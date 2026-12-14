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


CH_NL = {"Exhaust": "uitlaat (Exhaust)", "Engine": "motor (Engine)", "Intake": "inlaat (Intake)"}
CH_EN = {"Exhaust": "exhaust", "Engine": "engine", "Intake": "intake"}


def race_keep(code, current, new_names, levels, explicit=False, in_mediapc=None):
    """1.16: per kanaal de levels die een nieuwe build krijgt. Een eigen Race-bank blijft staan (dat kanaal krijgt
    Race niet), tenzij Race uitdrukkelijk gekozen is (explicit). Eigen Race-bank = de Race-bank van het kanaal in de
    huidige auto-xml is niet de Stock-bank en niet de nieuwe naam, en is een eigen kopie van deze auto
    (BMW_M3_21R_Eng) of staat in mediapc (RST, een eigen build, een andere mod). Het originele (versleutelde)
    gamegeluid of dezelfde bank als Stock wordt wel vervangen. Een kanaal zonder Race-attribuut krijgt geen Race.

    current: {"Engine": {"Stock": .., "Race": ..}, ..} (huidige auto-xml; leeg = onbekend: levels zoals gevraagd)
    new_names: {"Engine": "BMW_M3_21_Eng", ..} (kanalen die gebouwd worden)
    levels: lijst (voor alle kanalen) of {kanaal: lijst}; in_mediapc(naam) -> bool.
    Geeft ({kanaal: [levels]}, [{"channel", "bank", "level"}])."""
    out, kept = {}, []
    for ch, new in (new_names or {}).items():
        want = levels.get(ch) if isinstance(levels, dict) else levels
        mine = [lv for lv in LEVELS if lv in (want or ())]
        cur = (current or {}).get(ch)
        if cur is not None and "Race" in mine:
            race = str(cur.get("Race") or "").strip()
            low = race.lower()
            if not race or low == "none":
                mine.remove("Race")
            elif (not explicit and low != str(new or "").lower() and low != str(cur.get("Stock") or "").strip().lower()
                  and (is_own_name(code, race) or bool(in_mediapc and in_mediapc(race)))):
                mine.remove("Race")
                kept.append({"channel": ch, "bank": race, "level": "Race"})
        out[ch] = mine
    return out, kept


def apply_levels(text, new_names, plan):
    """1.16: zet in een auto-xml alleen de gevraagde levels van de gebouwde kanalen op de nieuwe banknamen; al het
    andere (andere levels, andere kanalen, props, profielen) blijft zoals het is. Alleen bestaande attributen worden
    aangepast (zoals fh6synth patch_car_xml). Geeft (tekst, [(kanaal, level, oud, nieuw)])."""
    changed = []
    for ch, new in (new_names or {}).items():
        lvs = [lv for lv in LEVELS if lv in ((plan or {}).get(ch) or ())]
        if not lvs or not new:
            continue
        tag = re.search(r'<Channel\s+Name="' + re.escape(ch) + r'"[^>]*/>', text)
        if not tag:
            continue
        t = tag.group(0)
        for lv in lvs:
            m = re.search(r'(\s' + lv + r'=")([^"]*)(")', t)
            if m and m.group(2) != new:
                changed.append((ch, lv, m.group(2), new))
                t = t[:m.start()] + m.group(1) + new + m.group(3) + t[m.end():]
        text = text[:tag.start()] + t + text[tag.end():]
    return text, changed


