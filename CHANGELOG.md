# Changelog

All notable changes to ModLab are listed here. Versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Fixed
- FH6 Map: the in-game map stayed black, even after switching back to *Original*. *Original* only removed what ModLab
  had recorded itself, so loose tiles from earlier attempts (or an empty `Map_Brio_<season>` folder), a map zip set
  from the Textures page and `zipmanifest.user.xml` lines pointing to a missing zip stayed behind, and the game kept
  loading them. *Original* now cleans up every map file in `mediapc` (with a backup on the game PC), and installing
  the map as a zip removes stray loose tiles first. The page warns when such leftovers are found.
- English interface: text that comes from the server (logs, status messages, errors, explanations) and text that pages
  build themselves was often still Dutch. About 700 missing sentences were added to `ui/i18n-en.js`, and pages with
  their own word lists now also translate server text that looks Dutch, without touching text that is already English.

### Added
- FH6 Map: *Map black in the game? Find the problem*, with two tests that each need one game start: the original tiles
  byte for byte (tests the zip, the manifest and the loader) and the original tiles re-encoded without a style (tests
  the texture encoder).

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
