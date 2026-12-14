"""FH6 'Back-up alles': volledige kopie van de audio-mapjes van de game, met sha256-manifest, en herstel.

Wat er in een back-up zit (paden relatief aan de game-map):
  - mediapc/Audio/EngineSynth   (alle motor-zips en -xml's, ook submappen)
  - mediapc/Audio/ModularCars   (de auto-xml's)
  - zipmanifest.user.xml        (lijst van gemodde zips die de ZipLoader laadt)
  - optioneel media/Cars + mediapc/Cars (car-zips: groot, ±17 GB)

Doel: standaard OP DE GAME-PC zelf, in een map naast de game (<share>/<ouder van game-map>/ModLab-backups/<stempel>/),
want de server heeft weinig ruimte. Met een lokale bron (MODLAB_GAME_REF) gaat het naar data/backups/full/.
Elke back-up heeft een manifest.json met per bestand pad, grootte en sha256.

Herstel per back-up maakt eerst automatisch een back-up van de huidige staat, schrijft daarna alleen de bestanden die
verschillen (sha256) terug en verwijdert desgewenst bestanden die er sinds de back-up bij gekomen zijn.
Weigert als forzahorizon6.exe draait (SMB: exe niet exclusief te openen); lokaal is dat niet te zien -> waarschuwing.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from fastapi import HTTPException

from plugins import fh6_gamefiles as G

ID = "fh6_backup"
NAME = "FH6 Back-up alles"
OPS = []

SECTIONS = {
    "engsynth": {"label": "mediapc/Audio/EngineSynth", "paths": ["mediapc/Audio/EngineSynth"], "default": True},
    "modcars": {"label": "mediapc/Audio/ModularCars", "paths": ["mediapc/Audio/ModularCars"], "default": True},
    "zipmanifest": {"label": "zipmanifest.user.xml", "paths": ["zipmanifest.user.xml"], "default": True},
    "cars": {"label": "car-zips (media/Cars + mediapc/Cars)", "paths": ["media/Cars", "mediapc/Cars"], "default": False},
}
BACKUP_DIR = "ModLab-backups"
# Gerichte back-ups (en herstel) mogen alleen hier komen: mediapc/ en de bestanden van Universal Radio (fh6_radio)
# naast forzahorizon6.exe. Nooit de game-exe of andere bestanden in de hoofdmap.
ROOT_EXTRA_FILES = {"version.dll", "splashscreen.png", "appwindowsplash.bmp",  # splash: fh6_branding
                    "zipmanifest.user.xml"}  # fh6_map: kaart als zip
ROOT_EXTRA_DIRS = ("fh6-radio/",)


def partial_path_ok(rel):
    parts = rel.split("/")
    if not rel or ".." in parts or "" in parts:
        return False
    low = rel.lower()
    return low.startswith("mediapc/") or low in ROOT_EXTRA_FILES or low.startswith(ROOT_EXTRA_DIRS)
ID_RE = re.compile(r"\d{8}_\d{6}(_\d+)?")
SKIP = (".modlab-part",)


def section_files(fs, keys):
    """[(echt pad, grootte, sectie)] voor de gekozen secties. Ontbrekende mappen/bestanden worden overgeslagen."""
    out = []
    for k in keys:
        for p in SECTIONS[k]["paths"]:
            real = fs.find(p)
            if not real:
                continue
            ents = None
            try:
                ents = fs.listdir(real)
            except Exception:
                ents = None
            if ents is None:              # een bestand, geen map
                size = fs.size(real)
                if size is not None:
                    out.append((real, size, k))
                continue
            for rel, size in G.walk(fs, real):
                if not rel.endswith(SKIP):
                    out.append((rel, size, k))
    return out


def in_sections(rel, keys):
    low = rel.lower()
    if ".." in rel.split("/"):
        return False
    for k in keys:
        for p in SECTIONS[k]["paths"]:
            pl = p.lower()
            if low == pl or low.startswith(pl + "/"):
                return True
    return False


def check_keys(keys):
    keys = [k for k in (keys or []) if k in SECTIONS] or [k for k, v in SECTIONS.items() if v["default"]]
    return list(dict.fromkeys(keys))


def register(app, C):
    lock = threading.Lock()
    JOB = {"state": "idle", "kind": None, "id": None, "files_done": 0, "files_total": 0, "bytes_done": 0,
           "bytes_total": 0, "message": "", "error": None, "started": None, "finished": None, "result": None}

    def game():
        if not getattr(C, "game_fs", None):
            raise HTTPException(503, "game-bron niet beschikbaar (FH6 Audio-plugin niet geladen)")
        return C.game_fs()

    def target():
        """(fs, map) waar de back-ups staan, plus een leesbare omschrijving."""
        g = game()
        if G.is_smb(g):
            gp = C.game_path() if getattr(C, "game_path", None) else ""
            parent = gp.rsplit("/", 1)[0] if "/" in gp else ""
            root = G.join(parent, BACKUP_DIR)
            return C.share_fs(), root, f"{C.share_fs().desc}/{root}"
        from plugins.fh6_cars import LocalFS
        d = C.DATA / "backups" / "full"
        d.mkdir(parents=True, exist_ok=True)
        return LocalFS(d), "", f"server: {d}"

    def read_json(fs, rel):
        return json.loads(fs.read_bytes(rel).decode("utf-8"))

    def write_json(fs, rel, obj):
        with G.open_write(fs, rel) as f:
            f.write(json.dumps(obj, indent=1).encode("utf-8"))

    def new_id(tfs, root):
        stamp = time.strftime("%Y%m%d_%H%M%S")
        bid, n = stamp, 1
        while tfs.find(G.join(root, bid)):
            n += 1
            bid = f"{stamp}_{n}"
        return bid

    def set_job(**kw):
        with lock:
            JOB.update(**kw)

    def bump(n):
        with lock:
            JOB["bytes_done"] += n

    # ---------------------------------------------------------------- back-up maken
    def do_backup(keys, label, auto=False):
        g = game()
        tfs, root, _ = target()
        files = section_files(g, keys)
        total = sum(s for _, s, _ in files)
        free = G.free_space(tfs, root if tfs.find(root) else "")
        if free is not None and free < total * 1.02 + 50_000_000:
            raise HTTPException(507, f"te weinig vrije ruimte op het doel: {free / 1e9:.1f} GB vrij, "
                                     f"{total / 1e9:.1f} GB nodig")
        bid = new_id(tfs, root)
        base = G.join(root, bid)
        man = {"id": bid, "kind": "full", "label": label or "", "auto": auto, "created": time.time(),
               "source": g.desc, "game_path": C.game_path() if getattr(C, "game_path", None) else "",
               "sections": keys, "files": [], "total_size": total, "complete": False, "restores": []}
        set_job(id=bid, files_total=len(files), files_done=0, bytes_total=total, bytes_done=0,
                message=("automatische back-up van de huidige staat" if auto else "back-up maken"))
        write_json(tfs, G.join(base, "manifest.json"), man)
        for i, (rel, size, sec) in enumerate(files):
            n, sha = G.copy(g, rel, tfs, G.join(base, "files", rel), progress=bump)
            man["files"].append({"rel": rel, "size": n, "sha256": sha, "section": sec})
            set_job(files_done=i + 1)
            if i % 200 == 199:
                write_json(tfs, G.join(base, "manifest.json"), man)
        man["total_size"] = sum(f["size"] for f in man["files"])
        man["complete"], man["finished"] = True, time.time()
        write_json(tfs, G.join(base, "manifest.json"), man)
        return man

    def do_paths_backup(rels, label, auto=False):
        """Gerichte back-up van losse bestanden (bv. vóór een handling-install), zelfde map en manifest als
        'Back-up alles'. Bestanden die nog niet bestaan komen in 'absent': bij herstel worden die weer verwijderd."""
        g = game()
        tfs, root, _ = target()
        rels = list(dict.fromkeys("/".join(x for x in r.split("/") if x) for r in rels))
        for r in rels:
            if not partial_path_ok(r):
                raise HTTPException(400, f"gerichte back-up alleen voor bestanden in mediapc/ (of Universal Radio): {r}")
        bid = new_id(tfs, root)
        base = G.join(root, bid)
        man = {"id": bid, "kind": "partial", "label": label or "", "auto": auto, "created": time.time(),
               "source": g.desc, "game_path": C.game_path() if getattr(C, "game_path", None) else "",
               "sections": [], "paths": [], "files": [], "absent": [], "complete": False, "restores": []}
        for r in rels:
            real = g.find(r)
            if real:
                n, sha = G.copy(g, real, tfs, G.join(base, "files", real))
                man["files"].append({"rel": real, "size": n, "sha256": sha, "section": "partial"})
                man["paths"].append(real)
            else:
                man["absent"].append(r)
                man["paths"].append(r)
        man["total_size"] = sum(f["size"] for f in man["files"])
        man["complete"], man["finished"] = True, time.time()
        write_json(tfs, G.join(base, "manifest.json"), man)
        return man

    C.backup_to_game = do_paths_backup  # voor fh6_handling: back-up op de game-pc vóór elke schrijfactie

    def summary(m):
        return {"id": m["id"], "label": m.get("label", ""), "auto": m.get("auto", False), "created": m.get("created"),
                "sections": m.get("sections", []), "files": len(m.get("files", [])),
                "size": sum(f["size"] for f in m.get("files", [])), "complete": m.get("complete", False),
                "restores": m.get("restores", []), "kind": m.get("kind", "full"),
                "paths": m.get("paths", [])[:20], "absent": len(m.get("absent", []))}

    def run(kind, fn):
        def go():
            try:
                res = fn()
                set_job(state="done", finished=time.time(), result=res, message="klaar")
            except HTTPException as e:
                set_job(state="error", finished=time.time(), error=e.detail)
            except Exception as e:
                set_job(state="error", finished=time.time(), error=f"{type(e).__name__}: {str(e)[:300]}")
        with lock:
            if JOB["state"] == "running":
                raise HTTPException(409, f"er loopt al een {JOB['kind']}")
            JOB.update(state="running", kind=kind, id=None, files_done=0, files_total=0, bytes_done=0, bytes_total=0,
                       message="verbinden", error=None, started=time.time(), finished=None, result=None)
        threading.Thread(target=go, daemon=True).start()
        return {"started": True}

    # ---------------------------------------------------------------- endpoints
    @app.get("/api/backupall/sections")
    def sections():
        return [{"key": k, "label": v["label"], "default": v["default"]} for k, v in SECTIONS.items()]

    @app.post("/api/backupall/plan")
    def plan(body: dict):
        keys = check_keys(body.get("sections"))
        g = game()
        try:
            files = section_files(g, keys)
            tfs, root, desc = target()
            free = G.free_space(tfs, root if tfs.find(root) else "")
            running = G.game_running(g)
        except HTTPException:
            raise
        except Exception as e:
            from plugins.fh6_cars import fs_error
            raise fs_error(e)
        per = {k: {"label": SECTIONS[k]["label"], "files": 0, "size": 0} for k in keys}
        for _, s, k in files:
            per[k]["files"] += 1
            per[k]["size"] += s
        total = sum(s for _, s, _ in files)
        return {"sections": per, "files": len(files), "size": total, "target": desc, "free": free,
                "fits": free is None or free >= total * 1.02 + 50_000_000, "game_running": running}

    @app.post("/api/backupall/start")
    def start(body: dict):
        keys = check_keys(body.get("sections"))
        G.refuse_if_running(game())
        label = str(body.get("label") or "")[:120]
        return run("back-up", lambda: summary(do_backup(keys, label)))

    @app.get("/api/backupall/status")
    def status():
        with lock:
            return dict(JOB)

    @app.get("/api/backupall/list")
    def listing():
        tfs, root, desc = target()
        out = []
        try:
            if root and not tfs.find(root):
                return {"target": desc, "items": []}
            for e in tfs.listdir(root):
                if not (e.is_dir and ID_RE.fullmatch(e.name)):
                    continue
                try:
                    out.append(summary(read_json(tfs, G.join(root, e.name, "manifest.json"))))
                except Exception:
                    out.append({"id": e.name, "complete": False, "broken": True})
        except HTTPException:
            raise
        except Exception as e:
            from plugins.fh6_cars import fs_error
            raise fs_error(e)
        return {"target": desc, "items": sorted(out, key=lambda x: x["id"], reverse=True)}

    def load_man(bid):
        if not ID_RE.fullmatch(bid or ""):
            raise HTTPException(400, "ongeldig back-up-id")
        tfs, root, _ = target()
        try:
            man = read_json(tfs, G.join(root, bid, "manifest.json"))
        except Exception:
            raise HTTPException(404, "back-up niet gevonden")
        if not man.get("complete"):
            raise HTTPException(400, "deze back-up is niet volledig (afgebroken); herstellen kan niet")
        return tfs, root, man

    def partial(man):
        return man.get("kind") == "partial"

    def allowed(man, rel):
        if partial(man):
            return rel.lower() in {p.lower() for p in man.get("paths", [])} and partial_path_ok(rel)
        return in_sections(rel, man.get("sections", []))

    def current_files(g, man):
        if partial(man):
            out = []
            for p in man.get("paths", []):
                real = g.find(p)
                if real:
                    out.append((real, g.size(real) or 0))
            return out
        return [(rel, size) for rel, size, _ in section_files(g, man.get("sections", []))]

    def compare(g, man, current=None):
        """Vergelijk de back-up met de huidige game-staat. current = {rel.lower(): sha256} als bekend."""
        now = {rel.lower(): (rel, size) for rel, size in current_files(g, man)}
        changed, missing, same = [], [], 0
        for f in man["files"]:
            cur = now.get(f["rel"].lower())
            if not cur:
                missing.append(f["rel"])
            elif current is not None:
                if current.get(f["rel"].lower()) != f["sha256"]:
                    changed.append(f["rel"])
                else:
                    same += 1
            elif cur[1] != f["size"]:
                changed.append(f["rel"])
            else:
                same += 1
        known = {f["rel"].lower() for f in man["files"]}
        extra = [rel for low, (rel, _) in sorted(now.items()) if low not in known]
        return {"changed": changed, "missing": missing, "extra": extra, "same": same}

    def manifest_scope(man):
        """Welke manifestregels bij deze back-up horen (functie path -> bool), of None = hele bestand (alleen als
        de back-up uitdrukkelijk alleen het zipmanifest bevat)."""
        if partial(man):
            keys = {G.manifest_key(p) for p in man.get("paths", []) + man.get("absent", []) if p.lower().endswith(".zip")}
            return lambda k: k in keys
        dirs = [G.manifest_key(p) + "\\" for k in man.get("sections", []) if k != "zipmanifest"
                for p in SECTIONS.get(k, {}).get("paths", [])]
        if not dirs:
            return None
        return lambda k: any(k.startswith(d) for d in dirs)

    def restore_manifest(g, tfs, root, bid, f, relevant):
        real = g.find(f["rel"])
        bak = tfs.read_bytes(G.join(root, bid, "files", f["rel"]))
        if not real:   # er is geen manifest meer: dan is er ook niets van andere mods te verliezen
            g.write_bytes(f["rel"], bak)
            return f"{f['rel']}: ontbrak, hele bestand teruggezet"
        cur = g.read_bytes(real)
        new, ch = G.manifest_restore_lines(cur, bak, relevant)
        if new == cur:
            return None
        g.write_bytes(real, new)
        return f"{f['rel']}: {len(ch)} regel(s) teruggezet, regels van andere mods ongemoeid"

    def do_restore(g, tfs, root, man, bid, delete_extra):
        """Herstel uitvoeren (synchroon). Eerst een automatische back-up van de huidige staat."""
        label = f"automatisch vóór herstel van {bid}"
        pre = do_paths_backup(man["paths"], label, auto=True) if partial(man) else \
            do_backup(man["sections"], label, auto=True)
        current = {f["rel"].lower(): f["sha256"] for f in pre["files"]}
        d = compare(g, man, current)
        want = set(d["changed"]) | set(d["missing"])
        todo = [f for f in man["files"] if f["rel"] in want]
        set_job(id=bid, message="terugzetten", files_total=len(todo), files_done=0,
                bytes_total=sum(f["size"] for f in todo), bytes_done=0)
        written, removed, notes = [], [], []
        for i, f in enumerate(todo):
            if not allowed(man, f["rel"]):
                continue
            if G.is_manifest(f["rel"]) and manifest_scope(man) is not None:
                # 1.15: zipmanifest.user.xml nooit in zijn geheel terugzetten, alleen de regels van deze back-up
                note = restore_manifest(g, tfs, root, bid, f, manifest_scope(man))
                if note:
                    written.append(f["rel"])
                    notes.append(note)
                set_job(files_done=i + 1)
                continue
            dst = g.find(f["rel"]) or f["rel"]
            n, sha = G.copy(tfs, G.join(root, bid, "files", f["rel"]), g, dst, progress=bump)
            if sha != f["sha256"]:
                raise HTTPException(502, f"{f['rel']}: sha256 van de back-up klopt niet (beschadigd?); gestopt. "
                                         f"De staat van vóór het herstel staat in back-up {pre['id']}.")
            written.append(f["rel"])
            set_job(files_done=i + 1)
        if delete_extra:
            for rel in d["extra"]:
                if allowed(man, rel):
                    g.remove(rel)
                    removed.append(rel)
        rec = {"at": time.time(), "auto_backup": pre["id"], "written": len(written), "removed": len(removed),
               **({"manifest": notes} if notes else {})}
        man.setdefault("restores", []).append(rec)
        write_json(tfs, G.join(root, bid, "manifest.json"), man)
        return {"id": bid, **rec, "unchanged": d["same"], "removed_files": removed[:50]}

    def restore_now(bid):
        """Voor andere plugins: een (kleine, gerichte) back-up meteen terugzetten. Weigert als de game draait."""
        tfs, root, man = load_man(bid)
        g = game()
        G.refuse_if_running(g)
        return do_restore(g, tfs, root, man, bid, True if partial(man) else False)

    C.restore_game_backup = restore_now
    C.list_game_backups = lambda: listing()

    @app.post("/api/backupall/restore")
    def restore(body: dict):
        """dry_run (standaard true): vergelijkt op grootte en toont wat er zou gebeuren. Echt herstellen loopt op
        de achtergrond: eerst een automatische back-up, dan alleen bestanden met een andere sha256 terugzetten."""
        bid = str(body.get("id") or "")
        delete_extra = bool(body.get("delete_extra", False))
        tfs, root, man = load_man(bid)
        if partial(man):
            delete_extra = True   # bestanden die er vóór de actie niet waren, horen weer weg
        g = game()
        if body.get("dry_run", True):
            d = compare(g, man)
            return {"dry_run": True, "id": bid, "changed": len(d["changed"]), "missing": len(d["missing"]),
                    "extra": len(d["extra"]), "same_size": d["same"], "delete_extra": delete_extra,
                    "examples": {k: d[k][:15] for k in ("changed", "missing", "extra")},
                    "game_running": G.game_running(g),
                    "note": "vergeleken op bestandsgrootte; bij echt herstellen wordt op sha256 vergeleken"}
        G.refuse_if_running(g)
        return run("herstel", lambda: do_restore(g, tfs, root, man, bid, delete_extra))

