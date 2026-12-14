"""FH6 'Geluid per auto': per auto zien welk motorgeluid in de ModularCar-xml staat, elke auto een eigen
combinatie geven (binnen hetzelfde motortype) en dat met back-up in de game zetten.

- Bron per auto: de autolijst van FH6 Audio (data/cars/index.json, na 'Scan autolijst').
- Pool van geluidsnamen per kanaal (Engine/Exhaust/Intake) = alle unieke namen uit de auto-xml's van de game,
  data/uploads en data/cars, maar alleen namen waarvan de EngineSynth-zip/xml echt in de game staat.
  Gegroepeerd op motortype, afgeleid uit de naam (G_V8TTM_... -> V8, E_E0NM_... -> elektrisch).
- Backfire, TurboBOV, GearCrack en Limiter: waarden die in de game-xml's bij hetzelfde motortype voorkomen.
- Ronde 9 (1.11): ook de profielen van Turbo, SuperCSC/SuperDSC (compressor) en Transmission
  (<Channel Name="Turbo" Profile=".."/>): die verwijzen via ModularCarConfig.xml naar versleutelde EngineSynth-zips,
  dus eigen geluid kan daar niet, wel het profiel van een andere auto met hetzelfde motortype. Alleen auto's die
  zo'n kanaal al hebben; een kanaal toevoegen doet ModLab niet. BOV/Backfire/GearCrack/Limiter zijn FMOD-banken:
  eigen geluid daarvoor via Effectgeluiden.
- 'Uniek toewijzen' is deterministisch (vaste seed): zelfde autolijst + seed = zelfde uitkomst.
- Toepassen schrijft ALLEEN gewijzigde xml's naar mediapc/Audio/ModularCars, met eerst een back-up op de server
  (zelfde formaat als /api/game/backups, terug te zetten met /api/game/restore) en een .bak naast het bestand
  (alleen als die er nog niet is: de .bak blijft het origineel van vóór ModLab).
- Alleen attribuutwaarden worden vervangen; de rest van de xml (opmaak, provenance-comments, BOM) blijft gelijk.
"""
from __future__ import annotations

import csv
import difflib
import io
import json
import os
import random
import re
import threading
import time
from collections import Counter

from fastapi import HTTPException
from fastapi.responses import Response

from plugins import fh6_gamefiles as G

ID = "fh6_sounds"
NAME = "FH6 Geluid per auto"
OPS = []

LEVELS = ("Stock", "Street", "Sport", "Race")
CHANNELS = ("Engine", "Exhaust", "Intake")
SUFFIX = {"Engine": "_Eng", "Exhaust": "_Exh", "Intake": "_Int"}
PROPS = ("Backfire", "TurboBOV", "GearCrack", "Limiter")
PROFILES = ("Turbo", "SuperCSC", "SuperDSC", "Transmission")   # ronde 9 (1.11): <Channel Name=".." Profile=".."/>
DEFAULT_LEVELS = ("Stock", "Race")
ALL_SLOTS = tuple(f"{ch}_{lv}" for ch in CHANNELS for lv in LEVELS) + PROPS + PROFILES
VALUE_OK = re.compile(r"[A-Za-z0-9_.\-]{1,120}")
CODE_OK = re.compile(r"[A-Za-z0-9_.\-]{1,80}")
TYPE_RE = re.compile(r"^[GDE]_([A-Z]+\d+)")
MODCARS = "mediapc/Audio/ModularCars"
SOURCES_MEDIA = "media/Audio/ModularCars"


# ===================================================================================== pure functies (getest)
def motor_type(name):
    """Motortype uit een geluidsnaam: G_V8TTM_European_Sport_9_Exh -> V8, E_E0NM_... -> elektrisch."""
    m = TYPE_RE.match(name or "")
    if not m:
        return None
    t = m.group(1)
    return "elektrisch" if t == "E0" else t


def car_type(values):
    for s in ("Exhaust_Stock", "Engine_Stock", "Intake_Stock"):
        t = motor_type(values.get(s, ""))
        if t:
            return t
    return None


def channel_of(slot):
    return slot.split("_", 1)[0] if "_" in slot else None


