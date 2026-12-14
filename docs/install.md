# Installing ModLab

*English · [Nederlands](install.nl.md)*

> **Experimental.** Many plugins are still early stage and carry an *Experimental* label in the app. ModLab writes to
> your game files, so **make a backup of your mods and saves first** (ModLab → Forza Horizon 6 → *FH6 Backup all*,
> and a copy of your save folder). Not affiliated with or endorsed by Microsoft, Xbox Game Studios or Playground Games.

## One line

**Linux** (amd64/arm64):

```bash
curl -fsSL https://docs.jbogaert.be/modlab/install.sh | bash
```

**Windows** (PowerShell, as your normal user):

```powershell
irm https://docs.jbogaert.be/modlab/install.ps1 | iex
```

Run the same command again to **update**. The installer never overwrites an existing `.env` (your secrets) or the
`data` folder (your banks, recordings, settings).

## Minimum requirements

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

## What the Linux installer does

1. Checks the CPU (amd64/arm64), RAM and free disk space (install folder and `/var/lib/docker`).
2. If Docker is missing, asks (on your terminal) to install it with the official script from get.docker.com.
   `NONINTERACTIVE=1` skips the question and installs it.
3. Checks that Docker runs and that Compose v2 (`docker compose`) is there.
4. Downloads `compose.yaml` from `jbogaert-labs/modlab` (branch `main`) into `/opt/modlab`.
5. Creates `/opt/modlab/.env` with random secrets (`chmod 600`), only if it does not exist yet.
6. Runs `docker compose pull` and `docker compose up -d`, then shows the URL and this documentation link.

Options: `MODLAB_DIR` (install folder), `MODLAB_PORT` (web port for a new `.env`), `MODLAB_BRANCH`, `NONINTERACTIVE=1`.
Example: `curl -fsSL https://docs.jbogaert.be/modlab/install.sh | MODLAB_PORT=8080 bash`.

## What the Windows installer does

1. Checks RAM and free disk space.
2. If Docker Desktop is missing, offers `winget install -e --id Docker.DockerDesktop`. Afterwards: restart if Windows
   asks, start Docker Desktop once, wait for "Engine running", open a new PowerShell window and run the one-liner again.
3. Stops with a clear message if Docker is installed but not running.
4. Installs into `%USERPROFILE%\modlab`: `compose.yaml` plus a `.env` with secrets from `RandomNumberGenerator`
   (readable by your user only).
5. Runs `docker compose pull` and `up -d` and opens ModLab in your browser.

## Windows, SMB share and local AI

Set up the game share, add it in ModLab and run local AI on the same PC: see [Windows & SMB](windows.md).

## Files

| Path | What |
|---|---|
| `/opt/modlab/compose.yaml` or `%USERPROFILE%\modlab\compose.yaml` | updated by every run of the installer |
| `.env` | your settings and secrets; created once, never overwritten |
| `data/` | all ModLab data; back it up together with `.env` |

ModLab has no login of its own. Do not expose port 8000 to the internet directly: put a reverse proxy with
authentication in front of it.
