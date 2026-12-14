# Updating

*English · [Nederlands](updating.nl.md)*

Run the same install command again. Your `.env` and `data` folder are never overwritten.

- Linux: `curl -fsSL https://docs.jbogaert.be/modlab/install.sh | bash`
- Windows: `irm https://docs.jbogaert.be/modlab/install.ps1 | iex`

By hand, in the install folder (`/opt/modlab` or `%USERPROFILE%\modlab`):

```bash
docker compose pull
docker compose up -d
```

Stay on one version: set `MODLAB_TAG=1.0.0` in `.env` (default `latest`).

From a git checkout (building from source):

```bash
git pull
MODLAB_VERSION=$(git describe --always --dirty) docker compose up -d --build
```

The version is shown at the top right of every page and under *Admin → About & updates* on the start page.
What changed: see the [releases](https://github.com/jbogaert-labs/modlab/releases).
