"""Plugin: Weergod (FH6-weer aanpassen).

Past het bestaande weer van Forza Horizon 6 aan vanuit een 'recept' (presets of eigen schuifjes): zichtbare
bliksemschichten, hoe vaak het onweert, weertype-kansen per seizoen, regen, wind, en speciale stormen (zand,
sneeuw/ijs, kersenbloesem, bladeren) met effecten die al in de game zitten. De opbouw zelf staat in
plugins/fh6_weergod_build.py, het .ppr-formaat in plugins/fh6_ppr.py.

Schrijven (via dezelfde game-bron als de andere FH6-plugins, SMB of lokaal):
  1. weigert als forzahorizon6.exe draait;
  2. de eerste keer worden de bestanden zoals de game ze nu gebruikt (mediapc/ als die er is, anders media/)
     bewaard als 'basis' in ModLab-backups/weergod/basis/ (lokale bron: data/backups/weergod/basis/); elke
     installatie bouwt vanuit die basis, dus opnieuw installeren stapelt nooit;
  3. back-up van de huidige mediapc-bestanden in ModLab-backups/weergod/<stempel>/ (met sha256);
  4. schrijven naar mediapc/Weather/ (eigen kopie; media/ blijft altijd het origineel) en teruglezen (sha256).
Verwijderen zet de basis terug (een kopie die Weergod zelf in mediapc maakte, wordt weer verwijderd).
Is een bestand intussen door iets anders veranderd (bv. een andere weer-mod via Vortex), dan weigert installeren
tot je kiest om de huidige versie als nieuwe basis te nemen.

'Weer-mod uit een zip' zet een gedownloade weer-mod (bv. een bliksem-mod van Nexus) ongewijzigd in mediapc, met
back-up; verwijderen zet die back-up terug. Alleen .ppr/.xml/.bin onder Weather/ en TimeOfDay/.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import time
import zipfile

from fastapi import File, HTTPException, UploadFile

from plugins import fh6_gamefiles as G
from plugins import fh6_weergod_build as B
from plugins.fh6_ppr import PprError

ID = "fh6_weergod"
NAME = "Weergod"
OPS = []

FILES = ["Weather/WeatherManager.ppr", "Weather/StormEffects.xml"]
BACKUP_DIR = "ModLab-backups"
SUBDIR = "weergod"
ID_RE = re.compile(r"\d{8}_\d{6}(_\d+)?")
MAX_SIZE = 4_000_000
MOD_EXT = (".ppr", ".xml", ".bin")
MOD_DIRS = ("weather", "timeofday")
MOD_MAX_FILES = 40
MOD_MAX_BYTES = 60_000_000


def sha(b: bytes | None):
    return hashlib.sha256(b).hexdigest() if b is not None else None


def err(code, nl, en):
    """Foutmelding in beide talen (de pagina kiest met I18N.pick)."""
    return HTTPException(code, {"nl": nl, "en": en})


def decode_xml(raw: bytes):
    bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        return raw.decode("utf-8-sig"), bom
    except UnicodeDecodeError:
        raise err(400, "StormEffects.xml is geen UTF-8-tekst", "StormEffects.xml is not UTF-8 text")


def build_file(rel, basis: bytes, cfg) -> bytes:
    try:
        if rel.endswith(".ppr"):
            return B.build_manager(basis, cfg)
        text, bom = decode_xml(basis)
        new = B.build_storm(text, cfg)
        if new == text:
            return basis
        return (b"\xef\xbb\xbf" if bom else b"") + new.encode("utf-8")
    except B.BuildError as e:
        raise err(400, f"{rel}: {e}", f"{rel}: {e.en}")
    except PprError as e:
        raise err(400, f"{rel}: {e}", f"{rel}: could not be read ({e})")


def restorable(rel):
    parts = rel.split("/")
    return (len(parts) == 3 and parts[0].lower() == "mediapc" and parts[1].lower() in MOD_DIRS
            and ".." not in parts and rel.lower().endswith(MOD_EXT))


def inspect_modzip(data: bytes):
    """Controleer een weer-mod-zip: alleen .ppr/.xml/.bin onder (mediapc/)Weather of (mediapc/)TimeOfDay."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise err(400, "geen geldige zip", "not a valid zip")
    files, skipped, problems, total = [], [], [], 0
    for i in z.infolist():
        name = i.filename.replace("\\", "/")
        if name.endswith("/"):
            continue
        parts = [x for x in name.split("/") if x]
        if not parts or ".." in parts or name.startswith("/") or ":" in parts[0]:
            problems.append(f"ongeldig pad: {name}")
            continue
        if len(parts) == 1 and parts[0].lower().endswith((".txt", ".md", ".pdf", ".png", ".jpg", ".url")):
            skipped.append(name)
            continue
        if parts[0].lower() == "mediapc":
            parts = parts[1:]
        if len(parts) != 2 or parts[0].lower() not in MOD_DIRS or not parts[1].lower().endswith(MOD_EXT):
            problems.append(f"niet toegestaan (alleen Weather/ en TimeOfDay/, .ppr/.xml/.bin): {name}")
            continue
        if i.flag_bits & 0x1 or i.compress_type not in (0, 8):
            problems.append(f"versleuteld of onbekende compressie: {name}")
            continue
        folder = "Weather" if parts[0].lower() == "weather" else "TimeOfDay"
        files.append((f"mediapc/{folder}/{parts[1]}", i.filename, i.file_size))
        total += i.file_size
    if not files:
        problems.append("geen weerbestanden gevonden")
    if len(files) > MOD_MAX_FILES or total > MOD_MAX_BYTES:
        problems.append(f"te groot ({len(files)} bestanden, {total} bytes)")
    return {"files": files, "skipped": skipped, "problems": problems, "total": total, "zip": z}


