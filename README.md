# ModLab

*English · [Nederlands](README.nl.md)*

ModLab is a self-hosted web app that bundles modding tools for Forza Horizon 6 (engine audio, handling, liveries,
textures, weather and more) and ReShade, and installs your mods on the game PC over the network with a backup first.

**[Documentation](https://docs.jbogaert.be/modlab/)** · [💬 Questions & ideas](https://github.com/orgs/jbogaert-labs/discussions) · [☕ Buy me a coffee](BMC_LINK)

## Install in one line

**Linux** (amd64/arm64, Docker is installed for you if it is missing):

```bash
curl -fsSL https://docs.jbogaert.be/modlab/install.sh | bash
```

**Windows** (PowerShell, needs Docker Desktop with WSL 2; the script offers to install it with winget):

```powershell
irm https://docs.jbogaert.be/modlab/install.ps1 | iex
```

Run the same command again to update: your `.env` (secrets) and `data` folder are never overwritten. Linux installs
in `/opt/modlab`, Windows in `%USERPROFILE%\modlab`. Then open `http://<machine>:8000/`.

## Requirements

Measured on a fresh install (Debian 13, idle after setup): about **170 MB RAM** and **1.8 GB disk**. The minimum is
that plus a margin; the recommended values are comfortable with real data and heavy audio analyses.

**Without optional parts** — ModLab itself: all FH6 and ReShade tools, audio analysis and building; AI off or via a
cloud API. This is what the one-line installers set up and check.

| | Minimum | Recommended |
|---|---|---|
| CPU | 2 cores, 64-bit (amd64 or arm64) | 4 cores |
| RAM, Linux | 512 MB | 2 GB (audio analysis) |
| RAM, Windows (Docker Desktop + WSL 2) | 4 GB | 8 GB |
| Free disk space | 5 GB | 20 GB (recordings, banks, backups) |
| Software, Linux | Docker Engine with Compose v2 | latest Docker Engine |
| Software, Windows | Windows 10 22H2 or 11 (64-bit), Docker Desktop with WSL 2 | Windows 11, latest Docker Desktop |

**With everything** — the above plus local AI on the same machine (Ollama and the AI worker for texture upscaling and
cleaning recordings). The AI values depend on the model and are estimates, not measurements.

| | Minimum | Recommended |
|---|---|---|
| CPU | 4 cores | 8 cores |
| RAM, Linux | 4 GB (small model, e.g. qwen3:0.6b ≈ 0.5 GB) | 16 GB (8B model ≈ 5-6 GB) |
| RAM, Windows (Docker Desktop + WSL 2) | 8 GB | 16 GB or more |
| GPU | none (AI on the CPU, slow) | NVIDIA with 8 GB VRAM (not used by a game at the same time) |
| Free disk space | 20 GB (models, worker image) | 50 GB |

Building ModLab from source (`docker compose up -d --build`) temporarily needs about 2 GB of free RAM; the one-line
installers download a prebuilt image instead. Below the minimum of the first table the installers stop; below the
recommended value they warn.

## Windows: Docker Desktop and the game share

ModLab runs in Docker. On Windows that means **Docker Desktop with WSL 2** (the installer offers
`winget install -e --id Docker.DockerDesktop`; restart, start Docker Desktop once, then run the one-liner again).
ModLab can run on the game PC itself or on another machine (Linux server, NAS, homelab); either way it reaches the
game files through an SMB share on the game PC.

**Share the game folder (on the game PC):**

1. Create a local user just for ModLab: Settings → Accounts → Other users → *Add account* → "I don't have this
   person's sign-in information" → *Add a user without a Microsoft account*, e.g. `modlab` with a strong password.
2. Right-click the folder that contains your game (for example `D:\Games`) → **Properties** → **Sharing** tab →
   **Advanced Sharing…**
3. Tick **Share this folder**, share name `Mods`.
4. **Permissions** → remove *Everyone* → **Add…** → `modlab` → tick **Change** and **Read** → OK.
5. **Security** tab → **Edit…** → **Add…** → `modlab` → allow **Modify** → OK.
6. The share is now `\\GAME-PC\Mods` (`GAME-PC` = the computer name from Settings → System → About, or its IP address).

**Add the share in ModLab:** FH6 Audio → 01 · Game source → Source type **SMB**, Server `GAME-PC`, Share `Mods`, user
`modlab` + password, game folder on the share e.g. `Forza Horizon 6` (the folder that contains `media` and `mediapc`)
→ **Test connection** → **Save**. All FH6 tools use this same source.

**Local AI on the same Windows PC:** the AI assistant can use Ollama on your own Windows machine (GPU through WSL;
ModLab finds it at `http://host.docker.internal:11434`). Better not while gaming: the game and the AI share the same
VRAM. Pause the AI on the AI page (⏸ Pause AI) before you start a game and resume it afterwards.

More detail: [docs/install.md](docs/install.md) ([Nederlands](docs/install.nl.md)).

## What it does

ModLab puts a set of modding tools behind one web page. The start page has two cards: the **Forza Horizon 6 modding
tool** (`ui/fh6.html`, all FH6 tools below) and **ReShade**. Every page is available in Dutch and English: use the
NL/EN button at the top right (the choice is stored per browser in `localStorage['modlab-lang']`).

The detailed feature descriptions are in the [Dutch README](README.md#wat-het-doet). In short:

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

## License

ModLab itself: MIT (see [LICENSE](LICENSE)). The underlying tools and shader packs have their own licences (Freesound = CC0/CC-BY per sample,
ReShade shaders = per repo).

## About this project

Built by a sysadmin as a homelab hobby, developed with the help of AI (Claude) and tested daily on a multi-node
Proxmox cluster.