def parse_xml(text):
    """Slots uit een ModularCar-xml: {'Engine_Stock': ..., 'Backfire': ...}."""
    out = {}
    for m in re.finditer(r'<Channel\s+Name="(\w+)"([^>]*?)/?>', text):
        if m.group(1) in CHANNELS:
            for k, v in re.findall(r'(\w+)="([^"]*)"', m.group(2)):
                if k in LEVELS:
                    out[f"{m.group(1)}_{k}"] = v
        elif m.group(1) in PROFILES:
            prof = dict(re.findall(r'(\w+)="([^"]*)"', m.group(2))).get("Profile")
            if prof is not None:
                out[m.group(1)] = prof
    for m in re.finditer(r'<Property\s+Name="(\w+)"\s+Value="([^"]*)"', text):
        if m.group(1) in PROPS:
            out[m.group(1)] = m.group(2)
    return out


def rewrite_xml(text, changes):
    """Vervang alleen de gevraagde attribuutwaarden. changes = {slot: waarde}. Geeft de nieuwe tekst terug."""
    for slot, value in changes.items():
        if not VALUE_OK.fullmatch(value or ""):
            raise ValueError(f"ongeldige waarde voor {slot}: {value!r}")
        if slot in PROFILES:   # 1.11: alleen een bestaand profiel vervangen, nooit een kanaal toevoegen
            tag = re.search(r'<Channel\s+Name="' + slot + r'"[^>]*?/?>', text)
            if not tag or not re.search(r'\sProfile="[^"]*"', tag.group(0)):
                raise ValueError(f"deze auto heeft geen {slot}-profiel in de xml (een kanaal toevoegen kan niet)")
            nt = re.sub(r'(\sProfile=")[^"]*(")', lambda m: m.group(1) + value + m.group(2), tag.group(0), count=1)
            text = text[:tag.start()] + nt + text[tag.end():]
            continue
        if slot in PROPS:
            pat = re.compile(r'(<Property\s+Name="' + slot + r'"\s+Value=")[^"]*(")')
            text, n = pat.subn(lambda m: m.group(1) + value + m.group(2), text, count=1)
            if n:
                continue
            props = list(re.finditer(r'([ \t]*)<Property\s[^>]*/>(\r?\n)?', text))
            if not props:
                raise ValueError(f"{slot}: geen <Property>-regels gevonden om naast te zetten")
            last = props[-1]
            nl = last.group(2) or "\n"
            line = f'{last.group(1)}<Property Name="{slot}" Value="{value}" />{nl}'
            if not last.group(2):
                line = nl + line.rstrip("\r\n")
            text = text[:last.end()] + line + text[last.end():]
            continue
        ch, _, lv = slot.partition("_")
        if ch not in CHANNELS or lv not in LEVELS:
            raise ValueError(f"onbekend slot: {slot}")
        tag = re.search(r'<Channel\s+Name="' + ch + r'"[^>]*?/?>', text)
        if not tag:
            raise ValueError(f"<Channel Name=\"{ch}\"> ontbreekt in de xml")
        t = tag.group(0)
        if re.search(r'\s' + lv + r'="[^"]*"', t):
            nt = re.sub(r'(\s' + lv + r'=")[^"]*(")', lambda m: m.group(1) + value + m.group(2), t, count=1)
        else:
            end = len(t) - (2 if t.endswith("/>") else 1)
            body = t[:end].rstrip()
            nt = body + f' {lv}="{value}"' + t[len(body):]
        text = text[:tag.start()] + nt + text[tag.end():]
    return text


def rewrite_bytes(raw, changes):
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    new = rewrite_xml(text, changes)
    return (b"\xef\xbb\xbf" if bom else b"") + new.encode("utf-8")


