"""Plugin: FH6 Lichten (koplampen, remlichten, knipperlichten).

Deel 1, lichtregeling voor alle auto's: past media/Cars/_library/DefaultLightControllers.xml aan vanuit een
'recept' (presets of schuifjes): helderheid per lampgroep, LED of gloeilamp (slew), knippertempo en het
noodremlicht (knipperend remlicht bij hard remmen, ook op alle remlichten). De opbouw staat in
plugins/fh6_lights_build.py; per-auto lichtkleur (LightPresets.bin) in plugins/fh6_lightpresets.py.

Schrijven (via dezelfde game-bron als de andere FH6-plugins, SMB of lokaal), zelfde werkwijze als Weergod:
  1. weigert als forzahorizon6.exe draait;
  2. de eerste keer wordt het bestand zoals de game het nu gebruikt (mediapc/ als die er is, anders media/)
     bewaard als 'basis' in ModLab-backups/lichten/basis/ (lokale bron: data/backups/lichten/basis/); elke
     installatie bouwt vanuit die basis, dus opnieuw installeren stapelt nooit;
  3. back-up van de huidige mediapc-versie in ModLab-backups/lichten/<stempel>/ (met sha256);
  4. schrijven naar mediapc/Cars/_library/ (media/ blijft altijd het origineel) en teruglezen (sha256).
Verwijderen zet de basis terug. Is het bestand intussen door iets anders veranderd (bv. een licht-mod via
Vortex), dan weigert installeren tot je kiest om de huidige versie als nieuwe basis te nemen.

'Licht-mod uit een zip' zet een gedownloade licht-mod (bv. van Nexus) ongewijzigd in mediapc, met back-up;
verwijderen zet die back-up terug. Alleen DefaultLightControllers.xml onder (mediapc/)Cars/_library/.
"""
from __future__ import annotations

import difflib
import hashlib
import io
import json
import re
import time
import zipfile

from fastapi import File, HTTPException, UploadFile

from plugins import fh6_gamefiles as G
from plugins import fh6_lights_build as B

ID = "fh6_lights"
NAME = "FH6 Lichten"
OPS = []

FILES = ["Cars/_library/DefaultLightControllers.xml"]
BACKUP_DIR = "ModLab-backups"
SUBDIR = "lichten"
ID_RE = re.compile(r"\d{8}_\d{6}(_\d+)?")
MAX_SIZE = 4_000_000
MOD_FILE = "defaultlightcontrollers.xml"
MOD_MAX_FILES = 1
MOD_MAX_BYTES = 2_000_000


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
        raise err(400, "DefaultLightControllers.xml is geen UTF-8-tekst", "DefaultLightControllers.xml is not UTF-8 text")


def build_file(rel, basis: bytes, cfg) -> bytes:
    text, bom = decode_xml(basis)
    try:
        new = B.build(text, cfg)
    except B.BuildError as e:
        raise err(400, f"{rel}: {e}", f"{rel}: could not be built ({e})")
    if new == text:
        return basis
    return (b"\xef\xbb\xbf" if bom else b"") + new.encode("utf-8")


def restorable(rel):
    parts = rel.split("/")
    return (len(parts) == 4 and parts[0].lower() == "mediapc" and parts[1].lower() == "cars"
            and parts[2].lower() == "_library" and parts[3].lower() == MOD_FILE and ".." not in parts)


