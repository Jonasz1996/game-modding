# ModLab-AI-worker als publieke image

Image: `ghcr.io/jbogaert-labs/modlab-ai-worker:<versie>` (eerste versie `1.0.0`; altijd een vaste tag, nooit `latest`).
Draaien zonder build: [`compose.yml`](compose.yml). Geen geheimen, interne adressen of hostnamen in image of compose;
alles via env-variabelen met neutrale standaardwaarden (zie de kop van `compose.yml`).

## Publiceren (eenmalig per versie)

Dit project heeft geen GitHub Actions, dus publiceren gebeurt met de hand op een machine met Docker en internet. Een
GPU is niet nodig om te bouwen, en de lopende worker wordt niet geraakt.

1. Maak een GitHub-token (classic) met de rechten `write:packages` en `read:packages`:
   GitHub → Settings → Developer settings → Personal access tokens.
2. Voer dit uit in de map `upscaler/` van de repo:
   ```
   GHCR_USER=<je GitHub-gebruiker> GHCR_TOKEN=<token> ./publish.sh 1.0.0
   ```
   Het script bouwt de image, logt in op ghcr.io, pusht de vaste tag en toont de digest.
3. De eerste keer is het pakket privé. Ga naar GitHub → de organisatie → Packages → `modlab-ai-worker` →
   Package settings → Change visibility → **Public**. Via het label `org.opencontainers.image.source` hangt het pakket
   al aan deze repo.
4. Controleer zonder inloggen met `docker pull ghcr.io/jbogaert-labs/modlab-ai-worker:1.0.0`.

Een nieuwe versie maak je met `./publish.sh 1.0.1`. Pas daarna de standaardwaarde van `WORKER_VERSION` in `compose.yml` aan.

## Draaien

```
mkdir -p models && docker compose -f compose.yml up -d
curl http://<host>:7860/health
```

`/health` geeft `version`, `device` (`cuda` = GPU gezien), `audio` (opschonen beschikbaar) en `auth` (sleutel aan).
Staat er `"device": "cpu"`, dan ziet de container de GPU niet: controleer `NVIDIA_LIB_DIR` en `/dev/nvidia*`.

Sleutel: zet `AI_WORKER_TOKEN` op de worker en dezelfde waarde als `MODLAB_AI_WORKER_TOKEN` in ModLab. Alleen `/health`
blijft dan zonder sleutel bereikbaar. Zet de worker liever niet open naar het internet, ook niet met een sleutel.

De worker gebruikt zelf geen Ollama: ModLab praat met Ollama en met de worker apart. Daarom staat er geen `OLLAMA_URL`
in deze compose.

| Env | Standaard | Wat |
| --- | --- | --- |
| `WORKER_VERSION` | `1.0.0` | image-tag |
| `WORKER_PORT` | `7860` | poort (host en container) |
| `AI_WORKER_TOKEN` | leeg | sleutel, leeg = geen |
| `AI_WORKER_GPU` | `0` | `CUDA_VISIBLE_DEVICES` |
| `NVIDIA_DEVICE` | `/dev/nvidia0` | GPU-apparaat van de host |
| `NVIDIA_LIB_DIR` | `/usr/lib/x86_64-linux-gnu` | driver-bibliotheken van de host |
| `NVIDIA_SMI` | `/usr/bin/nvidia-smi` | nvidia-smi van de host |
| `MODELS_DIR` | `./models` | eigen modellen (alleen-lezen) |
| `UPSCALE_TILE` | `512` | tegelgrootte bij opschalen |
