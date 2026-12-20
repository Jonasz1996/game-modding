# Reference

*English · [Nederlands](reference.nl.md)*

Details for advanced users and developers: what each tool does, how ModLab is built, running from source and behind a reverse proxy.

## What it does

ModLab puts a set of modding tools behind one web page. The start page has two cards: the **Forza Horizon 6 modding
tool** (`ui/fh6.html`, all FH6 tools below) and **ReShade**. Every page is available in Dutch and English: use the
NL/EN button at the top right (the choice is stored per browser in `localStorage['modlab-lang']`).

The detailed feature descriptions are in the [Dutch reference](reference.nl.md#wat-het-doet). In short:

- **FH6 Engine Audio** (`plugins/fh6_audio.py`, `plugins/audio_workbench.py`, `plugins/fh6_cars.py`): make your own
  engine sound for Forza Horizon 6. Pick a recording (own wav, Freesound or YouTube), analyse the RPM curve, cut
  Idle/Acc/Dec pieces, build loops and granules, create the MS-ADPCM zip + EngineSynth xml, compare with the original
  and install it into the game folder (with a backup) including `zipmanifest.user.xml`. Under the hood this uses the
  CLI tool `vendor/fh6synth`.
- **Recording search** (`plugins/fh6_recsearch.py`), **Automatic audio mod** (`plugins/fh6_autoaudio.py`) and the
  **audio mod simulator** (`plugins/fh6_audiosim.py`): find, score and cut YouTube recordings, build a complete sound
  set in one go and play a bank offline next to the recording.
- **Sound per car** (`plugins/fh6_sounds.py`), **Back up everything** (`plugins/fh6_backup.py`), **Crash log /
  roll back** (`plugins/fh6_crashlog.py`) and **Mod manager & health check** (`plugins/fh6_mods.py`).
- **Handling** (`plugins/fh6_handling.py`): live telemetry and tuning advice, surface grip and force feedback editor,
  pack a car.
- **Game settings, weather, sky & time, lights, tyre smoke, HUD, quick start, map, liveries, textures, logos &
  loading screens, parts, pause menu addon, radio**: one plugin each in `plugins/fh6_*.py` with a page in `ui/`.
- **ReShade** (`plugins/reshade.py`, `plugins/reshade_ingame.py`): preset builder, INI editor, live preview and
  in-game testing.
- **AI assistant** (`plugins/ai_*.py`): Ollama or a cloud API on the AI server, with a queue and a GPU window.

ModLab never writes game files without a backup first, and refuses to install while `forzahorizon6.exe` is running.

### Turning on FH6 telemetry

In FH6: Settings → HUD and Gameplay → Data Out = On, IP = the machine running ModLab, port 5685
(`MODLAB_TELEMETRY_PORT`, 0 = off). `compose.yaml` opens UDP 5685; if the server has a firewall, allow UDP 5685
from the game PC.

## Zip method 22 (original game zips)

The EngineSynth zips in FH6's `media` folder use zip method 22. That is not ordinary compression but Forza's own
encryption. ModLab deliberately does not extract it and shows a clear message. Ways to work:

1. the same engine from `mediapc` (mod versions are ordinary Deflate zips; the game gives `mediapc` priority);
2. an existing mod zip as the base;
3. only the car's XML files plus your own recordings.

Ordinary zip methods (Stored, Deflate, Deflate64, BZip2, LZMA, Zstandard) are read (`vendor/fh6synth/ziputil.py`).

## Architecture

```
/srv/modlab/
├── app.py              # FastAPI: jobs, uploads, plugin registration, security headers, static UI
├── plugins/            # one module per tool (register(app, C))
├── ui/                 # static frontend; i18n.js + i18n-en.js = Dutch/English
├── vendor/fh6synth/    # CLI tool, copied into the container as /app/tools/fh6synth
├── tests/              # python tests/smoke_test.py and tests/test_*.py
├── Dockerfile
├── compose.yaml        # also used by the one-line installers (prebuilt image)
├── docs/               # install.sh, install.ps1, install guides
└── data/               # runtime (gitignored): modlab.db, uploads/, jobs/, banks/, reshade/, audio-library/
```

## Installing from source (git checkout)

The container starts as root only to make `./data` writable for its app user (uid 10001), then drops root.
A `data` folder that Docker created as root therefore works without a manual `chown`.

```bash
# 1. Secrets
echo 'FREESOUND_API_KEY=your_key' > /srv/modlab/.env
chmod 600 /srv/modlab/.env

# 2. ReShade shader packs (optional, for the effect list)
mkdir -p /srv/modlab/data/reshade/shaders && cd /srv/modlab/data/reshade/shaders
git clone --depth 1 https://github.com/crosire/reshade-shaders
git clone --depth 1 https://github.com/martymcmodding/qUINT quintfx
git clone --depth 1 https://github.com/prod80/prod80-ReShade-Shaders prod80-shaders

# 3. Build & start
cd /srv/modlab
MODLAB_VERSION=$(git describe --always --dirty) docker compose up -d --build
docker compose logs --tail 20
```

Optional: `MODLAB_GAME_REF=/path/to/game` (read-only) if the game folder is mounted locally instead of via SMB.

## Running locally without Docker

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt   # ffmpeg must be installed
MODLAB_DATA=./data .venv/bin/uvicorn app:app --port 8000
.venv/bin/python tests/smoke_test.py                                   # quick self-test
```

## Behind Nginx Proxy Manager + Authentik (no login of its own)

ModLab has no login of its own and does not need one: Nginx Proxy Manager (NPM) with Authentik handles the login for
access from outside. The container listens on port 8000 on all interfaces, so NPM can reach it from another CT or VM.

Proxy Host in NPM:

- Forward Hostname/IP: the IP address of the CT or machine running ModLab, port `8000`, scheme `http`;
- SSL: Let's Encrypt certificate, Force SSL on;
- connect Authentik as for your other services (forward auth via the outpost, Advanced tab);
- in the same Advanced tab, for long build jobs and audio playback:

```nginx
proxy_read_timeout 3600s;
proxy_buffering off;
```

Uploads up to 2 GB work with NPM's default setting (`client_max_body_size 2000m`). Do not open port 8000 directly in
your router: from outside, everything goes through NPM and Authentik.

### Security headers

ModLab sends its own security headers, so a standalone installation without NPM is protected too:
`Content-Security-Policy` (scripts and styles only from ModLab itself, `frame-ancestors 'self'`, `object-src 'none'`),
`X-Frame-Options: SAMEORIGIN`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`,
`Permissions-Policy` (no camera, microphone, location, payment, USB) and `Cross-Origin-Opener-Policy: same-origin`.
A header the proxy already set is left alone. `MODLAB_CSP` replaces the CSP; `MODLAB_SECURITY_HEADERS=0` turns them
all off. TLS/HSTS belongs to the proxy, not to ModLab.

**Requests from other sites (CSRF).** Behind Authentik the browser also sends the login cookie when a page on another
site posts a form to ModLab. ModLab therefore refuses every writing request (POST, PUT, DELETE) that a browser marks as
coming from another site (`Sec-Fetch-Site: cross-site` or `same-site`, or an `Origin` that is not the ModLab host).
ModLab's own pages, `curl`, scripts and the AI worker keep working. `MODLAB_ALLOWED_ORIGINS` (comma-separated, for
example `https://tools.example.com`) allows extra origins; `MODLAB_CSRF_CHECK=0` turns the check off.

