"""ModLab — universele mod-server. Elke mod-soort is een plugin die z'n eigen endpoints registreert."""
from __future__ import annotations

import asyncio
import json
import os
import re
import sqlite3
import sys
import time
import uuid
import zipfile
from contextlib import closing
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("MODLAB_DATA", "/data"))
GAME_REF = os.environ.get("MODLAB_GAME_REF", "")
# In de container staat de tool in /app/tools/fh6synth; lokaal (zonder Docker) in vendor/fh6synth naast app.py.
_TOOL_DEFAULT = Path("/app/tools/fh6synth")
if not _TOOL_DEFAULT.is_dir():
    _TOOL_DEFAULT = HERE / "vendor" / "fh6synth"
TOOL = Path(os.environ.get("MODLAB_TOOL", str(_TOOL_DEFAULT)))
JOBS, UPLOAD = DATA / "jobs", DATA / "uploads"
for p in (DATA, JOBS, UPLOAD):
    p.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(HERE))
from plugins import fh6_audio, reshade, audio_workbench, fh6_handling, fh6_backup, fh6_sounds, fh6_owncopy, reshade_ingame  # noqa: E402
from plugins import fh6_mycopies  # noqa: E402
from plugins import fh6_handling_overview, fh6_tuning, fh6_livery, fh6_settings, fh6_textures, fh6_addon, fh6_parts  # noqa: E402
from plugins import fh6_radio, fh6_recsearch, ai_assistant, fh6_branding, fh6_weergod, fh6_map, fh6_crashlog, fh6_autoaudio  # noqa: E402
from plugins import fh6_mods, fh6_telemetry2, fh6_lucht  # noqa: E402
from plugins import fh6_tirefx, fh6_quickstart, fh6_hud, fh6_lights  # noqa: E402
from plugins import fh6_fxsounds, fh6_fxvalues  # noqa: E402
from plugins import fh6_audiosim  # noqa: E402

SAFE = re.compile(r"[^A-Za-z0-9._-]")
# Controleronde 20-12: bovengrens voor /api/uploads (opnames, video's, game-zips); standaard 4 GB
MAX_UPLOAD = int(float(os.environ.get("MODLAB_MAX_UPLOAD_MB", "4096")) * (1 << 20))


