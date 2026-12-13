# ModLab

Universele webinterface voor modding-tools. Draait in Docker achter nginx.

## Wat het doet

ModLab bundelt Jonas' modding-tools achter één webpagina:

- **FH6 Engine Audio** (`plugins/fh6_audio.py`, `plugins/audio_workbench.py`, `plugins/fh6_cars.py`):
  eigen motorgeluid maken voor Forza Horizon 6. Opname kiezen (eigen wav, Freesound of YouTube), toerentalcurve
  analyseren, Idle/Acc/Dec-stukken knippen, loops en granules bouwen, MS-ADPCM-zip + EngineSynth-xml maken,
  vergelijken met het origineel en (met back-up) in de game-map zetten inclusief `zipmanifest.user.xml`.
  Onder de motorkap draait de CLI-tool `vendor/fh6synth`.
- **FH6 Handling** (`plugins/fh6_handling.py`): live telemetrie via de officiële Data Out (UDP) met
  tuning-advies, editor voor grip/stuurgevoel per ondergrond (`NatalSurfaceTypes.xml`) en force feedback per
  stuur, en "Inpakken en installeren" van een automap naar `mediapc/Cars` (zoals FTS Zipper). Versleutelde
  game-bestanden (o.a. `gamedbRC.slt`) worden bewust niet ontsleuteld. Test: `python tests/test_fh6_handling.py`.
- **ReShade** (`plugins/reshade.py`): preset-builder met INI-editor en bestandsbeheer.
- **Audio-bibliotheek**: originele en gemodde bestanden naast elkaar bewaren en vergelijken.

### FH6 telemetrie aanzetten

In FH6: Settings → HUD and Gameplay → Data Out = On, IP = de machine waar ModLab draait, poort 5685 (`MODLAB_TELEMETRY_PORT`, 0 = uit). `docker-compose.yaml` zet UDP 5685 open; staat er een firewall op de server, laat UDP 5685 vanaf de game-pc toe.

## Zip-methode 22 (originele game-zips)

De EngineSynth-zips in de `media`-map van FH6 gebruiken zip-methode 22. Dat is geen gewone compressie maar
Forza's eigen versleuteling. ModLab pakt die bewust niet uit en geeft een duidelijke melding. Werkroutes:

1. dezelfde motor uit `mediapc` (mod-versies zijn gewone Deflate-zips; de game geeft `mediapc` voorrang);
2. een bestaande mod-zip als basis;
3. alleen de XML's van de auto plus eigen opnames.

Gewone zip-methodes (Stored, Deflate, Deflate64, BZip2, LZMA, Zstandard) worden wel gelezen (`vendor/fh6synth/ziputil.py`).

## Architectuur

```
/srv/modlab/
├── app.py              # FastAPI: jobs, uploads, plugin-registratie, statische UI
├── plugins/
│   ├── fh6_audio.py        # audio-analyse, review-banks, Freesound, YouTube, automod
│   ├── audio_workbench.py  # stap-voor-stap werkbank (importeren, bouwen, vergelijken)
│   ├── fh6_cars.py         # game-koppeling (SMB/lokaal), autolijst, installeren met back-up
│   ├── fh6_handling.py     # telemetrie + tuning-advies, ondergrond/FFB-editor, auto inpakken
│   └── reshade.py
├── ui/                 # statische frontend (fh6-audio.html is de hoofdpagina voor audio)
├── vendor/fh6synth/    # CLI-tool, in de container gekopieerd naar /app/tools/fh6synth
├── tests/              # rooktest (python tests/smoke_test.py)
├── Dockerfile
├── docker-compose.yaml
└── data/               # runtime (gitignored): modlab.db, uploads/, jobs/, banks/, reshade/, audio-library/
```

## Eerste installatie

```bash
# 1. Secrets
echo 'FREESOUND_API_KEY=jouw_key' > /srv/modlab/.env
chmod 600 /srv/modlab/.env

# 2. ReShade shader-packs (optioneel, voor de effect-lijst)
mkdir -p /srv/modlab/data/reshade/shaders && cd /srv/modlab/data/reshade/shaders
git clone --depth 1 https://github.com/crosire/reshade-shaders
git clone --depth 1 https://github.com/martymcmodding/qUINT quintfx
git clone --depth 1 https://github.com/prod80/prod80-ReShade-Shaders prod80-shaders

# 3. Bouwen & starten
cd /srv/modlab
docker compose up -d --build
docker compose logs --tail 20
```

Optioneel: `MODLAB_GAME_REF=/pad/naar/game` (alleen lezen) als de game-map lokaal gemount is in plaats van via SMB.

## Lokaal draaien zonder Docker

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt   # ffmpeg moet geïnstalleerd zijn
MODLAB_DATA=./data .venv/bin/uvicorn app:app --port 8000
.venv/bin/python tests/smoke_test.py                                   # snelle zelftest
```

## nginx + HTTPS (zonder login, alleen thuisnetwerk)

ModLab heeft zelf geen login. De container luistert op `127.0.0.1:8000`; nginx (of Nginx Proxy Manager) zet hem in je
netwerk. Standaard zonder wachtwoord, maar alleen bereikbaar vanaf je thuisnetwerk: ModLab kan bestanden schrijven,
jobs draaien en via SMB bij de game-pc, dus zet hem nooit zonder login of IP-beperking open op internet.
In Nginx Proxy Manager: Access List met alleen "Allow 192.168.0.0/16" (geen gebruikers) in plaats van een wachtwoord.

Je data (banks, jobs, opnames, instellingen) staat in `./data` naast `docker-compose.yaml` en blijft bij
`git pull` + `docker compose up -d --build` gewoon staan.

Voorbeeld nginx-blok (in `sites-available/modlab`):

```nginx
server {
    listen 443 ssl;
    server_name mods.jouwdomein.nl;
    ssl_certificate /etc/nginx/ssl/modlab.crt;
    ssl_certificate_key /etc/nginx/ssl/modlab.key;
    client_max_body_size 500m;
    # geen login, wel alleen het thuisnetwerk (pas aan aan je eigen netwerk)
    allow 192.168.0.0/16;
    allow 10.0.0.0/8;
    allow 127.0.0.1;
    deny all;
    # wil je hem toch van buitenaf gebruiken: zet dan deze login aan
    # auth_basic "ModLab";
    # auth_basic_user_file /etc/nginx/.htpasswd;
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
# in docker-compose.yaml onder volumes:
volumes:
  - ./data:/data
  - ./ui:/app/ui:ro
```

Dan is `docker compose restart modlab` genoeg.

Nieuwe plugin toevoegen: maak `plugins/<naam>.py` met `ID`, `NAME`, `OPS` en een `register(app, C)` functie, voeg toe aan `app.py` in de import-lijst.

## Licentie

ModLab zelf: MIT. De onderliggende tools en shader-packs hebben hun eigen licenties (Freesound = CC0/CC-BY per sample, ReShade shaders = per repo).
