"""Plugin: Lucht & tijd (FH6 TimeOfDay_Brio.ppr: lucht, mist, zon, nacht, wolken, sterren).

Bouwt op dezelfde aanpak als Weergod (plugins/fh6_weergod.py):
  1. weigert als forzahorizon6.exe draait;
  2. de eerste keer wordt het bestand zoals de game het nu gebruikt (mediapc/ als het er is, anders media/) bewaard
     als 'basis' in ModLab-backups/lucht/basis/ (lokale bron: data/backups/lucht/basis/); elke installatie bouwt
     vanuit die basis, dus opnieuw installeren stapelt nooit;
  3. back-up van de huidige mediapc-versie in ModLab-backups/lucht/<stempel>/ (met sha256);
  4. schrijven naar mediapc/TimeOfDay/ (eigen kopie; media/ blijft het origineel) en teruglezen (sha256).
Verwijderen zet de basis terug. Is het bestand intussen door iets anders veranderd, dan weigert installeren tot je
'huidige versie als nieuwe basis' kiest. Verschijnt in Mijn eigen kopieën (soort 'sky').

Open punt (13-12-2026): of de game een .ppr uit mediapc laadt, is voor WeatherManager.ppr (Weergod) nog niet in-game
bevestigd. Dezelfde test geldt hier.
"""
from __future__ import annotations

import hashlib
import json
import re
import time

from fastapi import HTTPException

from plugins import fh6_gamefiles as G
from plugins import fh6_lucht_build as B
from plugins.fh6_ppr import PprError

ID = "fh6_lucht"
NAME = "Lucht & tijd"
OPS = []

REL = "TimeOfDay/TimeOfDay_Brio.ppr"
BACKUP_DIR = "ModLab-backups"
SUBDIR = "lucht"
ID_RE = re.compile(r"\d{8}_\d{6}(_\d+)?")
MAX_SIZE = 16_000_000


def sha(b):
    return hashlib.sha256(b).hexdigest() if b is not None else None


def err(code, nl, en):
    return HTTPException(code, {"nl": nl, "en": en})


