# ModLab-AI-worker (AI-opschaling, aparte GPU-container)

Optionele service voor de **AI-assistent** en **FH6 Textures** in ModLab, bedoeld voor een AI-server met NVIDIA-GPU (zie
[DEPLOY.md](DEPLOY.md)). ModLab zelf draait zonder GPU en schaalt met Lanczos; met deze
container erbij kan het ook met Real-ESRGAN.

**Status: voorbereid, nog niet getest.** Test eerst met één texture.

## Starten

Op een host met een NVIDIA-GPU, NVIDIA-driver en `nvidia-container-toolkit`:

```
cd upscaler
docker compose up -d --build
curl http://localhost:7860/health
```

Zet daarna in ModLab op de pagina *AI-assistent → Beheer* het worker-adres `http://<host>:7860` (of
`MODLAB_AI_WORKER_URL`). FH6 Textures gebruikt die worker automatisch; een eigen adres bij *FH6 Textures →
AI-opschaling* of `MODLAB_UPSCALE_URL` gaat voor.

## Contract

| Aanroep | Wat |
| --- | --- |
| `GET /health` | 200 met `{"ok": true, "model": ..., "device": "cuda"}` |
| `GET /models` | modellen in `/models` (ook `/models/extra`, volume) en het huidige |
| `POST /model` | `{"name": "extra/<bestand>.pth"}`: ander model, wordt bij de volgende taak geladen |
| `POST /unload` | model uit het videogeheugen (VRAM vrij voor gamen of Ollama) |
| `POST /upscale` | multipart `image` (PNG, RGB) + `scale` (2 of 4) → PNG van precies `scale` keer de grootte |

ModLab stuurt alleen RGB; de alfa en normal maps schaalt ModLab zelf met Lanczos. Een ander model (bv. een
texture-specifiek ESRGAN-model) kan via `UPSCALE_MODEL=/models/<bestand>.pth`, zolang spandrel het kent.
