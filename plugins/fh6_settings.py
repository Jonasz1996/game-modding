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
import re
import time
import xml.etree.ElementTree as ET

from fastapi import HTTPException

from plugins import fh6_gamefiles as G

ID = "fh6_settings"
NAME = "FH6 Game-instellingen"
OPS = []

USERCONFIG_TAIL = "AppData/Local/ForzaHorizon6/LocalStorage_Shared/ForzaUserConfigSelections/UserConfigSelections"
GROUPS = {
    "weer": {"dirs": ["Weather", "TimeOfDay", "Sky"], "files": []},
    "rendering": {"dirs": ["Rendering", "LensFlare", "Water", "Tracks"], "files": ["PhotoModeEffectPresets.xml"]},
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
    fields, stack, n, section = [], [], 0, ""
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
        path = [s[1] for s in stack] + [label]
        line = text.count("\n", 0, m.start()) + 1
        for ai, (a, v, s, e) in enumerate(attrs):
            if a in KEY_ATTRS or a.startswith("xmlns"):
                continue
            fields.append({"key": f"{n}.{ai}", "path": path, "tag": tag, "attr": a, "value": v,
                           "kind": kind_of(v), "line": line, "section": section, "span": (s, e)})
        if not m.group("self"):
            stack.append((tag, label))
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
Q = {"0": "Laag", "1": "Middel", "2": "Hoog", "3": "Ultra", "4": "Extreme"}
QOFF = {"0": "Uit", "1": "Laag", "2": "Middel", "3": "Hoog", "4": "Ultra", "5": "Extreme"}
ONOFF = {"0": "Uit", "1": "Aan"}
OPTIONS = {
    "UseDynamicOptimization": ("Dynamische optimalisatie", ONOFF, False),
    "FrameRate": ("Framerate-limiet", None, True),
    "VSync": ("V-Sync", ONOFF, False),
    "EnableHDR": ("HDR", ONOFF, False),
    "MotionBlurAmount": ("Motion blur", {"0": "Uit", "1": "Kort", "2": "Lang"}, True),
    "ShowFPS": ("FPS tonen", ONOFF, False),
    "ResolutionScaling": ("Resolutieschaal", None, True),
    "DLSSMode": ("NVIDIA DLSS", None, True),
    "DLSSGMode": ("DLSS Frame Generation", ONOFF, True),
    "FSR3Mode": ("AMD FSR", None, True),
    "XeSSMode": ("Intel XeSS", None, True),
    "REFLEXMode": ("NVIDIA Reflex", None, True),
    "NVIDIATech": ("NVIDIA-technieken", ONOFF, True),
    "CarLOD": ("Auto-detail", Q, False),
    "EnvStreamingTex": ("Omgevingstexturen", Q, False),
    "GeometryQuality": ("Geometrie", Q, False),
    "ReflectionQuality": ("Reflecties", Q, False),
    "SSRQuality": ("Schermreflecties (SSR)", Q, False),
    "RTReflectionQuality": ("Ray-traced reflecties", QOFF, True),
    "ShadowQuality": ("Schaduwen", Q, False),
    "NightShadows": ("Schaduwen 's nachts", ONOFF, False),
    "SSGIQuality": ("Indirect licht (SSGI)", QOFF, True),
    "RTGIQuality": ("Ray-traced indirect licht", QOFF, True),
    "ShaderQuality": ("Shaders", Q, False),
    "AudioQuality": ("Audiokwaliteit", Q, True),
    "DeformableSnowQuality": ("Vervormbare sneeuw", Q, True),
    "ParticlesSettings": ("Deeltjes-effecten", Q, False),
    "VolumetricFogQuality": ("Volumetrische mist", Q, False),
    "LensEffects": ("Lenseffecten", Q, True),
    "MotionBlurQuality": ("Motion-blur-kwaliteit", Q, True),
    "TAA": ("TAA", ONOFF, True),
    "DLAA": ("DLAA", ONOFF, True),
    "FSR3AA": ("FSR native AA", ONOFF, True),
    "XeSSAA": ("XeSS native AA", ONOFF, True),
}
SETTING_GROUPS = [
    ("Camera (FOV)", re.compile(r"FOV$")),
    ("Beeld", re.compile(r"^(Resolution|Fullscreen|PresentInterval|MonitorRefresh|ShowFPS|UIScale|AllowScreenTearing|"
                         r"EnablePCHDR|UseDynamicOptimization|StreamerMode)")),
    ("Scherpte", re.compile(r"Sharpness$")),
    ("Spiegels", re.compile(r"Mirror")),
    ("Reflecties en cubemaps", re.compile(r"Cubemap|Reflection|EnvMap|Windshield")),
    ("Auto's en detail", re.compile(r"Car|LOD|AIDrivers|Collidable")),
]
DYNAMIC = ["Low", "Medium", "High", "Ultra", "Extreme", "Default"]


def userconfig_meta(fields):
    """Per veld: groep, nette naam en keuzes voor de GUI."""
    meta = {}
    for f in fields:
        p = f["path"]
        if len(p) >= 3 and p[-2] == "selections" and f["attr"] == "value":
            oid = p[-1][len("option["):-1] if p[-1].startswith("option[") else p[-1]
            lab, choices, guess = OPTIONS.get(oid, (oid, None, True))
            meta[f["key"]] = {"group": "Menu-opties", "label": lab, "id": oid, "choices": choices, "guess": guess}
        elif len(p) >= 3 and p[-2] == "settings":
            name = p[-1]
            grp = next((g for g, rx in SETTING_GROUPS if rx.search(name)), "Overig")
            lab = name if f["attr"] == "value" else f"{name} · {f['attr']}"
            m = {"group": grp, "label": lab, "id": name}
            if f["attr"] == "dynamicValue":
                m["choices"] = {v: v for v in DYNAMIC}
            elif f["attr"] in ("isDynamic", "Active") or (name in ("Fullscreen", "ShowFPS", "AllowScreenTearing",
                                                                   "EnablePCHDR", "StreamerMode", "KeepCarsClean")
                                                          and f["attr"] == "value"):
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
        if len(parts) == 1 and parts[0] in sum((g["files"] for g in GROUPS.values()), []):
            return parts[0]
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

    @app.get("/api/settings/files")
    def files(group: str):
        if group not in GROUPS:
            raise HTTPException(400, "groep moet weer of rendering zijn")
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
        items = sorted(out.values(), key=lambda x: x["rel"].lower())
        for it in items:
            try:
                with g.open(it["real"]) as fh:
                    head = fh.read(4096)
                it["readable"] = decode(head)[0] is not None
            except Exception:
                it["readable"] = False
            it.pop("real", None)
        return {"group": group, "source": g.desc, "files": items}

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
               "text": text if len(text) < 400_000 else text[:400_000] + "\n… (ingekort)"}
        if origin == "userconfig":
            res["meta"] = userconfig_meta(fields)
        return res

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
        man.setdefault("restores", []).append({"at": time.time(), "auto_backup": pre["id"]})
        write_json(tfs, G.join(root, bid, "manifest.json"), man)
        return {"restored": True, "auto_backup": pre["id"], "actions": done}