def inspect_modzip(data: bytes):
    """Controleer een licht-mod-zip: alleen DefaultLightControllers.xml onder (mediapc/)(Cars/_library/)."""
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
        if parts[-1].lower() != MOD_FILE:
            if parts[-1].lower().endswith((".txt", ".md", ".pdf", ".png", ".jpg", ".url")):
                skipped.append(name)
            else:
                problems.append(f"niet toegestaan (alleen DefaultLightControllers.xml): {name}")
            continue
        low = [x.lower() for x in parts[:-1]]
        if low[:1] == ["mediapc"] or low[:1] == ["media"]:
            low = low[1:]
        if low not in ([], ["cars", "_library"]):
            problems.append(f"onverwacht pad (verwacht (mediapc/)Cars/_library/): {name}")
            continue
        if i.flag_bits & 0x1 or i.compress_type not in (0, 8):
            problems.append(f"versleuteld of onbekende compressie: {name}")
            continue
        raw = z.read(i)
        try:
            B.parse(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, B.BuildError) as e:
            problems.append(f"{name}: geen geldige lichtregeling ({e})")
            continue
        files.append(("mediapc/Cars/_library/DefaultLightControllers.xml", i.filename, i.file_size))
        total += i.file_size
    if not files:
        problems.append("geen DefaultLightControllers.xml gevonden")
    if len(files) > MOD_MAX_FILES or total > MOD_MAX_BYTES:
        problems.append(f"te veel of te groot ({len(files)} bestanden, {total} bytes)")
    return {"files": files, "skipped": skipped, "problems": problems, "total": total, "zip": z}