def build_pools(sources, valid_names=None, prop_sources=None):
    """sources: lijst van slot-dicts (game + extra xml's). valid_names: set van namen (lowercase) die in de game
    bestaan, of None. prop_sources: slot-dicts waaruit prop-waarden komen (standaard = sources).
    Geeft {type: {kanaal/prop: [gesorteerde waarden]}}."""
    pools = {}
    for vals in sources:
        for slot, v in vals.items():
            ch = channel_of(slot)
            if ch not in CHANNELS or not v or not v.endswith(SUFFIX[ch]):
                continue
            if valid_names is not None and v.lower() not in valid_names:
                continue
            t = motor_type(v)
            if t:
                pools.setdefault(t, {}).setdefault(ch, set()).add(v)
    for vals in (sources if prop_sources is None else prop_sources):
        t = car_type(vals)
        if not t:
            continue
        for p in PROPS + PROFILES:
            v = vals.get(p)
            if v and VALUE_OK.fullmatch(v):
                pools.setdefault(t, {}).setdefault(p, set()).add(v)
    return {t: {k: sorted(v) for k, v in d.items()} for t, d in pools.items()}


def assign_unique(cars, pools, levels=DEFAULT_LEVELS, seed=1):
    """Geef elke auto een combinatie van Engine/Exhaust/Intake per gekozen level die binnen zijn motortype door geen
    andere auto gebruikt wordt. Deterministisch voor dezelfde invoer en seed.

    cars: [{'code', 'values': {slot: huidige waarde}, 'locked': bool}] (locked: waarden blijven zoals ze zijn).
    Geeft (resultaat {code: {slot: waarde}}, stats)."""
    levels = [lv for lv in LEVELS if lv in levels]
    slots = [f"{ch}_{lv}" for lv in levels for ch in CHANNELS]
    by_type = {}
    skipped = []
    for c in cars:
        t = car_type(c["values"])
        if t and t in pools:
            by_type.setdefault(t, []).append(c)
        else:
            skipped.append(c["code"])
    result, not_unique, assigned = {}, [], 0
    for t in sorted(by_type):
        rng = random.Random(f"modlab-sound:{seed}:{t}")
        order = {}
        for ch in CHANNELS:
            pool = list(pools[t].get(ch, []))
            rng.shuffle(pool)
            order[ch] = pool
        rank = {ch: {v: i for i, v in enumerate(order[ch])} for ch in CHANNELS}
        usage = {ch: Counter() for ch in CHANNELS}
        used = set()
        group = sorted(by_type[t], key=lambda c: (not c.get("locked"), c["code"]))
        for c in group:
            cur = c["values"]
            if c.get("locked"):
                combo = tuple(cur.get(s, "") for s in slots)
                used.add(combo)
                for s in slots:
                    usage[channel_of(s)][cur.get(s, "")] += 1
                result[c["code"]] = {s: cur.get(s, "") for s in slots}
                continue
            vals = {}

            def ranked(ch, slot, vals=vals):
                pool = order[ch]
                if not pool:
                    return [cur.get(slot, "")]
                other = {vals.get(f"{ch}_{lv}") for lv in levels if f"{ch}_{lv}" != slot}
                return sorted(pool, key=lambda v: (v in other and len(pool) > 1, usage[ch][v], rank[ch][v]))

            for s in slots:
                vals[s] = ranked(channel_of(s), s)[0]
            combo = tuple(vals[s] for s in slots)
            if combo in used:
                found = False
                for s in reversed(slots):
                    for v in ranked(channel_of(s), s):
                        trial = tuple(v if x == s else vals[x] for x in slots)
                        if trial not in used:
                            vals[s], combo, found = v, trial, True
                            break
                    if found:
                        break
                if not found:
                    not_unique.append(c["code"])
            used.add(combo)
            for s in slots:
                usage[channel_of(s)][vals[s]] += 1
            result[c["code"]] = vals
            assigned += 1
    return result, {"assigned": assigned, "not_unique": not_unique, "skipped": skipped,
                    "types": {t: len(v) for t, v in sorted(by_type.items())}}


def unified_diff(old, new, name):
    return "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                        fromfile=f"{name} (nu)", tofile=f"{name} (nieuw)", n=1))


CSV_COLS = ["code", "motortype"] + [f"{ch}_{lv}" for ch in CHANNELS for lv in LEVELS] + list(PROPS) + list(PROFILES) \
    + ["vast"]


def to_csv(rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, CSV_COLS, extrasaction="ignore", delimiter=";")
    w.writeheader()
    w.writerows(rows)
    return "﻿" + buf.getvalue()


