# ModLab-AI-worker: AI-opschaling van texturen (Real-ESRGAN) en opschonen van opnames (Demucs + ruisonderdrukking).
# Publieke image: ghcr.io/jonasz1996/modlab-ai-worker:<versie> (zie PUBLISH.md). Geen geheimen of adressen in de image:
# alles via env-variabelen (zie compose.yml).
FROM pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime
ARG VERSION=dev
LABEL org.opencontainers.image.title="modlab-ai-worker" \
      org.opencontainers.image.description="ModLab AI worker: Real-ESRGAN texture upscaling and engine-recording cleanup (Demucs) on an NVIDIA GPU" \
      org.opencontainers.image.source="https://github.com/Jonasz1996/game-modding" \
      org.opencontainers.image.version="${VERSION}"
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 TORCH_HOME=/models/torch \
    WORKER_VERSION=${VERSION} WORKER_PORT=7860 UPSCALE_TILE=512 AI_WORKER_TOKEN=""
# torch/torchaudio uit de image vastzetten, zodat demucs geen andere torch-versie binnenhaalt
RUN pip freeze | grep -iE '^(torch|torchaudio|torchvision)==' > /tmp/pin.txt && \
    pip install -c /tmp/pin.txt fastapi==0.115.6 "uvicorn[standard]==0.34.0" python-multipart==0.0.20 pillow==11.0.0 \
        spandrel==0.4.0 demucs==4.0.1 soundfile==0.12.1 scipy==1.14.1
ADD https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth /models/RealESRGAN_x4plus.pth
# Demucs-gewichten (htdemucs, ~80 MB) al bij het bouwen ophalen: de worker hoeft daarna niet online
RUN python -c "from demucs.pretrained import get_model; get_model('htdemucs')"
WORKDIR /app
COPY app.py audio_clean.py ./
EXPOSE 7860
HEALTHCHECK --interval=60s --timeout=5s --start-period=60s \
  CMD python -c "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('WORKER_PORT','7860'),timeout=4)" || exit 1
CMD ["sh", "-c", "exec uvicorn app:app --host 0.0.0.0 --port ${WORKER_PORT:-7860}"]
