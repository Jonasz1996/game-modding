"""FH6 'Eigen kopie per auto': elke geluidsbank waar de auto-xml van een auto naar verwijst (Engine, Exhaust,
Intake op alle levels) als eigen kopie onder de naam van de auto in mediapc/Audio/EngineSynth zetten, en de
auto-xml naar die kopieën laten wijzen. Originele bestanden (media/ en bestaande mediapc-banken) worden nooit
gewijzigd.

Naamgeving: <autocode>[letter]_<kanaal>, letter = eerste level waarop de bank gebruikt wordt:
Stock -> '', Street -> 'T', Sport -> 'S', Race -> 'R'. Voorbeeld BMW_M3_21: BMW_M3_21_Eng (Stock/Street),
BMW_M3_21S_Eng (Sport), BMW_M3_21R_Eng (Race). Bestaat zo'n naam al in de game en is hij niet door deze functie
gemaakt, dan wordt die auto overgeslagen en gemeld.

Kopieermethode per bank:
- 'kloon': leesbare zip (mediapc, gewone Deflate): kopie met interne namen herschreven (fh6synth core.clone_part).
- 'kopie': versleutelde zip (media, methode 22): 1-op-1 byte-kopie onder de nieuwe naam. Of de game die laadt,
  is niet zeker (interne namen + versleuteling per zip); daarom staat dit standaard UIT (include_encrypted).
Backfire/TurboBOV/GearCrack/Limiter en profielen zijn geen EngineSynth-banken: niet kopieerbaar, alleen gemeld.

Toepassen: weigert als forzahorizon6.exe draait, back-up in data/backups/<stamp> (zelfde formaat als
/api/game/install, terug te zetten met /api/game/restore), zipmanifest.user.xml bijgewerkt, idempotent: een
auto die al naar zijn eigen kopie wijst wordt overgeslagen, eerder gemaakte kopieën worden hergebruikt.
"""
from __future__ import annotations

import io
import json
import os
import re
import struct
import threading
import time
import zipfile

from fastapi import HTTPException

from plugins import fh6_gamefiles as G

ID = "fh6_owncopy"
NAME = "FH6 Eigen kopie per auto"
OPS = []

LEVELS = ("Stock", "Street", "Sport", "Race")
CHANNELS = ("Engine", "Exhaust", "Intake")
SFX = {"Engine": "Eng", "Exhaust": "Exh", "Intake": "Int"}
LETTER = {"Stock": "", "Street": "T", "Sport": "S", "Race": "R"}
PROPS = ("Backfire", "TurboBOV", "GearCrack", "Limiter")
CODE_OK = re.compile(r"[A-Za-z0-9_.\-]{1,80}")
ES_DIR = "mediapc/Audio/EngineSynth"
MC_DIR = "mediapc/Audio/ModularCars"
MANIFEST = "zipmanifest.user.xml"
GAME_METHOD = 22


# ===================================================================================== pure functies (getest)
def copy_name(code, channel, first_level):
    """BMW_M3_21 + Engine + Race -> BMW_M3_21R_Eng."""
    if channel not in SFX or first_level not in LETTER:
        raise ValueError("onbekend kanaal of level")
    if not CODE_OK.fullmatch(code or ""):
        raise ValueError(f"ongeldige autocode: {code!r}")
    return f"{code}{LETTER[first_level]}_{SFX[channel]}"


def own_base(code, levels):
    """Basisnaam (zonder kanaal) voor 'Bouw naar eigen kopie': autocode + letter van het eerste gekozen level.
    BMW_M3_21 + [Sport, Race] -> BMW_M3_21S; [Stock, ...] -> BMW_M3_21."""
    lv = [x for x in LEVELS if x in (levels or LEVELS)]
    if not lv:
        raise ValueError("geen geldig level")
    return copy_name(code, "Exhaust", lv[0])[:-len("_Exh")]


def is_own_name(code, name):
    """Hoort deze banknaam bij de eigen-kopie-naamgeving van deze auto? (<code>[T|S|R]_<Eng|Exh|Int>)"""
    return bool(re.fullmatch(re.escape(code) + r"[TSR]?_(Eng|Exh|Int)", name or "", re.I))


