"""Plugin: FH6 Addon (eigen pauzetab en pauzepagina's).

Bouwt bovenop de Season Changer-mod in mediapc/ een eigen tab in het pauzemenu met tegels naar wat je wilt
(eigen pagina, weer & tijd via fotomodus, instellingen, drone, ...) en eigen pagina's met kaarten (seizoenen,
live seizoen, snelkoppelingen, subpagina's). De opbouw zelf staat in plugins/fh6_addon_build.py.

Installeren (via dezelfde game-bron als de andere FH6-plugins, SMB of lokaal):
  1. weigert als forzahorizon6.exe draait;
  2. de eerste keer worden de drie bestanden zoals ze nu zijn bewaard als 'basis' in
     ModLab-backups/addon/basis/ (lokale bron: data/backups/addon/basis/); elke installatie bouwt vanuit die basis,
     dus opnieuw installeren voegt nooit dubbel in;
  3. back-up van de huidige bestanden in ModLab-backups/addon/<stempel>/ (met sha256);
  4. schrijven en teruglezen (sha256).
Verwijderen zet de basis terug. Is een bestand intussen door iets anders veranderd (bv. de mod bijgewerkt via
Vortex), dan weigert installeren tot je kiest om de huidige versie als nieuwe basis te nemen.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
import time

from fastapi import File, HTTPException, UploadFile

from plugins import fh6_addon_build as B
from plugins import fh6_gamefiles as G

ID = "fh6_addon"
NAME = "FH6 Addon"
OPS = []

BACKUP_DIR = "ModLab-backups"
SUBDIR = "addon"
ID_RE = re.compile(r"\d{8}_\d{6}(_\d+)?")
MAX_SIZE = 2_000_000


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def decode(raw: bytes):
    """(tekst met \\n, bom, crlf)."""
    bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(400, "bestand is geen UTF-8-tekst")
    crlf = "\r\n" in text
    return text.replace("\r\n", "\n"), bom, crlf


def encode(text: str, bom: bool, crlf: bool) -> bytes:
    if crlf:
        text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    return (b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8")


def build_bytes(base_raw: dict, cfg: dict) -> dict:
    """base_raw = {bestand: bytes} -> {bestand: bytes} in dezelfde codering en regeleinden als de basis."""
    dec = {f: decode(b) for f, b in base_raw.items()}
    try:
        out = B.build_all({f: d[0] for f, d in dec.items()}, cfg)
    except B.BuildError as e:
        raise HTTPException(400, str(e))
    return {f: encode(t, dec[f][1], dec[f][2]) for f, t in out.items()}


def parse_error(raw: bytes):
    import xml.etree.ElementTree as ET
    try:
        ET.fromstring(raw.decode("utf-8-sig").encode("utf-8"))
        return None
    except ET.ParseError as e:
        return str(e)


# =====================================================================================================
# Menu-mod uit een zip (bv. een zelf gedownloade mod van Nexus): ongewijzigd naar mediapc, met back-up
# =====================================================================================================
MOD_EXT = (".xml", ".xaml", ".swatchbin")
MOD_MAX_FILES = 300
MOD_MAX_BYTES = 150_000_000


def restorable(rel):
    parts = rel.split("/")
    return (len(parts) >= 2 and parts[0].lower() == "mediapc" and ".." not in parts
            and rel.lower().endswith(MOD_EXT))


def inspect_modzip(data: bytes):
    """Controleer een mod-zip. Geeft {files: [(doelpad, zip-naam, grootte)], skipped, problems} terug.
    Alleen XML/XAML/swatchbin onder mediapc/ (of Stateflow/, UI/, ... die dan onder mediapc/ komen);
    README's worden overgeslagen, al het andere (dll, exe, scripts) wordt geweigerd."""
    import io
    import zipfile
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise HTTPException(400, "geen geldige zip")
    files, skipped, problems, total = [], [], [], 0
    for i in z.infolist():
        name = i.filename.replace("\\", "/")
        if name.endswith("/"):
            continue
        parts = [x for x in name.split("/") if x]
        if not parts or ".." in parts or name.startswith("/") or ":" in parts[0]:
            problems.append(f"ongeldig pad: {name}")
            continue
        if len(parts) == 1 and parts[0].lower().endswith((".txt", ".md", ".pdf", ".png", ".jpg")):
            skipped.append(name)
            continue
        if not name.lower().endswith(MOD_EXT):
            problems.append(f"niet toegestaan bestandstype: {name}")
            continue
        if i.flag_bits & 0x1 or i.compress_type not in (0, 8):
            problems.append(f"versleuteld of onbekende compressie: {name}")
            continue
        if parts[0].lower() != "mediapc":
            parts = ["mediapc"] + parts
        files.append(("/".join(parts), i.filename, i.file_size))
        total += i.file_size
    if not files:
        problems.append("geen bestanden voor mediapc gevonden")
    if len(files) > MOD_MAX_FILES or total > MOD_MAX_BYTES:
        problems.append(f"te groot ({len(files)} bestanden, {total} bytes)")
    return {"files": files, "skipped": skipped, "problems": problems, "total": total, "zip": z}


