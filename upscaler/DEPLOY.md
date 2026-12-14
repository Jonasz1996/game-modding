# Uitrol op een AI-server (worker + Ollama)

Wat er op de AI-server (een machine met NVIDIA-GPU) moet komen voor de ModLab-AI-assistent. ModLab zelf kan op een andere machine draaien. In de voorbeelden heet de AI-server `ai-server`: vervang dat door de naam of het IP-adres van jouw machine.

## 1. Ollama (bestaat al)

| Wat | Waarde |
| --- | --- |
| Poort | `11434/tcp`, bereikbaar vanaf de ModLab-server |
| Luisteren | `OLLAMA_HOST=0.0.0.0:11434` (niet alleen 127.0.0.1) |
| Modellen | minstens één chatmodel dat JSON kan, bv. `ollama pull qwen2.5:7b` of `llama3.1:8b` (past in 8 GB VRAM). Kan ook vanuit ModLab: AI-assistent → Beheer → Model downloaden |
| Aanrader | `OLLAMA_KEEP_ALIVE=5m` (ModLab stuurt dit ook per vraag mee). ModLab haalt alleen zijn eigen modellen uit het VRAM, nooit die van andere diensten |
| Context | ModLab vraagt `num_ctx` 8192 per vraag (instelbaar op de pagina) en `think: false` voor denkmodellen |

Geen andere wijziging nodig; ModLab gebruikt alleen `/api/tags`, `/api/ps`, `/api/chat`, `/api/generate`
(uitladen met `keep_alive: 0`) en `/api/pull`.

## 2. ModLab-AI-worker (nieuw, deze map)

Kant-en-klaar zonder build: publieke image `ghcr.io/jbogaert-labs/modlab-ai-worker:<versie>` met `compose.yml`
(zie [PUBLISH.md](PUBLISH.md)); de tabel hieronder is de variant die zelf bouwt.

Container voor GPU-taken: Real-ESRGAN-opschaling (textures) en opnames opschonen (FH6 Audio, vinkje AI-bewerking), beheerbaar vanuit ModLab (status, VRAM vrijgeven, model
kiezen).

| Wat | Waarde |
| --- | --- |
| Map | kopie van `upscaler/` uit de repo, bv. `/srv/modlab-ai-worker` |
| Starten | `docker compose up -d --build` |
| Poort | `7860/tcp`, bereikbaar vanaf de ModLab-server |
| GPU | NVIDIA-driver op de host. **Zonder nvidia-container-toolkit (bv. in een LXC-container):** gebruik `docker compose -f docker-compose.nodriver.yaml up -d --build`; die zet `/dev/nvidia*` en de driver-bibliotheken (`libcuda.so.1`, `libnvidia-ml.so.1`, `libnvidia-ptxjitcompiler.so.1`, `libnvidia-nvvm.so.4` uit `NVIDIA_LIB_DIR`, plus `nvidia-smi`, standaard `/usr/lib/x86_64-linux-gnu`) in de container. Met toolkit: gewone `docker-compose.yaml` |
| Env | `AI_WORKER_GPU=0` (index van de kaart; bij meerdere GPU's kies je hier welke kaart de worker krijgt), `UPSCALE_TILE=512` (lager bij weinig VRAM) |
| Volume | `./models:/models/extra:ro` voor eigen modellen (`.pth`/`.safetensors`); Real-ESRGAN x4plus zit al in de image |
| Controle | `curl http://ai-server:7860/health` → `{"ok": true, "device": "cuda", ...}`; staat er `"device": "cpu"`, dan ziet de container de GPU niet (paden in de compose controleren) |

Vrij VRAM: ModLab start een worker-taak pas als er genoeg vrij is (standaard 2500 MB, instelbaar op de pagina). Houdt
Ollama van een andere dienst het VRAM vast, dan wacht de taak (ModLab laadt nooit andermans modellen uit). Een
`CUDA out of memory` van de worker zet de taak ook terug in de wachtrij.

Endpoints: `GET /health`, `GET /models`, `POST /model {"name": ...}`, `POST /unload`, `POST /upscale` (multipart
`image` + `scale` 2/4 → PNG), `POST /audio/clean` (multipart `audio` wav/flac + `voice` 1/0 + `denoise` 0..1 → WAV). Geen login: alleen op het LAN openzetten, niet via NPM naar buiten.

### Opnames opschonen (nieuw sinds de AI-bewerking in FH6 Audio)

Een al draaiende worker moet **opnieuw gebouwd** worden: `docker compose -f docker-compose.nodriver.yaml up -d --build`
(of de gewone compose met toolkit). De image krijgt `demucs` 4.0.1, `soundfile` en `scipy`; de Demucs-gewichten
(`htdemucs`, ~80 MB) worden tijdens de build gedownload van `dl.fbaipublicfiles.com` en staan daarna in de image.
Controle: `curl http://ai-server:7860/health` geeft `"audio": true`. Zolang dat niet zo is, meldt ModLab
"bouw de AI-worker opnieuw".

- Stemmen eruit: Demucs (`htdemucs`, bronscheiding; alles behalve de stem blijft). Ruis: eigen spectrale filter die
  smalle pieken (motortonen en harmonischen) spaart; gewone spraak-denoisers halen de motor zelf weg en zitten er dus
  bewust niet in.
- VRAM: Demucs gebruikt ~1-2 GB tijdens een opname van een paar seconden; Real-ESRGAN wordt eerst uitgeladen.
- Niet inbegrepen: "upscalen" (audio-superresolutie zoals AudioSR) is te zwaar voor de gedeelde 8 GB en ongetest;
  muziek onder een opname kan Demucs niet betrouwbaar van de motor scheiden.

## 3. ModLab instellen

In `/srv/modlab/.env` (optioneel, alles kan ook op de pagina `/ai.html`):

```
MODLAB_OLLAMA_URL=http://ai-server:11434
MODLAB_AI_WORKER_URL=http://ai-server:7860
# alleen als de worker met AI_WORKER_TOKEN draait: dezelfde waarde
# MODLAB_AI_WORKER_TOKEN=...
# aanbevolen: eigen sleutel voor het versleutelen van de cloud-API-sleutel
# maak er een met: python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
MODLAB_SECRET_KEY=...
TZ=Europe/Brussels
```

Daarna `git pull && docker compose up -d --build`. Zet je `MODLAB_SECRET_KEY` later pas, vul de cloud-sleutel dan
opnieuw in (de oude was met `data/ai/secret.key` versleuteld).

## 4. Firewall / netwerk

- ModLab-server → AI-server: `11434/tcp` (Ollama) en `7860/tcp` (worker).
- Cloud-provider (optioneel): ModLab-server → `api.anthropic.com` of `api.openai.com` (443).
- Niets van de AI-server naar internet openzetten.

## Gedrag als de AI-server uit staat (gamen)

Ollama-taken van ModLab wachten als er een model van een andere dienst in het VRAM zit (8 GB = één model), zodat
ModLab dat model niet verdringt; met de instelling "Andere diensten mogen verdrongen worden" kan dat toch.

GPU-venster: standaard "Altijd". Deel je de GPU met andere diensten, kies dan "Minuten van elk uur" met bv.
`15-20,35-45`, zodat elke dienst zijn eigen minuten heeft.

ModLab controleert met een korte timeout (1,5 s, 10 s gecachet) en toont "AI niet bereikbaar". Taken kun je in de
wachtrij zetten: ze starten vanzelf zodra de AI-server terug is en het GPU-venster open is (of met "Nu uitvoeren").