def rebuild_parts(car):
    """Zelfde 'parts'-lijst als fh6_cars.build_record, uit de kanaalvelden (na het omzetten naar eigen kopieën)."""
    parts = {}
    for ch in CHANNELS:
        for lv in LEVELS:
            eng = car.get(f"{ch}_{lv}") or ""
            if eng:
                e = parts.setdefault(eng, {"name": eng, "channels": [], "levels": []})
                if ch not in e["channels"]:
                    e["channels"].append(ch)
                if lv not in e["levels"]:
                    e["levels"].append(lv)
    return list(parts.values())


def bank_groups(car):
    """[(kanaal, bank, [levels])] in vaste volgorde; lege waarden overgeslagen."""
    out = []
    for ch in CHANNELS:
        seen = {}
        for lv in LEVELS:
            b = (car.get(f"{ch}_{lv}") or "").strip()
            if b and b.lower() != "none":
                seen.setdefault(b, []).append(lv)
        out += [(ch, b, lvs) for b, lvs in seen.items()]
    return out


def is_encrypted_zip(data):
    """True als een lokale header in de zip methode 22 (game-versleuteling) gebruikt."""
    if data[:4] != b"PK\x03\x04":
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return any(i.compress_type == GAME_METHOD for i in z.infolist())
    except zipfile.BadZipFile:
        return struct.unpack_from("<H", data, 8)[0] == GAME_METHOD


def manifest_entry(data, rel_game_path, priority=80):
    """Zelfde regel als fh6synth zipmanifest.entry, maar uit de bytes van de zip."""
    e = data.rfind(b"PK\x05\x06")
    if e < 0:
        raise ValueError(f"{rel_game_path}: geen zip")
    n, size, off = struct.unpack_from("<HII", data, e + 10)
    p = ("game:\\" + rel_game_path.replace("/", "\\")).lower()
    return p, (f'  <Zip version="1" path="{p}" priority="{priority}" dirstart="{off}" '
               f'dirsize="{size + 22}" direntries="{n}" />')


def plan_car(car, engsynth, created=(), include_encrypted=False):
    """Plan voor één auto. engsynth = index['engsynth'] (lowercase naam -> {'zip': {tree: {...}}, 'xml': ...}).
    created = namen (lowercase) die deze functie eerder maakte (mogen hergebruikt worden).

    Geeft {'code', 'status', 'banks': [...], 'props': [...], 'changes': {slot: nieuwe naam}, 'bytes', 'problems'}.
    status: 'klaar' (al eigen kopieën), 'te doen', 'overgeslagen' (naambotsing), 'niets'."""
    code = car["code"]
    created = {x.lower() for x in created}
    banks, changes, problems, total = [], {}, [], 0
    names_here = {}
    for ch, bank, lvs in bank_groups(car):
        target = copy_name(code, ch, lvs[0])
        row = {"channel": ch, "bank": bank, "levels": lvs, "target": target, "bytes": 0}
        low = target.lower()
        if names_here.get(low, bank) != bank:   # kan niet: eerste levels zijn uniek per kanaal
            problems.append(f"{target}: twee banken zouden dezelfde naam krijgen")
        names_here[low] = bank
        if bank.lower() == low:
            row.update(action="al eigen kopie", copyable=True)
            banks.append(row)
            continue
        src = engsynth.get(bank.lower()) or {}
        zips = src.get("zip") or {}
        if not zips:
            row.update(action="ontbreekt", copyable=False, note="zip van deze bank staat niet in de game")
            banks.append(row)
            continue
        tree = "mediapc" if "mediapc" in zips else "media"
        enc = tree == "media"            # media-zips zijn door de game versleuteld; bij toepassen gecontroleerd
        size = (zips[tree].get("size") or 0) + (((src.get("xml") or {}).get(tree) or
                                                  next(iter((src.get("xml") or {}).values()), {})).get("size") or 0)
        row.update(tree=tree, encrypted=enc, bytes=size)
        if low in engsynth and low not in created:
            row.update(action="naam bestaat al", copyable=False,
                       note=f"{target} bestaat al in de game (niet door ModLab gemaakt)")
            problems.append(row["note"])
        elif low in created:
            row.update(action="hergebruik", copyable=True, bytes=0)
            for lv in lvs:
                changes[f"{ch}_{lv}"] = target
        elif enc and not include_encrypted:
            row.update(action="niet kopieerbaar", copyable=False,
                       note="versleutelde bank (media): alleen met 'ook versleutelde banken (experimenteel)'")
        else:
            row.update(action="kopie" if enc else "kloon", copyable=True)
            total += size
            for lv in lvs:
                changes[f"{ch}_{lv}"] = target
        banks.append(row)
    props = [{"slot": p, "value": (car.get("props") or {}).get(p, ""),
              "note": "geen EngineSynth-bank (FMOD/profiel): niet kopieerbaar"}
             for p in PROPS if (car.get("props") or {}).get(p)]
    if problems:
        status, changes, total = "overgeslagen", {}, 0
    elif changes:
        status = "te doen"
    elif banks and all(b["action"] == "al eigen kopie" for b in banks):
        status = "klaar"
    else:
        status = "niets"
    return {"code": code, "status": status, "banks": banks, "props": props, "changes": changes,
            "bytes": total, "problems": problems}