def from_csv(text):
    text = (text or "").lstrip("﻿")
    first = text.split("\n", 1)[0]
    delim = ";" if first.count(";") >= first.count(",") else ","
    return list(csv.DictReader(io.StringIO(text), delimiter=delim))


# ===================================================================================== plugin
def register(app, C):
    D = C.DATA / "sounds"
    D.mkdir(parents=True, exist_ok=True)
    STATE = D / "assignment.json"
    IDX_FILE = C.DATA / "cars" / "index.json"
    BACKUPS = C.DATA / "backups"
    lock = threading.Lock()
    EXTRA = {"key": None, "data": []}

    def game():
        if not getattr(C, "game_fs", None):
            raise HTTPException(503, "game-bron niet beschikbaar (FH6 Audio-plugin niet geladen)")
        return C.game_fs()

    def load_index():
        try:
            return json.loads(IDX_FILE.read_text())
        except (OSError, ValueError):
            raise HTTPException(404, "nog geen autolijst: klik eerst bij FH6 Audio op 'Scan autolijst'")

    def save_index(d):
        tmp = IDX_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(d))
        os.replace(tmp, IDX_FILE)

    def load_state():
        try:
            s = json.loads(STATE.read_text())
        except (OSError, ValueError):
            s = {}
        s.setdefault("seed", 1)
        s.setdefault("levels", list(DEFAULT_LEVELS))
        s.setdefault("cars", {})
        return s

    def save_state(s):
        s["updated"] = time.time()
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(s, indent=1))
        os.replace(tmp, STATE)

    def current(c):
        vals = {f"{ch}_{lv}": c.get(f"{ch}_{lv}", "") for ch in CHANNELS for lv in LEVELS}
        for p in PROPS:
            vals[p] = (c.get("props") or {}).get(p, "")
        for p in PROFILES:
            vals[p] = (c.get("profiles") or {}).get(p, "")
        return vals

    def extra_sources():
        """Slot-dicts uit ModularCar-xml's in data/uploads en data/cars (gecachet op mtime)."""
        files = []
        for base in (C.DATA / "uploads", C.DATA / "cars"):
            if base.is_dir():
                files += [p for p in base.rglob("*.xml") if p.is_file()]
        key = tuple(sorted((str(p), p.stat().st_mtime) for p in files))
        if EXTRA["key"] != key:
            out = []
            for p in files:
                try:
                    t = p.read_text(encoding="utf-8-sig", errors="replace")
                except OSError:
                    continue
                if "<ModularCar" in t:
                    out.append(parse_xml(t))
            EXTRA.update(key=key, data=out)
        return EXTRA["data"]

    def context():
        d = load_index()
        cars = d["cars"]
        valid = set((d.get("engsynth") or {}).keys())
        game_vals = [current(c) for c in cars]
        extra = extra_sources()
        if load_state().get("all_synth"):
            # ook EngineSynth-namen uit de game die (nog) door geen enkele auto gebruikt worden
            for e in (d.get("engsynth") or {}).values():
                n = e.get("name") or ""
                for ch, sfx in SUFFIX.items():
                    if n.endswith(sfx):
                        extra = extra + [{f"{ch}_Stock": n}]
        pools = build_pools(game_vals + extra, valid_names=valid or None, prop_sources=game_vals)
        return d, cars, pools, valid

    def target_values(c, st):
        vals = current(c)
        a = st["cars"].get(c["code"]) or {}
        vals.update({k: v for k, v in (a.get("values") or {}).items() if k in ALL_SLOTS and v})
        return vals

    def changes_of(c, st):
        cur, tgt = current(c), target_values(c, st)
        return {k: tgt[k] for k in ALL_SLOTS if tgt.get(k) and tgt[k] != cur.get(k)}

    def valid_value(slot, value, t, pools, valid):
        if not VALUE_OK.fullmatch(value or ""):
            return False
        ch = channel_of(slot)
        if ch in CHANNELS:
            return value.endswith(SUFFIX[ch]) and (not valid or value.lower() in valid)
        if slot in PROPS or slot in PROFILES:
            return any(value in p.get(slot, []) for p in pools.values())
        return False

    # ---------------------------------------------------------------- lezen
    @app.get("/api/sounds/state")
    def state():
        d, cars, pools, _ = context()
        st = load_state()
        rows = []
        for c in cars:
            ch = changes_of(c, st)
            a = st["cars"].get(c["code"]) or {}
            rows.append({"code": c["code"], "type": car_type(current(c)), "source": c.get("source"),
                         "current": current(c), "target": target_values(c, st), "changed": sorted(ch),
                         "locked": bool(a.get("locked")), "profiles_known": "profiles" in c})
        types = Counter(r["type"] or "onbekend" for r in rows)
        return {"cars": rows, "pools": pools, "seed": st["seed"], "levels": st["levels"],
                "all_synth": bool(st.get("all_synth")),
                "types": dict(sorted(types.items())), "scanned": d.get("scanned"), "source": d.get("source"),
                "changed_cars": sum(1 for r in rows if r["changed"]), "extra_xmls": len(extra_sources()),
                # webronde 3 punt 6: auto's met een eigen auto-xml in mediapc (een geïnstalleerde mod) en wanneer
                # de autolijst na een installatie of controle het laatst bijgewerkt is
                "modded_cars": sum(1 for r in rows if r["source"] == "mediapc"), "updated": d.get("updated")}

    # ---------------------------------------------------------------- toewijzen
    @app.post("/api/sounds/assign")
    def assign(body: dict):
        seed = int(body.get("seed") or 1)
        levels = [lv for lv in (body.get("levels") or DEFAULT_LEVELS) if lv in LEVELS] or list(DEFAULT_LEVELS)
        only = set(body.get("types") or [])
        d, cars, pools, _ = context()
        with lock:
            st = load_state()
            todo = []
            for c in cars:
                a = st["cars"].get(c["code"]) or {}
                todo.append({"code": c["code"], "values": target_values(c, st) if a.get("locked") else current(c),
                             "locked": bool(a.get("locked")) or bool(only and car_type(current(c)) not in only)})
            res, stats = assign_unique(todo, pools, levels, seed)
            locked = {x["code"] for x in todo if x["locked"]}
            for code, vals in res.items():
                if code in locked:
                    continue
                a = st["cars"].setdefault(code, {})
                keep = {k: v for k, v in (a.get("values") or {}).items() if k in PROPS or k in PROFILES}
                a["values"] = {**keep, **vals}
                a["locked"] = False
            st["seed"], st["levels"] = seed, levels
            save_state(st)
        return {**stats, "seed": seed, "levels": levels}

    @app.post("/api/sounds/settings")
    def settings(body: dict):
        with lock:
            st = load_state()
            if "all_synth" in body:
                st["all_synth"] = bool(body["all_synth"])
            save_state(st)
        return {"all_synth": bool(st.get("all_synth"))}

    @app.post("/api/sounds/set")
    def set_value(body: dict):
        code, slot, value = str(body.get("code") or ""), str(body.get("slot") or ""), str(body.get("value") or "")
        if slot not in ALL_SLOTS:
            raise HTTPException(400, "onbekend slot")
        d, cars, pools, valid = context()
        c = next((x for x in cars if x["code"] == code), None)
        if not c:
            raise HTTPException(404, "auto niet gevonden")
        if value and not valid_value(slot, value, car_type(current(c)), pools, valid):
            raise HTTPException(400, f"{value} is geen geldige waarde voor {slot} (niet in de game gevonden)")
        if value and slot in PROFILES and not current(c).get(slot):
            raise HTTPException(400, f"{code} heeft geen {slot}-profiel in de auto-xml (een kanaal toevoegen kan niet)"
                                + ("" if "profiles" in c else "; of de autolijst is van vóór deze versie: scan de "
                                                               "autolijst opnieuw bij FH6 Audio"))
        with lock:
            st = load_state()
            a = st["cars"].setdefault(code, {"values": {}})
            a.setdefault("values", {})
            if value:
                a["values"][slot] = value
            else:
                a["values"].pop(slot, None)
            a["locked"] = True
            save_state(st)
        return {"code": code, "target": target_values(c, st), "changed": sorted(changes_of(c, st)), "locked": True}

    @app.post("/api/sounds/lock")
    def set_lock(body: dict):
        code = str(body.get("code") or "")
        with lock:
            st = load_state()
            a = st["cars"].setdefault(code, {"values": {}})
            a["locked"] = bool(body.get("locked"))
            save_state(st)
        return {"code": code, "locked": a["locked"]}

    @app.post("/api/sounds/reset")
    def reset(body: dict):
        """Toewijzing wissen (alle auto's of de gegeven codes): de game-xml's blijven zoals ze zijn."""
        with lock:
            st = load_state()
            codes = body.get("codes")
            if body.get("all"):
                n = len(st["cars"])
                st["cars"] = {}
            else:
                n = sum(1 for c in (codes or []) if st["cars"].pop(str(c), None) is not None)
            save_state(st)
        return {"reset": n}

    # ---------------------------------------------------------------- preview / toepassen
    def src_rel(g, c):
        """Huidige xml van de auto in de game (mediapc wint van media) en het doelpad in mediapc."""
        name = f"{c['code']}-Engine.xml"
        mine = g.find(f"{MODCARS}/{name}")
        src = mine or g.find(f"{SOURCES_MEDIA}/{name}") or c.get("xml_rel")
        folder = g.find(MODCARS) or MODCARS
        return src, mine or f"{folder}/{name}", bool(mine)

    def pick(cars, st, codes):
        if codes:
            want = {str(x) for x in codes}
            sel = [c for c in cars if c["code"] in want]
        else:
            sel = cars
        return [(c, changes_of(c, st)) for c in sel if changes_of(c, st)]

    @app.post("/api/sounds/preview")
    def preview(body: dict):
        d, cars, pools, _ = context()
        st = load_state()
        todo = pick(cars, st, body.get("codes"))
        limit = max(1, min(int(body.get("limit") or 20), 60))
        g = game()
        out = []
        try:
            for c, ch in todo[:limit]:
                src, dst, exists = src_rel(g, c)
                raw = g.read_bytes(src)
                new = rewrite_bytes(raw, ch)
                out.append({"code": c["code"], "source": src, "target": dst, "target_exists": exists,
                            "changes": ch, "diff": unified_diff(raw.decode("utf-8-sig"), new.decode("utf-8-sig"),
                                                                f"{c['code']}-Engine.xml")})
        except HTTPException:
            raise
        except Exception as e:
            from plugins.fh6_cars import fs_error
            raise fs_error(e)
        return {"total": len(todo), "shown": len(out), "items": out, "game_running": G.game_running(g)}

    def new_backup_dir():
        while True:
            stamp = time.strftime("%Y%m%d_%H%M%S")
            if not (BACKUPS / stamp).exists():
                (BACKUPS / stamp / "files").mkdir(parents=True)
                return stamp, BACKUPS / stamp
            time.sleep(1)

    @app.post("/api/sounds/apply")
    def apply(body: dict):
        """Schrijf de gewijzigde auto-xml's naar mediapc/Audio/ModularCars. dry_run (standaard true) toont alleen
        de aantallen. Back-up eerst (server + .bak); terugzetten via /api/game/restore met het back-up-id."""
        d, cars, pools, _ = context()
        st = load_state()
        todo = pick(cars, st, body.get("codes"))
        g = game()
        if body.get("dry_run", True):
            return {"dry_run": True, "cars": len(todo), "slots": sum(len(ch) for _, ch in todo),
                    "game_running": G.game_running(g), "source": g.desc}
        if not todo:
            raise HTTPException(400, "geen wijzigingen om toe te passen")
        G.refuse_if_running(g)
        with lock:
            stamp, bdir = new_backup_dir()
            man = {"id": stamp, "job": None, "label": f"geluid per auto: {len(todo)} auto's", "source": g.desc,
                   "created": time.time(), "backed_up": [], "added": [], "written": []}

            def save():
                (bdir / "manifest.json").write_text(json.dumps(man, indent=1))
            save()
            done, same, errors = [], 0, []
            try:
                for c, ch in todo:
                    src, dst, exists = src_rel(g, c)
                    raw = g.read_bytes(src)
                    new = rewrite_bytes(raw, ch)
                    if new == raw:
                        same += 1
                        continue
                    if exists:
                        f = bdir / "files" / dst
                        f.parent.mkdir(parents=True, exist_ok=True)
                        f.write_bytes(raw)
                        man["backed_up"].append(dst)
                    bak = dst + ".bak"
                    if not g.find(bak):
                        g.write_bytes(bak, raw)
                        man["added"].append(bak)
                    g.write_bytes(dst, new)
                    if g.size(dst) != len(new):
                        raise HTTPException(502, f"controle mislukt: {dst} heeft na het schrijven een andere grootte")
                    (man["written"] if exists else man["added"]).append(dst)
                    save()
                    done.append((c, ch, dst))
            except Exception as e:
                man["error"] = str(getattr(e, "detail", e))[:300]
                save()
                errors.append(man["error"])
            # autolijst bijwerken zodat 'nu' klopt zonder opnieuw te scannen
            if done:
                idx = load_index()
                by = {c["code"]: c for c in idx["cars"]}
                for c, ch, dst in done:
                    r = by.get(c["code"])
                    if not r:
                        continue
                    for k, v in ch.items():
                        if k in PROPS:
                            r.setdefault("props", {})[k] = v
                        elif k in PROFILES:
                            r.setdefault("profiles", {})[k] = v
                        else:
                            r[k] = v
                    r["source"], r["xml_rel"] = "mediapc", dst
                save_index(idx)
        if errors:
            raise HTTPException(502, f"gestopt na {len(done)} auto's: {errors[0]}. Al geschreven bestanden staan "
                                     f"in back-up {stamp} (terugzetten kan).")
        return {"dry_run": False, "backup": stamp, "written": len(done), "unchanged": same}

    @app.get("/api/sounds/backups")
    def sound_backups():
        out = []
        for m in sorted(BACKUPS.glob("*/manifest.json"), reverse=True):
            try:
                j = json.loads(m.read_text())
            except (OSError, ValueError):
                continue
            if str(j.get("label", "")).startswith("geluid per auto"):
                out.append({"id": j["id"], "label": j["label"], "created": j.get("created"),
                            "written": len(j.get("written", [])), "added": len(j.get("added", [])),
                            "restored": bool(j.get("restored")), "error": j.get("error")})
        return out

    # ---------------------------------------------------------------- export / import
    @app.get("/api/sounds/export")
    def export():
        d = load_index()
        st = load_state()
        rows = []
        for c in d["cars"]:
            tgt = target_values(c, st)
            rows.append({"code": c["code"], "motortype": car_type(current(c)) or "", **tgt,
                         "vast": "ja" if (st["cars"].get(c["code"]) or {}).get("locked") else ""})
        return Response(to_csv(rows), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="modlab_geluid_per_auto.csv"'})

    @app.post("/api/sounds/import")
    def import_csv(body: dict):
        """CSV (zoals export) inlezen als toewijzing. Alleen waarden die anders zijn dan nu en die in de game bestaan;
        ingelezen auto's worden 'vast' zodat 'Uniek toewijzen' ze niet overschrijft."""
        text = body.get("csv")
        if not isinstance(text, str) or len(text) > 5_000_000:
            raise HTTPException(400, "csv ontbreekt of is te groot")
        d, cars, pools, valid = context()
        by = {c["code"]: c for c in cars}
        unknown_cars, bad, n = [], [], 0
        with lock:
            st = load_state()
            for row in from_csv(text):
                code = (row.get("code") or "").strip()
                if not code:
                    continue
                c = by.get(code)
                if not c:
                    unknown_cars.append(code)
                    continue
                cur = current(c)
                vals = {}
                for slot in ALL_SLOTS:
                    v = (row.get(slot) or "").strip()
                    if not v or v == cur.get(slot):
                        continue
                    if valid_value(slot, v, car_type(cur), pools, valid):
                        vals[slot] = v
                    else:
                        bad.append(f"{code}.{slot}={v}")
                if vals:
                    st["cars"][code] = {"values": vals, "locked": True}
                    n += 1
            save_state(st)
        return {"imported": n, "unknown_cars": unknown_cars[:50], "unknown_cars_total": len(unknown_cars),
                "rejected": bad[:50], "rejected_total": len(bad)}