class Ctx:
    """Gedeelde context voor plugins."""
    DATA, JOBS, UPLOAD, TOOL, GAME_REF = DATA, JOBS, UPLOAD, TOOL, GAME_REF
    SEM = asyncio.Semaphore(2)
    plugins = []

    def db(self):
        c = sqlite3.connect(DATA / "modlab.db", timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        return c

    def newjob(self, jid, pid, oid, argv):
        with closing(self.db()) as c, c:
            c.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?)",
                      (jid, pid, oid, "queued", json.dumps(argv), None, time.time()))

    def setstatus(self, jid, status, code=None):
        with closing(self.db()) as c, c:
            c.execute("UPDATE jobs SET status=?, exit_code=? WHERE id=?", (status, code, jid))

    def job_dir(self, jid):
        if not re.fullmatch(r"[0-9a-f]{12}", jid or ""):
            raise HTTPException(400, "job-id")
        d = JOBS / jid
        if not d.is_dir():
            raise HTTPException(404, "job bestaat niet")
        return d

    def safe_path(self, p, must_be_dir=False, base=None):
        q = Path(p).resolve()
        b = Path(base).resolve() if base else DATA.resolve()
        try:
            q.relative_to(b)
        except ValueError:
            raise HTTPException(400, f"pad moet onder {b} liggen")
        if must_be_dir and not q.is_dir():
            raise HTTPException(400, "geen map")
        if not must_be_dir and not q.is_file():
            raise HTTPException(400, "geen bestand")
        return str(q)

    def stream(self, f: Path, request: Request, mime="application/octet-stream"):
        size = f.stat().st_size
        rng = request.headers.get("range", "")
        if rng.startswith("bytes="):
            a, _, b = rng[6:].split(",")[0].strip().partition("-")
            if not a and b.isdigit():           # 'bytes=-500' = de laatste 500 bytes (RFC 9110), niet de eerste
                start, end = max(size - int(b), 0), size - 1
            else:
                start = int(a) if a.isdigit() else 0
                end = min(int(b) if b.isdigit() else size - 1, size - 1)
            if start > end or size == 0:
                raise HTTPException(416, "range")
            n = end - start + 1

            def it():
                with f.open("rb") as fh:
                    fh.seek(start); left = n
                    while left > 0:
                        c = fh.read(min(65536, left))
                        if not c:
                            break
                        left -= len(c); yield c

            return StreamingResponse(it(), 206, media_type=mime,
                headers={"Content-Range": f"bytes {start}-{end}/{size}",
                         "Accept-Ranges": "bytes", "Content-Length": str(n),
                         "Cache-Control": "no-store"})
        return FileResponse(f, media_type=mime,
                            headers={"Accept-Ranges": "bytes", "Cache-Control": "no-store"})

    async def run_cli(self, jid, script, args, cwd, append=False, post=None):
        """Draai een CLI-commando als subprocess; log naar jobs/<id>/log.txt."""
        async with self.SEM:
            self.setstatus(jid, "running")
            code = 0
            try:
                mode = "a" if append else "w"
                with (JOBS / jid / "log.txt").open(mode) as f:
                    f.write(f"\n=== {script} {' '.join(args)} ===\n"); f.flush()
                    p = await asyncio.create_subprocess_exec(
                        sys.executable, str(script), *args, cwd=str(cwd),
                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
                    async for line in p.stdout:
                        f.write(line.decode(errors="replace")); f.flush()
                    code = await p.wait()
                    f.write(f"[exit {code}]\n"); f.flush()
                if code == 0 and post:
                    post(JOBS / jid / "cfg")
                self.setstatus(jid, "done" if code == 0 else "failed", code)
            except Exception as e:
                with (JOBS / jid / "log.txt").open("a") as f:
                    f.write(f"\n[modlab] {type(e).__name__}: {e}\n")
                self.setstatus(jid, "failed", -1)

    async def run_plugin(self, jid, plugin, op, argv):
        d = JOBS / jid
        cwd, args = TOOL, [op["cli"], *argv]
        post = None
        if op.get("pre") == "unzip":
            cfg = d / "cfg"
            import shutil as _sh
            _sh.rmtree(cfg, ignore_errors=True); cfg.mkdir(parents=True)
            try:
                with zipfile.ZipFile(argv[0]) as z:
                    z.extractall(cfg)
            except (zipfile.BadZipFile, OSError) as e:
                (d / "log.txt").write_text(f"[modlab] project-zip niet uit te pakken: {e}\n")
                self.setstatus(jid, "failed", -1)
                return
            if not (cfg / "config.json").is_file():
                (d / "log.txt").write_text("[modlab] project-zip bevat geen config.json in de hoofdmap\n")
                self.setstatus(jid, "failed", -1)
                return
            cwd, args = cfg, ["build", "config.json", "--wav-preview"]
            post = getattr(plugin, "post_install", None)
        elif op.get("cwd") == "out":
            cwd = d / "out"; cwd.mkdir(exist_ok=True)
        await self.run_cli(jid, TOOL / plugin.SCRIPT, args, cwd, post=post)


C = Ctx()
app = FastAPI(title="ModLab")

# Webcheck ronde 2: security-headers in de app zelf, voor installaties zonder Nginx Proxy Manager ervoor.
# 'unsafe-inline' is nodig: de pagina's gebruiken inline <script> en onclick. Externe bronnen alleen voor
# afbeeldingen en audio (zoekresultaten, Freesound-voorbeelden). Een header die de proxy al zette, blijft staan.
# MODLAB_CSP vervangt de CSP; MODLAB_SECURITY_HEADERS=0 zet alles uit.
CSP_DEFAULT = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
               "img-src 'self' data: blob: https:; media-src 'self' data: blob: https:; connect-src 'self' data: blob:; "
               "font-src 'self' data:; worker-src 'self' blob:; object-src 'none'; base-uri 'self'; "
               "form-action 'self'; frame-ancestors 'self'")
SECURITY_HEADERS = {
    b"content-security-policy": os.environ.get("MODLAB_CSP", CSP_DEFAULT).encode(),
    b"x-frame-options": b"SAMEORIGIN",
    b"x-content-type-options": b"nosniff",
    b"referrer-policy": b"strict-origin-when-cross-origin",
    b"permissions-policy": (b"camera=(), microphone=(), geolocation=(), payment=(), usb=(), serial=(), bluetooth=(), "
                            b"fullscreen=(self), screen-wake-lock=(self)"),
    b"cross-origin-opener-policy": b"same-origin",
}


