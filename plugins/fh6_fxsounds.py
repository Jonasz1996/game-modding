"""Plugin: FH6 Effectgeluiden (claxon, blow-off valve, backfire, gearcrack, limiter).

Deze geluiden zitten niet in EngineSynth-zips maar in FMOD-banks: media/Audio/FMODBanks/<Naam>.assets.bank
(+ een lege <Naam>.bank). Per bank kies je per geluid: origineel houden, een eigen opname (elk formaat dat ffmpeg
leest) of een geluid uit een andere bank van de game. ModLab bouwt daar een nieuwe .assets.bank van met hetzelfde
aantal geluiden (PCM16, 48 kHz mono) en zet die als eigen kopie in mediapc/Audio/FMODBanks/, zoals RevoluSound
dat ook doet. media/ blijft altijd het origineel. Bankformaat: plugins/fh6_fmodbank.py.

Schrijven:
  1. weigert als forzahorizon6.exe draait;
  2. back-up van wat er nu in mediapc staat (ook als dat een andere mod is, bv. RST) in
     ModLab-backups/fxsounds/<stempel>/ (lokale bron: data/backups/fxsounds/);
  3. schrijft <Naam>.assets.bank naar mediapc en leest terug (sha256); staat <Naam>.bank nog niet in mediapc,
     dan wordt die ongewijzigd uit media gekopieerd (net als RST);
  4. de eerste back-up per bank is de 'basis': 'Terug' zet die terug (of verwijdert de kopie als mediapc leeg was).
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections import OrderedDict

from fastapi import File, HTTPException, UploadFile
from fastapi.responses import Response

from plugins import fh6_fmodbank as M
from plugins import fh6_gamefiles as G

ID = "fh6_fxsounds"
NAME = "FH6 Effectgeluiden"
OPS = []

DIR = "Audio/FMODBanks"
EXT = ".assets.bank"
CATS = OrderedDict([
    ("horn_standard", ("Horn_Standard_", "Claxon standaard", "Horn standard")),
    ("horn_musical", ("Horn_Musical_", "Claxon muzikaal", "Horn musical")),
    ("horn_sfx", ("Horn_SFX_", "Claxon effect", "Horn effect")),
    ("bov", ("BOV_", "Blow-off valve", "Blow-off valve")),
    ("backfire", ("Backfire_", "Backfire", "Backfire")),
    ("gearcrack", ("GearCrack_", "Gearcrack", "Gear crack")),
    ("limiter", ("Limiter_", "Limiter", "Limiter")),
])
NAME_RE = re.compile(r"[A-Za-z0-9_\-]{1,120}")
UPLOAD_RE = re.compile(r"[0-9a-f]{16}")
ID_RE = re.compile(r"\d{8}_\d{6}(_\d+)?")
BACKUP_DIR = "ModLab-backups"
SUBDIR = "fxsounds"
MAX_UPLOAD = 40 * 1024 * 1024
MAX_SLOT_S = {"horn": 30.0}
DEFAULT_MAX_S = 10.0


def err(code, nl, en):
    return HTTPException(code, {"nl": nl, "en": en})


def sha(b):
    return hashlib.sha256(b).hexdigest() if b is not None else None


def category(name):
    for k, (pre, *_r) in CATS.items():
        if name.startswith(pre):
            return k
    return None


def max_seconds(name):
    return MAX_SLOT_S["horn"] if name.startswith("Horn_") else DEFAULT_MAX_S


def check_name(name):
    name = str(name or "")
    if name.lower().endswith(EXT):
        name = name[:-len(EXT)]
    if not NAME_RE.fullmatch(name) or not category(name):
        raise err(400, f"ongeldige banknaam: {name}", f"invalid bank name: {name}")
    return name


def clean_slot(s, nbanks_ok=True):
    """Valideer één regel van een recept."""
    if not isinstance(s, dict):
        s = {}
    mode = s.get("mode", "keep")
    out = {"mode": mode}
    if mode == "keep":
        return out
    num = lambda k, lo, hi, d: max(lo, min(hi, float(s.get(k) if s.get(k) not in (None, "") else d)))
    out.update(gain=num("gain", -40, 24, 0), start=num("start", 0, 120, 0), length=num("length", 0, 120, 0),
               normalize=bool(s.get("normalize")))
    if mode == "upload":
        uid = str(s.get("upload") or "")
        if not UPLOAD_RE.fullmatch(uid):
            raise err(400, "ongeldige opname", "invalid recording")
        out["upload"] = uid
    elif mode == "bank":
        out["bank"] = check_name(s.get("bank"))
        out["src"] = "media" if s.get("src") == "media" else "current"
        try:
            out["i"] = max(0, int(s.get("i") or 0))
        except (TypeError, ValueError):
            raise err(400, "ongeldig geluidsnummer", "invalid sound number")
    else:
        raise err(400, f"onbekende keuze: {mode}", f"unknown choice: {mode}")
    return out


def clean_recipe(r, count=None):
    if not isinstance(r, dict):
        raise err(400, "recept ontbreekt", "recipe missing")
    slots = r.get("slots")
    if not isinstance(slots, list) or not slots or len(slots) > 256:
        raise err(400, "recept heeft geen geldige lijst geluiden", "recipe has no valid list of sounds")
    if count is not None and len(slots) != count:
        raise err(400, f"de bank heeft {count} geluiden, het recept {len(slots)}",
                  f"the bank has {count} sounds, the recipe {len(slots)}")
    return {"base": "media" if r.get("base", "media") == "media" else "current",
            "slots": [clean_slot(s) for s in slots]}


def register(app, C):
    ROOT = C.DATA / "fxsounds"
    UP = ROOT / "uploads"
    REC = ROOT / "recipes"
    STATE = ROOT / "state.json"
    for d in (UP, REC):
        d.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()
    cache = OrderedDict()   # (pad, grootte) -> Bank
    listing_cache = {}

    # ------------------------------------------------------------ bron
    def game():
        if not getattr(C, "game_fs", None):
            raise err(503, "game-bron niet beschikbaar (FH6 Audio-plugin niet geladen)",
                      "game source not available (FH6 Audio plugin not loaded)")
        return C.game_fs()

    def gpath():
        return C.game_path() if getattr(C, "game_path", None) else ""

    def refuse_if_running(g):
        if G.game_running(g):
            raise err(409, "Forza Horizon 6 draait (forzahorizon6.exe is in gebruik). Sluit de game eerst af.",
                      "Forza Horizon 6 is running (forzahorizon6.exe is in use). Close the game first.")

    def folder(g, top):
        """(echte map, {naam-lowercase: (echte naam, grootte)}) van top/Audio/FMODBanks. media/ (2800+ bestanden,
        verandert niet) wordt een minuut gecachet; mediapc/ wordt altijd opnieuw gelezen (andere mods, Vortex)."""
        key = (g.desc, top)
        hit = listing_cache.get(key)
        if top == "media" and hit and time.time() - hit[0] < 60:
            return hit[1], hit[2]
        real = g.find(f"{top}/{DIR}")
        out = {}
        if real:
            for e in g.listdir(real):
                if not e.is_dir:
                    out[e.name.lower()] = (e.name, e.size)
        listing_cache[key] = (time.time(), real, out)
        return real, out

    def forget_listing():
        listing_cache.clear()

    def path_of(g, top, fname):
        """(pad, bestaat): bestaand pad met de echte hoofdletters, anders waar het bestand moet komen."""
        real, files = folder(g, top)
        hit = files.get(fname.lower())
        if hit:
            return f"{real}/{hit[0]}", True
        if real:
            return f"{real}/{fname}", False
        audio = g.find(f"{top}/Audio") or f"{g.find(top) or top}/Audio"
        return f"{audio}/FMODBanks/{fname}", False

    def read_bank(g, top, name):
        p, ok = path_of(g, top, name + EXT)
        if not ok:
            return None, p
        size = g.size(p)
        k = (g.desc, p, size)
        with lock:
            if k in cache:
                cache.move_to_end(k)
                return cache[k], p
        raw = g.read_bytes(p)
        try:
            b = M.parse(raw)
        except M.BankError as e:
            raise err(400, f"{name}: {e}", f"{name}: unreadable bank ({e})")
        with lock:
            cache[k] = b
            while len(cache) > 24:
                cache.popitem(last=False)
        return b, p

    def bank_for(g, name, src):
        """src 'media' = origineel; 'current' = wat de game nu gebruikt (mediapc als die er is)."""
        if src != "media":
            b, p = read_bank(g, "mediapc", name)
            if b:
                return b, p, "mediapc"
        b, p = read_bank(g, "media", name)
        if not b:
            raise err(404, f"bank {name} niet gevonden", f"bank {name} not found")
        return b, p, "media"

    # ------------------------------------------------------------ state / back-ups
    def load_state():
        try:
            return json.loads(STATE.read_text())
        except (OSError, ValueError):
            return {}

    def save_state(st):
        STATE.write_text(json.dumps(st, indent=1))

    def target():
        g = game()
        if G.is_smb(g):
            gp = gpath()
            parent = gp.rsplit("/", 1)[0] if "/" in gp else ""
            return C.share_fs(), G.join(parent, BACKUP_DIR, SUBDIR)
        from plugins.fh6_cars import LocalFS
        d = C.DATA / "backups" / "fxsounds"
        d.mkdir(parents=True, exist_ok=True)
        return LocalFS(d), ""

    def write(fs, rel, data):
        with G.open_write(fs, rel) as fh:
            fh.write(data)

    def make_backup(items, label):
        """items = [(pad, bytes|None)]"""
        tfs, root = target()
        stamp = time.strftime("%Y%m%d_%H%M%S")
        bid, n = stamp, 1
        while tfs.find(G.join(root, bid)):
            n += 1
            bid = f"{stamp}_{n}"
        man = {"id": bid, "label": label, "created": time.time(), "game_path": gpath(), "files": [], "absent": []}
        for rel, data in items:
            if data is None:
                man["absent"].append({"rel": rel})
                continue
            write(tfs, G.join(root, bid, "files", rel), data)
            man["files"].append({"rel": rel, "size": len(data), "sha256": sha(data)})
        write(tfs, G.join(root, bid, "manifest.json"), json.dumps(man, indent=1).encode("utf-8"))
        return man

    def backup_file(bid, rel):
        tfs, root = target()
        man = json.loads(tfs.read_bytes(G.join(root, bid, "manifest.json")).decode("utf-8"))
        for x in man["files"]:
            if x["rel"] == rel:
                b = tfs.read_bytes(G.join(root, bid, "files", rel))
                if sha(b) != x["sha256"]:
                    raise err(502, f"back-up {bid} is beschadigd ({rel})", f"backup {bid} is damaged ({rel})")
                return b
        return None

    # ------------------------------------------------------------ opnames
    def upload_pcm(uid):
        p = UP / f"{uid}.pcm"
        if not p.is_file():
            raise err(404, "opname niet gevonden (opnieuw uploaden)", "recording not found (upload again)")
        return p.read_bytes()

    def slot_pcm(g, name, base_bank, i, slot):
        mode = slot["mode"]
        if mode == "keep":
            return M.sample_pcm(base_bank, i)
        if mode == "upload":
            pcm = upload_pcm(slot["upload"])
        else:
            src, _, _ = bank_for(g, slot["bank"], slot["src"])
            if slot["i"] >= len(src.fsb.samples):
                raise err(400, f"{slot['bank']} heeft geen geluid {slot['i'] + 1}",
                          f"{slot['bank']} has no sound {slot['i'] + 1}")
            pcm = M.sample_pcm(src, slot["i"])
        out = M.shape(pcm, slot.get("gain", 0), slot.get("start", 0), slot.get("length") or None,
                      normalize=slot.get("normalize"))
        limit = max_seconds(name)
        if len(out) / 2 / M.RATE > limit:
            out = out[:int(limit * M.RATE) * 2]
        if len(out) < 2 * 64:
            raise err(400, f"geluid {i + 1} is (na inkorten) leeg", f"sound {i + 1} is empty (after trimming)")
        return out

    def build(g, name, recipe):
        base, _, origin = bank_for(g, name, recipe["base"])
        rec = clean_recipe(recipe, len(base.fsb.samples))
        if all(s["mode"] == "keep" for s in rec["slots"]):
            raise err(400, "er is niets veranderd: kies voor minstens één geluid iets anders dan 'origineel'",
                      "nothing changed: choose something other than 'original' for at least one sound")
        if base.fsb.codec not in (M.F.PCM16, M.F.VORBIS) and any(s["mode"] == "keep" for s in rec["slots"]):
            raise err(400, f"de basis is {base.fsb.codec_name}: die kan ModLab niet omzetten; kies basis "
                      "'origineel' of vervang alle geluiden", f"the base is {base.fsb.codec_name}, which ModLab "
                      "cannot convert; choose base 'original' or replace every sound")
        try:
            pcms = [slot_pcm(g, name, base, i, s) for i, s in enumerate(rec["slots"])]
            return M.build_pcm16(base, pcms), base, origin
        except M.BankError as e:
            raise err(400, f"{name}: {e}", f"{name}: build failed ({e})")

    # ------------------------------------------------------------ API
    @app.get("/api/fxsounds/list")
    def listing():
        g = game()
        _, media = folder(g, "media")
        _, pc = folder(g, "mediapc")
        st = load_state()
        out = []
        for low, (real, size) in media.items():
            if not low.endswith(EXT):
                continue
            name = real[:-len(EXT)]
            cat = category(name)
            if not cat:
                continue
            pcs = pc.get(low)
            mine = st.get(name)
            state = "original"
            if pcs:
                state = "modlab" if mine and mine.get("installed_size") == pcs[1] else "mod"
            out.append({"name": name, "cat": cat, "size": size, "state": state,
                        "recipe": (REC / f"{name}.json").is_file()})
        for low, (real, size) in pc.items():   # nieuwe banks van mods (bv. BOV_RST_*): alleen ter info
            if low.endswith(EXT) and low not in media and category(real[:-len(EXT)]):
                out.append({"name": real[:-len(EXT)], "cat": category(real[:-len(EXT)]), "size": size,
                            "state": "extra", "recipe": False})
        out.sort(key=lambda x: (list(CATS).index(x["cat"]), x["name"].lower()))
        return {"source": g.desc, "game_running": G.game_running(g), "banks": out,
                "cats": {k: {"nl": v[1], "en": v[2]} for k, v in CATS.items()}}

    @app.get("/api/fxsounds/bank")
    def bank_info(name: str, src: str = "current"):
        name = check_name(name)
        g = game()
        b, p, origin = bank_for(g, name, src)
        out = M.summary(b)
        out.update(name=name, path=p, origin=origin, cat=category(name), max_seconds=max_seconds(name),
                   playable=b.fsb.codec in (M.F.PCM16, M.F.VORBIS))
        try:
            out["recipe"] = json.loads((REC / f"{name}.json").read_text())
        except (OSError, ValueError):
            out["recipe"] = None
        out["installed"] = load_state().get(name)
        return out

    @app.get("/api/fxsounds/play")
    def play(name: str, i: int, src: str = "current"):
        name = check_name(name)
        b, _, _ = bank_for(game(), name, src)
        try:
            data, mime = M.sample_audio(b, int(i))
        except M.BankError as e:
            raise err(400, str(e), f"cannot play this sound ({e})")
        return Response(data, media_type=mime, headers={"Cache-Control": "no-store"})

    @app.post("/api/fxsounds/upload")
    async def upload(file: UploadFile = File(...)):
        data = await file.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            raise err(400, "bestand is te groot (max 40 MB)", "file too large (max 40 MB)")
        try:
            pcm = M.ffmpeg_pcm(data, max_seconds=60)
        except M.BankError as e:
            raise err(400, str(e), f"could not read the audio ({e})")
        uid = hashlib.sha256(pcm).hexdigest()[:16]
        (UP / f"{uid}.pcm").write_bytes(pcm)
        meta = {"name": (file.filename or "opname")[:120], "seconds": round(len(pcm) / 2 / M.RATE, 3),
                "at": time.time()}
        (UP / f"{uid}.json").write_text(json.dumps(meta))
        return {"upload": uid, **meta}

    @app.get("/api/fxsounds/uploads")
    def uploads():
        out = []
        for p in sorted(UP.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:100]:
            try:
                out.append({"upload": p.stem, **json.loads(p.read_text())})
            except (OSError, ValueError):
                continue
        return out

    @app.post("/api/fxsounds/preview")
    def preview(body: dict):
        """Eén geluid zoals het in de nieuwe bank komt (WAV)."""
        name = check_name(body.get("name"))
        slot = clean_slot(body.get("slot"))
        g = game()
        base, _, _ = bank_for(g, name, "media" if body.get("base", "media") == "media" else "current")
        i = int(body.get("i") or 0)
        if not 0 <= i < len(base.fsb.samples):
            raise err(400, "geen geluid met dat nummer", "no sound with that number")
        try:
            pcm = slot_pcm(g, name, base, i, slot)
        except M.BankError as e:
            raise err(400, str(e), f"preview failed ({e})")
        return Response(M.wav_bytes(pcm), media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @app.post("/api/fxsounds/recipe")
    def save_recipe(body: dict):
        name = check_name(body.get("name"))
        rec = clean_recipe(body.get("recipe"))
        (REC / f"{name}.json").write_text(json.dumps(rec, indent=1))
        return {"saved": True, "recipe": rec}

    @app.post("/api/fxsounds/build")
    def build_download(body: dict):
        """Bouw de nieuwe .assets.bank en geef hem als download (zonder iets in de game te zetten)."""
        name = check_name(body.get("name"))
        data, _, _ = build(game(), name, body.get("recipe"))
        return Response(data, media_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{name}{EXT}"'})

    @app.post("/api/fxsounds/install")
    def install(body: dict):
        name = check_name(body.get("name"))
        recipe = clean_recipe(body.get("recipe"))
        g = game()
        refuse_if_running(g)
        data, base, origin = build(g, name, recipe)
        pc_path, pc_exists = path_of(g, "mediapc", name + EXT)
        meta_pc, meta_exists = path_of(g, "mediapc", name + ".bank")
        cur = g.read_bytes(pc_path) if pc_exists else None
        st = load_state()
        mine = st.get(name) or {}
        man = make_backup([(pc_path, cur)], f"effectgeluiden: vóór installeren van {name}")
        if not mine.get("basis"):
            mine["basis"] = man["id"]
            mine["basis_absent"] = cur is None
            mine["basis_rel"] = pc_path
        try:
            write(g, pc_path, data)
            back = g.read_bytes(pc_path)
        except HTTPException:
            raise
        except Exception as e:
            raise err(502, f"schrijven van {pc_path} mislukt: {type(e).__name__}: {e} (back-up {man['id']})",
                      f"writing {pc_path} failed: {type(e).__name__}: {e} (backup {man['id']})")
        if sha(back) != sha(data):
            raise err(502, f"controle mislukt: {pc_path} (back-up {man['id']})",
                      f"verification failed: {pc_path} (backup {man['id']})")
        created_meta = False
        if not meta_exists:
            src_meta, ok = path_of(g, "media", name + ".bank")
            if ok:
                G.copy(g, src_meta, g, meta_pc)
                created_meta = True
        mine.update(installed_sha=sha(data), installed_size=len(data), installed_at=time.time(), path=pc_path,
                    recipe=recipe, base_origin=origin)
        if created_meta:
            mine["created_meta"] = meta_pc
        st[name] = mine
        save_state(st)
        (REC / f"{name}.json").write_text(json.dumps(recipe, indent=1))
        forget_listing()
        if getattr(C, "owncopy_register", None):
            try:
                C.owncopy_register("fxsound", [name], f"effectgeluiden: {sum(s['mode'] != 'keep' for s in recipe['slots'])}"
                                   f" van {len(recipe['slots'])} geluid(en) vervangen")
            except Exception:
                pass
        return {"installed": True, "path": pc_path, "size": len(data), "backup": man["id"],
                "meta_copied": created_meta}

    def do_revert(name, dry_run=False):
        st = load_state()
        mine = st.get(name)
        if not mine:
            raise err(404, f"{name} is niet via ModLab geïnstalleerd", f"{name} was not installed through ModLab")
        g = game()
        pc_path, exists = path_of(g, "mediapc", name + EXT)
        log = []
        if mine.get("basis_absent"):
            log.append(f"verwijderen: {pc_path}" if exists else f"staat al niet in mediapc: {pc_path}")
            if mine.get("created_meta"):
                log.append(f"verwijderen: {mine['created_meta']}")
        else:
            log.append(f"terugzetten uit back-up {mine['basis']}: {pc_path}")
        if dry_run:
            return {"dry_run": True, "log": log, "game_running": G.game_running(g)}
        refuse_if_running(g)
        cur = g.read_bytes(pc_path) if exists else None
        man = make_backup([(pc_path, cur)], f"effectgeluiden: vóór terugzetten van {name}")
        if mine.get("basis_absent"):
            if exists:
                g.remove(pc_path)
            meta = mine.get("created_meta")
            if meta and g.find(meta):
                g.remove(g.find(meta))
        else:
            old = backup_file(mine["basis"], mine.get("basis_rel") or pc_path)
            if old is None:
                raise err(404, f"basis-back-up {mine['basis']} bevat {name} niet",
                          f"basis backup {mine['basis']} does not contain {name}")
            write(g, pc_path, old)
        st.pop(name, None)
        save_state(st)
        forget_listing()
        return {"reverted": True, "log": log, "backup": man["id"]}

    @app.post("/api/fxsounds/revert")
    def revert(body: dict):
        return do_revert(check_name(body.get("name")), bool(body.get("dry_run")))

    # ------------------------------------------------------------ eigen-kopie-laag
    def oc_list():
        out = []
        for name, m in load_state().items():
            n = sum(1 for s in (m.get("recipe") or {}).get("slots", []) if s.get("mode") != "keep")
            out.append({"id": name, "name": name, "names": [name], "files": [m.get("path")],
                        "size": m.get("installed_size") or 0, "when": m.get("installed_at"),
                        "actions": ["revert", "delete"], "origin": f"effectgeluiden: {n} geluid(en) vervangen",
                        "note": "terug = de versie van vóór ModLab (origineel of andere mod); verwijderen wist ook het recept"})
        return out

    def oc_revert(name, dry_run=True, **_):
        return do_revert(check_name(name), dry_run)

    def oc_delete(name, dry_run=True, **_):
        name = check_name(name)
        r = do_revert(name, dry_run) if name in load_state() else {"log": []}
        if not dry_run:
            p = REC / f"{name}.json"
            if p.is_file():
                p.unlink()
                r.setdefault("log", []).append("recept verwijderd")
        return r

    if getattr(C, "owncopy_handler", None):
        C.owncopy_handler("fxsound", list=oc_list, revert=oc_revert, delete=oc_delete)
