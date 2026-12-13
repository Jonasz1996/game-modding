# ModLab

Universele webinterface voor modding-tools. Draait in Docker, achter Nginx Proxy Manager met Authentik als login.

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

## Achter Nginx Proxy Manager + Authentik (geen eigen login)

ModLab heeft zelf geen login en heeft er ook geen nodig: Nginx Proxy Manager (NPM) met Authentik regelt de login
voor toegang van buitenaf. De container luistert op poort 8000 op alle netwerkkaarten, zodat NPM er vanaf een andere
CT of VM bij kan.

Proxy Host in NPM:

- Forward Hostname/IP: het IP-adres van de CT of machine waar ModLab draait, poort `8000`, schema `http`;
- SSL: Let's Encrypt-certificaat, Force SSL aan;
- Authentik koppel je zoals bij je andere diensten (forward auth via de outpost, tabblad Advanced);
- in datzelfde tabblad Advanced, voor lange bouw-jobs en het afspelen van audio:

```nginx
proxy_read_timeout 3600s;
proxy_buffering off;
```

Uploads tot 2 GB werken met de standaardinstelling van NPM (`client_max_body_size 2000m`). Zet poort 8000 niet
rechtstreeks open in je router: van buitenaf loopt alles via NPM en Authentik.

## Bijwerken (data blijft staan)

Je data (banks, jobs, opnames, instellingen, `modlab.db`) staat in `./data` naast `docker-compose.yaml`. Die map
staat niet in git en blijft bij bijwerken gewoon staan:

```bash
cd /srv/modlab
git fetch origin && git checkout main && git pull
docker compose up -d --build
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