class SecurityHeaders:
    """Pure ASGI (geen BaseHTTPMiddleware): streams, Range en WebSockets blijven ongemoeid."""

    def __init__(self, app_):
        self.app = app_

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_h(msg):
            if msg["type"] == "http.response.start":
                have = {k.lower() for k, _ in msg.get("headers", [])}
                msg["headers"] = list(msg.get("headers", [])) + [(k, v) for k, v in SECURITY_HEADERS.items()
                                                                 if k not in have]
            await send(msg)

        await self.app(scope, receive, send_h)


class CrossSiteGuard:
    """Controleronde 20-12: geen schrijvende verzoeken vanaf een andere site (CSRF). Achter Authentik stuurt de browser
    de login-cookie ook mee als een vreemde pagina een formulier naar ModLab post; uploads (multipart) en POST's met
    alleen query-parameters gingen dan gewoon door. De pagina's van ModLab zelf zijn altijd same-origin. Verzoeken
    zonder Sec-Fetch-Site/Origin (curl, scripts, de AI-worker) blijven toegestaan.
    MODLAB_ALLOWED_ORIGINS: extra toegestane origins (komma's), MODLAB_CSRF_CHECK=0 zet de controle uit."""
    SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

    def __init__(self, app_):
        self.app = app_
        self.extra = {o.strip().rstrip("/").lower() for o in os.environ.get("MODLAB_ALLOWED_ORIGINS", "").split(",")
                      if o.strip()}

    def allowed(self, scope):
        h = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        origin = h.get("origin", "").strip().rstrip("/").lower()
        if origin and origin in self.extra:
            return True
        site = h.get("sec-fetch-site", "").lower()
        if site in ("cross-site", "same-site"):
            return False
        if site in ("same-origin", "none"):
            return True
        if not origin:
            return True
        if origin == "null":
            return False
        from urllib.parse import urlparse
        net = urlparse(origin).netloc
        hosts = {h.get("host", "").lower()} | {x.strip().lower() for x in h.get("x-forwarded-host", "").split(",")}
        return net in hosts

    async def __call__(self, scope, receive, send):
        if (scope["type"] == "http" and scope.get("method", "GET") not in self.SAFE_METHODS) or scope["type"] == "websocket":
            if not self.allowed(scope):
                if scope["type"] == "websocket":
                    return await send({"type": "websocket.close", "code": 1008})
                resp = JSONResponse({"detail": "Geweigerd: verzoek van een andere site (CSRF-bescherming)",
                                     "detail_en": "Refused: request from another site (CSRF protection)"},
                                    status_code=403)
                return await resp(scope, receive, send)
        return await self.app(scope, receive, send)


if os.environ.get("MODLAB_CSRF_CHECK", "1") != "0":
    app.add_middleware(CrossSiteGuard)
# SecurityHeaders als laatste toegevoegd = buitenste laag: ook een 403 van de guard krijgt de headers
if os.environ.get("MODLAB_SECURITY_HEADERS", "1") != "0":
    app.add_middleware(SecurityHeaders)


@app.exception_handler(RequestValidationError)
async def readable_validation(request: Request, exc: RequestValidationError):
    """Ontbrekende/ongeldige parameters: 400 met een leesbare tekst i.p.v. FastAPI's 422-lijst (die de pagina's als
    [object Object] toonden). Bv. 'Ongeldige aanvraag, parameter ontbreekt: key'."""
    missing, bad = [], []
    for e in exc.errors():
        name = str((e.get("loc") or ["?"])[-1])
        (missing if e.get("type") == "missing" else bad).append(name)
    parts = []
    if missing:
        parts.append("Ongeldige aanvraag, parameter ontbreekt: " + ", ".join(dict.fromkeys(missing)))
    if bad:
        parts.append("Ongeldige aanvraag, ongeldige waarde: " + ", ".join(dict.fromkeys(bad)))
    return JSONResponse({"detail": "; ".join(parts) or "Ongeldige aanvraag", "fields": missing + bad}, status_code=400)

with C.db() as c:
    c.execute("""CREATE TABLE IF NOT EXISTS jobs(
        id TEXT PRIMARY KEY, plugin TEXT, op TEXT, status TEXT, argv TEXT,
        exit_code INTEGER, created REAL)""")


