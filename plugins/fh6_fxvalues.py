"""Plugin: FH6 Effecten (PopcornFX): getallen in uitlaatvlammen, backfire, vonken, bandenrook, regen, ... aanpassen
of een effect vervangen door een ander effect uit de game. Experiment: nog niet in-game getest.

Effecten staan in media/PopcornFX.zip (gewone zip, 718 .pkfx). Formaat en wat aan te passen is:
plugins/fh6_pkfx.py. ModLab zet het aangepaste effect als los bestand in mediapc/PopcornFX/<pad in de zip>, net
zoals losse textures in mediapc/<zipnaam>/<pad> werken (bewezen voor WeatherTextures). media/ blijft origineel.

Schrijven: weigert als de game draait, back-up van een bestaand los bestand (andere mod) in
ModLab-backups/fxvalues/<stempel>/ (lokale bron: data/backups/fxvalues/), schrijven + teruglezen (sha256),
'Terug' zet de toestand van vóór ModLab terug. Verschijnt in Mijn eigen kopieën als soort 'effect'.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import zipfile
from collections import OrderedDict

from fastapi import HTTPException
from fastapi.responses import Response

from plugins import fh6_gamefiles as G
from plugins import fh6_pkfx as P

ID = "fh6_fxvalues"
NAME = "FH6 Effecten (PopcornFX)"
OPS = []

ZIP = "PopcornFX.zip"
LOOSE = "PopcornFX"
PATH_RE = re.compile(r"[A-Za-z0-9_\-./ ]{1,200}\.pkfx")
BACKUP_DIR = "ModLab-backups"
SUBDIR = "fxvalues"
MAX_EDITS = 2000
GROUPS = OrderedDict([
    ("car", ("Auto (uitlaat, backfire, vonken, lichten)", "Car (exhaust, backfire, sparks, lights)")),
    ("kickups", ("Opspattend (bandenrook, stof, water)", "Kick-ups (tyre smoke, dust, water)")),
    ("weather", ("Weer", "Weather")),
    ("ambient", ("Omgeving", "Ambient")),
    ("", ("Overig", "Other")),
])
HINTS = ("exhaust", "backfire", "flame", "spark", "smoke", "tyre", "tire", "rain", "precip", "anti_lag", "nitro")


def err(code, nl, en):
    return HTTPException(code, {"nl": nl, "en": en})


def sha(b):
    return hashlib.sha256(b).hexdigest() if b is not None else None


def check_path(p):
    p = str(p or "").replace("\\", "/").strip("/")
    if not PATH_RE.fullmatch(p) or ".." in p.split("/"):
        raise err(400, f"ongeldig effectpad: {p}", f"invalid effect path: {p}")
    return p


def group_of(path):
    parts = path.lower().split("/")
    if len(parts) > 1 and parts[0] == "particles":
        g = parts[1]
        if g in GROUPS:
            return g
        if g in ("environment", "amb", "ambient", "world"):
            return "ambient"
    return ""


def safe_name(path):
    return re.sub(r"[^A-Za-z0-9_.\-]", "_", path.replace("/", "__"))[:200]


def clean_recipe(r):
    if not isinstance(r, dict):
        raise err(400, "recept ontbreekt", "recipe missing")
    edits = r.get("edits") or []
    if not isinstance(edits, list) or len(edits) > MAX_EDITS:
        raise err(400, "ongeldige lijst wijzigingen", "invalid list of changes")
    out = []
    for e in edits:
        if not isinstance(e, dict) or not re.fullmatch(r"\d{1,8}:\d{1,2}", str(e.get("id") or "")):
            raise err(400, "ongeldige wijziging", "invalid change")
        try:
            out.append({"id": e["id"], "from": float(e["from"]) if e.get("from") is not None else None,
                        "value": float(e["value"])})
        except (TypeError, ValueError):
            raise err(400, "ongeldige waarde", "invalid value")
    swap = r.get("swap")
    return {"swap": check_path(swap) if swap else None, "edits": out}


def register(app, C):
    ROOT = C.DATA / "fxvalues"
    REC = ROOT / "recipes"
    STATE = ROOT / "state.json"
    REC.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()
    zcache = {}
    ecache = OrderedDict()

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

    # ------------------------------------------------------------ zip lezen
    def zip_path(g):
        p = g.find(f"media/{ZIP}")
        if not p:
            raise err(404, f"media/{ZIP} niet gevonden", f"media/{ZIP} not found")
        return p

    def entries(g):
        p = zip_path(g)
        size = g.size(p)
        k = (g.desc, p, size)
        with lock:
            if k in zcache:
                return zcache[k]
        with g.open(p) as fh:
            with zipfile.ZipFile(fh) as z:
                ents = {i.filename.replace("\\", "/").lower(): (i.filename, i.file_size, i.compress_type)
                        for i in z.infolist() if i.filename.lower().endswith(".pkfx")}
        with lock:
            zcache.clear()
            zcache[k] = ents
        return ents

    def read_effect(g, path):
        ents = entries(g)
        hit = ents.get(path.lower())
        if not hit:
            raise err(404, f"effect {path} staat niet in {ZIP}", f"effect {path} is not in {ZIP}")
        name, size, method = hit
        if method not in (0, 8):
            raise err(400, f"{path}: onbekende compressie ({method})", f"{path}: unknown compression ({method})")
        p = zip_path(g)
        k = (g.desc, p, g.size(p), name)
        with lock:
            if k in ecache:
                ecache.move_to_end(k)
                return ecache[k], name
        with g.open(p) as fh:
            with zipfile.ZipFile(fh) as z:
                data = z.read(name)
        with lock:
            ecache[k] = data
            while len(ecache) > 32:
                ecache.popitem(last=False)
        return data, name

    def loose_path(g, name):
        """(pad, bestaat) van het losse bestand in mediapc/PopcornFX/<pad in zip>; bestaande mappen met hun echte
        hoofdletters, de rest zoals in de zip."""
        parts = ["mediapc", LOOSE] + name.split("/")
        real = g.find("/".join(parts))
        if real:
            return real, True
        cur = ""
        for i, part in enumerate(parts[:-1]):
            nxt = g.find(f"{cur}/{part}" if cur else part)
            if not nxt:
                return "/".join([cur] + parts[i:] if cur else parts), False
            cur = nxt
        return f"{cur}/{parts[-1]}", False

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
        d = C.DATA / "backups" / "fxvalues"
        d.mkdir(parents=True, exist_ok=True)
        return LocalFS(d), ""

    def write(fs, rel, data):
        with G.open_write(fs, rel) as fh:
            fh.write(data)

    def make_backup(rel, data, label):
        tfs, root = target()
        stamp = time.strftime("%Y%m%d_%H%M%S")
        bid, n = stamp, 1
        while tfs.find(G.join(root, bid)):
            n += 1
            bid = f"{stamp}_{n}"
        man = {"id": bid, "label": label, "created": time.time(), "game_path": gpath(), "files": [], "absent": []}
        if data is None:
            man["absent"].append({"rel": rel})
        else:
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
                    raise err(502, f"back-up {bid} is beschadigd", f"backup {bid} is damaged")
                return b
        return None

    def load_recipe(path):
        try:
            return json.loads((REC / f"{safe_name(path)}.json").read_text())
        except (OSError, ValueError):
            return None

    # ------------------------------------------------------------ bouwen
    def build(g, path, rec):
        src = rec["swap"] or path
        raw, _ = read_effect(g, src)
        if not rec["edits"] and not rec["swap"]:
            raise err(400, "er is niets veranderd", "nothing changed")
        try:
            return P.patch(raw, rec["edits"]) if rec["edits"] else raw
        except P.PkfxError as e:
            raise err(400, f"{src}: {e}", f"{src}: cannot apply the changes ({e})")

    # ------------------------------------------------------------ API
    @app.get("/api/fxvalues/list")
    def listing(all: bool = False):
        g = game()
        ents = entries(g)
        st = load_state()
        out = []
        for low, (name, size, _) in ents.items():
            if size <= 400 and not all:
                continue   # lege stubs
            out.append({"path": name, "group": group_of(name), "size": size,
                        "hint": any(h in low for h in HINTS), "installed": name in st,
                        "recipe": (REC / f"{safe_name(name)}.json").is_file()})
        out.sort(key=lambda x: (list(GROUPS).index(x["group"]), not x["hint"], x["path"].lower()))
        return {"source": g.desc, "game_running": G.game_running(g), "effects": out,
                "groups": {k: {"nl": v[0], "en": v[1]} for k, v in GROUPS.items()}}

    @app.get("/api/fxvalues/effect")
    def effect(path: str):
        path = check_path(path)
        g = game()
        raw, name = read_effect(g, path)
        try:
            s = P.summary(raw)
        except P.PkfxError as e:
            raise err(400, f"{path}: {e}", f"{path}: unreadable effect ({e})")
        s.pop("class_counts", None)
        lp, exists = loose_path(g, name)
        mine = load_state().get(name)
        return {"path": name, "size": len(raw), "info": s, "loose": lp, "loose_exists": exists,
                "loose_is_modlab": bool(mine and exists), "recipe": load_recipe(name), "installed": mine}

    @app.post("/api/fxvalues/recipe")
    def save_recipe(body: dict):
        path = check_path(body.get("path"))
        rec = clean_recipe(body.get("recipe"))
        (REC / f"{safe_name(path)}.json").write_text(json.dumps(rec, indent=1))
        return {"saved": True, "recipe": rec}

    @app.post("/api/fxvalues/build")
    def build_download(body: dict):
        path = check_path(body.get("path"))
        data = build(game(), path, clean_recipe(body.get("recipe")))
        return Response(data, media_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{path.rsplit("/", 1)[-1]}"'})

    @app.post("/api/fxvalues/install")
    def install(body: dict):
        path = check_path(body.get("path"))
        rec = clean_recipe(body.get("recipe"))
        g = game()
        refuse_if_running(g)
        _, name = read_effect(g, path)
        data = build(g, name, rec)
        lp, exists = loose_path(g, name)
        cur = g.read_bytes(lp) if exists else None
        st = load_state()
        mine = st.get(name) or {}
        man = make_backup(lp, cur, f"effecten: vóór installeren van {name}")
        if not mine.get("basis"):
            mine.update(basis=man["id"], basis_absent=cur is None, basis_rel=lp)
        write(g, lp, data)
        if sha(g.read_bytes(lp)) != sha(data):
            raise err(502, f"controle mislukt: {lp} (back-up {man['id']})", f"verification failed: {lp} (backup {man['id']})")
        mine.update(installed_sha=sha(data), installed_size=len(data), installed_at=time.time(), path=lp, recipe=rec)
        st[name] = mine
        save_state(st)
        (REC / f"{safe_name(name)}.json").write_text(json.dumps(rec, indent=1))
        if getattr(C, "owncopy_register", None):
            try:
                what = f"vervangen door {rec['swap']}" if rec["swap"] else ""
                C.owncopy_register("effect", [name], f"effecten: {len(rec['edits'])} waarde(n) aangepast {what}".strip())
            except Exception:
                pass
        return {"installed": True, "path": lp, "size": len(data), "backup": man["id"]}

    def do_revert(name, dry_run=False):
        st = load_state()
        mine = st.get(name)
        if not mine:
            raise err(404, f"{name} is niet via ModLab geïnstalleerd", f"{name} was not installed through ModLab")
        g = game()
        lp, exists = loose_path(g, name)
        log = [f"verwijderen: {lp}" if mine.get("basis_absent") else f"terugzetten uit back-up {mine['basis']}: {lp}"]
        if dry_run:
            return {"dry_run": True, "log": log, "game_running": G.game_running(g)}
        refuse_if_running(g)
        man = make_backup(lp, g.read_bytes(lp) if exists else None, f"effecten: vóór terugzetten van {name}")
        if mine.get("basis_absent"):
            if exists:
                g.remove(lp)
        else:
            old = backup_file(mine["basis"], mine.get("basis_rel") or lp)
            if old is None:
                raise err(404, f"basis-back-up {mine['basis']} bevat {name} niet",
                          f"basis backup {mine['basis']} does not contain {name}")
            write(g, lp, old)
        st.pop(name, None)
        save_state(st)
        return {"reverted": True, "log": log, "backup": man["id"]}

    @app.post("/api/fxvalues/revert")
    def revert(body: dict):
        return do_revert(check_path(body.get("path")), bool(body.get("dry_run")))

    # ------------------------------------------------------------ eigen-kopie-laag
    def oc_list():
        out = []
        for name, m in load_state().items():
            rec = m.get("recipe") or {}
            what = (f"vervangen door {rec['swap']}; " if rec.get("swap") else "") + f"{len(rec.get('edits') or [])} waarde(n)"
            out.append({"id": name, "name": name, "names": [name], "files": [m.get("path")],
                        "size": m.get("installed_size") or 0, "when": m.get("installed_at"),
                        "actions": ["revert", "delete"], "origin": f"effecten: {what}",
                        "note": "terug = toestand van vóór ModLab; verwijderen wist ook het recept"})
        return out

    def oc_revert(name, dry_run=True, **_):
        return do_revert(check_path(name), dry_run)

    def oc_delete(name, dry_run=True, **_):
        name = check_path(name)
        r = do_revert(name, dry_run) if name in load_state() else {"log": []}
        if not dry_run:
            p = REC / f"{safe_name(name)}.json"
            if p.is_file():
                p.unlink()
                r.setdefault("log", []).append("recept verwijderd")
        return r

    if getattr(C, "owncopy_handler", None):
        C.owncopy_handler("effect", list=oc_list, revert=oc_revert, delete=oc_delete)