def register(app, C):
    CFG = C.DATA / "fh6_lights.json"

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
        d = C.DATA / "backups" / "lichten"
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

    def read_current(g):
        """{rel: {'pc': (pad, bytes|None), 'media': bytes|None}}"""
        out = {}
        for rel in FILES:
            pc = g.find("mediapc/" + rel)
            md = g.find("media/" + rel)
            out[rel] = {"pc_path": pc or mediapc_path(g, rel), "pc": read(g, pc) if pc else None,
                        "media": read(g, md) if md else None}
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
        anders veranderd zijn; een bestand dat nog de eigen installatie van FH6 Lichten is, houdt zijn oude basis."""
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
                raise err(404, "geen basis gevonden: FH6 Lichten is via ModLab nog niet geïnstalleerd",
                          "no basis found: FH6 Lights has not been installed through ModLab yet")
            base = basis_bytes(tfs, root, st)
            origins = {rel: st["basis"][rel]["origin"] for rel in FILES}
            out = {rel: base[rel] if origins[rel] == "mediapc" else None for rel in FILES}
            return g, cur, st, base, origins, out, out, warn
        keep = set(FILES) - set(changed_elsewhere(cur, st)) if st and rebase else set()
        kept = basis_bytes(tfs, root, st, keep) if keep else {}
        if not st or rebase:
            if any(rel not in keep and cur[rel]["pc"] is not None and B.MARK.encode() in cur[rel]["pc"] for rel in FILES):
                raise err(409, "mediapc bevat al een versie van FH6 Lichten, maar er is geen basis (meer). Zet eerst een "
                          "back-up van daarvoor terug.", "mediapc already contains an FH6 Lights version but there is "
                          "no basis (any more). Restore a backup from before that first.")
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
        x = data_by_rel.get(FILES[0])
        try:
            return B.describe(x.decode("utf-8-sig")) if x else None
        except UnicodeDecodeError:
            return None

    # ---------------------------------------------------------------- API
    @app.get("/api/lights/status")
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
                                     "is_installed": bool(st and h and h == st.get("installed", {}).get(rel))}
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

    @app.get("/api/lights/config")
    def get_config():
        return {"config": load_cfg(), "saved": CFG.is_file(), "presets": {p: B.preset(p) for p in B.PRESETS},
                "groups": B.GROUPS}

    def checked(body):
        try:
            return B.validate((body or {}).get("config"))
        except B.BuildError as e:
            raise err(400, str(e), f"invalid recipe: {e}")

    @app.post("/api/lights/config")
    def set_config(body: dict):
        cfg = checked(body)
        CFG.write_text(json.dumps(cfg, indent=1, ensure_ascii=False))
        return {"saved": True, "config": cfg}

    @app.post("/api/lights/preview")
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
        rel = FILES[0]
        diff, log = None, []
        if out[rel] is not None and out[rel] != base[rel]:
            a, b = base[rel].decode("utf-8-sig").splitlines(), out[rel].decode("utf-8-sig").splitlines()
            diff = "\n".join(list(difflib.unified_diff(a, b, "basis", "nieuw", n=1, lineterm=""))[:1500])
            log = B.build_log(base[rel].decode("utf-8-sig"), cfg)
        return {"files": files, "warnings": warn, "game_running": G.game_running(g),
                "before": summary(base), "after": summary(new), "diff": diff, "log": log,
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

    @app.post("/api/lights/install")
    def install(body: dict):
        cfg = checked(body)
        if mod_state():
            raise err(409, "er staat een licht-mod uit een zip (via ModLab) in mediapc. Verwijder die eerst onderaan "
                      "bij 'Licht-mod uit een zip'.", "a light mod from a zip (via ModLab) is installed in mediapc. "
                      "Remove it first under 'Light mod from a zip'.")
        g = game()
        refuse_if_running(g)
        g, cur, st, base, origins, new, out, warn = plan(cfg, bool(body.get("rebase")))
        tfs, root = target()
        if not st or body.get("rebase"):
            st = save_basis(tfs, root, cur, st)
        man, done = apply(g, cur, out, "lichten: vóór installeren")
        st["installed"] = {rel: sha(out[rel]) for rel in FILES}
        st["installed_at"] = time.time()
        st["recipe"] = cfg
        write_state(st)
        CFG.write_text(json.dumps(cfg, indent=1, ensure_ascii=False))
        return {"installed": True, "written": done, "backup": man["id"], "warnings": warn}

    @app.post("/api/lights/uninstall")
    def uninstall(body: dict = None):
        g = game()
        refuse_if_running(g)
        g, cur, st, base, origins, new, out, warn = plan(None, uninstall=True)
        man, done = apply(g, cur, out, "lichten: vóór verwijderen")
        st["installed"] = {}
        write_state(st)
        return {"uninstalled": True, "written": done, "backup": man["id"]}

    @app.get("/api/lights/backups")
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

    @app.post("/api/lights/restore")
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

    # ---------------------------------------------------------------- licht-mod uit een zip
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

    @app.get("/api/lights/modzip")
    def modzip_status():
        return {"installed": mod_state()}

    @app.post("/api/lights/modzip/inspect")
    async def modzip_inspect(file: UploadFile = File(...)):
        data = await file.read()
        info = inspect_modzip(data)
        try:
            g = game()
        except HTTPException:
            g = None
        return {"name": file.filename, **mod_view(info, g)}

    @app.post("/api/lights/modzip/install")
    async def modzip_install(file: UploadFile = File(...)):
        data = await file.read()
        info = inspect_modzip(data)
        if info["problems"]:
            raise err(400, "zip geweigerd: " + "; ".join(info["problems"][:10]),
                      "zip refused: " + "; ".join(info["problems"][:10]))
        if mod_state():
            raise err(409, "er is al een licht-mod via ModLab geïnstalleerd; verwijder die eerst",
                      "a light mod is already installed through ModLab; remove it first")
        _, _, st = basis_state()
        if st and st.get("installed"):
            raise err(409, "de eigen lichtregeling is geïnstalleerd; verwijder die eerst (de mod gebruikt hetzelfde bestand)",
                      "the custom light setup is installed; uninstall it first (the mod uses the same file)")
        g = game()
        refuse_if_running(g)
        rels = [rel for rel, _, _ in info["files"]]
        name = re.sub(r"[^\w .()\-]", "_", file.filename or "mod.zip")[:120]
        man = make_backup(g, read_paths(g, rels), f"licht-mod: vóór installeren van {name}", auto=True)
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

    @app.post("/api/lights/modzip/uninstall")
    def modzip_uninstall(body: dict = None):
        st = mod_state()
        if not st:
            raise err(404, "geen licht-mod via ModLab geïnstalleerd", "no light mod installed through ModLab")
        r = restore({"id": st["backup"]})
        tfs, root = target()
        tfs.remove(tfs.find(G.join(root, MODSTATE)))
        return {"uninstalled": True, "name": st["name"], **r}

    # ---------------------------------------------------------------- deel 2: lichtkleur per auto
    register_cars(app, C, game, target, refuse_if_running, write)


CAR_RE = re.compile(r"[A-Za-z0-9_]{1,60}")
MANIFEST = "zipmanifest.user.xml"


def register_cars(app, C, game, target, refuse_if_running, write):
    """Eigen kopie van een auto-zip in mediapc/Cars/<auto>.zip met aangepaste LightPresets.bin (en gloed lampglas)
    + regel in zipmanifest.user.xml (de ZipLoader laadt alleen zips die daarin staan)."""
    import threading

    from plugins import fh6_lightpresets as LP
    from plugins.fh6_parts import zip_entry_line

    STATE = C.DATA / "lights" / "cars.json"
    STATE.parent.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()
    cache = {}

    def load_state():
        try:
            return json.loads(STATE.read_text())
        except (OSError, ValueError):
            return {}

    def save_state(st):
        STATE.write_text(json.dumps(st, indent=1))

    def check_car(name):
        name = str(name or "")
        if not CAR_RE.fullmatch(name):
            raise err(400, "ongeldige autonaam", "invalid car name")
        return name

    def media_rel(car):
        return f"media/Cars/{car}.zip"

    def pc_rel(car):
        return f"mediapc/Cars/{car}.zip"

    def manifest_tool():
        tool = str(C.TOOL)
        import sys
        if tool not in sys.path:
            sys.path.insert(0, tool)
        import zipmanifest
        return zipmanifest

    def read_zip(g, rel):
        real = g.find(rel)
        return (real, g.read_bytes(real)) if real else (None, None)

    def lp_error(e):
        return err(400, str(e), f"could not be read or built ({e})")

    @app.get("/api/lights/cars")
    def cars():
        g = game()
        key = g.desc
        with lock:
            if key in cache and time.time() - cache[key][0] < 300:
                lst = cache[key][1]
            else:
                lst = None
        if lst is None:
            d = g.find("media/Cars")
            if not d:
                raise err(404, "media/Cars niet gevonden", "media/Cars not found")
            lst = sorted(e.name[:-4] for e in g.listdir(d)
                         if not e.is_dir and e.name.lower().endswith(".zip") and CAR_RE.fullmatch(e.name[:-4]))
            with lock:
                cache[key] = (time.time(), lst)
        st = load_state()
        return {"cars": lst, "installed": sorted(st), "colours": LP.HEAD_COLOURS}

    @app.get("/api/lights/car/{car}")
    def car_info(car: str):
        car = check_car(car)
        g = game()
        st = load_state().get(car)
        pc_real, pc = read_zip(g, pc_rel(car))
        _, md = read_zip(g, media_rel(car))
        if md is None and pc is None:
            raise err(404, f"{car}.zip niet gevonden", f"{car}.zip not found")
        try:
            ov = LP.overview(pc if pc is not None else md)
            orig = LP.overview(md) if (md is not None and pc is not None) else None
        except LP.LightError as e:
            raise lp_error(e)
        own = bool(st and pc is not None and sha(pc) == st.get("sha"))
        return {"car": car, "source": "mediapc" if pc is not None else "media", "own_copy": own,
                "other_copy": pc is not None and not own, "state": st, **ov,
                "original": orig and orig["presets"]}

    def plan(car, cfg):
        g = game()
        st = load_state().get(car)
        pc_real, pc = read_zip(g, pc_rel(car))
        _, md = read_zip(g, media_rel(car))
        if md is None:
            raise err(404, f"media/Cars/{car}.zip niet gevonden", f"media/Cars/{car}.zip not found")
        ours = bool(st and pc is not None and sha(pc) == st.get("sha"))
        if pc is not None and not ours:
            if st:
                raise err(409, f"mediapc/Cars/{car}.zip is na de vorige installatie door iets anders veranderd. "
                          "Zet eerst terug of verwijder die versie.",
                          f"mediapc/Cars/{car}.zip was changed by something else since the last install. "
                          "Restore or remove that version first.")
            base, origin = pc, "mediapc"          # bv. een andere eigen kopie van deze auto: daarop verder bouwen
        elif ours and st.get("basis") == "mediapc":
            tfs, root = target()
            base = tfs.read_bytes(G.join(root, "autos", car, "basis.zip"))
            if sha(base) != st.get("basis_sha"):
                raise err(502, "basis van deze auto is beschadigd (sha256 klopt niet)",
                          "basis of this car is damaged (sha256 mismatch)")
            origin = "mediapc"
        else:
            base, origin = md, "media"
        try:
            new, log = LP.rebuild_car_zip(base, cfg)
        except LP.LightError as e:
            raise lp_error(e)
        return g, st, pc_real, pc, base, origin, new, log

    def checked(body):
        try:
            return LP.validate((body or {}).get("config"))
        except LP.LightError as e:
            raise lp_error(e)

    @app.post("/api/lights/car/preview")
    def car_preview(body: dict):
        car = check_car((body or {}).get("car"))
        cfg = checked(body)
        g, st, pc_real, pc, base, origin, new, log = plan(car, cfg)
        return {"car": car, "basis": origin, "target": pc_rel(car), "exists": pc is not None,
                "size": len(new), "log": log, "noop": LP.is_noop(cfg), "game_running": G.game_running(g),
                "after": LP.overview(new)["presets"]}

    def set_manifest(g, entries=None, remove=None):
        mreal = g.find(MANIFEST)
        if not mreal:
            return {"nl": f"{MANIFEST} niet gevonden: de ZipLoader laadt de auto-zip dan waarschijnlijk niet",
                    "en": f"{MANIFEST} not found: the ZipLoader will probably not load the car zip"}
        zm = manifest_tool()
        raw = g.read_bytes(mreal)
        tfs, root = target()
        write(tfs, G.join(root, "manifest", time.strftime("%Y%m%d_%H%M%S") + "_" + MANIFEST), raw)
        if entries:
            new, _, _ = zm.apply_bytes(raw, entries)
        else:
            bom = raw.startswith(b"\xef\xbb\xbf")
            new = (b"\xef\xbb\xbf" if bom else b"") + zm.remove(raw.decode("utf-8-sig"), remove).encode("utf-8")
        if new != raw:
            write(g, mreal, new)
        return None

    def backup_car(g, car, pc_real, pc, label):
        tfs, root = target()
        stamp = time.strftime("%Y%m%d_%H%M%S")
        bid, n = stamp, 1
        while tfs.find(G.join(root, bid)):
            n += 1
            bid = f"{stamp}_{n}"
        man = {"id": bid, "label": label, "auto": True, "created": time.time(), "files": [], "absent": [],
               "restores": [], "car": car}
        rel = pc_real or pc_rel(car)
        if pc is None:
            man["absent"].append({"rel": rel})
        else:
            write(tfs, G.join(root, bid, "files", rel), pc)
            man["files"].append({"rel": rel, "size": len(pc), "sha256": sha(pc)})
        write(tfs, G.join(root, bid, "manifest.json"), json.dumps(man, indent=1).encode("utf-8"))
        return bid

    def put_zip(g, car, pc_real, data):
        dest = pc_real or pc_rel(car)
        write(g, dest, data)
        if sha(g.read_bytes(dest)) != sha(data):
            raise err(502, f"controle mislukt: {dest} is anders dan verwacht", f"verification failed: {dest}")
        path, line = zip_entry_line(data, pc_rel(car))
        return dest, set_manifest(g, entries=[(path, line)])

    @app.post("/api/lights/car/install")
    def car_install(body: dict):
        car = check_car((body or {}).get("car"))
        cfg = checked(body)
        g, st, pc_real, pc, base, origin, new, log = plan(car, cfg)
        refuse_if_running(g)
        if LP.is_noop(cfg):
            return car_uninstall({"car": car})
        bid = backup_car(g, car, pc_real, pc, f"lichten: {car} vóór installeren")
        rec = dict(st or {})
        if origin == "mediapc" and not (st and st.get("basis") == "mediapc"):
            tfs, root = target()
            write(tfs, G.join(root, "autos", car, "basis.zip"), base)
            rec.update(basis="mediapc", basis_sha=sha(base))
        elif origin == "media":
            rec.update(basis="media", basis_sha=None)
        dest, warn = put_zip(g, car, pc_real, new)
        rec.update(sha=sha(new), config=cfg, at=time.time(), backup=bid, file=dest)
        s = load_state()
        s[car] = rec
        save_state(s)
        if getattr(C, "owncopy_register", None):
            try:
                C.owncopy_register("lights", [car], "FH6 Lichten: lichtkleur", car=car)
            except ValueError:
                pass
        return {"installed": True, "car": car, "file": dest, "backup": bid, "log": log,
                "warnings": [warn] if warn else []}

    @app.post("/api/lights/car/uninstall")
    def car_uninstall(body: dict):
        car = check_car((body or {}).get("car"))
        g = game()
        refuse_if_running(g)
        s = load_state()
        st = s.get(car)
        pc_real, pc = read_zip(g, pc_rel(car))
        if not st:
            return {"uninstalled": False, "car": car, "log": [{"nl": "niets te doen: geen lichtkleur via ModLab",
                                                              "en": "nothing to do: no light colour via ModLab"}]}
        if pc is not None and sha(pc) != st.get("sha"):
            raise err(409, f"mediapc/Cars/{car}.zip is door iets anders veranderd; ModLab laat die staan",
                      f"mediapc/Cars/{car}.zip was changed by something else; ModLab leaves it alone")
        bid = backup_car(g, car, pc_real, pc, f"lichten: {car} vóór terugzetten")
        warn = None
        if st.get("basis") == "mediapc":
            tfs, root = target()
            base = tfs.read_bytes(G.join(root, "autos", car, "basis.zip"))
            if sha(base) != st.get("basis_sha"):
                raise err(502, "basis van deze auto is beschadigd (sha256 klopt niet)",
                          "basis of this car is damaged (sha256 mismatch)")
            _, warn = put_zip(g, car, pc_real, base)
        else:
            if pc_real:
                g.remove(pc_real)
            path = ("game:\\" + pc_rel(car).replace("/", "\\")).lower()
            warn = set_manifest(g, remove=[path])
        s.pop(car, None)
        save_state(s)
        return {"uninstalled": True, "car": car, "backup": bid, "warnings": [warn] if warn else []}

    def oc_list():
        return [{"id": car, "name": car, "names": [car], "car": car, "files": [pc_rel(car)], "when": v.get("at"),
                 "actions": ["revert"], "origin": "FH6 Lichten: lichtkleur"} for car, v in sorted(load_state().items())]

    def oc_revert(car, dry_run=True, **_):
        if dry_run:
            return {"files": [pc_rel(car)], "log": [f"lichtkleur van {car} terugzetten"]}
        r = car_uninstall({"car": car})
        return {"files": [pc_rel(car)], "log": [f"teruggezet (back-up {r.get('backup')})"]}

    if getattr(C, "owncopy_handler", None):
        try:
            C.owncopy_handler("lights", list=oc_list, revert=oc_revert)
        except ValueError:
            pass
