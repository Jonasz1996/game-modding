# ModLab-upscaler (AI-opschaling, aparte GPU-container)

Optionele service voor **FH6 Textures** in ModLab. ModLab zelf draait zonder GPU en schaalt met Lanczos; met deze
container erbij kan het ook met Real-ESRGAN.

**Status: voorbereid, nog niet getest.** Test eerst met één texture.

## Starten

Op een host met een NVIDIA-GPU, NVIDIA-driver en `nvidia-container-toolkit`:

```
cd upscaler
docker compose up -d --build
curl http://localhost:7860/health
```

Zet daarna in ModLab bij *FH6 Textures → AI-opschaling* het adres `http://<host>:7860`, of geef ModLab de
omgevingsvariabele `MODLAB_UPSCALE_URL`.

## Contract

| Aanroep | Wat |
| --- | --- |
| `GET /health` | 200 met `{"ok": true, "model": ..., "device": "cuda"}` |
| `POST /upscale` | multipart `image` (PNG, RGB) + `scale` (2 of 4) → PNG van precies `scale` keer de grootte |

ModLab stuurt alleen RGB; de alfa en normal maps schaalt ModLab zelf met Lanczos. Een ander model (bv. een
texture-specifiek ESRGAN-model) kan via `UPSCALE_MODEL=/models/<bestand>.pth`, zolang spandrel het kent.
