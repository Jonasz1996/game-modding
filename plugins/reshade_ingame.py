"""Plugin: ReShade in-game testen. Werkt via dezelfde game-bron als de andere FH6-plugins (SMB of lokaal).

Waarom: een foto of video in de browser heeft geen dieptebuffer en geen spelbeweging, dus MXAO, DOF, fog,
motion blur en eye adaptation zijn daar niet te beoordelen. Hier laat de game zelf het effect zien:
  1. ReShade.ini zo instellen dat elke screenshot een paar 'Before' + 'After' en de gebruikte preset bewaart
     (SaveBeforeShot=1, SavePresetFile=1), en die paren hier tonen;
  2. een DisplayDepth-testpreset op de game-pc zetten om de diepte-instellingen (reversed e.d.) te controleren;
  3. presets uit ModLab naar de game-pc schrijven (ReShade leest een preset opnieuw van schijf als het bestand
     veranderd is: kies hem in de overlay of druk op de reload-toets);
  4. een presetcontrole: dubbele technieken (oorzaak van de crash met 466 shaders), ontbrekende .fx, aantallen,
     diepte-effecten zonder diepte-instellingen.
"""
from __future__ import annotations

import io
import json
import re
import time
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import Response

from plugins import fh6_gamefiles as G

ID = "reshade_ingame"
NAME = "ReShade in-game testen"
SCRIPT = ""
OPS = []

IMG_EXT = (".png", ".jpg", ".jpeg", ".bmp")
SHOT_RE = re.compile(r"^(?P<base>.+?) (?P<kind>Before|After)$", re.I)
GAME_STEM = "forzahorizon6"  # %AppName% = naam van de exe zonder .exe
NOT_PRESETS = {"reshade.ini", "steam_emu.ini", "steam_api.ini", "steam_interfaces.ini", "dxvk.conf", "d3d11.ini",
               "dxgi.ini", "unins000.ini", "desktop.ini"}
TECH_LIMIT = 30  # daarboven waarschuwen: FH6 crashte eerder met een overvolle preset

# Effecten die diepte nodig hebben (op bestandsnaam of technieknaam), en effecten die beweging/tijd nodig hebben.
DEPTH_RE = re.compile(r"mxao|ssao|hbao|ssdo|\bao\b|_ao\b|ambientocclusion|dof|depthoffield|bokeh|fog|rtgi|ssr\b|"
                      r"reflection|displaydepth|depth|haze|glamarye|marty|immerse|outline|tiltshift", re.I)
MOTION_RE = re.compile(r"motionblur|trails|taa\b|temporal|framegen|eyeadapt|adaptation|autoexposure|"
                       r"lumasharpen_temporal", re.I)
SHARPEN_RE = re.compile(r"sharpen|cas\b|contrastadaptivesharpen|clarity|lumasharpen", re.I)


# ------------------------------------------------------------------ ini-hulpjes (tekst blijft verder intact)
def ini_sections(text: str) -> dict:
    """{sectie: {sleutel: waarde}}; sleutels vóór de eerste sectie staan onder ''."""
    out, cur = {"": {}}, ""
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith((";", "#")):
            continue
        if s.startswith("[") and s.endswith("]"):
            cur = s[1:-1].strip()
            out.setdefault(cur, {})
            continue
        if "=" in s:
            k, v = s.split("=", 1)
            out.setdefault(cur, {})[k.strip()] = v.strip()
    return out


def ini_set(text: str, section: str, values: dict) -> str:
    """Zet sleutels in een sectie; behoudt de rest van het bestand (volgorde, commentaar, regeleinden)."""
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    todo = dict(values)
    start = end = None
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            if start is not None and end is None:
                end = i
            if s[1:-1].strip().lower() == section.lower():
                start, end = i, None
    if start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"[{section}]")
        lines += [f"{k}={v}" for k, v in todo.items()]
        return nl.join(lines) + nl
    if end is None:
        end = len(lines)
    for i in range(start + 1, end):
        s = lines[i].strip()
        if "=" in s and not s.startswith((";", "#")):
            k = s.split("=", 1)[0].strip()
            for want in list(todo):
                if want.lower() == k.lower():
                    lines[i] = f"{k}={todo.pop(want)}"
    ins = end
    while ins > start + 1 and not lines[ins - 1].strip():
        ins -= 1
    lines[ins:ins] = [f"{k}={v}" for k, v in todo.items()]
    return nl.join(lines) + nl


