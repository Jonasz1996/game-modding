# Bijwerken

*[English](updating.md) · Nederlands*

Draai hetzelfde installatiecommando opnieuw. Je `.env` en de map `data` worden nooit overschreven.

- Linux: `curl -fsSL https://docs.jbogaert.be/modlab/install.sh | bash`
- Windows: `irm https://docs.jbogaert.be/modlab/install.ps1 | iex`

Met de hand, in de installatiemap (`/opt/modlab` of `%USERPROFILE%\modlab`):

```bash
docker compose pull
docker compose up -d
```

Op één versie blijven: zet `MODLAB_TAG=1.0.0` in `.env` (standaard `latest`).

Vanuit een git-checkout (bouwen uit broncode):

```bash
git pull
MODLAB_VERSION=$(git describe --always --dirty) docker compose up -d --build
```

De versie staat rechtsboven op elke pagina en onder *Beheer → Over & updates* op de startpagina. Wat er veranderd is:
zie de [releases](https://github.com/jbogaert-labs/modlab/releases).
