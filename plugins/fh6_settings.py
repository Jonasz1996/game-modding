"""Plugin: FH6 Game-instellingen.

Bewerkt de gewone (onversleutelde) instellingsbestanden van Forza Horizon 6 via dezelfde bron als de andere
FH6-plugins (SMB-share of lokale map):

  Grafisch    <share>/Users/<gebruiker>/AppData/Local/ForzaHorizon6/LocalStorage_Shared/
              ForzaUserConfigSelections/UserConfigSelections
              Het grafische menu van de game (<selections>) plus verborgen waarden (<settings>): FOV per camera,
              spiegels, cubemaps, resolutie, scherpte. De game schrijft dit bestand bij afsluiten.
  Weer & tijd media/ of mediapc/ Weather/*.xml, TimeOfDay/*.xml, Sky/*.xml
  Rendering   mediapc/Rendering/*.xml (DatabaseFile-formaat), LensFlare, Water, Tracks, PhotoModeEffectPresets.xml

Bestanden uit media/ worden nooit overschreven: een gewijzigde versie gaat naar mediapc/ (wint van media/).
Versleutelde bestanden (bv. media/Rendering.zip, methode 22) worden herkend en alleen als 'niet leesbaar' getoond.

Bewerken gebeurt per attribuut, in de tekst zelf: opmaak, commentaar, BOM en CRLF blijven precies zoals ze waren.
Vóór elke schrijfactie gaat een kopie (met sha256) naar ModLab-backups/instellingen/<stempel>/ op de game-pc
(lokale bron: data/backups/settings/). Schrijven en herstellen worden geweigerd als forzahorizon6.exe draait.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import threading
import time
import xml.etree.ElementTree as ET

from fastapi import HTTPException

from plugins import fh6_gamefiles as G
from plugins import ai_settings as AS
from plugins import fh6_settings_info as I
from plugins import fh6_settings_presets as PR

ID = "fh6_settings"
NAME = "FH6 Game-instellingen"
OPS = []

USERCONFIG_TAIL = "AppData/Local/ForzaHorizon6/LocalStorage_Shared/ForzaUserConfigSelections/UserConfigSelections"
GROUPS = {
    "weer": {"dirs": ["Weather", "TimeOfDay", "Sky"], "files": []},
    "rendering": {"dirs": ["Rendering", "LensFlare", "Water", "Tracks"], "files": ["PhotoModeEffectPresets.xml"]},
    # bandenrook/stof/spray en brokstukken (plat in media/Physics); de Bandenrook-editor (fh6_tirefx) bouwt hierop
    "effecten": {"dirs": [], "files": ["Physics/TireEffectsDefinitions.xml", "Physics/BreakEffects.xml"]},
}
FILE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_ .\-]{0,80}\.xml", re.I)
BACKUP_DIR = "ModLab-backups"
SUBDIR = "instellingen"
ID_RE = re.compile(r"\d{8}_\d{6}(_\d+)?")
MAX_SIZE = 2_000_000

# =====================================================================================================
# Attributen lezen en bewerken in de tekst zelf
# =====================================================================================================
TOKEN = re.compile(
    r"<!--(?P<comment>.*?)-->|<!\[CDATA\[.*?\]\]>|<\?.*?\?>|<![^>]*>"
    r"|<(?P<close>/?)(?P<tag>[A-Za-z_][\w.:\-]*)(?P<attrs>(?:\s+[^\s=/>]+\s*=\s*(?:\"[^\"]*\"|'[^']*'))*)\s*(?P<self>/?)>",
    re.S)
ATTR = re.compile(r"([^\s=/>]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')")
KEY_ATTRS = {"id", "name", "path", "type", "tags", "Name", "preset1", "preset2"}
BOOL = {"true", "false"}
INT = re.compile(r"[+-]?\d+")
FLOAT = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?")


def kind_of(v: str) -> str:
    s = v.strip()
    if s.lower() in BOOL:
        return "bool"
    if INT.fullmatch(s):
        return "int"
    if FLOAT.fullmatch(s):
        return "float"
    return "text"


def _label(tag, attrs):
    d = {a: v for a, v, *_ in attrs}
    for k in ("id", "name", "Name", "path"):
        if d.get(k):
            return f"{tag}[{d[k]}]"
    if d.get("preset1") and d.get("preset2"):
        return f"{tag}[{d['preset1']} → {d['preset2']}]"
    if d.get("tags"):
        return f"{tag}[{d['tags']}]"
    return tag


def scan(text: str):
    """Alle bewerkbare attributen: [{key, path, tag, attr, value, kind, line, section}].
    key = '<elementnummer>.<attribuutnummer>' en blijft gelijk zolang de structuur niet verandert."""
    fields, stack, n, section, top = [], [], 0, "", {}
    for m in TOKEN.finditer(text):
        if m.group("comment") is not None:
            c = " ".join(m.group("comment").split())
            if c and len(c) < 160:
                section = c
            continue
        tag = m.group("tag")
        if not tag:
            continue
        if m.group("close"):
            while stack:
                if stack.pop()[0] == tag:
                    break
            continue
        astr, a0 = m.group("attrs") or "", m.start("attrs")
        attrs = []
        for am in ATTR.finditer(astr):
            g = 2 if am.group(2) is not None else 3
            attrs.append((am.group(1), am.group(g), a0 + am.start(g), a0 + am.end(g)))
        label = _label(tag, attrs)
        if label == tag and tag in ("element", "Element", "item", "Item", "Level", "level"):
            cnt = stack[-1][2] if stack else top
            cnt[tag] = cnt.get(tag, 0) + 1
            label = f"{tag} #{cnt[tag]}"  # lijsten (bv. schaduwcascades) nummeren
        path = [s[1] for s in stack] + [label]
        line = text.count("\n", 0, m.start()) + 1
        for ai, (a, v, s, e) in enumerate(attrs):
            if a in KEY_ATTRS or a.startswith("xmlns"):
                continue
            fields.append({"key": f"{n}.{ai}", "path": path, "tag": tag, "attr": a, "value": v,
                           "kind": kind_of(v), "line": line, "section": section, "span": (s, e)})
        if not m.group("self"):
            stack.append((tag, label, {}))
        n += 1
    return fields


def clean_value(f, new):
    new = str(new).strip()
    k = f["kind"]
    if k == "bool":
        if new.lower() not in BOOL:
            raise HTTPException(400, f"{f['attr']} ({' › '.join(f['path'])}): verwacht true of false, kreeg '{new}'")
        old = f["value"].strip()
        return new.lower().capitalize() if old[:1].isupper() else new.lower()
    if k in ("int", "float"):
        new = new.replace(",", ".")
        if k == "int" and not INT.fullmatch(new):
            raise HTTPException(400, f"{f['attr']} ({' › '.join(f['path'])}): verwacht een geheel getal, kreeg '{new}'")
        if k == "float" and not (FLOAT.fullmatch(new) or INT.fullmatch(new)):
            raise HTTPException(400, f"{f['attr']} ({' › '.join(f['path'])}): verwacht een getal, kreeg '{new}'")
        old = f["value"].strip()
        if k == "float" and INT.fullmatch(new) and "." in old and "e" not in old.lower():
            new = f"{int(new)}.{'0' * max(1, len(old.split('.')[1]))}"  # zelfde opmaak als het origineel
        return new
    if any(c in new for c in "\"<>&\r\n"):
        raise HTTPException(400, f"{f['attr']}: tekens \" < > & en regeleinden zijn niet toegestaan")
    if len(new) > 200:
        raise HTTPException(400, f"{f['attr']}: waarde te lang")
    return new


def apply_edits(text: str, edits: dict):
    """edits = {key: nieuwe waarde}. Geeft (nieuwe tekst, [wijzigingen]) terug."""
    by_key = {f["key"]: f for f in scan(text)}
    todo = []
    for key, new in (edits or {}).items():
        f = by_key.get(str(key))
        if not f:
            raise HTTPException(400, f"onbekend veld {key} (is het bestand intussen veranderd? Herlaad de pagina)")
        v = clean_value(f, new)
        if v != f["value"]:
            todo.append((f, v))
    out = text
    for f, v in sorted(todo, key=lambda x: x[0]["span"][0], reverse=True):
        s, e = f["span"]
        out = out[:s] + v + out[e:]
    changes = [{"key": f["key"], "path": " › ".join(f["path"]), "attr": f["attr"], "old": f["value"], "new": v,
                "line": f["line"]} for f, v in sorted(todo, key=lambda x: x[0]["span"][0])]
    return out, changes


def parse_check(text: str):
    """None als de XML klopt, anders de foutmelding."""
    try:
        ET.fromstring(text.lstrip("﻿").encode("utf-8"))
        return None
    except ET.ParseError as e:
        return str(e)


def decode(raw: bytes):
    """(tekst, bom) of (None, None) als het geen leesbare tekst-XML is (bv. versleuteld)."""
    if not raw or b"\x00" in raw[:4096]:
        return None, None
    bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = raw.decode("cp1252")
        except UnicodeDecodeError:
            return None, None
    if not text.lstrip().startswith("<"):
        return None, None
    return text, bom


def encode(text: str, bom: bool) -> bytes:
    return (b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8")


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# =====================================================================================================
# Betekenis van de menu-opties in UserConfigSelections (afgeleid van de waarden en het FH-menu; 'gok' = geschat)
# =====================================================================================================
Q = {"0": "Laag|Low", "1": "Middel|Medium", "2": "Hoog|High", "3": "Ultra|Ultra", "4": "Extreme|Extreme"}
QOFF = {"0": "Uit|Off", "1": "Laag|Low", "2": "Middel|Medium", "3": "Hoog|High", "4": "Ultra|Ultra",
        "5": "Extreme|Extreme"}
ONOFF = {"0": "Uit|Off", "1": "Aan|On"}
# id: (nl, en, keuzes, geschat, uitleg nl, uitleg en)
OPTIONS = {
    "UseDynamicOptimization": ("Dynamische optimalisatie", "Dynamic optimisation", ONOFF, False,
                               "De game verlaagt zelf instellingen als de framerate zakt.",
                               "The game lowers settings by itself when the frame rate drops."),
    "FrameRate": ("Framerate-limiet", "Frame rate limit", None, True, "Maximale fps (waarde is een stand in het menu).",
                  "Maximum fps (value is a menu step)."),
    "VSync": ("V-Sync", "V-Sync", ONOFF, False, "Synchroniseert met de monitor: geen tearing, iets meer vertraging.",
              "Syncs with the monitor: no tearing, slightly more latency."),
    "EnableHDR": ("HDR", "HDR", ONOFF, False, "HDR-weergave (alleen met een HDR-scherm).", "HDR output (HDR display only)."),
    "MotionBlurAmount": ("Motion blur", "Motion blur", {"0": "Uit|Off", "1": "Kort|Short", "2": "Lang|Long"}, True,
                         "Bewegingsonscherpte bij snelheid.", "Motion blur at speed."),
    "ShowFPS": ("FPS tonen", "Show FPS", ONOFF, False, "Toont de framerate in beeld.", "Shows the frame rate on screen."),
    "ResolutionScaling": ("Resolutieschaal", "Resolution scaling", None, True, "Interne renderresolutie.",
                          "Internal render resolution."),
    "DLSSMode": ("NVIDIA DLSS", "NVIDIA DLSS", None, True, "DLSS-stand (0 = uit, hoger = meer prestaties, minder scherp).",
                 "DLSS mode (0 = off, higher = more performance, less sharp)."),
    "DLSSGMode": ("DLSS Frame Generation", "DLSS Frame Generation", ONOFF, True, "Extra tussenbeelden (RTX 40+).",
                  "Generated extra frames (RTX 40+)."),
    "FSR3Mode": ("AMD FSR", "AMD FSR", None, True, "FSR-stand (0 = uit).", "FSR mode (0 = off)."),
    "XeSSMode": ("Intel XeSS", "Intel XeSS", None, True, "XeSS-stand (0 = uit).", "XeSS mode (0 = off)."),
    "REFLEXMode": ("NVIDIA Reflex", "NVIDIA Reflex", None, True, "Minder invoervertraging.", "Lower input latency."),
    "NVIDIATech": ("NVIDIA-technieken", "NVIDIA technologies", ONOFF, True, "Gebruik DLSS/Reflex in plaats van FSR/XeSS.",
                   "Use DLSS/Reflex instead of FSR/XeSS."),
    "CarLOD": ("Auto-detail", "Car detail", Q, False, "Detail van auto's, ook die van anderen.",
               "Detail of cars, including other cars."),
    "EnvStreamingTex": ("Omgevingstexturen", "Environment textures", Q, False, "Scherpte van de texturen van de wereld.",
                        "Sharpness of the world textures."),
    "GeometryQuality": ("Geometrie", "Geometry", Q, False, "Detail en zichtafstand van gebouwen, bomen en terrein.",
                        "Detail and draw distance of buildings, trees and terrain."),
    "ReflectionQuality": ("Reflecties", "Reflections", Q, False, "Kwaliteit van de omgevingsreflecties.",
                          "Quality of environment reflections."),
    "SSRQuality": ("Schermreflecties (SSR)", "Screen-space reflections", Q, False, "Reflecties op natte weg en lak.",
                   "Reflections on wet roads and paint."),
    "RTReflectionQuality": ("Ray-traced reflecties", "Ray-traced reflections", QOFF, True, "Ray tracing voor reflecties.",
                            "Ray tracing for reflections."),
    "ShadowQuality": ("Schaduwen", "Shadows", Q, False, "Scherpte en afstand van schaduwen.",
                      "Sharpness and distance of shadows."),
    "NightShadows": ("Schaduwen 's nachts", "Night shadows", ONOFF, False, "Schaduwen van koplampen 's nachts.",
                     "Headlight shadows at night."),
    "SSGIQuality": ("Indirect licht (SSGI)", "Indirect light (SSGI)", QOFF, True, "Licht dat terugkaatst op het scherm.",
                    "Bounced light computed on screen."),
    "RTGIQuality": ("Ray-traced indirect licht", "Ray-traced GI", QOFF, True, "Ray tracing voor indirect licht.",
                    "Ray tracing for indirect light."),
    "ShaderQuality": ("Shaders", "Shaders", Q, False, "Kwaliteit van materialen en lichtberekening.",
                      "Quality of materials and lighting."),
    "AudioQuality": ("Audiokwaliteit", "Audio quality", Q, True, "Aantal geluiden tegelijk en hun kwaliteit.",
                     "Number of simultaneous sounds and their quality."),
    "DeformableSnowQuality": ("Vervormbare sneeuw", "Deformable snow", Q, True, "Sporen in sneeuw en modder.",
                              "Tracks in snow and mud."),
    "ParticlesSettings": ("Deeltjes-effecten", "Particle effects", Q, False, "Rook, stof en spatten.",
                          "Smoke, dust and splashes."),
    "VolumetricFogQuality": ("Volumetrische mist", "Volumetric fog", Q, False, "Mist en lichtbundels.",
                             "Fog and light shafts."),
    "LensEffects": ("Lenseffecten", "Lens effects", Q, True, "Lens flares en gloed.", "Lens flares and glow."),
    "MotionBlurQuality": ("Motion-blur-kwaliteit", "Motion blur quality", Q, True, "Gladheid van de motion blur.",
                          "Smoothness of the motion blur."),
    "TAA": ("TAA", "TAA", ONOFF, True, "Temporele anti-aliasing.", "Temporal anti-aliasing."),
    "DLAA": ("DLAA", "DLAA", ONOFF, True, "NVIDIA anti-aliasing op volle resolutie.", "NVIDIA anti-aliasing at native "
             "resolution."),
    "FSR3AA": ("FSR native AA", "FSR native AA", ONOFF, True, "AMD anti-aliasing op volle resolutie.",
               "AMD anti-aliasing at native resolution."),
    "XeSSAA": ("XeSS native AA", "XeSS native AA", ONOFF, True, "Intel anti-aliasing op volle resolutie.",
               "Intel anti-aliasing at native resolution."),
}
SETTING_GROUPS = [
    ("cam", "Camera (FOV)", "Camera (FOV)", re.compile(r"FOV$")),
    ("beeld", "Beeld", "Display", re.compile(r"^(Resolution|Fullscreen|PresentInterval|MonitorRefresh|ShowFPS|UIScale|"
                                            r"AllowScreenTearing|EnablePCHDR|UseDynamicOptimization|StreamerMode)")),
    ("scherp", "Scherpte", "Sharpness", re.compile(r"Sharpness$")),
    ("spiegel", "Spiegels", "Mirrors", re.compile(r"Mirror")),
    ("refl", "Reflecties en cubemaps", "Reflections and cubemaps", re.compile(r"Cubemap|Reflection|EnvMap|Windshield")),
    ("auto", "Auto's en detail", "Cars and detail", re.compile(r"Car|LOD|AIDrivers|Collidable")),
]
DYNAMIC = ["Low", "Medium", "High", "Ultra", "Extreme", "Default"]
BOOL_SETTINGS = ("Fullscreen", "ShowFPS", "AllowScreenTearing", "EnablePCHDR", "StreamerMode", "KeepCarsClean",
                 "EnableWindshieldReflections", "HalfRateMirror", "CollidablesInMirror", "ParticlesInMirror",
                 "LOD3CarsInMirror", "CollidableShadows", "UIHUDGlassCaptureEnabled", "UseLowQualityAIDrivers")


def userconfig_meta(fields):
    """Per veld: groep, nette naam (nl/en), uitleg en keuzes voor de GUI."""
    meta = {}
    for f in fields:
        p = f["path"]
        if len(p) >= 3 and p[-2] == "selections" and f["attr"] == "value":
            oid = p[-1][len("option["):-1] if p[-1].startswith("option[") else p[-1]
            nl, en, choices, guess, hnl, hen = OPTIONS.get(oid, (oid, oid, None, True, "", ""))
            meta[f["key"]] = {"group": "menu", "group_nl": "Menu-opties", "group_en": "Menu options", "nl": nl,
                              "en": en, "help_nl": hnl, "help_en": hen, "id": oid, "choices": choices,
                              "guess": guess, "simple": True}
        elif len(p) >= 3 and p[-2] == "settings":
            name = p[-1]
            g = next((x for x in SETTING_GROUPS if x[3].search(name)), ("rest", "Overig", "Other", None))
            info = I.describe("UserConfigSelections", f)
            nl, en = (info["nl"], info["en"])
            if f["attr"] != "value":
                nl, en = f"{nl} · {f['attr']}", f"{en} · {f['attr']}"
            m = {"group": g[0], "group_nl": g[1], "group_en": g[2], "id": name, "nl": nl, "en": en,
                 "help_nl": info["help_nl"] if f["attr"] == "value" else "",
                 "help_en": info["help_en"] if f["attr"] == "value" else "",
                 "min": info["min"], "max": info["max"], "simple": f["attr"] in ("value", "dynamicValue", "min", "max")}
            if f["attr"] == "dynamicValue":
                m["choices"] = {v: v for v in DYNAMIC}
                m["help_nl"] = "Niveau dat de game automatisch kiest (alleen gebruikt als isDynamic = 1)."
                m["help_en"] = "Level the game picks automatically (only used when isDynamic = 1)."
            elif f["attr"] in ("isDynamic", "Active") or (name in BOOL_SETTINGS and f["attr"] == "value"):
                m["choices"] = ONOFF
            meta[f["key"]] = m
    return meta


# =====================================================================================================
# Endpoints
# =====================================================================================================
def register(app, C):
    CFG = C.DATA / "fh6_settings.json"

    def load_cfg():
        try:
            return json.loads(CFG.read_text())
        except (OSError, ValueError):
            return {}

    def need(attr):
        if not getattr(C, attr, None):
            raise HTTPException(503, "game-bron niet beschikbaar (FH6 Audio-plugin niet geladen)")
        return getattr(C, attr)()

    def game():
        return need("game_fs")

    def share():
        return need("share_fs")

    def gpath():
        return C.game_path() if getattr(C, "game_path", None) else ""

    def running():
        try:
            return G.game_running(game())
        except HTTPException:
            return None

    def refuse_if_running():
        G.refuse_if_running(game())

    # ---------------------------------------------------------------- UserConfigSelections zoeken
    def find_userconfig(s):
        cfg = load_cfg()
        if cfg.get("userconfig"):
            real = s.find(cfg["userconfig"])
            return real, "ingesteld"
        users = s.find("Users")
        if not users:
            return None, "map Users niet gevonden op de bron"
        try:
            names = [e.name for e in s.listdir(users) if e.is_dir]
        except Exception:
            names = []
        hits = []
        for u in names:
            if u.lower() in ("public", "default", "default user", "all users"):
                continue
            real = s.find(f"{users}/{u}/{USERCONFIG_TAIL}")
            if real:
                hits.append((s.size(real) or 0, real))
        if not hits:
            return None, "geen UserConfigSelections gevonden onder Users/*/" + USERCONFIG_TAIL
        return sorted(hits)[-1][1], "automatisch gevonden"

    @app.get("/api/settings/status")
    def status():
        out = {"game_running": None, "userconfig": None, "userconfig_note": "", "source": None, "error": None}
        try:
            g = game()
            out["source"] = g.desc
            out["game_running"] = G.game_running(g)
            out["userconfig"], out["userconfig_note"] = find_userconfig(share())
        except HTTPException as e:
            out["error"] = e.detail
        out["userconfig_setting"] = load_cfg().get("userconfig", "")
        return out

    @app.post("/api/settings/userconfig_path")
    def set_userconfig_path(body: dict):
        p = "/".join(x for x in re.split(r"[\\/]+", str(body.get("path") or "")) if x and x != ".")
        if ".." in p.split("/"):
            raise HTTPException(400, "ongeldig pad")
        if p and not p.lower().endswith("userconfigselections"):
            raise HTTPException(400, "het pad moet eindigen op UserConfigSelections")
        cfg = load_cfg()
        cfg["userconfig"] = p
        CFG.write_text(json.dumps(cfg, indent=1))
        return status()

    # ---------------------------------------------------------------- bestanden
    def check_rel(rel):
        parts = [x for x in str(rel or "").split("/") if x]
        exact = {f.lower(): f for g in GROUPS.values() for f in g["files"]}
        if "/".join(parts).lower() in exact:
            return exact["/".join(parts).lower()]
        dirs = {d.lower(): d for g in GROUPS.values() for d in g["dirs"]}
        if len(parts) != 2 or parts[0].lower() not in dirs or not FILE_NAME.fullmatch(parts[1]):
            raise HTTPException(400, f"bestand niet toegestaan: {rel}")
        return f"{dirs[parts[0].lower()]}/{parts[1]}"

    def resolve(fid):
        """fid = 'userconfig' of 'game:<map>/<bestand>.xml' -> (fs, echt pad om te lezen, pad om te schrijven,
        herkomst, fs-naam voor back-ups)."""
        if fid == "userconfig":
            s = share()
            real, note = find_userconfig(s)
            if not real:
                raise HTTPException(404, f"UserConfigSelections: {note}")
            return s, real, real, "userconfig", "share"
        if not str(fid).startswith("game:"):
            raise HTTPException(400, "onbekend bestand")
        rel = check_rel(fid[5:])
        g = game()
        own = g.find("mediapc/" + rel)
        if own:
            return g, own, own, "mediapc", "game"
        orig = g.find("media/" + rel)
        if not orig:
            raise HTTPException(404, f"{rel} bestaat niet in media/ of mediapc/")
        folder, _, name = ("mediapc/" + rel).rpartition("/")
        dst = f"{g.find(folder) or folder}/{name}"
        return g, orig, dst, "media", "game"

    def read(f, real):
        size = f.size(real)
        if size is not None and size > MAX_SIZE:
            raise HTTPException(400, f"bestand te groot om hier te bewerken ({size} bytes)")
        return f.read_bytes(real)

    def list_group(group):
        """Bestanden van een groep zonder ze te openen: [{rel, media, mediapc, size, real}]."""
        g = game()
        out = {}

        def add(rel, where, real):
            e = out.setdefault(rel.lower(), {"rel": rel, "media": False, "mediapc": False, "size": 0})
            e[where] = True
            if where == "mediapc" or not e["mediapc"]:
                e["size"] = g.size(real) or 0
                e["real"] = real

        for d in GROUPS[group]["dirs"]:
            for where in ("media", "mediapc"):
                real_dir = g.find(f"{where}/{d}")
                if not real_dir:
                    continue
                try:
                    ents = g.listdir(real_dir)
                except Exception:
                    continue
                for e in ents:
                    if not e.is_dir and FILE_NAME.fullmatch(e.name):
                        add(f"{d}/{e.name}", where, f"{real_dir}/{e.name}")
        for name in GROUPS[group]["files"]:
            for where in ("media", "mediapc"):
                real = g.find(f"{where}/{name}")
                if real:
                    add(name, where, real)
        return sorted(out.values(), key=lambda x: x["rel"].lower())

    @app.get("/api/settings/files")
    def files(group: str):
        if group not in GROUPS:
            raise HTTPException(400, "groep moet weer, rendering of effecten zijn")
        g = game()
        items = list_group(group)
        for it in items:
            try:
                with g.open(it["real"]) as fh:
                    head = fh.read(4096)
                it["readable"] = decode(head)[0] is not None
            except Exception:
                it["readable"] = False
            it.pop("real", None)
            it["info"] = I.file_info(it["rel"])
            folder = it["rel"].split("/")[0] if "/" in it["rel"] else ""
            it["media_zip"] = bool(not it["media"] and folder and g.find(f"media/{folder}.zip"))
        return {"group": group, "source": g.desc, "files": items,
                "topics": [{"id": t, "nl": nl, "en": en} for t, nl, en in I.TOPICS]}

    def load(fid):
        f, real, dst, origin, fsname = resolve(fid)
        raw = read(f, real)
        text, bom = decode(raw)
        return f, real, dst, origin, fsname, raw, text, bom

    @app.get("/api/settings/file")
    def file_get(id: str):
        f, real, dst, origin, fsname, raw, text, bom = load(id)
        base = {"id": id, "path": real, "target": dst, "origin": origin, "sha": sha(raw), "size": len(raw)}
        if text is None:
            return {**base, "readable": False, "fields": [], "note": "geen leesbare tekst (versleuteld of binair)"}
        fields = scan(text)
        out = [{k: v for k, v in x.items() if k != "span"} for x in fields]
        res = {**base, "readable": True, "fields": out, "parse_error": parse_check(text),
               "text": text if len(text) < 400_000 else text[:400_000] + "\n… (ingekort)",
               "mod_notes": I.mod_notes(text)}
        if origin == "userconfig":
            res["meta"] = userconfig_meta(fields)
            res["orig_source"] = "none"
            return res
        rel = id[5:]
        res["info"] = I.file_info(rel)
        for x in out:
            x["info"] = I.describe(rel, x)
        res["orig_source"] = "self" if origin == "media" else original_values(f, rel, out)
        return res

    def original_values(g, rel, out):
        """Vul x['orig'] in met de waarde uit media/ (het origineel), als dat een leesbaar los bestand is."""
        real = g.find("media/" + rel)
        if not real:
            folder = rel.split("/")[0]
            return "encrypted" if folder and g.find(f"media/{folder}.zip") else "none"
        try:
            text, _ = decode(read(g, real))
        except HTTPException:
            text = None
        if text is None:
            return "encrypted"
        seen, orig = {}, {}
        for x in scan(text):
            k = (tuple(x["path"]), x["attr"])
            n = seen.get(k, 0)
            seen[k] = n + 1
            orig[k + (n,)] = x["value"]
        seen = {}
        for x in out:
            k = (tuple(x["path"]), x["attr"])
            n = seen.get(k, 0)
            seen[k] = n + 1
            if k + (n,) in orig:
                x["orig"] = orig[k + (n,)]
            else:
                x["orig_missing"] = True
        return "media"

    def build(body):
        fid = str(body.get("id") or "")
        f, real, dst, origin, fsname, raw, text, bom = load(fid)
        if text is None:
            raise HTTPException(400, "dit bestand is niet leesbaar (versleuteld of binair) en kan hier niet bewerkt worden")
        if body.get("sha") and body["sha"] != sha(raw):
            raise HTTPException(409, "het bestand is veranderd sinds je het opende (door de game of een andere mod). "
                                     "Herlaad en voer je wijzigingen opnieuw in.")
        new, changes = apply_edits(text, body.get("edits") or {})
        before, after = parse_check(text), parse_check(new)
        if after and not before:
            raise HTTPException(400, f"na de wijziging is de XML ongeldig: {after}")
        diff = "".join(difflib.unified_diff(text.splitlines(True), new.splitlines(True),
                                            fromfile=real, tofile=dst, n=1))
        return {"f": f, "real": real, "dst": dst, "origin": origin, "fsname": fsname, "raw": raw,
                "data": encode(new, bom), "changes": changes, "diff": diff, "parse_error": after}

    @app.post("/api/settings/preview")
    def preview(body: dict):
        b = build(body)
        return {"target": b["dst"], "origin": b["origin"], "changes": b["changes"], "diff": b["diff"],
                "parse_error": b["parse_error"], "game_running": running(),
                "new_file": b["origin"] == "media"}

    # ---------------------------------------------------------------- back-ups
    def target():
        """(fs, map) waar de back-ups van deze plugin staan."""
        g = game()
        if G.is_smb(g):
            gp = gpath()
            parent = gp.rsplit("/", 1)[0] if "/" in gp else ""
            return share(), G.join(parent, BACKUP_DIR, SUBDIR)
        from plugins.fh6_cars import LocalFS
        d = C.DATA / "backups" / "settings"
        d.mkdir(parents=True, exist_ok=True)
        return LocalFS(d), ""

    def fs_by_name(name):
        return share() if name == "share" else game()

    def write_json(fs, rel, obj):
        with G.open_write(fs, rel) as fh:
            fh.write(json.dumps(obj, indent=1).encode("utf-8"))

    def make_backup(items, label, auto=False):
        """items = [(fs-naam, pad)]; ontbrekende bestanden komen in 'absent' (bij herstel weer verwijderd)."""
        tfs, root = target()
        stamp = time.strftime("%Y%m%d_%H%M%S")
        bid, n = stamp, 1
        while tfs.find(G.join(root, bid)):
            n += 1
            bid = f"{stamp}_{n}"
        base = G.join(root, bid)
        man = {"id": bid, "label": label, "auto": auto, "created": time.time(), "game_path": gpath(),
               "files": [], "absent": [], "restores": []}
        for fsname, rel in items:
            f = fs_by_name(fsname)
            real = f.find(rel)
            if real:
                size, h = G.copy(f, real, tfs, G.join(base, "files", fsname, real))
                man["files"].append({"fs": fsname, "rel": real, "size": size, "sha256": h})
            else:
                man["absent"].append({"fs": fsname, "rel": rel})
        write_json(tfs, G.join(base, "manifest.json"), man)
        return man

    def load_backup(bid):
        if not ID_RE.fullmatch(bid or ""):
            raise HTTPException(400, "ongeldig back-up-id")
        tfs, root = target()
        try:
            man = json.loads(tfs.read_bytes(G.join(root, bid, "manifest.json")).decode("utf-8"))
        except Exception:
            raise HTTPException(404, "back-up niet gevonden")
        return tfs, root, man

    def allowed(fsname, rel):
        parts = rel.split("/")
        if ".." in parts:
            return False
        if fsname == "share":
            return rel.lower().endswith("userconfigselections")
        if len(parts) < 2 or parts[0].lower() != "mediapc":
            return False
        try:
            check_rel("/".join(parts[1:]))
            return True
        except HTTPException:
            return False

    @app.post("/api/settings/save")
    def save(body: dict):
        b = build(body)
        if not b["changes"]:
            raise HTTPException(400, "geen wijzigingen")
        refuse_if_running()
        if not allowed(b["fsname"], b["dst"]):
            raise HTTPException(400, f"schrijven naar {b['dst']} is niet toegestaan")
        label = (f"instellingen: {b['dst'].rsplit('/', 1)[-1]} "
                 f"({len(b['changes'])} wijziging{'en' if len(b['changes']) != 1 else ''})")
        man = make_backup([(b["fsname"], b["dst"])], label)
        f = b["f"]
        try:
            with G.open_write(f, b["dst"]) as fh:
                fh.write(b["data"])
            back = f.read_bytes(b["dst"])
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(502, f"schrijven mislukt: {type(e).__name__}: {e} (back-up {man['id']})")
        if sha(back) != sha(b["data"]):
            raise HTTPException(502, f"controle mislukt: {b['dst']} is na het schrijven anders dan verwacht "
                                     f"(terugzetten: back-up {man['id']})")
        if b["fsname"] == "game" and getattr(C, "owncopy_register", None) and (
                b["origin"] == "media" or any(r["name"].lower() == b["dst"].lower() for r in C.owncopy_records("preset"))):
            C.owncopy_register("preset", [b["dst"]], f"instellingen: {len(b['changes'])} wijziging(en)")
        idx_forget(str(body.get("id") or ""))
        return {"saved": True, "target": b["dst"], "backup": man["id"], "changes": b["changes"],
                "sha": sha(back), "new_file": b["origin"] == "media"}

    @app.get("/api/settings/backups")
    def backups():
        tfs, root = target()
        real = tfs.find(root) if root else ""
        if real is None:
            return []
        out = []
        try:
            ents = tfs.listdir(real)
        except Exception:
            return []
        for e in ents:
            if not e.is_dir or not ID_RE.fullmatch(e.name):
                continue
            try:
                m = json.loads(tfs.read_bytes(G.join(real, e.name, "manifest.json")).decode("utf-8"))
            except Exception:
                continue
            out.append({"id": m["id"], "label": m.get("label", ""), "auto": m.get("auto", False),
                        "created": m.get("created"), "files": [x["rel"] for x in m.get("files", [])],
                        "absent": [x["rel"] for x in m.get("absent", [])], "restores": m.get("restores", [])})
        return sorted(out, key=lambda x: x["id"], reverse=True)

    @app.post("/api/settings/restore")
    def restore(body: dict):
        bid = str(body.get("id") or "")
        tfs, root, man = load_backup(bid)
        refuse_if_running()
        items = [(x["fs"], x["rel"]) for x in man.get("files", []) + man.get("absent", [])]
        for fsname, rel in items:
            if not allowed(fsname, rel):
                raise HTTPException(400, f"back-up bevat een pad dat niet hersteld mag worden: {rel}")
        pre = make_backup(items, f"automatisch vóór herstel van {bid}", auto=True)
        done = []
        for x in man.get("files", []):
            f = fs_by_name(x["fs"])
            dst = f.find(x["rel"]) or x["rel"]
            n, h = G.copy(tfs, G.join(root, bid, "files", x["fs"], x["rel"]), f, dst)
            if h != x["sha256"]:
                raise HTTPException(502, f"{x['rel']}: sha256 van de back-up klopt niet; gestopt. "
                                         f"Staat van daarvoor: back-up {pre['id']}")
            done.append("teruggezet: " + x["rel"])
        for x in man.get("absent", []):
            f = fs_by_name(x["fs"])
            real = f.find(x["rel"])
            if real:
                f.remove(real)
                done.append("verwijderd (bestond toen nog niet): " + real)
        idx_forget(None)
        man.setdefault("restores", []).append({"at": time.time(), "auto_backup": pre["id"]})
        write_json(tfs, G.join(root, bid, "manifest.json"), man)
        return {"restored": True, "auto_backup": pre["id"], "actions": done}

    # ---------------------------------------------------------------- V3: Mijn eigen kopieën (soort preset)
    def oc_list():
        if not getattr(C, "owncopy_records", None):
            return []
        g = game()
        out = []
        for r in C.owncopy_records("preset"):
            real = g.find(r["name"])
            if not real:
                continue
            out.append({"id": r["name"], "name": real.split("/", 1)[-1], "names": [r["name"]], "files": [real],
                        "size": g.size(real) or 0, "when": r.get("updated"), "actions": ["revert"],
                        "note": "terugzetten = de game gebruikt weer het origineel uit media/"})
        return out

    def oc_revert(rel, dry_run=True, **_):
        if not any(r["name"].lower() == rel.lower() for r in C.owncopy_records("preset")):
            raise HTTPException(404, "deze eigen kopie is niet (meer) bekend")
        g = game()
        real = g.find(rel)
        if not real:
            return {"files": [], "log": ["niets te doen: de eigen kopie staat niet meer in mediapc"]}
        if not allowed("game", real) or not g.find("media/" + real.split("/", 1)[1]):
            raise HTTPException(409, "terugzetten kan niet: geen origineel in media/ voor " + real)
        plan = {"files": [real], "game_running": running()}
        if dry_run:
            return plan
        refuse_if_running()
        man = make_backup([("game", real)], f"eigen kopie terug naar origineel: {real.rsplit('/', 1)[-1]}")
        g.remove(real)
        return {**plan, "backup": man["id"], "log": [f"back-up: {man['id']}", f"verwijderd: {real}"]}

    if getattr(C, "owncopy_handler", None):
        C.owncopy_handler("preset", list=oc_list, revert=oc_revert)

    # voor fh6_tirefx (Bandenrook-editor): zelfde lezen, voorbeeld, back-up en eigen-kopie-registratie
    C.settings_file = file_get
    C.settings_preview = preview
    C.settings_save = save

    # =================================================================================================
    # Index, presets en AI-hulp
    # =================================================================================================
    IDX_DIR = C.DATA / "fh6_settings"
    IDX_FILE = IDX_DIR / "index.json"
    OWN_PRESETS = IDX_DIR / "presets.json"
    IDX_MAX_AGE = 12 * 3600
    IDX_PAUSE = float(os.environ.get("MODLAB_SETTINGS_IDX_PAUSE", "0.02"))
    idx_lock = threading.Lock()

    def idx_load():
        try:
            return json.loads(IDX_FILE.read_text())
        except (OSError, ValueError):
            return {"built": 0, "files": {}}

    def idx_save(idx):
        IDX_DIR.mkdir(parents=True, exist_ok=True)
        tmp = IDX_FILE.with_suffix(".part")
        tmp.write_text(json.dumps(idx, separators=(",", ":")))
        tmp.replace(IDX_FILE)

    def idx_forget(fid):
        """Na een schrijfactie: dat bestand (None = alles) bij de volgende vraag opnieuw lezen."""
        with idx_lock:
            idx = idx_load()
            if fid is None:
                idx["files"] = {k: dict(v, stale=True) for k, v in idx["files"].items()}
            elif fid in idx["files"]:
                idx["files"][fid]["stale"] = True
            else:
                return
            idx_save(idx)

    def idx_entry(fid):
        f, real, dst, origin, fsname, raw, text, bom = load(fid)
        if text is None:
            return None
        fields = scan(text)[:6000]
        return {"id": fid, "rel": "UserConfigSelections" if fid == "userconfig" else fid[5:], "size": len(raw),
                "origin": origin, "fields": [{"name": PR.field_name(x), "attr": x["attr"], "path": x["path"],
                                              "kind": x["kind"], "value": x["value"]} for x in fields]}

    def get_index(force=False):
        """Alle leesbare instellingsbestanden (weer + rendering + grafisch menu), licht en na elkaar gelezen.
        Wordt bewaard in data/fh6_settings/index.json en alleen opnieuw opgebouwd als hij ouder is dan 12 uur,
        bij 'vernieuwen', of per bestand nadat ModLab het veranderde."""
        with idx_lock:
            idx = idx_load()
            full = force or time.time() - idx.get("built", 0) > IDX_MAX_AGE or not idx.get("files")
            if full:
                ids = []
                for grp in ("weer", "rendering"):
                    ids += ["game:" + it["rel"] for it in list_group(grp) if (it.get("size") or 0) <= MAX_SIZE]
                ids.append("userconfig")
                old, idx = idx.get("files", {}), {"built": time.time(), "files": {}, "skipped": []}
            else:
                ids = [k for k, v in idx["files"].items() if v.get("stale")]
                old = {}
            for fid in ids:
                try:
                    e = idx_entry(fid)
                except HTTPException as ex:
                    if fid == "userconfig" or ex.status_code in (400, 404):
                        idx.setdefault("skipped", []).append(fid)
                        idx["files"].pop(fid, None)
                        continue
                    raise
                if e:
                    idx["files"][fid] = e
                else:
                    idx["files"].pop(fid, None)
                if IDX_PAUSE:
                    time.sleep(IDX_PAUSE)  # de share licht belasten
            if ids:
                idx_save(idx)
            return idx

    @app.get("/api/settings/index")
    def index_status():
        idx = idx_load()
        return {"built": idx.get("built") or None, "files": len(idx.get("files", {})),
                "fields": sum(len(v["fields"]) for v in idx.get("files", {}).values()),
                "stale": sum(1 for v in idx.get("files", {}).values() if v.get("stale"))}

    @app.post("/api/settings/index")
    def index_rebuild():
        get_index(force=True)
        return index_status()

    def describe_any(fid, rel, field):
        """Uitleg + bereik + keuzes, ook voor het grafische menu."""
        if fid == "userconfig":
            m = userconfig_meta([{**field, "key": "k"}]).get("k")
            if m:
                return {"nl": m["nl"], "en": m["en"], "help_nl": m.get("help_nl", ""), "help_en": m.get("help_en", ""),
                        "min": m.get("min"), "max": m.get("max"), "choices": m.get("choices"), "known": True}
            return {**I.describe("UserConfigSelections", field), "choices": None}
        return {**I.describe(rel, field), "choices": None}

    # ---------------------------------------------------------------- gemeenschappelijk: plan met meerdere bestanden
    def plan_build(plan):
        """plan = [{id, sha, edits}] -> [build()-resultaat] (controleert alles, schrijft niets)."""
        if not isinstance(plan, list) or not plan or len(plan) > 20:
            raise HTTPException(400, "leeg of te groot plan")
        seen, out = set(), []
        for p in plan:
            fid = str((p or {}).get("id") or "")
            if fid in seen:
                raise HTTPException(400, f"bestand twee keer in het plan: {fid}")
            seen.add(fid)
            b = build(p)
            if b["changes"]:
                b["id"] = fid
                out.append(b)
        return out

    def plan_public(bs):
        return {"files": [{"id": b["id"], "target": b["dst"], "origin": b["origin"], "changes": b["changes"],
                           "diff": b["diff"], "new_file": b["origin"] == "media", "parse_error": b["parse_error"]}
                          for b in bs],
                "n": sum(len(b["changes"]) for b in bs), "game_running": running()}

    @app.post("/api/settings/plan/preview")
    def plan_preview(body: dict):
        return plan_public(plan_build(body.get("plan")))

    @app.post("/api/settings/plan/apply")
    def plan_apply(body: dict):
        """Alles of niets controleren, dan één back-up van alle doelbestanden, dan schrijven en nalezen."""
        bs = plan_build(body.get("plan"))
        if not bs:
            raise HTTPException(400, "geen wijzigingen")
        refuse_if_running()
        for b in bs:
            if not allowed(b["fsname"], b["dst"]):
                raise HTTPException(400, f"schrijven naar {b['dst']} is niet toegestaan")
        n = sum(len(b["changes"]) for b in bs)
        what = re.sub(r"[\r\n]+", " ", str(body.get("label") or "plan"))[:80]
        man = make_backup([(b["fsname"], b["dst"]) for b in bs],
                          f"{what}: {n} wijziging{'en' if n != 1 else ''} in {len(bs)} bestand{'en' if len(bs) != 1 else ''}")
        done = []
        for b in bs:
            f = b["f"]
            try:
                with G.open_write(f, b["dst"]) as fh:
                    fh.write(b["data"])
                back = f.read_bytes(b["dst"])
            except Exception as e:
                raise HTTPException(502, f"schrijven van {b['dst']} mislukt: {type(e).__name__}: {e}. "
                                         f"Al geschreven: {', '.join(done) or 'niets'}. Alles terugzetten: back-up {man['id']}")
            if sha(back) != sha(b["data"]):
                raise HTTPException(502, f"controle mislukt: {b['dst']} is na het schrijven anders dan verwacht "
                                         f"(terugzetten: back-up {man['id']})")
            done.append(b["dst"])
            idx_forget(b["id"])
            if b["fsname"] == "game" and getattr(C, "owncopy_register", None) and (
                    b["origin"] == "media" or any(r["name"].lower() == b["dst"].lower() for r in C.owncopy_records("preset"))):
                C.owncopy_register("preset", [b["dst"]], f"{what}: {len(b['changes'])} wijziging(en)")
        return {"saved": True, "backup": man["id"], "files": done, "n": n,
                "new_files": [b["dst"] for b in bs if b["origin"] == "media"]}

    # ---------------------------------------------------------------- presets
    def own_presets():
        try:
            return json.loads(OWN_PRESETS.read_text())
        except (OSError, ValueError):
            return []

    def preset_public(p, own=False):
        return {"id": p["id"], "nl": p["nl"], "en": p.get("en") or p["nl"], "icon": p.get("icon", "⭐" if own else ""),
                "about_nl": p.get("about_nl", ""), "about_en": p.get("about_en", ""), "own": own,
                "rules": p["rules"], "created": p.get("created")}

    @app.get("/api/settings/presets")
    def presets_list():
        return {"presets": [preset_public(p) for p in PR.PRESETS] + [preset_public(p, True) for p in own_presets()]}

    @app.post("/api/settings/presets/own")
    def preset_own_add(body: dict):
        name = " ".join(str(body.get("name") or "").split())[:60]
        if len(name) < 2:
            raise HTTPException(400, "geef de preset een naam")
        try:
            rules = PR.check_rules(body.get("rules"))
        except ValueError as e:
            raise HTTPException(400, str(e))
        lst = own_presets()
        pid = "eigen_" + (re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:40] or "preset")
        base, k = pid, 2
        while any(p["id"] == pid for p in lst) or PR.by_id(pid):
            pid, k = f"{base}_{k}", k + 1
        about = " ".join(str(body.get("about") or "").split())[:400]
        p = {"id": pid, "nl": name, "en": name, "about_nl": about, "about_en": about, "rules": rules,
             "created": time.time()}
        lst.append(p)
        IDX_DIR.mkdir(parents=True, exist_ok=True)
        OWN_PRESETS.write_text(json.dumps(lst, indent=1))
        return preset_public(p, True)

    @app.delete("/api/settings/presets/own/{pid}")
    def preset_own_delete(pid: str):
        lst = own_presets()
        new = [p for p in lst if p["id"] != pid]
        if len(new) == len(lst):
            raise HTTPException(404, "eigen preset niet gevonden")
        OWN_PRESETS.write_text(json.dumps(new, indent=1))
        return {"deleted": pid}

    @app.post("/api/settings/presets/preview")
    def preset_preview(body: dict):
        """Wat een preset zou veranderen: rijen per instelling + een plan voor /plan/apply. Schrijft niets."""
        p = PR.by_id(str(body.get("id") or ""), own_presets())
        if not p:
            raise HTTPException(404, "preset niet gevonden")
        rules = p["rules"]
        idx = get_index()
        want = {r["name"].lower() for r in rules}
        todo = []
        for fid, e in idx["files"].items():
            names = {x["name"].lower() for x in e["fields"]}
            if any(r["name"].lower() in names and PR.file_matches(r, e["rel"]) for r in rules) and names & want:
                todo.append(fid)
        rows, plan, hits = [], [], {}
        for fid in sorted(todo, key=lambda x: (x != "userconfig", x.lower())):
            f, real, dst, origin, fsname, raw, text, bom = load(fid)
            if text is None:
                continue
            rel = "UserConfigSelections" if fid == "userconfig" else fid[5:]
            fields = scan(text)
            edits, rws, h = PR.apply_rules(rules, rel, fields, lambda x, fid=fid, rel=rel: describe_any(fid, rel, x))
            for i, n in h.items():
                hits[i] = hits.get(i, 0) + n
            for r in rws:
                rows.append({**r, "fid": fid, "file": rel, "target": dst, "origin": origin})
            if edits:
                plan.append({"id": fid, "sha": sha(raw), "edits": edits})
        rule_state = []
        for i, r in enumerate(rules):
            changed = sum(1 for x in rows if x["rule"] == i)
            rule_state.append({**r, "found": hits.get(i, 0), "changed": changed,
                               "state": "missing" if not hits.get(i) else "changed" if changed else "same"})
        return {"preset": preset_public(p, p in own_presets()), "rows": rows, "plan": plan, "rules": rule_state,
                "game_running": running(), "index_built": idx.get("built")}

    # ---------------------------------------------------------------- AI-hulp
    def build_candidates(sel):
        order, groups = [], {}
        for c in sel:
            if c["fid"] not in groups:
                order.append(c["fid"])
            groups.setdefault(c["fid"], []).append(c)
        cands = []
        for fid in order:
            try:
                f, real, dst, origin, fsname, raw, text, bom = load(fid)
            except HTTPException:
                continue
            if text is None:
                continue
            rel = "UserConfigSelections" if fid == "userconfig" else fid[5:]
            by_name = {}
            for x in scan(text):
                by_name.setdefault(PR.field_name(x).lower(), []).append(x)
            for c in groups[fid]:
                fl = by_name.get(c["name"].lower())
                if not fl:
                    continue
                kind = fl[0]["kind"]
                fl = [x for x in fl if x["kind"] == kind]
                info = describe_any(fid, rel, fl[0])
                choices = info.get("choices")
                cands.append({
                    "ref": f"S{len(cands) + 1}", "fid": fid, "rel": rel, "name": c["name"], "kind": kind,
                    "values": list(dict.fromkeys(x["value"] for x in fl))[:6], "count": len(fl),
                    "olds": {x["key"]: x["value"] for x in fl}, "sha": sha(raw), "target": dst, "origin": origin,
                    "nl": info.get("nl") or c["name"], "en": info.get("en") or c["name"],
                    "help_nl": info.get("help_nl") or "", "help_en": info.get("help_en") or "",
                    "min": info.get("min"), "max": info.get("max"),
                    "choices": {k: I18N_en(v) for k, v in choices.items()} if choices else None,
                    "choices_nl": {k: v.split("|")[0] for k, v in choices.items()} if choices else None})
        return cands

    def I18N_en(v):
        return v.split("|")[-1]

    def cand_public(c):
        return {k: c[k] for k in ("ref", "fid", "rel", "name", "kind", "values", "count", "nl", "en", "help_nl",
                                  "help_en", "min", "max", "choices", "choices_nl", "target", "origin")}

    def need_ai():
        ai = getattr(C, "ai", None)
        if not ai or not getattr(ai, "enqueue", None):
            raise HTTPException(503, "AI-assistent niet geladen")
        return ai

    @app.post("/api/settings/ai/ask")
    def ai_ask(body: dict):
        """Probleem in gewone taal -> kandidaat-instellingen + AI-taak in de wachtrij. Schrijft niets."""
        problem = " ".join(str(body.get("problem") or "").split())[:800]
        if len(problem) < 4:
            raise HTTPException(400, "beschrijf wat je wil veranderen (bv. 'als het regent zijn mijn ruiten te nat')")
        ai = need_ai()
        idx = get_index()
        sel = AS.select(problem, [{"id": k, "rel": v["rel"], "fields": v["fields"]} for k, v in idx["files"].items()],
                        lambda f, x: describe_any(f["id"], f["rel"], x), I.file_info)
        cands = build_candidates(sel)
        pub = [cand_public(c) for c in cands]
        if not cands:
            return {"ok": False, "candidates": [], "nothing": True}
        res = ai.enqueue("settings", "settings", "Game-instellingen: " + problem[:80],
                         {"problem": problem, "cands": cands}, wait=bool(body.get("wait")))
        return {**res, "candidates": pub}

    def advice_rows(adv, cands):
        by_ref = {c["ref"]: c for c in cands}
        rows, plans = [], {}
        for ch in adv.get("changes") or []:
            c = by_ref.get(ch["ref"])
            if not c:
                continue
            info = {"min": c.get("min"), "max": c.get("max")}
            rule = {"op": "set" if ch["mode"] == "to" else "mul", "value": ch["value"]}
            for key, old in c["olds"].items():
                nv = PR.new_value({"value": old, "kind": c["kind"]}, rule, info)
                if nv is None:
                    continue
                p = plans.setdefault(c["fid"], {"id": c["fid"], "sha": c["sha"], "edits": {}})
                p["edits"][key] = nv
                rows.append({"ref": c["ref"], "fid": c["fid"], "file": c["rel"], "key": key, "name": c["name"],
                             "nl": c["nl"], "en": c["en"], "old": old, "new": nv, "target": c["target"],
                             "origin": c["origin"], "why_nl": ch.get("why_nl", ""), "why_en": ch.get("why_en", ""),
                             "mode": ch["mode"], "value": ch["value"]})
        return rows, list(plans.values())

    @app.get("/api/settings/ai/result")
    def ai_result(job: str):
        ai = need_ai()
        j = ai.queue.get(job)
        if not j or j.get("kind") != "settings":
            raise HTTPException(404, "AI-taak niet gevonden")
        out = {"job": ai.queue.public(j), "candidates": [cand_public(c) for c in j["params"].get("cands", [])],
               "problem": j["params"].get("problem", "")}
        if j["status"] == "done" and isinstance(j.get("result"), dict):
            rows, plan = advice_rows(j["result"], j["params"].get("cands", []))
            out.update(advice=j["result"], rows=rows, plan=plan, game_running=running())
        return out

    @app.get("/api/settings/ai/history")
    def ai_history():
        ai = getattr(C, "ai", None)
        if not ai:
            return []
        return [{"id": j["id"], "status": j["status"], "label": j["label"], "created": j["created"]}
                for j in ai.queue.list() if j.get("kind") == "settings"][:20]