def rel_path(p: str) -> str | None:
    """ReShade-pad (relatief t.o.v. de ReShade-map) -> '/'-pad; None bij een absoluut pad (C:\\...)."""
    p = (p or "").strip().strip('"')
    if re.match(r"^[A-Za-z]:|^[\\/]{2}", p):
        return None
    parts = [x for x in re.split(r"[\\/]+", p) if x and x != "."]
    if any(x == ".." for x in parts):
        return None
    return "/".join(parts)


def split_list(v: str) -> list:
    return [x.strip() for x in (v or "").split(",") if x.strip()]


def tech_file(t: str) -> tuple:
    name, _, fx = t.partition("@")
    return name, fx


def defines(v: str) -> dict:
    out = {}
    for d in split_list(v):
        k, _, val = d.partition("=")
        out[k.strip()] = val.strip()
    return out


# ------------------------------------------------------------------ presetcontrole
def lint_preset(text: str, shader_files: set | None = None, reshade_ini: str | None = None) -> dict:
    secs = ini_sections(text)
    g = secs.get("", {})
    techs = split_list(g.get("Techniques", ""))
    sorting = split_list(g.get("TechniqueSorting", ""))
    issues = []

    def add(level, nl, en, items=None):
        issues.append({"level": level, "nl": nl, "en": en, "items": items or []})

    if not techs:
        add("error", "Geen technieken gevonden: is dit wel een ReShade-preset?",
            "No techniques found: is this a ReShade preset?")
    for name, lst in (("Techniques", techs), ("TechniqueSorting", sorting)):
        seen, dup = set(), []
        for t in lst:
            (dup.append(t) if t.lower() in seen else seen.add(t.lower()))
        if dup:
            add("error", f"Dubbele technieken in {name}: dit gaf eerder de crash met 466 shaders.",
                f"Duplicate techniques in {name}: this caused the earlier crash with 466 shaders.", sorted(set(dup)))
    if len(techs) > TECH_LIMIT:
        add("warn", f"{len(techs)} actieve technieken (meer dan {TECH_LIMIT}): houd de set klein, FH6 is gevoelig.",
            f"{len(techs)} active techniques (more than {TECH_LIMIT}): keep the set small, FH6 is sensitive.")
    low_sort = {t.lower() for t in sorting}
    missing_sort = [t for t in techs if t.lower() not in low_sort]
    if sorting and missing_sort:
        add("info", "Actief maar niet in TechniqueSorting (ReShade zet ze achteraan).",
            "Active but not in TechniqueSorting (ReShade puts them last).", missing_sort)
    fx_used = sorted({tech_file(t)[1] for t in techs if tech_file(t)[1]})
    if shader_files is not None:
        miss = [f for f in fx_used if f.lower() not in shader_files]
        if miss:
            add("error", "Deze .fx-bestanden staan niet in de shadermap: ReShade geeft dan een fout.",
                "These .fx files are not in the shader folder: ReShade will show an error.", miss)
    depth = [t for t in techs if DEPTH_RE.search(t)]
    motion = [t for t in techs if MOTION_RE.search(t)]
    sharp = [t for t in techs if SHARPEN_RE.search(t)]
    all_defs = defines(g.get("PreprocessorDefinitions", ""))
    if reshade_ini:
        all_defs = {**defines(ini_sections(reshade_ini).get("GENERAL", {}).get("PreprocessorDefinitions", "")),
                    **all_defs}
    if depth:
        add("info", "Deze effecten hebben diepte nodig: de browserpreview kan ze niet tonen, test ze in-game "
                    "(eerst de diepte controleren met de DisplayDepth-testpreset).",
            "These effects need depth: the browser preview cannot show them, test them in-game "
            "(check depth first with the DisplayDepth test preset).", depth)
        if "RESHADE_DEPTH_INPUT_IS_REVERSED" not in all_defs:
            add("warn", "Geen RESHADE_DEPTH_INPUT_IS_REVERSED ingesteld: diepte-effecten kunnen verkeerd uitvallen.",
                "RESHADE_DEPTH_INPUT_IS_REVERSED is not set: depth effects may look wrong.")
    if motion:
        add("info", "Deze effecten reageren op beweging of tijd: vergelijk ze met twee opnames van dezelfde replay.",
            "These effects react to motion or time: compare them with two recordings of the same replay.", motion)
    if len(sharp) > 2:
        add("info", f"{len(sharp)} verscherpers tegelijk: let op halo's rond randen.",
            f"{len(sharp)} sharpeners at once: watch for halos around edges.", sharp)
    if reshade_ini is not None:
        gen = ini_sections(reshade_ini).get("GENERAL", {})
        if gen.get("SkipLoadingDisabledEffects", "0").strip() != "1":
            add("warn", "SkipLoadingDisabledEffects staat niet op 1 in ReShade.ini: ReShade compileert dan alle "
                        "shaders, ook de uitgeschakelde.",
                "SkipLoadingDisabledEffects is not 1 in ReShade.ini: ReShade then compiles every shader, "
                "including disabled ones.")
    return {"techniques": len(techs), "files": fx_used, "depth": depth, "motion": motion,
            "defines": all_defs, "issues": issues,
            "ok": not any(i["level"] == "error" for i in issues)}