def apply_levels_bytes(raw, new_names, plan):
    """apply_levels op bytes: BOM en regeleinden blijven zoals in het origineel."""
    bom = raw.startswith(b"\xef\xbb\xbf")
    text, changed = apply_levels(raw.decode("utf-8-sig"), new_names, plan)
    return (b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"), changed


def kept_text(kept):
    """(nl, en) zin over eigen Race-banken die blijven staan, of ("", "")."""
    if not kept:
        return "", ""
    nl = "; ".join(f"Race van {CH_NL.get(k['channel'], k['channel'])} blijft {k['bank']}" for k in kept)
    en = "; ".join(f"the {CH_EN.get(k['channel'], k['channel'])} keeps {k['bank']} on Race" for k in kept)
    return f"Eigen Race-bank blijft staan: {nl}.", f"Own Race bank kept: {en}."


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
                prev = c.get(n.lower()) or {}
                # 'from' = de bank van vóór ModLab (nodig voor 'terug naar origineel'): niet overschrijven
                c[n.lower()] = {**prev, "from": prev.get("from") or f"build {job}",
                                "method": prev.get("method") or "build", "car": car or prev.get("car"),
                                "build": job, "when": time.time()}
            save_created(c)

    C.owncopy_register_build = register_build   # oude naam; C.owncopy_register komt nu van fh6_mycopies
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
        if getattr(C, "owncopy_register", None):
            for p, _ in done_cars:
                C.owncopy_register("audio", [b["target"] for b in p["banks"] if b["action"] in ("kloon", "kopie", "hergebruik")],
                                   "eigen kopie per auto", car=p["code"])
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

    # ===================================================================== V3: Mijn eigen kopieën (soort audio)
    SLOTS = [f"{ch}_{lv}" for ch in CHANNELS for lv in LEVELS]

    def on_register(names, origin, car, extra):
        """Via C.owncopy_register('audio', ...): builds naar eigen-kopienamen tellen als door ModLab gemaakt."""
        with lock:
            c = load_created()
            new = [n for n in names if n.lower() not in c or origin.startswith("build")]
        if new:
            register_build(new, origin[len("build "):] if origin.startswith("build ") else origin, car)

    def new_backup(label):
        """Back-up in data/backups/<stempel> (zelfde formaat als /api/game/install: terug te zetten via
        /api/game/restore en zichtbaar in de back-uplijst)."""
        stamp, n = time.strftime("%Y%m%d_%H%M%S"), 1
        while (BACKUPS / stamp).exists():
            n += 1
            stamp = time.strftime("%Y%m%d_%H%M%S") + f"_{n}"
        bdir = BACKUPS / stamp
        (bdir / "files").mkdir(parents=True)
        man = {"id": stamp, "job": None, "label": label, "source": None, "created": time.time(),
               "backed_up": [], "added": [], "written": []}
        return bdir, man

    def keep(g, bdir, man, real):
        f = bdir / "files" / real
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(g.read_bytes(real))
        man["backed_up"].append(real)

    def bank_name(idx, low):
        return ((idx.get("engsynth") or {}).get(low) or {}).get("name") or low

    def media_slots(g, code):
        """Kanalen + props uit de originele auto-xml in media/, of None als die er niet is."""
        try:
            morig = g.find(f"media/Audio/ModularCars/{code}-Engine.xml")
            if not morig:
                return None
            from plugins.fh6_sounds import parse_xml
            return parse_xml(g.read_bytes(morig).decode("utf-8-sig", "replace"))
        except Exception:
            return None

    def source_of(info):
        """Bank waarvan de kopie gemaakt is (kloon/kopie), of None (build: geen bron, dan telt media/)."""
        frm = info.get("from") or ""
        return frm if info.get("method") in ("kloon", "kopie") and frm and not frm.startswith("build") else None

    def origin_of(info):
        if info.get("build"):
            return f"build {info['build']}"
        if info.get("method") == "build":
            return info.get("from") or "build"
        if info.get("method") == "gevonden":
            return "gevonden in mediapc (van vóór de lijst)"
        if info.get("method") in ("kloon", "kopie"):
            return f"eigen kopie per auto ({info['method']} van {info.get('from')})"
        return "eigen kopie per auto"

    def chan_of(name):
        return {"eng": "Engine", "exh": "Exhaust", "int": "Intake"}.get(name.rsplit("_", 1)[-1].lower())

    def adopt_found(idx, by):
        """Banken in mediapc met de eigen-kopienaam van een auto die niet in created.json staan (bv. een proefkopie
        van vóór de lijst, zoals BMW_M3_21R_Eng): voortaan als eigen kopie van die auto bijhouden."""
        found = {}
        with lock:
            c = load_created()
            for low, e in (idx.get("engsynth") or {}).items():
                name = e.get("name") or low
                if low in c or "mediapc" not in (e.get("zip") or {}):
                    continue
                m = re.fullmatch(r"(.+?)([TSR]?)_(Eng|Exh|Int)", name, re.I)
                if not m:
                    continue
                code = next((x for x in (m.group(1) + m.group(2), m.group(1)) if x in by and is_own_name(x, name)), None)
                if code:
                    found[low] = {"from": None, "method": "gevonden", "car": code,
                                  "size": int(((e.get("zip") or {}).get("mediapc") or {}).get("size") or 0), "when": time.time()}
            if found:
                c.update(found)
                save_created(c)
        return found

    def mc_list():
        try:
            idx = json.loads(IDX_FILE.read_text())
        except (OSError, ValueError):
            idx = {}
        by = {c["code"]: c for c in idx.get("cars", [])}
        adopt_found(idx, by)
        created = load_created()
        groups = {}
        for low, info in created.items():
            car = info.get("car") or ""
            groups.setdefault(car if car in by else "bank:" + low, []).append((low, info))
        try:
            g = game()
        except Exception:
            g = None
        out = []
        for gid, lst in groups.items():
            rec = by.get(gid) or {}
            is_car = gid in by
            media = media_slots(g, gid) if (is_car and g) else None
            cur = {s: str(rec.get(s) or "") for s in SLOTS}
            parts = []
            for low, info in sorted(lst, key=lambda x: x[0]):
                n = bank_name(idx, low)
                used = [s for s in SLOTS if cur[s].lower() == low]
                src = source_of(info)
                parts.append({"name": n, "channel": chan_of(n), "levels": [s.split("_", 1)[1] for s in used],
                              "slots": used, "size": int(info.get("size") or 0), "when": info.get("when"),
                              "origin": origin_of(info), "source": src, "in_game": bool(used),
                              "media": {s: (media or {}).get(s) for s in used} if media is not None else None,
                              "actions": (["revert"] if used and src and (media is None or any(media.get(s) != src for s in used))
                                          else []) + (["revert_media"] if used and media else []) + ["delete"]})
            slots = [{"slot": s, "current": cur[s] or None, "media": (media or {}).get(s) if media is not None else None,
                      "own": is_own_name(gid, cur[s]),
                      "source": source_of(created.get(cur[s].lower()) or {}) if is_own_name(gid, cur[s]) else None,
                      "built": bool(is_own_name(gid, cur[s]) and ((created.get(cur[s].lower()) or {}).get("build")
                                                                  or (created.get(cur[s].lower()) or {}).get("method") == "build"))}
                     for s in SLOTS] if is_car else []
            differs = media is not None and any(x["current"] and x["media"] and x["current"] != x["media"] for x in slots)
            in_use = any(p["in_game"] for p in parts)
            hist = sorted(({"origin": p["origin"], "when": p["when"]} for p in parts if p["when"]), key=lambda h: h["when"])
            acts = (["revert"] if any("revert" in p["actions"] for p in parts) else []) + \
                   (["revert_media"] if differs else []) + ["delete"]
            out.append({"id": gid, "name": rec.get("name") or gid if is_car else parts[0]["name"],
                        "car": gid if is_car else (lst[0][1].get("car") or None),
                        "names": [p["name"] for p in parts], "files": [f"{ES_DIR}/{p['name']}.zip" for p in parts],
                        "size": sum(p["size"] for p in parts), "when": hist[-1]["when"] if hist else None,
                        "in_game": in_use, "levels": [lv for lv in LEVELS if any(lv in p["levels"] for p in parts)],
                        "origin": hist[-1]["origin"] if hist else None, "history": hist[-10:],
                        "parts": parts, "slots": slots, "media_found": media is not None, "differs_from_media": differs,
                        "actions": acts,
                        "note": None if in_use else "niet in gebruik: de auto gebruikt de originele banken"})
        return out

    def revert_plan(g, d, code, to="source", names=None):
        """to='source': elk slot met een eigen kopie terug naar de bank waarvan de kopie gemaakt is (kloon), anders
        naar media/. to='media': naar de waarden in media/; zonder names ook slots zonder eigen kopie en de props
        (helemaal terug naar het game-origineel). names = alleen slots die naar deze kopieën wijzen."""
        car = next((c for c in d["cars"] if c["code"] == code), None)
        if not car:
            raise HTTPException(404, f"auto {code} staat niet in de autolijst")
        if to not in ("source", "media"):
            raise HTTPException(400, "to moet source of media zijn")
        created = load_created()
        media = media_slots(g, code)
        want = {n.lower() for n in names} if names else None
        changes, problems, rows = {}, [], []
        if to == "media" and media is None:
            return car, {}, [f"{code}-Engine.xml staat niet in media/: geen game-origineel"], []
        for slot in SLOTS:
            v = car.get(slot) or ""
            own = is_own_name(code, v)
            if want is not None and v.lower() not in want:
                continue
            if to == "media":
                m = media.get(slot)
                if m and m != v:
                    changes[slot] = m
                elif not m and own:
                    problems.append(f"{slot}: geen waarde in media/")
                continue
            if not own:
                continue
            back = source_of(created.get(v.lower()) or {}) or (media or {}).get(slot)
            if back and not is_own_name(code, back):
                changes[slot] = back
            else:
                problems.append(f"{slot}: originele bank onbekend")
        if to == "media" and want is None:
            props = car.get("props") or {}
            for pr in PROPS:
                m = media.get(pr)
                if m and m != props.get(pr):
                    changes[pr] = m
        for slot, new in changes.items():
            old = (car.get("props") or {}).get(slot) if slot in PROPS else car.get(slot)
            rows.append({"slot": slot, "from": old, "to": new,
                         "kind": "media" if (media or {}).get(slot) == new else "bron"})
        return car, changes, problems, rows

    def mc_revert(code, dry_run=True, to="source", names=None):
        g = game()
        d = load_index()
        car, changes, problems, rows = revert_plan(g, d, code, to, names)
        _, mine = src_xml_rel(g, d, code)
        plan = {"target": mine, "to": to, "changes": changes, "rows": rows, "problems": problems,
                "game_running": G.game_running(g)}
        if problems and not dry_run:
            raise HTTPException(409, "terugzetten kan niet: " + "; ".join(problems))
        if dry_run or not changes:
            return {**plan, "log": [] if changes else [f"niets te doen: {code} staat al zo"]}
        if not mine:
            raise HTTPException(409, f"{code}-Engine.xml staat niet in mediapc: klik eerst bij FH6 Audio op 'Scan autolijst'")
        G.refuse_if_running(g)
        bdir, man = new_backup(f"eigen kopie terug naar {'media-origineel' if to == 'media' else 'origineel'}: {code}")
        man["source"] = g.desc
        raw = g.read_bytes(mine)
        keep(g, bdir, man, mine)
        (bdir / "manifest.json").write_text(json.dumps(man, indent=1))
        from plugins.fh6_sounds import rewrite_bytes
        new = rewrite_bytes(raw, changes)
        g.write_bytes(mine, new)
        if g.size(mine) != len(new):
            raise HTTPException(502, f"controle mislukt: {mine} heeft na het schrijven een andere grootte "
                                     f"(terugzetten: back-up {man['id']})")
        man["written"].append(mine)
        (bdir / "manifest.json").write_text(json.dumps(man, indent=1))
        before = {str(car.get(s) or "").lower() for s in changes if s in SLOTS}
        for slot, v in changes.items():
            if slot in PROPS:
                car.setdefault("props", {})[slot] = v
            else:
                car[slot] = v
        car["parts"] = rebuild_parts(car)
        save_index(d)
        mine_names = [k for k in load_created_names(code) if k in before]
        return {**plan, "backup": man["id"], "names": mine_names,
                "log": [f"back-up: {man['id']}"] + [f"{r['slot']}: {r['from']} -> {r['to']}" for r in rows]}

    def load_created_names(code):
        return [k for k, v in load_created().items() if v.get("car") == code]

    def mc_delete(cid, dry_run=True, to="source", names=None):
        g = game()
        created = load_created()
        if cid.startswith("bank:"):
            lows = [cid[5:]] if cid[5:] in created else []
            code = (created.get(cid[5:]) or {}).get("car")
        else:
            code, lows = cid, load_created_names(cid)
        if names:
            want = {n.lower() for n in names}
            lows = [x for x in lows if x in want]
        if not lows:
            raise HTTPException(404, "deze eigen kopie is niet (meer) bekend")
        try:
            d = load_index()
        except HTTPException:
            d = {"cars": [], "engsynth": {}}
        used_by = sorted({c["code"] for c in d["cars"] for s in SLOTS if str(c.get(s) or "").lower() in lows})
        others = [x for x in used_by if x != code]
        if others:
            raise HTTPException(409, "verwijderen kan niet: ook in gebruik bij " + ", ".join(others))
        files = []
        for low in lows:
            n = bank_name(d, low)
            for ext in ("zip", "xml"):
                real = g.find(f"{ES_DIR}/{n}.{ext}")
                if real:
                    files.append(real)
        plan = {"files": files, "revert_first": bool(used_by), "to": to, "game_running": G.game_running(g)}
        if dry_run:
            if used_by:
                _, plan["changes"], plan["problems"], plan["rows"] = revert_plan(g, d, code, to, lows)
            return plan
        G.refuse_if_running(g)
        log = []
        if used_by:
            probs = revert_plan(g, d, code, to, lows)[2]
            if probs:   # nooit een bank weghalen waar de auto nog naar wijst
                raise HTTPException(409, "verwijderen kan niet, terugzetten lukt niet: " + "; ".join(probs))
            r = mc_revert(code, False, to, lows)
            log += r.get("log", [])
        bdir, man = new_backup(f"eigen kopie verwijderd: {code or lows[0]}")
        man["source"] = g.desc
        for real in files:
            keep(g, bdir, man, real)
        mreal = g.find(MANIFEST)
        paths = [f"game:\\mediapc\\audio\\enginesynth\\{low}.zip" for low in lows]
        mnew = None
        if mreal:
            mraw = g.read_bytes(mreal)
            import zipmanifest
            bom = mraw.startswith(b"\xef\xbb\xbf")
            mnew = (b"\xef\xbb\xbf" if bom else b"") + zipmanifest.remove(mraw.decode("utf-8-sig"), paths).encode("utf-8")
            if mnew != mraw:
                keep(g, bdir, man, mreal)
            else:
                mnew = None
        (bdir / "manifest.json").write_text(json.dumps(man, indent=1))
        log.append(f"back-up: {man['id']}")
        for real in files:
            g.remove(real)
            log.append(f"verwijderd: {real}")
        if mnew is not None:
            g.write_bytes(mreal, mnew)
            man["written"].append(mreal)
            log.append(f"{MANIFEST}: regel(s) verwijderd")
        (bdir / "manifest.json").write_text(json.dumps(man, indent=1))
        with lock:
            c = load_created()
            for low in lows:
                c.pop(low, None)
            save_created(c)
        if d.get("cars"):
            d = load_index()   # mc_revert kan de autolijst al bijgewerkt hebben
            for low in lows:
                (d.get("engsynth") or {}).pop(low, None)
            save_index(d)
        return {**plan, "backup": man["id"], "names": [bank_name(d, low) for low in lows], "log": log}

    if getattr(C, "owncopy_handler", None):
        C.owncopy_handler("audio", list=mc_list, revert=mc_revert, delete=mc_delete, on_register=on_register)
