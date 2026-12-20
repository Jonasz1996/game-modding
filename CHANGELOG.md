# Changelog

All notable changes to ModLab are listed here. Versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Security
- ModLab refuses writing requests (POST, PUT, DELETE) that come from another website (CSRF). Behind Authentik the
  browser sends the login cookie along, so a foreign page could post uploads or forms to ModLab. ModLab's own pages,
  scripts and the AI worker are not affected. `MODLAB_ALLOWED_ORIGINS` and `MODLAB_CSRF_CHECK=0` are available.
- `/api/uploads` has an upper limit (`MODLAB_MAX_UPLOAD_MB`, default 4096 MB) and never uses `.` or `..` as file name.
- Old automod page: Freesound names, users and links (third-party text) were placed in the page as HTML. They are
  now escaped, and only `http(s)` links are used. Also escaped: telemetry recording names and AI audio assignments.

### Fixed
- Duplicate banks were not merged automatically at startup: the background task could start before a helper existed,
  so it stopped after removing the duplicates and before writing the aliases for the old bank ids.
- Audio streaming: a `Range: bytes=-N` request (the last N bytes, used by some players) returned the first N bytes.
- FH6 Map: the map test was not updated for the new `leftovers` status field.
- FH6 Map: the Dutch and English help text of *Find the problem* now say the same thing.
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
