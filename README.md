> [!IMPORTANT]
> **Archived.** ModLab development moved to [jbogaert-labs/modlab](https://github.com/jbogaert-labs/modlab) on 2026-12-20. This repository is no longer updated; open issues and pull requests there.

<p align="center">
  <img src="docs/assets/logo.svg" alt="ModLab" width="96">
</p>

<h1 align="center">ModLab</h1>

<p align="center">
  <b>A modding workbench for Forza Horizon 6 on your own PC: engine sounds, handling, textures and mod health, with automatic backups.</b><br>
  English · <a href="README.nl.md">Nederlands</a>
</p>

<p align="center">
  <a href="https://github.com/jbogaert-labs/modlab/releases"><img src="https://img.shields.io/github/v/release/jbogaert-labs/modlab?include_prereleases" alt="Release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/jbogaert-labs/modlab" alt="License"></a>
  <!-- Activated after the security test round:
  <a href="https://scorecard.dev/viewer/?uri=github.com/jbogaert-labs/modlab"><img src="https://api.scorecard.dev/projects/github.com/jbogaert-labs/modlab/badge" alt="OpenSSF Scorecard"></a>
  <a href="https://github.com/jbogaert-labs/modlab/actions/workflows/codeql.yml"><img src="https://github.com/jbogaert-labs/modlab/actions/workflows/codeql.yml/badge.svg" alt="CodeQL"></a>
  <a href="https://www.bestpractices.dev/projects/PROJECT_ID"><img src="https://www.bestpractices.dev/projects/PROJECT_ID/badge" alt="OpenSSF Best Practices"></a>
  -->
</p>

<p align="center">
  <a href="https://docs.jbogaert.be/modlab/"><b>📖 Documentation</b></a> ·
  <a href="https://github.com/orgs/jbogaert-labs/discussions">💬 Questions &amp; ideas</a> ·
  <a href="https://github.com/sponsors/Jonasz1996">💖 Sponsor</a> ·
  <a href="https://buymeacoffee.com/jbogaertlabs">☕ Buy me a coffee</a>
</p>

<p align="center">
  <img src="docs/assets/screenshots/home.png" alt="ModLab home" width="900">
</p>

<details>
<summary>More screenshots</summary>

| | |
|---|---|
| ![Audio](docs/assets/screenshots/audio.png) | ![Engine sound workbench](docs/assets/screenshots/engine-sound-workbench.png) |
| ![Handling](docs/assets/screenshots/handling.png) | ![Mod health](docs/assets/screenshots/mod-health.png) |

</details>

> [!WARNING]
> **Experimental.** Many plugins are still **early stage**: they carry an *Experimental* label in the app. ModLab writes to your game files, so **make a backup of your mods and saves first** (ModLab has a backup page). Not affiliated with or endorsed by Microsoft, Xbox Game Studios or Playground Games.

## Key features

- **Engine sounds**: sound per car, an engine sound workbench and automatic audio mods.
- **Handling and textures**: tuning advice from live telemetry, grip and force feedback; view, replace and upscale car textures.
- **Mod health check**: finds broken or conflicting files and offers a fix where it can.
- **Telemetry**: live data from the game while you drive.
- **Backups** before every change, restore with one click.
- **Optional AI** suggestions via a local Ollama server or a cloud API (see also [Lokale AI](https://github.com/jbogaert-labs/lokale-ai)).
- English and Dutch interface.

## Quick start

**Linux** (Debian, Ubuntu, Proxmox LXC, … with or without Docker installed):
```bash
curl -fsSL https://docs.jbogaert.be/modlab/install.sh | bash
```

**Windows** (PowerShell, Docker Desktop):
```powershell
irm https://docs.jbogaert.be/modlab/install.ps1 | iex
```

The script checks your system, offers to install Docker, creates a `.env` with random secrets and starts ModLab.
Running the same command again updates it; your `.env` is never overwritten.
Then open the URL it prints.

## Windows setup

1. **Docker Desktop** (with WSL 2) is needed. The Windows one-liner offers to install it with `winget`.
2. **Share your mods/game folder over SMB** on the gaming PC: right-click the folder → *Properties* → *Sharing* → *Advanced Sharing* → *Share this folder*, and give access to a separate **local** user (not your Microsoft account).
3. In ModLab: *Forza Horizon 6 → FH6 Audio → 01 · Game source* → source type SMB, server `GAME-PC`, share `Mods` (`\\GAME-PC\Mods`) with that user. All FH6 tools use this source.
4. **Local AI on the same PC works** (GPU via Docker Desktop/WSL), but **don't run it while you game**: the game and the AI share the same video memory and both will stutter. The AI page has a pause button and a tip to pause the AI while a game is running.

## Requirements

| | Minimum | Recommended | With local AI on the same machine |
|---|---|---|---|
| CPU | 2 cores (amd64 or arm64) | 4 cores (audio analysis) | 4–8 cores |
| RAM | 512 MB (Windows: 4 GB for Docker Desktop) | 2 GB (Windows: 8 GB) | 4–16 GB, depends on the model |
| Disk | 5 GB | 20 GB | 20–50 GB |
| GPU | none | none | optional: NVIDIA with 8 GB VRAM |
| Software | Windows 10/11 with Docker Desktop (WSL 2), or Linux with Docker and Compose v2 | | |

Measured at rest after a fresh install: about 170 MB RAM and 1.8 GB disk. Details: [Installation](https://docs.jbogaert.be/modlab/install/).

## Other ways to install

- **Docker Compose by hand**: download [`compose.yaml`](compose.yaml) and [`.env.example`](.env.example) (save it as `.env` and fill in the secrets), `docker compose up -d`. See [Installation](https://docs.jbogaert.be/modlab/install/).
- **Separate server**: ModLab can also run on a Linux server or a ClusterForge host and reach your gaming PC over SMB.

## Documentation

[Installation](https://docs.jbogaert.be/modlab/install/) ·
[Windows & SMB](https://docs.jbogaert.be/modlab/windows/) ·
[Audio mods](https://docs.jbogaert.be/modlab/audio/) ·
[Backups](https://docs.jbogaert.be/modlab/backups/) ·
[Updating](https://docs.jbogaert.be/modlab/updating/)

## Security

Found a vulnerability? Please **do not** open a public issue. Report it privately as described in the [security policy](https://github.com/jbogaert-labs/modlab/security/policy).

## Support the project

ModLab is free. If it helps you, you can [💖 sponsor me on GitHub](https://github.com/sponsors/Jonasz1996) or [☕ buy me a coffee](https://buymeacoffee.com/jbogaertlabs). It keeps the updates coming.

## About this project

Built by a sysadmin as a homelab hobby, developed with the help of AI (Claude) and tested daily on a multi-node Proxmox cluster.
The code is largely "vibe-coded" with Claude: I design, test and run it, the AI writes most of the code. Review it like you would any young project before trusting it with important data.

## License

[GNU AGPL-3.0](LICENSE). You may use, change and share it; if you offer a modified version as a service, you must share your changes too. Third-party code in `vendor/` keeps its own licence.
