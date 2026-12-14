# Backups

*English · [Nederlands](backups.nl.md)*

**Make a backup of your mods and saves before you start.** Many plugins are still *Experimental*.

- **Automatic backups**: every ModLab tool makes a backup on the game PC before it writes a game file, and refuses to
  write while the game is running. Each tool can put its own changes back.
- **Backup all** (Forza Horizon 6 → *FH6 Backup all*): a full copy of the engine audio (EngineSynth, ModularCars) and
  `zipmanifest`, with a sha256 manifest, stored on the game PC next to the game folder in `ModLab-backups/`. **Restore** first makes a
  backup of the current state, then puts back only the files that changed.
- **Crash log**: shows game crashes with error code and module, linked to what ModLab changed just before, and rolls
  back everything since a chosen moment in one go (dry run first).
- **Saves**: ModLab does not touch your saves, but copy your save folder yourself before you try experimental plugins.
- **ModLab's own data** is in the `data` folder next to `compose.yaml`. Back it up together with `.env` (it holds the
  key for stored API keys).