**Upload limit.** `/api/uploads` accepts files up to `MODLAB_MAX_UPLOAD_MB` (default 4096 MB); larger files get a 413
and leave nothing behind on disk.

## Updating (your data stays)

Your data (banks, jobs, recordings, settings, `modlab.db`) is in `./data` next to `compose.yaml`. That folder is
not in git and stays in place when you update:

```bash
cd /srv/modlab
git fetch origin && git checkout main && git pull
MODLAB_VERSION=$(git describe --always --dirty) docker compose up -d --build
```

`MODLAB_VERSION` sets the version/commit shown at the top right of every page (and in `/api/version`). Without it the
build still works, but the UI shows "version unknown".

### Screenshots for docs/GitHub

Open a page with `?mask=1` (e.g. `/fh6-backup.html?mask=1`): IP addresses, `smb://` and `\\server\share` paths and
domain names are replaced on screen by sample values, and saving/installing is disabled in that mode. Nothing changes
in the real configuration. `?mask=0` turns it off again (the choice is kept per browser).

## Development

Test UI changes without a rebuild:

```yaml
# in compose.yaml under volumes:
volumes:
  - ./data:/data
  - ./ui:/app/ui:ro
```

Then `docker compose restart modlab` is enough.

Adding a plugin: create `plugins/<name>.py` with `ID`, `NAME`, `OPS` and a `register(app, C)` function, and add it to
the import list in `app.py`. New Dutch text on a page with `data-auto` needs an entry in `ui/i18n-en.js`; server
messages can also send an `*_en` field.

