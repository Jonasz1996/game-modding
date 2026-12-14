# Changelog

All notable changes to ModLab are listed here. Versions follow [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-14

First public release.

### Added
- One-line installers: `install.sh` for Linux (amd64/arm64) and `install.ps1` for Windows (Docker Desktop with WSL 2).
  Running the same command again updates ModLab; your `.env` and `data` folder are never overwritten.
- Prebuilt image `ghcr.io/jbogaert-labs/modlab` for amd64 and arm64.
- Forza Horizon 6 tools: engine audio (recording search, analysis, building, automatic audio mod, simulator), sound per
  car, handling and telemetry, game settings, weather, sky & time, lights, tyre smoke, HUD, quick start, map,
  liveries, textures, logos & loading screens, parts, pause-menu addon, radio, mod manager with health check, backup
  and crash log. Every tool makes a backup on the game PC before it writes anything.
- ReShade: preset builder, INI editor, live preview and in-game testing.
- AI assistant: local Ollama or a cloud API, with a queue, a GPU window and a pause button for gaming.
- Dutch and English user interface.
- Requirements based on measurements (about 170 MB RAM and 1.8 GB disk at rest).
- *Admin → About & updates* on the start page, with links to sponsor the project.
- *Experimental* label on plugins that are not stable yet.
- Licensed under the GNU AGPL-3.0.