def register(app, C):
    CFG = C.DATA / "fh6_weergod.json"

    def load_cfg():
        try:
            return B.validate(json.loads(CFG.read_text()))
        except (OSError, ValueError):
            return B.default_config()

    def need(attr):
        if not getattr(C, attr, None):
            raise err(503, "game-bron niet beschikbaar (FH6 Audio-plugin niet geladen)",
                      "game source not available (FH6 Audio plugin not loaded)")
        return getattr(C, attr)()

    def game():
        return need("game_fs")

    def share():
        return need("share_fs")

    def gpath():
        return C.game_path() if getattr(C, "game_path", None) else ""

    def refuse_if_running(g):
        if G.game_running(g):
            raise err(409, "Forza Horizon 6 draait (forzahorizon6.exe is in gebruik). Sluit de game eerst af.",
                      "Forza Horizon 6 is running (forzahorizon6.exe is in use). Close the game first.")

    def target():
        g = game()
        if G.is_smb(g):
            gp = gpath()
            parent = gp.rsplit("/", 1)[0] if "/" in gp else ""
            return share(), G.join(parent, BACKUP_DIR, SUBDIR)
        from plugins.fh6_cars import LocalFS
        d = C.DATA / "backups" / "weergod"
        d.mkdir(parents=True, exist_ok=True)
        return LocalFS(d), ""

    def write(fs, rel, data: bytes):
        with G.open_write(fs, rel) as fh:
            fh.write(data)

    def read(g, real):
        size = g.size(real)
        if size is not None and size > MAX_SIZE:
            raise err(400, f"{real} is te groot ({size} bytes)", f"{real} is too large ({size} bytes)")
        return g.read_bytes(real)

    def mediapc_path(g, rel):
        folder, _, name = ("mediapc/" + rel).rpartition("/")
        real = g.find("mediapc/" + rel)
        return real or f"{g.find(folder) or folder}/{name}"

    def vortex_managed(g, rel):
        """True als de map in mediapc door Vortex beheerd wordt en het bestand er al stond (bv. een weer-mod)."""
        folder = "mediapc/" + rel.rpartition("/")[0]
        return bool(g.find("mediapc/" + rel) and g.find(folder + "/__folder_managed_by_vortex"))

    def read_current(g):
        """{rel: {'pc': (pad, bytes|None), 'media': bytes|None}}"""
        out = {}
        for rel in FILES:
            pc = g.find("mediapc/" + rel)
            md = g.find("media/" + rel)
            out[rel] = {"pc_path": pc or mediapc_path(g, rel), "pc": read(g, pc) if pc else None,
                        "media": read(g, md) if md else None, "vortex": vortex_managed(g, rel)}
        return out

    # ---------------------------------------------------------------- basis
    def basis_state():
        tfs, root = target()
        try:
            st = json.loads(tfs.read_bytes(G.join(root, "basis", "state.json")).decode("utf-8"))
        except Exception:
            return tfs, root, None
        return tfs, root, st

    def basis_bytes(tfs, root, st, rels=None):
        out = {}
        for rel in (rels if rels is not None else FILES):
            b = tfs.read_bytes(G.join(root, "basis", "files", rel))
            if sha(b) != st["basis"][rel]["sha"]:
                raise err(502, f"basis van {rel} is beschadigd (sha256 klopt niet)",
                          f"basis of {rel} is damaged (sha256 mismatch)")
            out[rel] = b
        return out

    def save_basis(tfs, root, cur, st=None):
        """Neem de huidige bestanden als basis. Bij 'nieuwe basis' (st bestaat al) alleen de bestanden die door iets
        anders veranderd zijn; een bestand dat nog Weergods eigen installatie is, houdt zijn oude basis."""
        keep = set(FILES) - set(changed_elsewhere(cur, st)) if st and st.get("basis") else set()
        st = st or {}
        old = st.get("basis") or {}
        st["basis"] = {rel: old[rel] for rel in keep}
        for rel in FILES:
            if rel in keep:
                continue
            c = cur[rel]
            data, origin = (c["pc"], "mediapc") if c["pc"] is not None else (c["media"], "media")
            if data is None:
                raise err(404, f"{rel} staat niet in media/ of mediapc/", f"{rel} not found in media/ or mediapc/")
            write(tfs, G.join(root, "basis", "files", rel), data)
            st["basis"][rel] = {"sha": sha(data), "origin": origin}
        st["basis_at"] = time.time()
        st["installed"] = {}
        write(tfs, G.join(root, "basis", "state.json"), json.dumps(st, indent=1).encode("utf-8"))
        return st

    def write_state(st):
        tfs, root = target()
        write(tfs, G.join(root, "basis", "state.json"), json.dumps(st, indent=1).encode("utf-8"))

    def make_backup(g, items, label, auto=False):
        """items = [(mediapc-pad, bytes|None)]: ontbrekende bestanden komen in 'absent'."""
        tfs, root = target()
        stamp = time.strftime("%Y%m%d_%H%M%S")
        bid, n = stamp, 1
        while tfs.find(G.join(root, bid)):
            n += 1
            bid = f"{stamp}_{n}"
        man = {"id": bid, "label": label, "auto": auto, "created": time.time(), "game_path": gpath(),
               "files": [], "absent": [], "restores": []}
        for rel, data in items:
            if data is None:
                man["absent"].append({"rel": rel})
                continue
            write(tfs, G.join(root, bid, "files", rel), data)
            man["files"].append({"rel": rel, "size": len(data), "sha256": sha(data)})
        write(tfs, G.join(root, bid, "manifest.json"), json.dumps(man, indent=1).encode("utf-8"))
        return man

    def read_paths(g, rels):
        out = []
        for rel in rels:
            real = g.find(rel)
            out.append((real or rel, read(g, real) if real else None))
        return out

    # ---------------------------------------------------------------- plan
    def wanted(rel, origin, basis, new):
        """Wat er in mediapc moet staan: bytes, of None (= geen eigen kopie, de game gebruikt media/)."""
        if origin == "media" and new == basis:
            return None
        return new

    def plan(cfg, rebase=False, uninstall=False):
        g = game()
        cur = read_current(g)
        tfs, root, st = basis_state()
        warn = []
        if st and not uninstall:
            changed = changed_elsewhere(cur, st)
            if changed and not rebase:
                raise err(409, "deze bestanden zijn na de vorige installatie door iets anders veranderd: "
                          + ", ".join(changed) + ". Kies 'huidige versie als nieuwe basis' of zet eerst de basis terug.",
                          "these files were changed by something else since the last install: " + ", ".join(changed)
                          + ". Choose 'use current version as new basis' or restore the basis first.")
            if changed:
                warn.append({"nl": "de huidige bestanden worden de nieuwe basis",
                             "en": "the current files become the new basis"})
        if uninstall:
            if not st:
                raise err(404, "geen basis gevonden: Weergod is via ModLab nog niet geïnstalleerd",
                          "no basis found: Weergod has not been installed through ModLab yet")
            base = basis_bytes(tfs, root, st)
            origins = {rel: st["basis"][rel]["origin"] for rel in FILES}
            out = {rel: base[rel] if origins[rel] == "mediapc" else None for rel in FILES}
            return g, cur, st, base, origins, out, out, warn
        keep = set(FILES) - set(changed_elsewhere(cur, st)) if st and rebase else set()
        kept = basis_bytes(tfs, root, st, keep) if keep else {}
        if not st or rebase:
            if any(rel not in keep and cur[rel]["pc"] is not None and B.MARK.encode() in cur[rel]["pc"] for rel in FILES):
                raise err(409, "mediapc bevat al een Weergod-versie, maar er is geen basis (meer). Zet eerst een "
                          "back-up van vóór Weergod terug.", "mediapc already contains a Weergod version but there is "
                          "no basis (any more). Restore a backup from before Weergod first.")
            base, origins = {}, {}
            for rel in FILES:
                if rel in keep:
                    base[rel], origins[rel] = kept[rel], st["basis"][rel]["origin"]
                    continue
                c = cur[rel]
                if c["pc"] is None and c["media"] is None:
                    raise err(404, f"{rel} staat niet in media/ of mediapc/", f"{rel} not found in media/ or mediapc/")
                base[rel], origins[rel] = (c["pc"], "mediapc") if c["pc"] is not None else (c["media"], "media")
        else:
            base = basis_bytes(tfs, root, st)
            origins = {rel: st["basis"][rel]["origin"] for rel in FILES}
        new = {rel: build_file(rel, base[rel], cfg) for rel in FILES}
        out = {rel: wanted(rel, origins[rel], base[rel], new[rel]) for rel in FILES}
        return g, cur, st, base, origins, new, out, warn

    def changed_elsewhere(cur, st):
        out = []
        for rel in FILES:
            h = sha(cur[rel]["pc"])
            b = st["basis"][rel]
            basis_pc = b["sha"] if b["origin"] == "mediapc" else None
            if h not in (basis_pc, st.get("installed", {}).get(rel, "-")):
                out.append(rel)
        return out

    def summary(data_by_rel):
        ppr = data_by_rel.get("Weather/WeatherManager.ppr")
        try:
            return B.describe_manager(ppr) if ppr else None
        except (PprError, B.BuildError):
            return None

    # ---------------------------------------------------------------- API
    @app.get("/api/weergod/status")
    def status():
        out = {"source": None, "game_running": None, "error": None, "files": {}, "installed": False,
               "basis": False, "modzip": mod_state()}
        try:
            g = game()
            out["source"] = g.desc
            out["game_running"] = G.game_running(g)
            cur = read_current(g)
            _, _, st = basis_state()
            for rel in FILES:
                c = cur[rel]
                h = sha(c["pc"])
                out["files"][rel] = {"mediapc": c["pc"] is not None, "media": c["media"] is not None,
                                     "path": c["pc_path"], "size": len(c["pc"] or c["media"] or b""),
                                     "is_installed": bool(st and h and h == st.get("installed", {}).get(rel)),
                                     "vortex": c["vortex"]}
            used = {rel: cur[rel]["pc"] if cur[rel]["pc"] is not None else cur[rel]["media"] for rel in FILES}
            out["current"] = summary(used)
            out["basis"] = bool(st)
            out["basis_at"] = st.get("basis_at") if st else None
            out["installed"] = bool(st and st.get("installed"))
            out["installed_at"] = st.get("installed_at") if st else None
            out["changed_elsewhere"] = changed_elsewhere(cur, st) if st else []
        except HTTPException as e:
            out["error"] = e.detail
        return out

    @app.get("/api/weergod/config")
    def get_config():
        return {"config": load_cfg(), "saved": CFG.is_file(), "presets": {p: B.preset(p) for p in B.PRESETS},
                "bolts": B.BOLTS, "seasons": B.SEASONS,
                "specials": {k: {"nl": v["nl"], "en": v["en"], "effects": v["effects"]} for k, v in B.SPECIALS.items()}}

    def checked(body):
        try:
            return B.validate((body or {}).get("config"))
        except B.BuildError as e:
            raise err(400, str(e), e.en)

    @app.post("/api/weergod/config")
    def set_config(body: dict):
        cfg = checked(body)
        CFG.write_text(json.dumps(cfg, indent=1, ensure_ascii=False))
        return {"saved": True, "config": cfg}

    @app.post("/api/weergod/preview")
    def preview(body: dict):
        cfg = checked(body)
        g, cur, st, base, origins, new, out, warn = plan(cfg, bool(body.get("rebase")))
        files = {}
        for rel in FILES:
            now = cur[rel]["pc"]
            files[rel] = {"target": cur[rel]["pc_path"], "origin": origins[rel],
                          "action": "keep" if out[rel] == now else ("remove" if out[rel] is None else
                                                                     ("create" if now is None else "write")),
                          "size": len(out[rel]) if out[rel] is not None else 0}
        for rel in FILES:
            if cur[rel]["vortex"] and origins[rel] == "mediapc":
                if rel.endswith("StormEffects.xml") and cfg.get("storm_mode") != "add":
                    extra_nl = " Kies 'stormen alleen toevoegen' om de effecten van die mod te houden."
                    extra_en = " Choose 'only add storms' to keep that mod's effects."
                else:
                    extra_nl = extra_en = ""
                warn.append({"nl": f"{cur[rel]['pc_path']} komt van een Vortex-mod. Weergod bewaart hem als basis, maar "
                                   f"Vortex kan hem bij 'Deploy' of 'Purge' terugzetten of verwijderen; installeer Weergod "
                                   f"daarna opnieuw (of kies 'huidige versie als nieuwe basis').{extra_nl}",
                             "en": f"{cur[rel]['pc_path']} comes from a Vortex mod. Weather God keeps it as basis, but "
                                   f"Vortex may restore or remove it on 'Deploy' or 'Purge'; install Weather God again "
                                   f"afterwards (or choose 'use current version as new basis').{extra_en}",
                             "vortex": True})
        storm = None
        if out["Weather/StormEffects.xml"] is not None and out["Weather/StormEffects.xml"] != base["Weather/StormEffects.xml"]:
            storm = out["Weather/StormEffects.xml"].decode("utf-8-sig")
        return {"files": files, "warnings": warn, "game_running": G.game_running(g),
                "before": summary(base), "after": summary(new), "storm_xml": storm,
                "unchanged": all(out[rel] == cur[rel]["pc"] for rel in FILES)}

    def apply(g, cur, out, label):
        """Zet mediapc in de gewenste staat (out[rel] = bytes of None) met eerst een back-up."""
        man = make_backup(g, [(cur[rel]["pc_path"], cur[rel]["pc"]) for rel in FILES], label, auto=True)
        done = []
        for rel in FILES:
            path, now, want = cur[rel]["pc_path"], cur[rel]["pc"], out[rel]
            if want == now:
                continue
            try:
                if want is None:
                    g.remove(path)
                    done.append("verwijderd: " + path)
                    continue
                write(g, path, want)
                back = g.read_bytes(path)
            except HTTPException:
                raise
            except Exception as e:
                raise err(502, f"schrijven van {path} mislukt: {type(e).__name__}: {e} (terugzetten: back-up {man['id']})",
                          f"writing {path} failed: {type(e).__name__}: {e} (restore: backup {man['id']})")
            if sha(back) != sha(want):
                raise err(502, f"controle mislukt: {path} is anders dan verwacht (back-up {man['id']})",
                          f"verification failed: {path} differs from what was written (backup {man['id']})")
            done.append(path)
        return man, done

    @app.post("/api/weergod/install")
    def install(body: dict):
        cfg = checked(body)
        if mod_state():
            raise err(409, "er staat een weer-mod uit een zip (via ModLab) in mediapc. Verwijder die eerst onderaan "
                      "bij 'Weer-mod uit een zip'.", "a weather mod from a zip (via ModLab) is installed in mediapc. "
                      "Remove it first under 'Weather mod from a zip'.")
        g = game()
        refuse_if_running(g)
        g, cur, st, base, origins, new, out, warn = plan(cfg, bool(body.get("rebase")))
        tfs, root = target()
        if not st or body.get("rebase"):
            st = save_basis(tfs, root, cur, st)
        man, done = apply(g, cur, out, "weergod: vóór installeren")
        st["installed"] = {rel: sha(out[rel]) for rel in FILES}
        st["installed_at"] = time.time()
        st["recipe"] = cfg
        write_state(st)
        CFG.write_text(json.dumps(cfg, indent=1, ensure_ascii=False))
        return {"installed": True, "written": done, "backup": man["id"], "warnings": warn}

    @app.post("/api/weergod/uninstall")
    def uninstall(body: dict = None):
        g = game()
        refuse_if_running(g)
        g, cur, st, base, origins, new, out, warn = plan(None, uninstall=True)
        man, done = apply(g, cur, out, "weergod: vóór verwijderen")
        st["installed"] = {}
        write_state(st)
        return {"uninstalled": True, "written": done, "backup": man["id"]}

    @app.get("/api/weergod/backups")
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

    @app.post("/api/weergod/restore")
    def restore(body: dict):
        bid = str((body or {}).get("id") or "")
        if not ID_RE.fullmatch(bid):
            raise err(400, "ongeldig back-up-id", "invalid backup id")
        tfs, root = target()
        try:
            man = json.loads(tfs.read_bytes(G.join(root, bid, "manifest.json")).decode("utf-8"))
        except Exception:
            raise err(404, "back-up niet gevonden", "backup not found")
        for x in man.get("files", []) + man.get("absent", []):
            if not restorable(x["rel"]):
                raise err(400, f"back-up bevat een pad dat niet hersteld mag worden: {x['rel']}",
                          f"backup contains a path that may not be restored: {x['rel']}")
        g = game()
        refuse_if_running(g)
        paths = [x["rel"] for x in man.get("files", []) + man.get("absent", [])]
        pre = make_backup(g, read_paths(g, paths), f"automatisch vóór herstel van {bid}", auto=True)
        done = []
        for x in man.get("files", []):
            dst = g.find(x["rel"]) or x["rel"]
            n, h = G.copy(tfs, G.join(root, bid, "files", x["rel"]), g, dst)
            if h != x["sha256"]:
                raise err(502, f"{x['rel']}: sha256 van de back-up klopt niet; gestopt (staat van daarvoor: "
                          f"back-up {pre['id']})", f"{x['rel']}: backup sha256 mismatch; stopped (previous state: "
                          f"backup {pre['id']})")
            done.append(x["rel"])
        for x in man.get("absent", []):
            real = g.find(x["rel"])
            if real:
                g.remove(real)
                done.append("verwijderd: " + real)
        man.setdefault("restores", []).append({"at": time.time(), "auto_backup": pre["id"]})
        write(tfs, G.join(root, bid, "manifest.json"), json.dumps(man, indent=1).encode("utf-8"))
        return {"restored": True, "auto_backup": pre["id"], "files": done}

    # ---------------------------------------------------------------- weer-mod uit een zip
    MODSTATE = "modzip.json"

    def mod_state():
        try:
            tfs, root = target()
            return json.loads(tfs.read_bytes(G.join(root, MODSTATE)).decode("utf-8"))
        except Exception:
            return None

    def mod_view(info, g=None):
        out = {"files": [], "skipped": info["skipped"], "problems": info["problems"], "total": info["total"]}
        for rel, _, size in info["files"]:
            out["files"].append({"rel": rel, "size": size, "exists": bool(g and g.find(rel))})
        notes = []
        for i in info["zip"].infolist():
            low = i.filename.lower()
            if low.endswith((".txt", ".md")) and i.file_size < 20000 and any(w in low for w in ("perm", "licen", "readme")):
                notes.append({"name": i.filename, "text": info["zip"].read(i).decode("utf-8", "replace")[:4000]})
        out["notes"] = notes
        return out

    C.weergod_modzip_state = mod_state   # voor fh6_lucht (TimeOfDay/ hoort ook bij een weer-mod uit een zip)

    @app.get("/api/weergod/modzip")
    def modzip_status():
        return {"installed": mod_state()}

    @app.post("/api/weergod/modzip/inspect")
    async def modzip_inspect(file: UploadFile = File(...)):
        data = await file.read()
        info = inspect_modzip(data)
        try:
            g = game()
        except HTTPException:
            g = None
        return {"name": file.filename, **mod_view(info, g)}

    @app.post("/api/weergod/modzip/install")
    async def modzip_install(file: UploadFile = File(...)):
        data = await file.read()
        info = inspect_modzip(data)
        if info["problems"]:
            raise err(400, "zip geweigerd: " + "; ".join(info["problems"][:10]),
                      "zip refused: " + "; ".join(info["problems"][:10]))
        if mod_state():
            raise err(409, "er is al een weer-mod via ModLab geïnstalleerd; verwijder die eerst",
                      "a weather mod is already installed through ModLab; remove it first")
        _, _, st = basis_state()
        if st and st.get("installed"):
            raise err(409, "Weergod is geïnstalleerd; verwijder Weergod eerst (de mod gebruikt dezelfde bestanden)",
                      "Weergod is installed; uninstall Weergod first (the mod uses the same files)")
        lucht = getattr(C, "lucht_installed", None)
        if lucht and any(rel.lower().startswith("mediapc/timeofday/") for rel, _, _ in info["files"]) and lucht():
            raise err(409, "Lucht & tijd is geïnstalleerd en gebruikt TimeOfDay/; verwijder dat eerst",
                      "Sky & time is installed and uses TimeOfDay/; uninstall it first")
        g = game()
        refuse_if_running(g)
        rels = [rel for rel, _, _ in info["files"]]
        name = re.sub(r"[^\w .()\-]", "_", file.filename or "mod.zip")[:120]
        man = make_backup(g, read_paths(g, rels), f"weer-mod: vóór installeren van {name}", auto=True)
        written = []
        for rel, zn, _ in info["files"]:
            b = info["zip"].read(zn)
            dst = g.find(rel) or rel
            write(g, dst, b)
            if sha(g.read_bytes(dst)) != sha(b):
                raise err(502, f"controle mislukt: {dst} (terugzetten: back-up {man['id']})",
                          f"verification failed: {dst} (restore: backup {man['id']})")
            written.append(dst)
        st = {"name": name, "installed_at": time.time(), "backup": man["id"], "files": written,
              "sha256_zip": sha(data)}
        tfs, root = target()
        write(tfs, G.join(root, MODSTATE), json.dumps(st, indent=1).encode("utf-8"))
        return {"installed": True, **st}

    @app.post("/api/weergod/modzip/uninstall")
    def modzip_uninstall(body: dict = None):
        st = mod_state()
        if not st:
            raise err(404, "geen weer-mod via ModLab geïnstalleerd", "no weather mod installed through ModLab")
        r = restore({"id": st["backup"]})
        tfs, root = target()
        tfs.remove(tfs.find(G.join(root, MODSTATE)))
        return {"uninstalled": True, "name": st["name"], **r}