def summarize(plans):
    s = {"cars": len(plans), "todo": 0, "done": 0, "skipped": 0, "nothing": 0, "copies": 0, "reuse": 0,
         "not_copyable": 0, "encrypted": 0, "bytes": 0, "conflicts": []}
    for p in plans:
        s["bytes"] += p["bytes"]
        s[{"te doen": "todo", "klaar": "done", "overgeslagen": "skipped", "niets": "nothing"}[p["status"]]] += 1
        if p["status"] == "overgeslagen":
            s["conflicts"] += [f"{p['code']}: {x}" for x in p["problems"]]
        if p["status"] != "te doen":
            if p["status"] != "overgeslagen":
                s["not_copyable"] += sum(1 for b in p["banks"] if not b.get("copyable"))
            continue
        for b in p["banks"]:
            if b["action"] in ("kloon", "kopie"):
                s["copies"] += 1
                s["encrypted"] += b["action"] == "kopie"
            elif b["action"] == "hergebruik":
                s["reuse"] += 1
            elif not b.get("copyable"):
                s["not_copyable"] += 1
    s["gb"] = round(s["bytes"] / 1e9, 3)
    return s


# ===================================================================================== app
def register(app, C):
    D = C.DATA / "owncopy"
    D.mkdir(parents=True, exist_ok=True)
    CREATED = D / "created.json"
    IDX_FILE = C.DATA / "cars" / "index.json"
    BACKUPS = C.DATA / "backups"
    lock = threading.Lock()
    JOB = {"state": "idle"}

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

    def load_created():
        try:
            return json.loads(CREATED.read_text())
        except (OSError, ValueError):
            return {}

    def save_created(c):
        tmp = CREATED.with_suffix(".tmp")
        tmp.write_text(json.dumps(c, indent=1))
        os.replace(tmp, CREATED)

    def select(cars, body):
        scope = body.get("scope") or "codes"
        if scope == "all":
            return cars
        if scope == "make":
            mk = str(body.get("make") or "").strip()
            if not mk:
                raise HTTPException(400, "kies een merk")
            return [c for c in cars if c.get("make_code") == mk]
        want = {str(x) for x in (body.get("codes") or [])}
        if not want:
            raise HTTPException(400, "kies minstens één auto")
        return [c for c in cars if c["code"] in want]

    def make_plans(body):
        d = load_index()
        created = load_created()
        sel = select(d["cars"], body)
        inc = bool(body.get("include_encrypted"))
        return d, [plan_car(c, d.get("engsynth") or {}, created.keys(), inc) for c in sel]

    C.owncopy_created = lambda: {k.lower() for k in load_created()}

    def register_build(names, job, car):
        """Een build die naar eigen-kopienamen schrijft (Bouw naar eigen kopie): die namen tellen voortaan als
        door ModLab gemaakt, zodat Eigen kopie per auto ze herkent en niet als 'naam bestaat al' weigert."""
        with lock:
            c = load_created()
            for n in names:
                c[n.lower()] = {"from": f"build {job}", "method": "build", "car": car, "when": time.time()}
            save_created(c)

    C.owncopy_register = register_build
    C.owncopy_base = own_base
    C.owncopy_is_own = is_own_name

    @app.post("/api/owncopy/preview")
    def preview(body: dict):
        d, plans = make_plans(body)
        limit = max(1, min(int(body.get("limit") or 50), 1000))
        shown = sorted(plans, key=lambda p: ({"te doen": 0, "overgeslagen": 1, "niets": 2, "klaar": 3}[p["status"]],
                                             p["code"]))[:limit]
        makes = sorted({c.get("make_code") for c in d["cars"] if c.get("make_code")})
        return {"summary": summarize(plans), "items": shown, "makes": makes, "job": status()}

    @app.get("/api/owncopy/status")
    def status():
        with lock:
            return {k: v for k, v in JOB.items() if k != "thread"}

    def src_xml_rel(g, d, code):
        name = f"{code}-Engine.xml"
        mine = g.find(f"{MC_DIR}/{name}")
        return mine or g.find(f"media/Audio/ModularCars/{name}"), mine

    def engsynth_rel(d, name, kind, tree):
        e = (d.get("engsynth") or {}).get(name.lower()) or {}
        f = (e.get(kind) or {}).get(tree)
        if not f:
            f = next(iter((e.get(kind) or {}).values()), None)
            tree = next(iter(e.get(kind) or {}), tree)
        if not f:
            return None
        folder = d["dirs"][tree]["engsynth"]
        return f"{folder}/{f['file']}"

    def run(plans, d, stamp, bdir, g):
        import core  # fh6synth (sys.path via fh6_audio)
        from plugins.fh6_sounds import rewrite_bytes
        man = {"id": stamp, "job": None, "label": f"eigen kopie per auto: {sum(1 for p in plans if p['status'] == 'te doen')} auto's",
               "source": g.desc, "created": time.time(), "backed_up": [], "added": [], "written": []}

        def save_man():
            (bdir / "manifest.json").write_text(json.dumps(man, indent=1))
        save_man()
        created = load_created()
        es_folder = g.find(ES_DIR) or ES_DIR
        mc_folder = g.find(MC_DIR) or MC_DIR
        entries, done_cars, errors = [], [], []
        todo = [p for p in plans if p["status"] == "te doen"]
        with lock:
            JOB.update(total=len(todo), done=0, bytes_done=0)
        try:
            for p in todo:
                with lock:
                    if JOB.get("cancel"):
                        errors.append("afgebroken")
                        break
                    JOB["current"] = p["code"]
                for b in p["banks"]:
                    if b["action"] not in ("kloon", "kopie", "hergebruik"):
                        continue
                    tgt_zip, tgt_xml = f"{es_folder}/{b['target']}.zip", f"{es_folder}/{b['target']}.xml"
                    if b["action"] == "hergebruik":
                        have = g.find(tgt_zip)
                        if have:   # eerder gemaakt en nog aanwezig: alleen (opnieuw) aanmelden in zipmanifest
                            entries.append(manifest_entry(g.read_bytes(have), f"mediapc/audio/enginesynth/{b['target']}.zip"))
                            continue
                        if not b.get("tree"):
                            raise HTTPException(409, f"{b['target']}: eerdere kopie is weg en de bron is onbekend")
                    if g.find(tgt_zip) and b["target"].lower() not in created:
                        raise HTTPException(409, f"{b['target']}.zip bestaat al (niet door ModLab gemaakt)")
                    raw = g.read_bytes(engsynth_rel(d, b["bank"], "zip", b["tree"]))
                    enc = is_encrypted_zip(raw)
                    data, method = raw, "kopie"
                    if not enc:
                        tmp = D / "tmp_src.zip"
                        tmp.write_bytes(raw)
                        try:
                            _, _, data = core.clone_part(str(tmp), b["target"].rsplit("_", 1)[0], log=lambda *a: None)
                            method = "kloon"
                        except Exception:   # onbekende indeling: dan gewoon een kopie
                            data, method = raw, "kopie"
                    xrel = engsynth_rel(d, b["bank"], "xml", b["tree"])
                    xml = g.read_bytes(xrel) if xrel else None
                    for rel, blob in ((tgt_zip, data), (tgt_xml, xml)):
                        if blob is None:
                            continue
                        exists = bool(g.find(rel))
                        g.write_bytes(rel, blob)
                        if g.size(rel) != len(blob):
                            raise HTTPException(502, f"controle mislukt: {rel} heeft na het schrijven een andere grootte")
                        if not exists:
                            man["added"].append(rel)
                    entries.append(manifest_entry(data, f"mediapc/audio/enginesynth/{b['target']}.zip"))
                    created[b["target"].lower()] = {"from": b["bank"], "method": method, "car": p["code"],
                                                    "size": len(data), "when": time.time()}
                    save_created(created)
                    b["method"] = method
                    with lock:
                        JOB["bytes_done"] = JOB.get("bytes_done", 0) + len(data)
                # auto-xml naar de kopieën laten wijzen
                src, mine = src_xml_rel(g, d, p["code"])
                if not src:
                    raise HTTPException(404, f"{p['code']}-Engine.xml niet gevonden")
                raw = g.read_bytes(src)
                new = rewrite_bytes(raw, p["changes"])
                dst = mine or f"{mc_folder}/{p['code']}-Engine.xml"
                if new != raw:
                    if mine:
                        f = bdir / "files" / dst
                        f.parent.mkdir(parents=True, exist_ok=True)
                        f.write_bytes(raw)
                        man["backed_up"].append(dst)
                    g.write_bytes(dst, new)
                    if g.size(dst) != len(new):
                        raise HTTPException(502, f"controle mislukt: {dst} heeft na het schrijven een andere grootte")
                    (man["written"] if mine else man["added"]).append(dst)
                done_cars.append((p, dst))
                save_man()
                with lock:
                    JOB["done"] = len(done_cars)
        except Exception as e:
            errors.append(str(getattr(e, "detail", e))[:300])
        # zipmanifest bijwerken voor alle nieuwe zips (ook bij een fout: wat geschreven is, moet laden)
        if entries:
            try:
                import zipmanifest
                real = g.find(MANIFEST)
                if real:
                    mraw = g.read_bytes(real)
                    mnew, _, _ = zipmanifest.apply_bytes(mraw, entries)
                    if mnew != mraw:
                        f = bdir / "files" / real
                        f.parent.mkdir(parents=True, exist_ok=True)
                        f.write_bytes(mraw)
                        man["backed_up"].append(real)
                        g.write_bytes(real, mnew)
                        man["written"].append(real)
                else:
                    errors.append(MANIFEST + " niet gevonden: zips niet aangemeld")
            except Exception as e:
                errors.append(f"zipmanifest: {getattr(e, 'detail', e)}"[:300])
        if errors:
            man["error"] = errors[0]
        save_man()
        # autolijst bijwerken (nieuwe namen + verwijzingen), zodat Geluid per auto en een nieuwe preview kloppen
        if done_cars:
            idx = load_index()
            by = {c["code"]: c for c in idx["cars"]}
            es = idx.setdefault("engsynth", {})
            for p, dst in done_cars:
                r = by.get(p["code"])
                if r:
                    r.update(p["changes"])
                    r["source"], r["xml_rel"] = "mediapc", dst
                    r["parts"] = rebuild_parts(r)   # FH6 Audio (auto kiezen) leest 'parts': anders oude bank tot rescan
                for b in p["banks"]:
                    if b["action"] in ("kloon", "kopie"):
                        size = (created.get(b["target"].lower()) or {}).get("size", 0)
                        es[b["target"].lower()] = {"name": b["target"],
                                                   "zip": {"mediapc": {"file": b["target"] + ".zip", "size": size}},
                                                   "xml": {"mediapc": {"file": b["target"] + ".xml", "size": 0}}}
            save_index(idx)
        with lock:
            JOB.update(state="error" if errors else "done", finished=time.time(), backup=stamp,
                       cars_done=len(done_cars), error=errors[0] if errors else None, current=None)

    @app.post("/api/owncopy/apply")
    def apply(body: dict):
        """dry_run (standaard true): alleen de samenvatting. Anders: achtergrondjob, voortgang via /api/owncopy/status."""
        d, plans = make_plans(body)
        g = game()
        summ = summarize(plans)
        if body.get("dry_run", True):
            return {"dry_run": True, "summary": summ, "game_running": G.game_running(g), "source": g.desc}
        if not summ["todo"]:
            raise HTTPException(400, "niets te kopiëren voor deze selectie")
        G.refuse_if_running(g)
        with lock:
            if JOB.get("state") == "running":
                raise HTTPException(409, "er loopt al een kopieerjob")
            while True:
                stamp = time.strftime("%Y%m%d_%H%M%S")
                if not (BACKUPS / stamp).exists():
                    break
                time.sleep(1)
            bdir = BACKUPS / stamp
            (bdir / "files").mkdir(parents=True)
            JOB.clear()
            JOB.update(state="running", started=time.time(), backup=stamp, summary=summ, cancel=False)
        t = threading.Thread(target=run, args=(plans, d, stamp, bdir, g), daemon=True)
        t.start()
        return {"dry_run": False, "started": True, "backup": stamp, "summary": summ}

    @app.post("/api/owncopy/cancel")
    def cancel():
        with lock:
            if JOB.get("state") != "running":
                return {"cancelled": False}
            JOB["cancel"] = True
        return {"cancelled": True}
