"""ModLab-upscaler: kleine AI-opschaal-service voor een aparte container met NVIDIA-GPU.

Contract met ModLab (plugins/fh6_textures.py):
  GET  /health                       -> 200 {"ok": true, "model": ..., "device": ...}
  POST /upscale  (multipart)         -> PNG
       image: PNG (RGB; ModLab schaalt alfa zelf)
       scale: 2 of 4
Het model (standaard Real-ESRGAN x4plus) wordt met spandrel geladen; bij scale 2 wordt het x4-resultaat met Lanczos
gehalveerd. Grote texturen gaan in tegels door de GPU zodat 8-12 GB VRAM genoeg is.
NIET GETEST in deze vorm: eerst proberen met één texture.
"""
from __future__ import annotations

import io
import os

import numpy as np
import torch
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from PIL import Image
from spandrel import ModelLoader

MODEL_PATH = os.environ.get("UPSCALE_MODEL", "/models/RealESRGAN_x4plus.pth")
TILE = int(os.environ.get("UPSCALE_TILE", "512"))
PAD = 16
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"

app = FastAPI(title="ModLab upscaler")
_model = None


def model():
    global _model
    if _model is None:
        m = ModelLoader().load_from_file(MODEL_PATH)
        m = m.to(DEVICE).eval()
        if DEVICE == "cuda" and m.supports_half:
            m = m.half()
        _model = m
    return _model


@torch.inference_mode()
def run(img: Image.Image) -> Image.Image:
    m = model()
    s = m.scale
    a = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
    x = torch.from_numpy(a).permute(2, 0, 1).unsqueeze(0).to(DEVICE)
    if next(m.model.parameters()).dtype == torch.float16:
        x = x.half()
    _, _, h, w = x.shape
    out = torch.zeros((1, 3, h * s, w * s), dtype=x.dtype, device=DEVICE)
    for y0 in range(0, h, TILE):
        for x0 in range(0, w, TILE):
            y1, x1 = min(y0 + TILE, h), min(x0 + TILE, w)
            ya, xa = max(y0 - PAD, 0), max(x0 - PAD, 0)
            yb, xb = min(y1 + PAD, h), min(x1 + PAD, w)
            r = m(x[:, :, ya:yb, xa:xb])
            out[:, :, y0 * s:y1 * s, x0 * s:x1 * s] = r[:, :, (y0 - ya) * s:(y0 - ya + y1 - y0) * s,
                                                        (x0 - xa) * s:(x0 - xa + x1 - x0) * s]
    o = out.squeeze(0).float().clamp(0, 1).permute(1, 2, 0).cpu().numpy()
    return Image.fromarray((o * 255 + 0.5).astype(np.uint8), "RGB")


@app.get("/health")
def health():
    ok = os.path.isfile(MODEL_PATH)
    return {"ok": ok, "model": os.path.basename(MODEL_PATH), "device": DEVICE,
            "gpu": torch.cuda.get_device_name(0) if DEVICE == "cuda" else None}


@app.post("/upscale")
async def upscale(image: UploadFile = File(...), scale: int = Form(2)):
    if scale not in (2, 4):
        raise HTTPException(400, "scale moet 2 of 4 zijn")
    try:
        img = Image.open(io.BytesIO(await image.read()))
        img.load()
    except Exception:
        raise HTTPException(400, "geen geldige afbeelding")
    if max(img.size) > 2048:
        raise HTTPException(400, "maximaal 2048 px per zijde aan de invoer")
    out = run(img)
    want = (img.width * scale, img.height * scale)
    if out.size != want:
        out = out.resize(want, Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return Response(buf.getvalue(), media_type="image/png")