def depth_test_preset(defs: dict) -> str:
    """Preset met alleen DisplayDepth en de diepte-instellingen van de huidige preset."""
    d = {"RESHADE_DEPTH_INPUT_IS_REVERSED": "1", "RESHADE_DEPTH_INPUT_IS_UPSIDE_DOWN": "0",
         "RESHADE_DEPTH_INPUT_IS_LOGARITHMIC": "0", "RESHADE_DEPTH_LINEARIZATION_FAR_PLANE": "1000.0"}
    d.update({k: v for k, v in (defs or {}).items() if k.startswith("RESHADE_DEPTH")})
    pre = ",".join(f"{k}={v}" for k, v in d.items())
    return ("; ModLab: DisplayDepth-test. Links/boven: diepte (dichtbij donker, ver licht), rechts: normalen.\r\n"
            f"PreprocessorDefinitions={pre}\r\n"
            "Techniques=DisplayDepth@DisplayDepth.fx\r\n"
            "TechniqueSorting=DisplayDepth@DisplayDepth.fx\r\n\r\n"
            "[DisplayDepth.fx]\r\nbUIUsePreprocessorDefs=1\r\n")


DEFAULT_NAMING = "%AppName% %Date% %Time%_%Count%"
_MACRO = {"appname": re.escape(GAME_STEM), "date": r"\d{4}-\d{2}-\d{2}", "time": r"\d{2}-\d{2}-\d{2}",
          "count": r"\d+", "beforeafter": r"(?:Before|After)?", "year": r"\d{4}", "dateyear": r"\d{4}",
          "month": r"\d{2}", "datemonth": r"\d{2}", "day": r"\d{2}", "dateday": r"\d{2}", "hour": r"\d{2}",
          "timehour": r"\d{2}", "minute": r"\d{2}", "timeminute": r"\d{2}", "second": r"\d{2}",
          "timesecond": r"\d{2}", "millisecond": r"\d{3}", "timemillisecond": r"\d{3}", "timems": r"\d{3}"}