def mark_orphaned_jobs():
    """Jobs die bij het starten nog op 'queued' of 'running' staan, draaien niet meer (de taak zat in het geheugen van
    het vorige proces, bv. vóór een herstart of docker compose up). Zet ze op 'interrupted' i.p.v. eeuwig 'queued'."""
    with closing(C.db()) as c, c:
        rows = [r["id"] for r in c.execute("SELECT id FROM jobs WHERE status IN ('queued','running')")]
        c.execute("UPDATE jobs SET status='interrupted', exit_code=-2 WHERE status IN ('queued','running')")
    for jid in rows:
        try:
            with (JOBS / jid / "log.txt").open("a") as f:
                f.write("\n[modlab] onderbroken: de server is herstart terwijl deze job nog niet klaar was. Start hem opnieuw.\n")
        except OSError:
            pass
    return rows


mark_orphaned_jobs()


@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)


@app.get("/api/health")
def health():
    return {"ok": True, "tool": str(TOOL), "game_ref": GAME_REF or None,
            "plugins": [p.ID for p in C.plugins]}


def _git_version(root: Path):
    """Commit uit .git zonder git-binary (lokaal draaien); None als er geen .git is."""
    try:
        g = root / ".git"
        head = (g / "HEAD").read_text().strip()
        if not head.startswith("ref: "):
            return head[:7], None
        ref = head[5:]
        branch = ref[11:] if ref.startswith("refs/heads/") else ref
        f = g / ref
        if f.is_file():
            return f.read_text().strip()[:7], branch
        for line in (g / "packed-refs").read_text().splitlines():
            if line.endswith(" " + ref):
                return line.split()[0][:7], branch
    except OSError:
        pass
    return None


@app.get("/api/version")
def version():
    """Webcheck 9: welke versie draait er. In Docker via de build-arg MODLAB_VERSION (zie README, bijwerken),
    lokaal uit .git."""
    v = os.environ.get("MODLAB_VERSION", "").strip()
    if v:
        return {"version": v, "source": "build"}
    gv = _git_version(HERE)
    if gv:
        return {"version": gv[0] + (f" ({gv[1]})" if gv[1] else ""), "source": "git"}
    return {"version": None, "source": None}


@app.get("/api/plugins")
def plugins():
    # niet elke plugin heeft OPS/NAME (bv. audio_workbench): nooit een 500 om een ontbrekend attribuut
    return [{"ID": getattr(p, "ID", p.__name__.rsplit(".", 1)[-1]), "NAME": getattr(p, "NAME", getattr(p, "ID", "")),
             "OPS": getattr(p, "OPS", [])} for p in C.plugins]


@app.post("/api/uploads")
async def upload(file: UploadFile = File(...)):
    name = SAFE.sub("_", file.filename or "upload.bin").lstrip(".") or "upload.bin"   # nooit '.' of '..'
    d = UPLOAD / uuid.uuid4().hex[:8]; d.mkdir(parents=True)
    n = 0
    with (d / name).open("wb") as f:
        while chunk := await file.read(1 << 20):
            n += len(chunk)
            if n > MAX_UPLOAD:
                break
            f.write(chunk)
    if n > MAX_UPLOAD:
        import shutil as _sh
        _sh.rmtree(d, ignore_errors=True)
        raise HTTPException(413, f"bestand groter dan {MAX_UPLOAD >> 20} MB (MODLAB_MAX_UPLOAD_MB)")
    return {"path": str(d / name), "name": name}


@app.post("/api/jobs")
async def create(body: dict):
    p = next((m for m in C.plugins if m.ID == body.get("plugin")), None)
    if not p:
        raise HTTPException(404, "onbekende plugin")
    op = next((o for o in p.OPS if o["id"] == body.get("op")), None)
    if not op:
        raise HTTPException(404, "onbekende operatie")
    vals = {}
    for f in op["fields"]:
        v = body.get("params", {}).get(f["name"])
        if v in (None, ""):
            if f.get("required"):
                raise HTTPException(400, f"{f['name']} ontbreekt")
            v = None
        elif f["type"] == "int":
            v = int(v)
        elif f["type"] == "float":
            v = float(v)
        elif f["type"] == "bool":
            v = str(v).strip().lower() in ("1", "true", "yes", "on")
        elif f["type"] == "file":
            v = C.safe_path(v)
        elif f["type"] == "dir":
            v = C.safe_path(v, must_be_dir=True)
        vals[f["name"]] = v
    jid = uuid.uuid4().hex[:12]
    d = JOBS / jid; (d / "out").mkdir(parents=True)
    argv = op["argv"](vals, d / "out")
    C.newjob(jid, p.ID, op["id"], argv)
    asyncio.create_task(C.run_plugin(jid, p, op, argv))
    return {"id": jid, "argv": argv}