def register(app, C):
    CFG = C.DATA / "fh6_addon.json"

    def load_cfg(lang="nl"):
        try:
            return json.loads(CFG.read_text())
        except (OSError, ValueError):
            return B.default_config(lang)

    def need(attr):
        if not getattr(C, attr, None):
            raise HTTPException(503, "game-bron niet beschikbaar (FH6 Audio-plugin niet geladen)")
        return getattr(C, attr)()

    def game():
        return need("game_fs")

    def share():
        return need("share_fs")

    def gpath():
        return C.game_path() if getattr(C, "game_path", None) else ""

    def target():
        """(fs, map) voor back-ups en de basis."""
        g = game()
        if G.is_smb(g):
            gp = gpath()
            parent = gp.rsplit("/", 1)[0] if "/" in gp else ""
            return share(), G.join(parent, BACKUP_DIR, SUBDIR)
        from plugins.fh6_cars import LocalFS
        d = C.DATA / "backups" / "addon"
        d.mkdir(parents=True, exist_ok=True)
        return LocalFS(d), ""

    def write(fs, rel, data: bytes):
        with G.open_write(fs, rel) as fh:
            fh.write(data)

    def read_current(g):
        """{bestand: (echt pad of None, bytes of None)}."""
        out = {}
        for f in B.FILES:
            real = g.find(f)
            if not real:
                out[f] = (None, None)
                continue
            size = g.size(real)
            if size is not None and size > MAX_SIZE:
                raise HTTPException(400, f"{f} is te groot ({size} bytes)")
            out[f] = (real, g.read_bytes(real))
        return out

    def basis_state():
        tfs, root = target()
        try:
            st = json.loads(tfs.read_bytes(G.join(root, "basis", "state.json")).decode("utf-8"))
        except Exception:
            return tfs, root, None
        return tfs, root, st

    def basis_bytes(tfs, root, st):
        out = {}
        for f in B.FILES:
            b = tfs.read_bytes(G.join(root, "basis", "files", f))
            if sha(b) != st["basis"][f]:
                raise HTTPException(502, f"basis van {f} is beschadigd (sha256 klopt niet)")
            out[f] = b
        return out

    def save_basis(tfs, root, cur, st=None):
        st = st or {}
        st["basis"] = {}
        for f in B.FILES:
            write(tfs, G.join(root, "basis", "files", f), cur[f][1])
            st["basis"][f] = sha(cur[f][1])
        st["basis_at"] = time.time()
        st.setdefault("installed", {})
        write(tfs, G.join(root, "basis", "state.json"), json.dumps(st, indent=1).encode("utf-8"))
        return st

    def make_backup(g, cur, label, auto=False):
        tfs, root = target()
        stamp = time.strftime("%Y%m%d_%H%M%S")
        bid, n = stamp, 1
        while tfs.find(G.join(root, bid)):
            n += 1
            bid = f"{stamp}_{n}"
        man = {"id": bid, "label": label, "auto": auto, "created": time.time(), "game_path": gpath(),
               "files": [], "absent": [], "restores": []}
        for f in cur:
            real, data = cur[f]
            if data is None:
                man["absent"].append({"rel": f})
                continue
            write(tfs, G.join(root, bid, "files", real), data)
            man["files"].append({"rel": real, "size": len(data), "sha256": sha(data)})
        write(tfs, G.join(root, bid, "manifest.json"), json.dumps(man, indent=1).encode("utf-8"))
        return man

    def status_of(cur, st):
        texts = {}
        files = {}
        for f in B.FILES:
            real, data = cur[f]
            t = decode(data)[0] if data is not None else None
            texts[f] = t
            h = sha(data) if data is not None else None
            files[f] = {"path": real or f, "exists": data is not None, "size": len(data) if data else 0,
                        "is_basis": bool(st and h == st["basis"].get(f)),
                        "is_installed": bool(st and h and h == st.get("installed", {}).get(f))}
        det = B.detect(texts)
        changed = [f for f, x in files.items() if st and x["exists"] and not x["is_basis"] and not x["is_installed"]]
        return {"files": files, "detect": det, "basis": bool(st), "basis_at": st.get("basis_at") if st else None,
                "installed": bool(st and st.get("installed")) and all(x["is_installed"] for x in files.values()),
                "changed_elsewhere": changed}

    def read_paths(g, rels):
        out = {}
        for rel in rels:
            real = g.find(rel)
            out[rel] = (real, g.read_bytes(real)) if real else (None, None)
        return out

    # ---------------------------------------------------------------- API
    @app.get("/api/addon/status")
    def status():
        out = {"source": None, "game_running": None, "error": None}
        try:
            g = game()
            out["source"] = g.desc
            out["game_running"] = G.game_running(g)
            cur = read_current(g)
            _, _, st = basis_state()
            out.update(status_of(cur, st))
        except HTTPException as e:
            out["error"] = e.detail
        return out

    @app.get("/api/addon/config")
    def get_config(lang: str = "nl"):
        # R5-6: nog niets bewaard -> standaardindeling in de taal van de pagina (in-game teksten NL of EN)
        return {"config": load_cfg("en" if lang == "en" else "nl"), "saved": CFG.is_file(), "actions": {"tile": list(B.TILE_ACTIONS), "page": list(B.PAGE_ACTIONS) + B.TIME_CHOICES},
                "icons": list(B.ICONS), "limits": {"items": B.MAX_ITEMS, "pages": B.MAX_PAGES,
                                                     "tiles": B.MAX_TILES}}

    @app.get("/api/addon/defaults")
    def defaults(lang: str = "nl"):
        return B.default_config(lang)

    @app.post("/api/addon/config")
    def set_config(body: dict):
        try:
            cfg = B.validate(body.get("config"))
        except B.BuildError as e:
            raise HTTPException(400, str(e))
        CFG.write_text(json.dumps(cfg, indent=1, ensure_ascii=False))
        return {"saved": True, "config": cfg}

    def plan(cfg, rebase=False):
        """Wat installeren zou schrijven: (g, cur, st, nieuwe bytes per bestand, waarschuwingen)."""
        g = game()
        cur = read_current(g)
        missing = [f for f in B.FILES if cur[f][1] is None]
        if missing:
            raise HTTPException(404, "niet gevonden in de game-map: " + ", ".join(missing) +
                                ". De addon bouwt verder op de Season Changer-mod; installeer die eerst in mediapc.")
        texts = {f: cur[f][1].decode("utf-8-sig", "replace") for f in B.FILES}
        if B.detect(texts)["foreign_menu"]:
            raise HTTPException(409, "in mediapc staat een andere menu-mod (bv. Endgame Mod Menu) die dezelfde bestanden "
                                "gebruikt. De addon bouwt daar niet op verder: verwijder die mod eerst (onderaan bij "
                                "'Menu-mod uit een zip') en installeer dan opnieuw.")
        tfs, root, st = basis_state()
        warn = []
        if st:
            changed = [f for f in B.FILES if sha(cur[f][1]) not in (st["basis"][f], st.get("installed", {}).get(f))]
            if changed and not rebase:
                raise HTTPException(409, "deze bestanden zijn na de vorige installatie door iets anders veranderd: "
                                    + ", ".join(changed) + ". Kies 'huidige versie als nieuwe basis' of zet eerst "
                                    "de basis terug.")
            if changed:
                warn.append("de huidige bestanden worden de nieuwe basis")
        if not st or rebase:
            marked = [f for f in B.FILES if B.MARK.encode() in cur[f][1]]
            if marked:
                raise HTTPException(409, "de huidige bestanden bevatten al een ModLab-addon, maar er is geen basis "
                                    "(meer): " + ", ".join(marked) + ". Zet eerst een back-up van vóór de addon terug.")
            base = {f: cur[f][1] for f in B.FILES}
        else:
            base = basis_bytes(tfs, root, st)
        new = build_bytes(base, cfg)
        for f, b in new.items():
            err = parse_error(b)
            if err and not parse_error(base[f]):
                raise HTTPException(400, f"{f}: na het opbouwen ongeldige XML ({err})")
        return g, cur, st, base, new, warn

    @app.post("/api/addon/preview")
    def preview(body: dict):
        cfg = body.get("config") or load_cfg()
        g, cur, st, base, new, warn = plan(cfg, bool(body.get("rebase")))
        diffs = {}
        for f in B.FILES:
            a = cur[f][1].decode("utf-8-sig").replace("\r\n", "\n").splitlines(True)
            b = new[f].decode("utf-8-sig").replace("\r\n", "\n").splitlines(True)
            d = "".join(difflib.unified_diff(a, b, fromfile=f"{f} (nu)", tofile=f"{f} (na installeren)", n=1))
            diffs[f] = d if len(d) < 120_000 else d[:120_000] + "\n… (ingekort)"
        return {"diffs": diffs, "warnings": warn, "game_running": G.game_running(g),
                "unchanged": all(new[f] == cur[f][1] for f in B.FILES)}

    @app.post("/api/addon/install")
    def install(body: dict):
        cfg = body.get("config")
        if cfg is not None:
            set_config({"config": cfg})
        cfg = load_cfg()
        g = game()
        G.refuse_if_running(g)
        g, cur, st, base, new, warn = plan(cfg, bool(body.get("rebase")))
        tfs, root = target()
        if not st or body.get("rebase"):
            st = save_basis(tfs, root, cur, st)
        man = make_backup(g, cur, "addon: vóór installeren", auto=True)
        written = []
        for f in B.FILES:
            real = cur[f][0]
            if new[f] == cur[f][1]:
                continue
            try:
                write(g, real, new[f])
                back = g.read_bytes(real)
            except HTTPException:
                raise
            except Exception as e:
                raise HTTPException(502, f"schrijven van {real} mislukt: {type(e).__name__}: {e} "
                                         f"(terugzetten: back-up {man['id']})")
            if sha(back) != sha(new[f]):
                raise HTTPException(502, f"controle mislukt: {real} is anders dan verwacht (back-up {man['id']})")
            written.append(real)
        st["installed"] = {f: sha(new[f]) for f in B.FILES}
        st["installed_at"] = time.time()
        write(tfs, G.join(root, "basis", "state.json"), json.dumps(st, indent=1).encode("utf-8"))
        return {"installed": True, "written": written, "backup": man["id"], "warnings": warn}

    @app.post("/api/addon/uninstall")
    def uninstall(body: dict = None):
        g = game()
        G.refuse_if_running(g)
        tfs, root, st = basis_state()
        if not st:
            raise HTTPException(404, "geen basis gevonden: de addon is via ModLab nog niet geïnstalleerd")
        cur = read_current(g)
        base = basis_bytes(tfs, root, st)
        man = make_backup(g, cur, "addon: vóór verwijderen", auto=True)
        done = []
        for f in B.FILES:
            real = cur[f][0] or f
            if cur[f][1] == base[f]:
                continue
            write(g, real, base[f])
            if sha(g.read_bytes(real)) != st["basis"][f]:
                raise HTTPException(502, f"controle mislukt: {real} (back-up {man['id']})")
            done.append(real)
        st["installed"] = {}
        write(tfs, G.join(root, "basis", "state.json"), json.dumps(st, indent=1).encode("utf-8"))
        return {"uninstalled": True, "written": done, "backup": man["id"]}

    @app.get("/api/addon/backups")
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
                        "restores": m.get("restores", [])})
        return sorted(out, key=lambda x: x["id"], reverse=True)

    @app.post("/api/addon/restore")
    def restore(body: dict):
        bid = str(body.get("id") or "")
        if not ID_RE.fullmatch(bid):
            raise HTTPException(400, "ongeldig back-up-id")
        tfs, root = target()
        try:
            man = json.loads(tfs.read_bytes(G.join(root, bid, "manifest.json")).decode("utf-8"))
        except Exception:
            raise HTTPException(404, "back-up niet gevonden")
        for x in man.get("files", []) + man.get("absent", []):
            if not restorable(x["rel"]):
                raise HTTPException(400, f"back-up bevat een pad dat niet hersteld mag worden: {x['rel']}")
        g = game()
        G.refuse_if_running(g)
        paths = [x["rel"] for x in man.get("files", []) + man.get("absent", [])]
        pre = make_backup(g, read_paths(g, paths), f"automatisch vóór herstel van {bid}", auto=True)
        done = []
        for x in man.get("files", []):
            dst = g.find(x["rel"]) or x["rel"]
            n, h = G.copy(tfs, G.join(root, bid, "files", x["rel"]), g, dst)
            if h != x["sha256"]:
                raise HTTPException(502, f"{x['rel']}: sha256 van de back-up klopt niet; gestopt "
                                         f"(staat van daarvoor: back-up {pre['id']})")
            done.append(x["rel"])
        for x in man.get("absent", []):
            real = g.find(x["rel"])
            if real:
                g.remove(real)
                done.append("verwijderd: " + real)
        man.setdefault("restores", []).append({"at": time.time(), "auto_backup": pre["id"]})
        write(tfs, G.join(root, bid, "manifest.json"), json.dumps(man, indent=1).encode("utf-8"))
        return {"restored": True, "auto_backup": pre["id"], "files": done}

    # ---------------------------------------------------------------- menu-mod uit een zip
    MODSTATE = "modzip.json"

    def mod_state():
        tfs, root = target()
        try:
            return json.loads(tfs.read_bytes(G.join(root, MODSTATE)).decode("utf-8"))
        except Exception:
            return None

    def mod_view(info, g=None):
        out = {"files": [], "skipped": info["skipped"], "problems": info["problems"], "total": info["total"]}
        for rel, _, size in info["files"]:
            out["files"].append({"rel": rel, "size": size, "exists": bool(g and g.find(rel))})
        texts = {}
        for rel, zn, _ in info["files"]:
            if rel.lower() in {f.lower() for f in B.FILES}:
                texts[next(f for f in B.FILES if f.lower() == rel.lower())] = \
                    info["zip"].read(zn).decode("utf-8-sig", "replace")
        out["detect"] = B.detect(texts)
        out["touches_addon_files"] = sorted(texts)
        return out

    @app.get("/api/addon/modzip")
    def modzip_status():
        return {"installed": mod_state()}

    @app.post("/api/addon/modzip/inspect")
    async def modzip_inspect(file: UploadFile = File(...)):
        data = await file.read()
        info = inspect_modzip(data)
        try:
            g = game()
        except HTTPException:
            g = None
        return {"name": file.filename, **mod_view(info, g)}

    @app.post("/api/addon/modzip/install")
    async def modzip_install(file: UploadFile = File(...)):
        data = await file.read()
        info = inspect_modzip(data)
        if info["problems"]:
            raise HTTPException(400, "zip geweigerd: " + "; ".join(info["problems"][:10]))
        if mod_state():
            raise HTTPException(409, "er is al een menu-mod via ModLab geïnstalleerd; verwijder die eerst")
        g = game()
        G.refuse_if_running(g)
        rels = [rel for rel, _, _ in info["files"]]
        name = re.sub(r"[^\w .()\-]", "_", file.filename or "mod.zip")[:120]
        man = make_backup(g, read_paths(g, rels), f"menu-mod: vóór installeren van {name}", auto=True)
        written = []
        for rel, zn, _ in info["files"]:
            b = info["zip"].read(zn)
            dst = g.find(rel) or rel
            write(g, dst, b)
            if sha(g.read_bytes(dst)) != sha(b):
                raise HTTPException(502, f"controle mislukt: {dst} (terugzetten: back-up {man['id']})")
            written.append(dst)
        st = {"name": name, "installed_at": time.time(), "backup": man["id"], "files": written,
              "sha256_zip": sha(data)}
        tfs, root = target()
        write(tfs, G.join(root, MODSTATE), json.dumps(st, indent=1).encode("utf-8"))
        return {"installed": True, **st}

    @app.post("/api/addon/modzip/uninstall")
    def modzip_uninstall(body: dict = None):
        st = mod_state()
        if not st:
            raise HTTPException(404, "geen menu-mod via ModLab geïnstalleerd")
        r = restore({"id": st["backup"]})
        tfs, root = target()
        tfs.remove(tfs.find(G.join(root, MODSTATE)))
        return {"uninstalled": True, "name": st["name"], **r}