def naming_regex(naming: str | None):
    """FileNaming uit ReShade.ini -> regex voor de bestandsnaam (zonder extensie en zonder ' Before'/' After').
    None als de naam geen macro's bevat (dan is niets te herkennen en tonen we alle afbeeldingen)."""
    naming = naming or DEFAULT_NAMING
    parts, pos, found = [], 0, False
    for m in re.finditer(r"%([^%]+)%", naming):
        parts.append(re.escape(naming[pos:m.start()]))
        name = m.group(1)
        parts.append(".*?" if ":" in name else _MACRO.get(name.lower(), ".+?"))
        found = True
        pos = m.end()
    parts.append(re.escape(naming[pos:]))
    return re.compile("^" + "".join(parts) + "$", re.I) if found else None


def group_shots(entries, rx=None) -> list:
    """Bestandsnamen -> [{name, before, after, preset}] (nieuwste eerst). rx: alleen namen volgens FileNaming,
    zodat andere afbeeldingen in dezelfde map (bv. SplashScreen.png in de game-map) wegblijven."""
    groups = {}
    names = {e.name for e in entries if not e.is_dir}
    for e in entries:
        if e.is_dir or not e.name.lower().endswith(IMG_EXT):
            continue
        stem = e.name.rsplit(".", 1)[0]
        m = SHOT_RE.match(stem)
        base, kind = (m.group("base"), m.group("kind").lower()) if m else (stem, "after")
        if rx is not None and not (rx.match(base) or rx.match(stem)):
            continue
        g = groups.setdefault(base, {"name": base, "before": None, "after": None, "preset": None, "size": 0})
        g[kind] = e.name
        g["size"] += e.size
        for ini in (stem + ".ini", base + ".ini"):
            if ini in names:
                g["preset"] = ini
    return sorted(groups.values(), key=lambda g: g["name"], reverse=True)


