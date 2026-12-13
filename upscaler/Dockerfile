# ModLab-AI-worker: AI-opschaling van texturen (Real-ESRGAN) en opschonen van opnames (Demucs + ruisonderdrukking).
# Draait op de AI-box (CT 151) met NVIDIA-GPU; zie CT151.md (ook zonder nvidia-container-toolkit).
FROM pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 TORCH_HOME=/models/torch
# torch/torchaudio uit de image vastzetten, zodat demucs geen andere torch-versie binnenhaalt
RUN pip freeze | grep -iE '^(torch|torchaudio|torchvision)==' > /tmp/pin.txt && \
    pip install -c /tmp/pin.txt fastapi "uvicorn[standard]" python-multipart pillow spandrel \
        demucs==4.0.1 soundfile scipy
ADD https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth /models/RealESRGAN_x4plus.pth
# Demucs-gewichten (htdemucs, ~80 MB) al bij het bouwen ophalen: de worker hoeft daarna niet online
RUN python -c "from demucs.pretrained import get_model; get_model('htdemucs')"
WORKDIR /app
COPY app.py audio_clean.py ./
EXPOSE 7860
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "7860"]