@app.get("/api/jobs")
def jobs():
    with closing(C.db()) as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM jobs ORDER BY created DESC LIMIT 100")]
    for r in rows:
        d = JOBS / r["id"]
        r["wavs"] = len(list(d.rglob("*.wav"))) if d.is_dir() else 0
    return rows


@app.get("/api/jobs/{jid}")
def job(jid: str):
    with closing(C.db()) as c:
        row = c.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
    if not row:
        raise HTTPException(404)
    d = JOBS / jid; log = d / "log.txt"
    return {**dict(row),
            "artifacts": sorted(str(f.relative_to(d)) for f in d.rglob("*") if f.is_file()),
            "log": log.read_text(errors="replace")[-20000:] if log.exists() else ""}


@app.get("/api/jobs/{jid}/file")
def artifact(jid: str, path: str, request: Request):
    d = C.job_dir(jid).resolve()
    f = (d / path).resolve()
    try:
        f.relative_to(d)  # geen '../' buiten de job-map
    except ValueError:
        raise HTTPException(400, "pad moet binnen de job blijven")
    if not f.is_file():
        raise HTTPException(404)
    mime = "audio/wav" if f.suffix.lower() == ".wav" else "application/octet-stream"
    return C.stream(f, request, mime)


@app.get("/api/jobs/{jid}/mediapc.zip")
def job_mediapc_zip(jid: str):
    """Alles wat de build voor de game maakt in één zip, met de mediapc-mapstructuur, klaar om te kopiëren."""
    import io
    d = C.job_dir(jid)
    roots = sorted(p for p in d.rglob("mediapc") if p.is_dir() and "raw" not in p.relative_to(d).parts)
    if not roots:
        raise HTTPException(404, "Deze job heeft geen mediapc-bestanden.")
    base = roots[0]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for f in sorted(base.rglob("*")):
            if f.is_file():
                z.write(f, "mediapc/" + f.relative_to(base).as_posix())
        ri = d / "raw" / "index.json"
        if ri.is_file():
            try:
                lines = ["Bronnen van deze mod (voor later opnieuw zoeken)", ""]
                for e in json.loads(ri.read_text()):
                    lines.append(f"- {e.get('title') or e.get('label')}")
                    for k, n in (("kind", "type"), ("url", "link"), ("channel", "kanaal"), ("query", "gezocht op"), ("roles", "gebruikt voor")):
                        v = e.get(k)
                        if v:
                            lines.append(f"    {n}: {', '.join(v) if isinstance(v, list) else v}")
                z.writestr("bronnen.txt", "\n".join(lines) + "\n")
            except (ValueError, TypeError):
                pass
        snip = base.parent / "zipmanifest_snippet.txt"
        if snip.is_file():
            z.write(snip, "zipmanifest_snippet.txt")
    name = re.sub(r"[^A-Za-z0-9._-]", "_", jid)
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="modlab_{name}_mediapc.zip"'})


# fh6_backup en fh6_sounds na fh6_audio: zij gebruiken de game-bron (C.game_fs) die fh6_audio/fh6_cars zet
for _mod in (fh6_mycopies, fh6_audio, audio_workbench, fh6_recsearch, reshade, fh6_handling, fh6_backup, fh6_sounds, fh6_owncopy, fh6_handling_overview,
             fh6_tuning, fh6_livery, fh6_settings, fh6_tirefx, fh6_textures, fh6_branding, fh6_quickstart, fh6_hud, fh6_map, fh6_crashlog, fh6_autoaudio, fh6_audiosim, fh6_addon, fh6_parts, fh6_radio, reshade_ingame,
             fh6_weergod, fh6_lights, fh6_lucht, fh6_mods, fh6_telemetry2, fh6_fxsounds, fh6_fxvalues, ai_assistant):
    _mod.register(app, C)
    C.plugins.append(_mod)

app.mount("/", StaticFiles(directory=str(HERE / "ui"), html=True), name="ui")
