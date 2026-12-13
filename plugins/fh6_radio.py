"""FH6 Radio: de mod FH6 Universal Radio (g0ldyy, Nexus 215, GPLv3) installeren, bijwerken en verwijderen.

Universal Radio voegt een eigen radiozender toe aan Forza Horizon 6 (via Streamer Mode) met YouTube-links,
internetradio, lokale muziek, Spotify en Jellyfin, te bedienen op http://<game-pc>:8420 terwijl de game draait.
Het is een version.dll naast forzahorizon6.exe plus de map fh6-radio/.

ModLab levert versie 1.1.10 mee (vendor/universal-radio, ongewijzigd, met licentie en bronlink). Een nieuwere
release-zip kun je uploaden. Installeren schrijft via de game-bron (SMB of lokaal) naar de gamemap:
  - eerst een gerichte back-up op de game-pc (Back-up alles), weigert als forzahorizon6.exe draait;
  - een version.dll die niet van ModLab komt (bv. een andere mod) wordt alleen vervangen met replace_foreign;
  - fh6-radio/config.toml blijft staan als hij er al is (jouw instellingen uit het dashboard).
Verwijderen haalt version.dll en de door ModLab gezette bestanden weg (met back-up); config.toml en wat de mod
zelf aanmaakt (fh6-radio/bin met yt-dlp/ffmpeg, caches) blijven staan, behalve met 'alles opruimen'.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import threading
import time
import zipfile
from pathlib import Path

from fastapi import File, HTTPException, UploadFile

from plugins import fh6_gamefiles as G

ID = "fh6_radio"
NAME = "FH6 Radio (Universal Radio)"
OPS = []

DLL = "version.dll"
DIR = "fh6-radio"
KEEP = {"fh6-radio/config.toml"}            # instellingen van de gebruiker: niet overschrijven of weggooien
NO_BACKUP_PREFIX = "fh6-radio/bin/"         # door de mod gedownloade yt-dlp/ffmpeg/librespot: groot, opnieuw te halen
BUNDLED_DIR = Path(__file__).resolve().parent.parent / "vendor" / "universal-radio"
NEXUS = "https://www.nexusmods.com/forzahorizon6/mods/215"
SOURCE = "https://github.com/g0ldyy/fh6-universal-radio"
MAX_ENTRIES, MAX_BYTES, MAX_UPLOAD = 2000, 300 << 20, 200 << 20
NAME_RE = re.compile(r"[A-Za-z0-9 _.()+,'&~-]+")
VERSION_RE = re.compile(r"(\d+\.\d+\.\d+)")
PKG_RE = re.compile(r"[A-Za-z0-9._-]+\.zip")


def version_of(name):
    m = VERSION_RE.search(name or "")
    return m.group(1) if m else None


def _vkey(v):
    try:
        return tuple(int(x) for x in (v or "").split("."))
    except ValueError:
        return ()


def read_package(data: bytes):
    """Controleer een release-zip van Universal Radio. -> {"files": {doelpad: (zip-naam, grootte)}, "bytes"}.
    De zip mag één bovenmap hebben (bv. 'FH6 Universal Radio/version.dll'); alleen version.dll en fh6-radio/**
    worden gebruikt, de rest (README.txt) niet. Weigert vreemde paden, te veel of te grote bestanden."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        infos = z.infolist()
    except zipfile.BadZipFile:
        raise HTTPException(400, "geen geldige zip")
    if len(infos) > MAX_ENTRIES:
        raise HTTPException(400, f"te veel bestanden in de zip ({len(infos)})")
    if sum(i.file_size for i in infos) > MAX_BYTES:
        raise HTTPException(400, "zip pakt uit tot meer dan 300 MB: dit is geen Universal Radio-release")
    names = []
    for i in infos:
        n = i.filename.replace("\\", "/")
        parts = n.rstrip("/").split("/")
        if n.startswith("/") or ".." in parts or ":" in parts[0] or any(not NAME_RE.fullmatch(p) for p in parts if p):
            raise HTTPException(400, f"ongeldig pad in de zip: {i.filename[:120]}")
        if not i.is_dir():
            names.append((n, i))
    dlls = sorted((n for n, _ in names if n.lower().rsplit("/", 1)[-1] == DLL), key=lambda n: n.count("/"))
    if not dlls or dlls[0].count("/") > 1:
        raise HTTPException(400, "geen version.dll gevonden: is dit wel de zip van Universal Radio (Nexus 215)?")
    prefix = dlls[0][:-len(DLL)]
    files = {}
    for n, i in names:
        if not n.startswith(prefix):
            continue
        rel = n[len(prefix):]
        low = rel.lower()
        if low == DLL:
            files[DLL] = (n, i.file_size)
        elif low.startswith(DIR + "/"):
            files[DIR + rel[len(DIR):]] = (n, i.file_size)
    if not any(k.lower().startswith(DIR + "/") for k in files):
        raise HTTPException(400, "map fh6-radio/ ontbreekt in de zip: is dit wel de zip van Universal Radio?")
    return {"files": files, "bytes": sum(s for _, s in files.values())}


def register(app, C):
    root = C.DATA / "universal-radio"
    pkg_dir = root / "packages"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    state_file = root / "state.json"
    io_lock = threading.Lock()

    def fs():
        if not getattr(C, "game_fs", None):
            raise HTTPException(503, "game-bron niet beschikbaar (FH6 Audio-plugin niet geladen)")
        return C.game_fs()

    def load_state():
        try:
            return json.loads(state_file.read_text())
        except (OSError, ValueError):
            return {}

    def save_state(s):
        tmp = state_file.with_suffix(".part")
        tmp.write_text(json.dumps(s, indent=1))
        tmp.replace(state_file)

    # ------------------------------------------------------------------ pakketten
    def packages():
        out = []
        for d, bundled in ((BUNDLED_DIR, True), (pkg_dir, False)):
            if not d.is_dir():
                continue
            for p in sorted(d.glob("*.zip")):
                out.append({"id": ("bundled:" if bundled else "upload:") + p.name, "name": p.name, "bundled": bundled,
                            "version": version_of(p.name), "size": p.stat().st_size, "path": p})
        out.sort(key=lambda x: (_vkey(x["version"]), not x["bundled"]), reverse=True)
        return out

    def get_package(pid):
        pkgs = packages()
        if not pkgs:
            raise HTTPException(404, "geen Universal Radio-pakket op de server: upload eerst de zip van Nexus 215")
        if not pid:
            return pkgs[0]
        for p in pkgs:
            if p["id"] == pid:
                return p
        raise HTTPException(404, "pakket niet gevonden")

    def public(p):
        return {k: v for k, v in p.items() if k != "path"}

    @app.post("/api/radio/upload")
    async def upload(file: UploadFile = File(...)):
        data = await file.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            raise HTTPException(400, "zip is groter dan 200 MB")
        pkg = read_package(data)
        base = (file.filename or "").rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
        ver = version_of(base)
        name = f"fh6-universal-radio-{ver}.zip" if ver else \
            f"fh6-universal-radio-{hashlib.sha256(data).hexdigest()[:10]}.zip"
        (pkg_dir / name).write_bytes(data)
        return {"saved": name, "version": ver, "files": len(pkg["files"]), "bytes": pkg["bytes"]}

    @app.post("/api/radio/package/delete")
    def package_delete(body: dict):
        name = str(body.get("name") or "")
        if not PKG_RE.fullmatch(name) or not (pkg_dir / name).is_file():
            raise HTTPException(404, "geüpload pakket niet gevonden (meegeleverde pakketten kun je niet wissen)")
        (pkg_dir / name).unlink()
        return {"deleted": name}

    # ------------------------------------------------------------------ status
    def game_state(f):
        st = load_state()
        inst = st.get("installed") or {}
        real_dll = f.find(DLL)
        dll_size = f.size(real_dll) if real_dll else None
        mine = inst.get("files", {}).get(DLL)
        if not real_dll:
            dll = "absent"
        elif mine and dll_size == mine["size"]:
            dll = "modlab"
        else:
            dll = "foreign"
        return {"installed": inst or None, "dll": dll, "dll_size": dll_size, "dir": bool(f.find(DIR)),
                "config": bool(f.find("fh6-radio/config.toml"))}

    def dashboard_url(f):
        host = getattr(f, "server", None) or "localhost"
        return f"http://{host}:8420"

    @app.get("/api/radio/status")
    def status():
        out = {"packages": [public(p) for p in packages()], "nexus": NEXUS, "source": SOURCE, "error": None}
        try:
            f = fs()
            out.update(game=game_state(f), game_running=G.game_running(f), source_desc=f.desc,
                       dashboard=dashboard_url(f))
        except HTTPException as e:
            out["error"] = e.detail
        return out

    # ------------------------------------------------------------------ installeren
    def backup(rels, label):
        if getattr(C, "backup_to_game", None):
            return C.backup_to_game(rels, label)["id"]
        raise HTTPException(503, "Back-up alles is niet geladen: ModLab installeert niets zonder back-up")

    def write(f, rel, data):
        target = f.find(rel) or rel
        with G.open_write(f, target) as out:
            out.write(data)
        got = f.size(target)
        if got != len(data):
            raise HTTPException(502, f"controle mislukt: {target} is {got} bytes, verwacht {len(data)}")
        return target

    @app.post("/api/radio/install")
    def install(body: dict):
        """dry_run (standaard true) = plan. package = pakket-id (standaard de nieuwste). replace_foreign = een
        version.dll van iets anders mag vervangen worden (staat dan in de back-up)."""
        p = get_package(body.get("package"))
        data = p["path"].read_bytes()
        pkg = read_package(data)
        f = fs()
        gs = game_state(f)
        files, skipped = [], []
        for rel in sorted(pkg["files"], key=lambda r: (r != DLL, r.lower())):
            real = f.find(rel)
            if rel.lower() in KEEP and real:
                skipped.append(rel)
                continue
            files.append({"rel": rel, "size": pkg["files"][rel][1], "exists": bool(real)})
        plan = {"package": public(p), "files": files, "skipped": skipped, "bytes": sum(x["size"] for x in files),
                "dll": gs["dll"], "game_running": G.game_running(f), "source_desc": f.desc,
                "update": bool(gs["installed"])}
        if body.get("dry_run", True):
            return {"dry_run": True, **plan}
        if gs["dll"] == "foreign" and not body.get("replace_foreign"):
            raise HTTPException(409, "er staat al een version.dll van een andere mod in de gamemap; vink "
                                     "'vervangen' aan als Universal Radio die mag vervangen (komt in de back-up)")
        with io_lock:
            G.refuse_if_running(f)
            label = f"Universal Radio {p['version'] or ''} installeren".replace("  ", " ")
            bid = backup([x["rel"] for x in files], label)
            log = [f"back-up op de game-pc: {bid}"]
            z = zipfile.ZipFile(io.BytesIO(data))
            done = {}
            try:
                for x in files:
                    blob = z.read(pkg["files"][x["rel"]][0])
                    target = write(f, x["rel"], blob)
                    done[x["rel"]] = {"target": target, "size": len(blob), "sha256": hashlib.sha256(blob).hexdigest()}
                log.append(f"geschreven: {len(done)} bestand(en), {sum(v['size'] for v in done.values()) / 1e6:.1f} MB")
            except HTTPException as e:
                raise HTTPException(e.status_code, f"{e.detail} (terugzetten: back-up {bid})")
            except Exception as e:
                raise HTTPException(502, f"schrijven mislukt: {type(e).__name__}: {e} (terugzetten: back-up {bid})")
            finally:
                if done:
                    st = load_state()
                    prev = (st.get("installed") or {}).get("files", {})
                    keep = {k: v for k, v in prev.items() if k.lower() in KEEP}
                    st["installed"] = {"version": p["version"], "package": p["name"], "at": time.time(), "backup": bid,
                                       "replaced_foreign_dll": gs["dll"] == "foreign", "files": {**keep, **done}}
                    st.setdefault("history", []).append({"at": time.time(), "action": "install", "version": p["version"],
                                                         "backup": bid})
                    save_state(st)
            if skipped:
                log.append("laten staan (jouw instellingen): " + ", ".join(skipped))
        return {"dry_run": False, **plan, "backup": bid, "log": log, "dashboard": dashboard_url(f)}

    # ------------------------------------------------------------------ verwijderen
    def remove_empty_dirs(f, rel):
        """Lege mappen onder rel (en rel zelf) weghalen, diepste eerst."""
        real = f.find(rel)
        if not real:
            return
        for e in f.listdir(real):
            if e.is_dir:
                remove_empty_dirs(f, f"{real}/{e.name}")
        if f.listdir(real):
            return
        if G.is_smb(f):
            f._smb().rmdir(f._unc(real), **f._kw())
        else:
            f._p(real).rmdir()

    @app.post("/api/radio/uninstall")
    def uninstall(body: dict):
        """dry_run (standaard true) = plan. purge = ook config.toml en alles wat de mod zelf in fh6-radio/ heeft
        gezet (bin/, caches) weghalen. Zonder purge blijven config.toml en bin/ staan voor een herinstallatie."""
        purge = bool(body.get("purge"))
        f = fs()
        gs = game_state(f)
        mine = (gs["installed"] or {}).get("files", {})
        remove = []
        if gs["dll"] == "modlab" or (gs["dll"] == "foreign" and body.get("remove_foreign")):
            remove.append(f.find(DLL))
        for rel in sorted(mine):
            if rel.lower() == DLL or (rel.lower() in KEEP and not purge):
                continue
            real = f.find(rel)
            if real:
                remove.append(real)
        if purge and f.find(DIR):
            have = {r.lower() for r in remove}
            remove += [r for r, _ in G.walk(f, f.find(DIR)) if r.lower() not in have]
        backed = [r for r in remove if not r.lower().startswith(NO_BACKUP_PREFIX)]
        plan = {"remove": remove, "count": len(remove), "purge": purge, "dll": gs["dll"],
                "kept": [] if purge else [r for r in mine if r.lower() in KEEP], "game_running": G.game_running(f),
                "not_backed_up": [r for r in remove if r.lower().startswith(NO_BACKUP_PREFIX)]}
        if body.get("dry_run", True):
            return {"dry_run": True, **plan}
        log = []
        with io_lock:
            if remove:
                G.refuse_if_running(f)
                bid = backup(backed, "Universal Radio verwijderen") if backed else None
                if bid:
                    log.append(f"back-up op de game-pc: {bid}")
                for r in remove:
                    f.remove(r)
                log.append(f"verwijderd: {len(remove)} bestand(en)")
                if f.find(DIR):
                    try:
                        remove_empty_dirs(f, DIR)
                    except Exception:
                        pass
            st = load_state()
            st.pop("installed", None)
            if not purge and mine:
                kept = {k: v for k, v in mine.items() if k.lower() in KEEP}
                if kept:
                    st["kept"] = kept
            st.setdefault("history", []).append({"at": time.time(), "action": "uninstall", "purge": purge})
            save_state(st)
        return {"dry_run": False, **plan, "log": log or ["niets te verwijderen"]}