def register(app, C):
    CFG = C.DATA / "fh6_lucht.json"
    MIRROR = C.DATA / "fh6_lucht_state.json"   # kopie van de installatiestaat op de server (vangnet)

    def load_cfg():
        try:
            return B.validate(json.loads(CFG.read_text()))
        except (OSError, ValueError):
            return B.default_config()

    def game():
        if not getattr(C, "game_fs", None):
            raise err(503, "game-bron niet beschikbaar (FH6 Audio-plugin niet geladen)",
                      "game source not available (FH6 Audio plugin not loaded)")
        return C.game_fs()

    def refuse_if_running(g):
        if G.game_running(g):
            raise err(409, "Forza Horizon 6 draait (forzahorizon6.exe is in gebruik). Sluit de game eerst af.",
                      "Forza Horizon 6 is running (forzahorizon6.exe is in use). Close the game first.")

    def target():
        g = game()
        if G.is_smb(g):
            gp = C.game_path() if getattr(C, "game_path", None) else ""
            parent = gp.rsplit("/", 1)[0] if "/" in gp else ""
            return C.share_fs(), G.join(parent, BACKUP_DIR, SUBDIR)
        from plugins.fh6_cars import LocalFS
        d = C.DATA / "backups" / "lucht"
        d.mkdir(parents=True, exist_ok=True)
        return LocalFS(d), ""

    def write(fs, rel, data):
        with G.open_write(fs, rel) as fh:
            fh.write(data)

    def read(g, real):
        size = g.size(real)
        if size is not None and size > MAX_SIZE:
            raise err(400, f"{real} is te groot ({size} bytes)", f"{real} is too large ({size} bytes)")
        return g.read_bytes(real)

    def current(g):
        pc = g.find("mediapc/" + REL)
        md = g.find("media/" + REL)
        folder = g.find("mediapc/TimeOfDay") or "mediapc/TimeOfDay"
        return {"pc_path": pc or f"{folder}/TimeOfDay_Brio.ppr", "pc": read(g, pc) if pc else None,
                "media": read(g, md) if md else None}

    def state():
        tfs, root = target()
        try:
            return tfs, root, json.loads(tfs.read_bytes(G.join(root, "basis", "state.json")).decode("utf-8"))
        except Exception:
            return tfs, root, None

    def write_state(tfs, root, st):
        write(tfs, G.join(root, "basis", "state.json"), json.dumps(st, indent=1).encode("utf-8"))
        MIRROR.write_text(json.dumps({k: st.get(k) for k in ("installed", "installed_at", "history")}))

    def basis_bytes(tfs, root, st):
        b = tfs.read_bytes(G.join(root, "basis", "file.ppr"))
        if sha(b) != st["sha"]:
            raise err(502, "basis is beschadigd (sha256 klopt niet)", "basis is damaged (sha256 mismatch)")
        return b

    def changed_elsewhere(cur, st):
        h = sha(cur["pc"])
        basis_pc = st["sha"] if st["origin"] == "mediapc" else None
        return h not in (basis_pc, st.get("installed") or "-")

    def ever_installed(h):
        try:
            m = json.loads(MIRROR.read_text())
        except (OSError, ValueError):
            return False
        return h is not None and (h == m.get("installed") or h in (m.get("history") or []))

    def make_backup(g, path, data, label):
        tfs, root = target()
        stamp = time.strftime("%Y%m%d_%H%M%S")
        bid, n = stamp, 1
        while tfs.find(G.join(root, bid)):
            n += 1
            bid = f"{stamp}_{n}"
        man = {"id": bid, "label": label, "created": time.time(), "rel": "mediapc/" + REL, "path": path,
               "absent": data is None, "sha256": sha(data), "restores": []}
        if data is not None:
            write(tfs, G.join(root, bid, "file.ppr"), data)
        write(tfs, G.join(root, bid, "manifest.json"), json.dumps(man, indent=1).encode("utf-8"))
        return man

    def checked(body):
        try:
            return B.validate((body or {}).get("config"))
        except B.BuildError as e:
            raise err(400, str(e), f"invalid recipe: {e}")

    def plan(cfg, rebase=False):
        g = game()
        cur = current(g)
        tfs, root, st = state()
        warn = []
        if st and changed_elsewhere(cur, st):
            if not rebase:
                raise err(409, "TimeOfDay_Brio.ppr is na de vorige installatie door iets anders veranderd. Kies 'huidige "
                          "versie als nieuwe basis' of zet eerst de basis terug.", "TimeOfDay_Brio.ppr was changed by "
                          "something else since the last install. Choose 'use current version as new basis' or restore "
                          "the basis first.")
            warn.append({"nl": "de huidige versie wordt de nieuwe basis", "en": "the current version becomes the new basis"})
        if not st or rebase:
            if cur["pc"] is None and cur["media"] is None:
                raise err(404, f"{REL} staat niet in media/ of mediapc/", f"{REL} not found in media/ or mediapc/")
            if cur["pc"] is not None and ever_installed(sha(cur["pc"])) and not (st and rebase):
                raise err(409, "mediapc bevat al een versie van Lucht & tijd, maar er is geen basis (meer). Zet eerst een "
                          "back-up van daarvoor terug.", "mediapc already contains a Sky & time version but there is no "
                          "basis (any more). Restore a backup from before first.")
            base, origin = (cur["pc"], "mediapc") if cur["pc"] is not None else (cur["media"], "media")
        else:
            base, origin = basis_bytes(tfs, root, st), st["origin"]
        try:
            new, count = B.build(base, cfg)
        except PprError as e:
            raise err(400, f"TimeOfDay_Brio.ppr is niet te lezen: {e}", f"TimeOfDay_Brio.ppr cannot be read: {e}")
        want = None if (origin == "media" and new == base) else new
        return g, cur, st, base, origin, new, want, count, warn

    @app.get("/api/lucht/status")
    def status():
        out = {"source": None, "game_running": None, "error": None, "installed": False, "basis": False,
               "mediapc": False, "media": False}
        try:
            g = game()
            out["source"] = g.desc
            out["game_running"] = G.game_running(g)
            cur = current(g)
            _, _, st = state()
            out.update(mediapc=cur["pc"] is not None, media=cur["media"] is not None, path=cur["pc_path"],
                       size=len(cur["pc"] or cur["media"] or b""), basis=bool(st),
                       basis_at=st.get("basis_at") if st else None, basis_origin=st.get("origin") if st else None,
                       installed=bool(st and st.get("installed") and sha(cur["pc"]) == st.get("installed")),
                       installed_at=st.get("installed_at") if st else None,
                       changed_elsewhere=bool(st and changed_elsewhere(cur, st)))
            mz = getattr(C, "weergod_modzip_state", None)
            m = mz() if mz else None
            out["weather_modzip"] = m["name"] if m and any("timeofday/" in f.lower() for f in m.get("files", [])) else None
        except HTTPException as e:
            out["error"] = e.detail
        return out

    @app.get("/api/lucht/config")
    def get_config():
        return {"config": load_cfg(), "saved": CFG.is_file(), "presets": {p: B.preset(p) for p in B.PRESETS},
                "sliders": {k: {x: v[x] for x in ("nl", "en", "min", "max", "help_nl", "help_en")} for k, v in B.SLIDERS.items()},
                "ops": list(B.OPS)}

    @app.post("/api/lucht/config")
    def set_config(body: dict):
        cfg = checked(body)
        CFG.write_text(json.dumps(cfg, indent=1))
        return {"saved": True, "config": cfg}

    @app.get("/api/lucht/catalog")
    def catalog():
        g = game()
        cur = current(g)
        data = cur["pc"] if cur["pc"] is not None else cur["media"]
        if data is None:
            raise err(404, f"{REL} niet gevonden", f"{REL} not found")
        try:
            out = B.catalog(data)
        except PprError as e:
            raise err(400, f"niet te lezen: {e}", f"cannot be read: {e}")
        out["kinds"] = B.KIND_NL
        out["from"] = "mediapc" if cur["pc"] is not None else "media"
        return out

    @app.get("/api/lucht/values")
    def values(field: str, type: str = "*", block: str = "*"):
        g = game()
        cur = current(g)
        data = cur["pc"] if cur["pc"] is not None else cur["media"]
        if data is None:
            raise err(404, f"{REL} niet gevonden", f"{REL} not found")
        return B.field_values(data, field[:120], type[:120], block[:120])

    @app.post("/api/lucht/preview")
    def preview(body: dict):
        cfg = checked(body)
        g, cur, st, base, origin, new, want, count, warn = plan(cfg, bool(body.get("rebase")))
        action = "keep" if want == cur["pc"] else ("remove" if want is None else ("create" if cur["pc"] is None else "write"))
        return {"action": action, "origin": origin, "count": count, "warnings": warn, "target": cur["pc_path"],
                "game_running": G.game_running(g), "changed": new != base}

    @app.post("/api/lucht/install")
    def install(body: dict):
        cfg = checked(body)
        mz = getattr(C, "weergod_modzip_state", None)
        m = mz() if mz else None
        if m and any("timeofday/" in f.lower() for f in m.get("files", [])):
            raise err(409, "er staat een weer-mod uit een zip met TimeOfDay-bestanden (via Weergod). Verwijder die eerst.",
                      "a weather mod from a zip with TimeOfDay files is installed (via Weather God). Remove it first.")
        g = game()
        refuse_if_running(g)
        rebase = bool(body.get("rebase"))
        g, cur, st, base, origin, new, want, count, warn = plan(cfg, rebase)
        tfs, root = target()
        if not st or rebase:
            write(tfs, G.join(root, "basis", "file.ppr"), base)
            st = {"sha": sha(base), "origin": origin, "basis_at": time.time(), "history": (st or {}).get("history", [])}
        man = make_backup(g, cur["pc_path"], cur["pc"], "lucht: vóór installeren")
        if want != cur["pc"]:
            if want is None:
                g.remove(cur["pc_path"])
            else:
                write(g, cur["pc_path"], want)
                if sha(g.read_bytes(cur["pc_path"])) != sha(want):
                    raise err(502, f"controle mislukt: {cur['pc_path']} (back-up {man['id']})",
                              f"verification failed: {cur['pc_path']} (backup {man['id']})")
        st["installed"] = sha(want) if want is not None else None
        st["installed_at"] = time.time()
        st["recipe"] = cfg
        if st["installed"]:
            st["history"] = (st.get("history", []) + [st["installed"]])[-20:]
        write_state(tfs, root, st)
        CFG.write_text(json.dumps(cfg, indent=1))
        if want is not None and getattr(C, "owncopy_register", None):
            try:
                C.owncopy_register("sky", ["TimeOfDay_Brio.ppr"], f"lucht & tijd: {cfg['preset']}")
            except Exception:
                pass
        return {"installed": True, "backup": man["id"], "count": count, "warnings": warn,
                "written": cur["pc_path"] if want is not None else None}

    def do_uninstall():
        g = game()
        refuse_if_running(g)
        cur = current(g)
        tfs, root, st = state()
        if not st:
            raise err(404, "geen basis gevonden: Lucht & tijd is via ModLab nog niet geïnstalleerd",
                      "no basis found: Sky & time has not been installed through ModLab yet")
        base = basis_bytes(tfs, root, st)
        man = make_backup(g, cur["pc_path"], cur["pc"], "lucht: vóór verwijderen")
        if st["origin"] == "mediapc":
            write(g, cur["pc_path"], base)
        elif cur["pc"] is not None:
            g.remove(cur["pc_path"])
        st["installed"] = None
        write_state(tfs, root, st)
        return {"uninstalled": True, "backup": man["id"]}

    @app.post("/api/lucht/uninstall")
    def uninstall(body: dict = None):
        return do_uninstall()

    C.lucht_installed = lambda: bool(state()[2] and state()[2].get("installed"))

    @app.get("/api/lucht/backups")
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
                out.append(json.loads(tfs.read_bytes(G.join(real, e.name, "manifest.json")).decode("utf-8")))
            except Exception:
                continue
        return sorted(out, key=lambda x: x["id"], reverse=True)

    @app.post("/api/lucht/restore")
    def restore(body: dict):
        bid = str((body or {}).get("id") or "")
        if not ID_RE.fullmatch(bid):
            raise err(400, "ongeldig back-up-id", "invalid backup id")
        tfs, root = target()
        try:
            man = json.loads(tfs.read_bytes(G.join(root, bid, "manifest.json")).decode("utf-8"))
        except Exception:
            raise err(404, "back-up niet gevonden", "backup not found")
        g = game()
        refuse_if_running(g)
        cur = current(g)
        pre = make_backup(g, cur["pc_path"], cur["pc"], f"automatisch vóór herstel van {bid}")
        if man.get("absent"):
            if cur["pc"] is not None:
                g.remove(cur["pc_path"])
        else:
            data = tfs.read_bytes(G.join(root, bid, "file.ppr"))
            if sha(data) != man["sha256"]:
                raise err(502, "back-up beschadigd (sha256)", "backup damaged (sha256)")
            write(g, cur["pc_path"], data)
        man.setdefault("restores", []).append({"at": time.time(), "auto_backup": pre["id"]})
        write(tfs, G.join(root, bid, "manifest.json"), json.dumps(man, indent=1).encode("utf-8"))
        return {"restored": True, "auto_backup": pre["id"]}

    # Mijn eigen kopieën: soort 'sky'
    def oc_list():
        try:
            g = game()
            cur = current(g)
            _, _, st = state()
        except HTTPException:
            return []
        if not st or not st.get("installed"):
            return []
        return [{"id": "TimeOfDay_Brio.ppr", "name": "TimeOfDay_Brio.ppr", "names": ["TimeOfDay_Brio.ppr"],
                 "files": [cur["pc_path"]], "size": len(cur["pc"] or b""), "when": st.get("installed_at"),
                 "in_game": sha(cur["pc"]) == st.get("installed"), "origin": "lucht & tijd",
                 "actions": ["revert"], "note": "basis: " + st.get("origin", "?")}]

    def oc_revert(cid, dry_run, **_):
        if dry_run:
            return {"log": ["basis terugzetten: mediapc/" + REL]}
        r = do_uninstall()
        return {"log": [f"teruggezet (back-up {r['backup']})"]}

    if getattr(C, "owncopy_handler", None):
        try:
            C.owncopy_handler("sky", list=oc_list, revert=oc_revert)
        except ValueError:
            pass
