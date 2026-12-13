# ModLab

Universele webinterface voor modding-tools. Draait in Docker achter nginx.

## Plugins

- **fh6_audio** — Forza Horizon 6 Engine Audio: RPM-curve-analyse, loop-knip, MS-ADPCM, Freesound-zoeker, automod
- **reshade** — ReShade preset builder met live preview, INI-editor en bestandsbeheer
- **fh6_handling** — Forza Horizon 6 handling: live telemetrie via de officiële Data Out (UDP) met tuning-advies, editor voor grip/stuurgevoel per ondergrond (`NatalSurfaceTypes.xml`) en force feedback per stuur, en "Inpakken en installeren" van een automap naar `mediapc/Cars` (zoals FTS Zipper). Versleutelde game-bestanden (o.a. `gamedbRC.slt`) worden bewust niet ontsleuteld. Test: `python tests/test_fh6_handling.py`

### FH6 telemetrie aanzetten

In FH6: Settings → HUD and Gameplay → Data Out = On, IP = de machine waar ModLab draait, poort 5685 (`MODLAB_TELEMETRY_PORT`, 0 = uit). `docker-compose.yaml` zet UDP 5685 open; staat er een firewall op de server, laat UDP 5685 vanaf de game-pc toe.

## Architectuur

```
/srv/modlab/
├── app.py              # FastAPI universeel
├── plugins/            # één Python-module per plugin
│   ├── fh6_audio.py
│   └── reshade.py
├── ui/                 # statische frontend
│   ├── index.html
│   ├── review.html
│   ├── automod.html
│   └── reshade.html
├── vendor/fh6synth/    # CLI-tool (fh6synth.py + modules)
├── Dockerfile
├── compose.yml
└── data/               # runtime (gitignored)
    ├── modlab.db
    ├── uploads/
    ├── jobs/
    ├── reshade/
    │   ├── shaders/
    │   ├── presets/
    │   └── screenshots/
    └── banks/
```

## Eerste installatie

```bash
# 1. Tool-bestanden
mkdir -p /srv/modlab/vendor
cp -r ~/fh6-audio/fh6synth /srv/modlab/vendor/fh6synth

# 2. Secrets
echo 'FREESOUND_API_KEY=jouw_key' > /srv/modlab/.env
chmod 600 /srv/modlab/.env

# 3. ReShade shader-packs (optioneel, voor de effect-lijst)
cd /srv/modlab/data/reshade/shaders
git clone --depth 1 https://github.com/crosire/reshade-shaders
git clone --depth 1 https://github.com/martymcmodding/qUINT quintfx
git clone --depth 1 https://github.com/prod80/prod80-ReShade-Shaders prod80-shaders

# 4. Bouwen & starten
cd /srv/modlab
docker compose up -d --build
docker compose logs --tail 20
```

## nginx + HTTPS

Gebruik Nginx Proxy Manager of plain nginx met `auth_basic` + TLS. De container luistert op `127.0.0.1:8000`.

Voorbeeld nginx-blok (in `sites-available/modlab`):

```nginx
server {
    listen 443 ssl;
    server_name mods.jouwdomein.nl;
    ssl_certificate /etc/nginx/ssl/modlab.crt;
    ssl_certificate_key /etc/nginx/ssl/modlab.key;
    client_max_body_size 500m;
    auth_basic "ModLab";
    auth_basic_user_file /etc/nginx/.htpasswd;
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_buffering off;
        proxy_read_timeout 3600s;
    }
}
```

## Ontwikkeling

UI-wijzigingen testen zonder rebuild:

```yaml
# in compose.yml onder volumes:
volumes:
  - ./data:/data
  - ./ui:/app/ui:ro
```

Dan is `docker compose restart modlab` genoeg.

Nieuwe plugin toevoegen: maak `plugins/<naam>.py` met `ID`, `NAME`, `OPS` en een `register(app, C)` functie, voeg toe aan `app.py` in de import-lijst.

## Licentie

ModLab zelf: MIT. De onderliggende tools en shader-packs hebben hun eigen licenties (Freesound = CC0/CC-BY per sample, ReShade shaders = per repo).