# ------------------------------------------------------------------ plugin
def register(app, C):
    base = (C.DATA / "reshade").resolve()
    CFG = base / "game.json"
    CACHE = base / "game-cache"

    def load_cfg():
        try:
            return json.loads(CFG.read_text())
        except (OSError, ValueError):
            return {"dir": ""}

    def game():
        if not getattr(C, "game_fs", None):
            raise HTTPException(503, "game-bron niet beschikbaar (stel eerst de bron in bij FH6)")
        return C.game_fs()

    def rdir():
        return "/".join(p for p in re.split(r"[\\/]+", load_cfg().get("dir", "")) if p and p not in (".", ".."))

    def j(*parts):
        return G.join(*parts)

    def read_text(fs, rel):
        return fs.read_bytes(rel).decode("utf-8", "replace")

    def reshade_ini(fs):
        p = fs.find(j(rdir(), "ReShade.ini"))
        return (p, read_text(fs, p)) if p else (None, None)

    def shots_dir(ini_text):
        sp = ini_sections(ini_text or "").get("SCREENSHOT", {}).get("SavePath", ".\\")
        r = rel_path(sp)
        return None if r is None else j(rdir(), r), sp

    def is_preset(fs, rel):
        """Een ReShade-preset heeft Techniques= (of TechniqueSorting=) vóór de eerste sectie; steam_emu.ini,
        dxvk.conf-achtige of andere ini's van de game niet."""
        try:
            head = fs.read_bytes(rel)[:65536].decode("utf-8", "replace")
        except Exception:
            return False
        for line in head.splitlines():
            t = line.strip().lower()
            if t.startswith("["):
                return False
            if t.startswith(("techniques=", "techniquesorting=")):
                return True
        return False

    def safe_name(name, exts):
        if not name or "/" in name or "\\" in name or name.startswith(".") or not name.lower().endswith(exts):
            raise HTTPException(400, "ongeldige bestandsnaam")
        return name

    def wrap(fn):
        try:
            return fn()
        except HTTPException:
            raise
        except Exception as e:  # SMB-fouten leesbaar maken
            from plugins.fh6_cars import fs_error
            raise fs_error(e)

    @app.get("/api/reshade/game/config")
    def cfg_get():
        return load_cfg()

    @app.post("/api/reshade/game/config")
    def cfg_set(body: dict):
        cfg = load_cfg()
        cfg["dir"] = "/".join(p for p in re.split(r"[\\/]+", body.get("dir", "")) if p and p not in (".", ".."))
        CFG.write_text(json.dumps(cfg))
        return cfg

    @app.get("/api/reshade/game/status")
    def status():
        def go():
            try:
                fs = game()
            except HTTPException as e:
                # testronde 2 punt 6: nog geen (bereikbare) game-bron = nette lege status, geen 400 in de console
                return {"configured": False, "reason": e.detail, "desc": None, "dir": rdir(), "running": None,
                        "reshade_ini": None, "presets": [], "screenshot": {}, "shots_dir": None, "preset_path": None,
                        "keys": {}}
            ini_p, ini = reshade_ini(fs)
            out = {"configured": True, "desc": fs.desc, "dir": rdir(), "running": G.game_running(fs), "reshade_ini": ini_p,
                   "presets": [], "screenshot": {}, "shots_dir": None, "preset_path": None, "keys": {}}
            if ini is None:
                return out
            s = ini_sections(ini)
            sc = s.get("SCREENSHOT", {})
            out["screenshot"] = {k: sc.get(k) for k in ("SaveBeforeShot", "SavePresetFile", "SavePath", "FileFormat")}
            out["shots_dir"], out["shots_raw"] = shots_dir(ini)
            out["shots_in_root"] = out["shots_dir"] == rdir()
            raw_pp = (s.get("GENERAL", {}).get("PresetPath", "") or "").strip().strip('"')
            out["preset_raw"] = raw_pp or None
            inp = s.get("INPUT", {})
            out["keys"] = {k: inp.get(k) for k in ("KeyScreenshot", "KeyReload", "KeyEffects", "KeyOverlay")}
            out["skip_disabled"] = s.get("GENERAL", {}).get("SkipLoadingDisabledEffects") == "1"
            names = [e.name for e in fs.listdir(rdir())
                     if not e.is_dir and e.name.lower().endswith(".ini") and e.name.lower() not in NOT_PRESETS
                     and " after" not in e.name.lower()]
            out["presets"] = [n for n in names if is_preset(fs, j(rdir(), n))]
            # PresetPath kan relatief (.\x.ini) of absoluut (C:\Games\...\x.ini) zijn: toon dan de bestandsnaam
            rp = rel_path(raw_pp)
            if rp is None and raw_pp:
                base = re.split(r"[\\/]", raw_pp)[-1]
                hit = next((n for n in out["presets"] if n.lower() == base.lower()), None)
                rp = hit
                out["preset_external"] = None if hit else raw_pp
            out["preset_path"] = rp
            return out
        return wrap(go)

    @app.post("/api/reshade/game/shotsetup")
    def shotsetup():
        """Zet het screenshotpaar aan. Alleen met de game dicht: ReShade schrijft ReShade.ini bij afsluiten terug."""
        def go():
            fs = game()
            G.refuse_if_running(fs)
            ini_p, ini = reshade_ini(fs)
            if ini is None:
                raise HTTPException(404, "ReShade.ini niet gevonden in de ReShade-map: controleer de map hierboven")
            vals = {"SaveBeforeShot": "1", "SavePresetFile": "1"}
            sc = ini_sections(ini).get("SCREENSHOT", {})
            if not sc.get("SavePath") or rel_path(sc.get("SavePath")) == "":
                vals["SavePath"] = ".\\ReShade-shots\\"
            if sc.get("FileFormat") not in ("1", "2"):
                vals["FileFormat"] = "1"  # PNG
            new = ini_set(ini, "SCREENSHOT", vals)
            bak = ini_p + ".modlab-" + time.strftime("%Y%m%d-%H%M%S") + ".bak"
            with G.open_write(fs, bak) as f:
                f.write(ini.encode("utf-8"))
            with G.open_write(fs, ini_p) as f:
                f.write(new.encode("utf-8"))
            return {"ok": True, "backup": bak, "set": vals}
        return wrap(go)

    @app.get("/api/reshade/game/shots")
    def shots():
        def go():
            fs = game()
            _, ini = reshade_ini(fs)
            d, raw = shots_dir(ini)
            if d is None:
                raise HTTPException(400, f"SavePath '{raw}' is een absoluut pad: ModLab kan alleen paden binnen de "
                                         "game-map lezen. Gebruik 'Screenshotpaar aanzetten' of een relatief pad.")
            real = fs.find(d) if d else ""
            if real is None:
                return {"dir": d, "shots": []}
            naming = ini_sections(ini or "").get("SCREENSHOT", {}).get("FileNaming")
            return {"dir": real, "root": d == rdir(), "shots": group_shots(fs.listdir(real), naming_regex(naming))}
        return wrap(go)

    def shot_rel(name, exts=IMG_EXT):
        safe_name(name, exts)
        fs = game()
        _, ini = reshade_ini(fs)
        d, _ = shots_dir(ini)
        if d is None:
            raise HTTPException(400, "SavePath is een absoluut pad")
        return fs, j(d, name)

    @app.get("/api/reshade/game/shot")
    def shot(name: str, max: int = 0):  # noqa: A002 (queryparameter)
        """Screenshot van de game-pc; max>0 = verkleinde JPEG (gecachet), anders het origineel."""
        def go():
            fs, rel = shot_rel(name)
            size = fs.size(rel)
            if size is None:
                raise HTTPException(404, "screenshot niet gevonden")
            if max <= 0:
                ext = name.rsplit(".", 1)[1].lower()
                mime = {"png": "image/png", "bmp": "image/bmp"}.get(ext, "image/jpeg")
                return Response(fs.read_bytes(rel), media_type=mime)
            m = int(min(max, 4096))
            CACHE.mkdir(parents=True, exist_ok=True)
            key = CACHE / (re.sub(r"[^A-Za-z0-9._-]", "_", name) + f".{size}.{m}.jpg")
            if not key.is_file():
                from PIL import Image
                im = Image.open(io.BytesIO(fs.read_bytes(rel))).convert("RGB")
                im.thumbnail((m, m))
                im.save(key, "JPEG", quality=90)
            return Response(key.read_bytes(), media_type="image/jpeg")
        return wrap(go)

    @app.get("/api/reshade/game/shotpreset")
    def shotpreset(name: str):
        def go():
            fs, rel = shot_rel(name, (".ini",))
            text = read_text(fs, rel)
            return {"name": name, "content": text, "lint": lint_preset(text)}
        return wrap(go)

    @app.post("/api/reshade/game/import")
    def import_shot(body: dict):
        """Kopieer een screenshotpaar (en preset) naar ModLab: screenshots/ingame/."""
        def go():
            dst = base / "screenshots" / "ingame"
            dst.mkdir(parents=True, exist_ok=True)
            done = []
            for n in body.get("names", []):
                if not n:
                    continue
                fs, rel = shot_rel(n, IMG_EXT + (".ini",))
                (dst / n).write_bytes(fs.read_bytes(rel))
                done.append(f"screenshots/ingame/{n}")
            return {"imported": done}
        return wrap(go)

    @app.get("/api/reshade/game/preset")
    def game_preset(name: str):
        def go():
            fs = game()
            p = fs.find(j(rdir(), safe_name(name, (".ini",))))
            if not p:
                raise HTTPException(404, "preset niet gevonden")
            return {"name": name, "content": read_text(fs, p)}
        return wrap(go)

    @app.post("/api/reshade/game/push")
    def push(body: dict):
        """Schrijf een preset naar de ReShade-map op de game-pc (bestaande versie eerst als .modlab-bak)."""
        def go():
            name = safe_name(body.get("name", ""), (".ini",))
            if name.lower() == "reshade.ini":
                raise HTTPException(400, "ReShade.ini overschrijven kan hier niet: kies een presetnaam")
            text = body.get("content")
            if text is None and body.get("path"):
                q = (base / body["path"]).resolve()
                if base not in q.parents or not q.is_file():
                    raise HTTPException(400, "preset niet gevonden in ModLab")
                text = q.read_text(errors="replace")
            if not text or "Techniques=" not in text:
                raise HTTPException(400, "lege of ongeldige preset (geen Techniques=)")
            fs = game()
            rel = j(rdir(), name)
            old = fs.find(rel)
            backup = None
            if old:
                backup = old + ".modlab-bak"
                with G.open_write(fs, backup) as f:
                    f.write(fs.read_bytes(old))
            with G.open_write(fs, old or rel) as f:
                f.write(text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8"))
            return {"ok": True, "path": old or rel, "backup": backup, "running": G.game_running(fs)}
        return wrap(go)

    @app.post("/api/reshade/game/depthtest")
    def depthtest(body: dict):
        """Zet ModLab_DepthTest.ini op de game-pc met de diepte-instellingen van de actieve (of gekozen) preset."""
        def go():
            fs = game()
            ini_p, ini = reshade_ini(fs)
            defs = defines(ini_sections(ini or "").get("GENERAL", {}).get("PreprocessorDefinitions", ""))
            src = (body or {}).get("preset") or (rel_path(ini_sections(ini or "").get("GENERAL", {})
                                                          .get("PresetPath", "")) or "")
            if src:
                p = fs.find(src if "/" in src else j(rdir(), src)) or fs.find(j(rdir(), src))
                if p:
                    defs.update(defines(ini_sections(read_text(fs, p)).get("", {}).get("PreprocessorDefinitions", "")))
            text = depth_test_preset(defs)
            rel = j(rdir(), "ModLab_DepthTest.ini")
            with G.open_write(fs, fs.find(rel) or rel) as f:
                f.write(text.encode("utf-8"))
            has_fx = any(n.lower().endswith("/displaydepth.fx") or n.lower() == "displaydepth.fx"
                         for n in shader_list(fs))
            return {"ok": True, "path": rel, "content": text, "displaydepth_found": has_fx}
        return wrap(go)

    def shader_list(fs):
        _, ini = reshade_ini(fs)
        paths = split_list(ini_sections(ini or "").get("GENERAL", {}).get("EffectSearchPaths", "")) or \
            [".\\reshade-shaders\\Shaders\\**"]
        out = []
        for sp in paths:
            r = rel_path(sp.rstrip("*").rstrip("\\/"))
            if r is None:
                continue
            real = fs.find(j(rdir(), r)) if r else rdir()
            if real is None:
                continue
            out += [p for p, _ in G.walk(fs, real) if p.lower().endswith(".fx")]
        return out

    @app.post("/api/reshade/game/lint")
    def lint(body: dict):
        """Presetcontrole. body: content (tekst) of game_preset (naam op de game-pc) of path (in ModLab);
        check_files=true vergelijkt met de .fx-bestanden op de game-pc (anders die in ModLab/shaders)."""
        def go():
            text, fs, rini = body.get("content"), None, None
            if body.get("game_preset") or body.get("check_files"):
                fs = game()
                _, rini = reshade_ini(fs)
            if text is None and body.get("game_preset"):
                p = fs.find(j(rdir(), safe_name(body["game_preset"], (".ini",))))
                if not p:
                    raise HTTPException(404, "preset niet gevonden")
                text = read_text(fs, p)
            if text is None and body.get("path"):
                q = (base / body["path"]).resolve()
                if base not in q.parents or not q.is_file():
                    raise HTTPException(400, "preset niet gevonden in ModLab")
                text = q.read_text(errors="replace")
            files = None
            if fs is not None and body.get("check_files"):
                files = {p.rsplit("/", 1)[-1].lower() for p in shader_list(fs)}
            elif (base / "shaders").is_dir() and any((base / "shaders").rglob("*.fx")):
                files = {p.name.lower() for p in (base / "shaders").rglob("*.fx")}
            res = lint_preset(text or "", files, rini)
            res["checked_against"] = "game" if fs is not None and body.get("check_files") else (
                "modlab" if files is not None else None)
            return res
        return wrap(go)
