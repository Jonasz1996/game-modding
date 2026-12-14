"""Test van de AI-worker-opschoning (upscaler/audio_clean.py) zonder GPU of Demucs-model.

Bronscheiding wordt nagebootst: de nep-scheider weet welk deel 'stem' is. Getest wordt wat ModLab
belooft: motorgeluid blijft (grondtoon en harmonischen), stem en ruis gaan eruit, vorm en lengte blijven."""
import re
import sys
from pathlib import Path

def _skip_if_missing(mods, pip_names):
    """Ontbreken afhankelijkheden (bv. buiten de juiste container), dan overslaan met een duidelijke melding."""
    import importlib.util
    missing = [pip_names.get(m, m) for m in mods if importlib.util.find_spec(m) is None]
    if missing:
        print(f"OVERGESLAGEN {Path(__file__).name}: ontbrekende afhankelijkheden: {', '.join(missing)}\n"
              f"  installeer met: pip install {' '.join(missing)}  (of draai de test in de ModLab-image)")
        sys.exit(0)


_skip_if_missing(["numpy", "scipy", "soundfile", "fastapi", "httpx", "multipart"], {"multipart": "python-multipart"})

import numpy as np  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "upscaler"))
import audio_clean as AC  # noqa: E402

fails = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FOUT ") + name + ("" if cond else f"  {extra}"))
    if not cond:
        fails.append(name)


def band(x, sr, f, w=8):
    s = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    fr = np.fft.rfftfreq(len(x), 1 / sr)
    return float(s[(fr > f - w) & (fr < f + w)].max())


sr = 44100
t = np.arange(sr * 4) / sr
rng = np.random.default_rng(1)
# motor: toerental-sweep 1500 -> 6000 rpm, V10 = 5e orde -> 125..500 Hz, met harmonischen
rpm = np.linspace(1500, 6000, t.size)
ph = 2 * np.pi * np.cumsum(rpm / 60 * 5) / sr
engine = 0.3 * np.sin(ph) + 0.15 * np.sin(2 * ph) + 0.08 * np.sin(3 * ph)
idle = 0.3 * np.sin(2 * np.pi * 90 * t) + 0.1 * np.sin(2 * np.pi * 180 * t)
noise = 0.05 * rng.standard_normal(t.size)
voice = 0.2 * np.sin(2 * np.pi * 440 * t) * (np.sin(2 * np.pi * 3 * t) > 0)

# 1. ruisfilter spaart de motor
out = AC.spectral_gate((idle + noise).astype(np.float32), sr, 0.5)
check("ruis: 90 Hz grondtoon blijft (>85%)", band(out, sr, 90) > 0.85 * band(idle + noise, sr, 90))
check("ruis: ruis duidelijk lager", np.std(out - idle) < 0.7 * np.std(noise), np.std(out - idle))
sw = AC.spectral_gate((engine + noise).astype(np.float32), sr, 0.5)
corr = float(np.corrcoef(sw, engine)[0, 1])
check("ruis: sweep blijft (correlatie > 0,98)", corr > 0.98, corr)
check("ruis: sterkte 0 = vrijwel onveranderd",
      np.max(np.abs(AC.spectral_gate((idle + noise).astype(np.float32), sr, 0.0) - (idle + noise))) < 0.05)


# 2. stem eruit via (nep-)scheider
class FakeSep:
    def __init__(self, v):
        self.v = v
        self.calls = 0

    def __call__(self, st):
        self.calls += 1
        v = np.stack([self.v, self.v])[:, :st.shape[1]]
        return {"vocals": v, "other": st - v, "drums": np.zeros_like(st), "bass": np.zeros_like(st)}


mix = (idle + voice).astype(np.float32)  # stationair: 440 Hz is dan alleen stem
sep = FakeSep(voice.astype(np.float32))
y, steps = AC.clean(mix, sr, voice=True, denoise=0, separator=sep)
check("stem: mono blijft mono, zelfde lengte", y.shape == mix.shape and y.dtype == np.float32, y.shape)
check("stem: 440 Hz weg", band(y, sr, 440, 3) < 0.05 * band(mix, sr, 440, 3))
check("stem: motor blijft", float(np.corrcoef(y, idle)[0, 1]) > 0.99)
check("stem: stap gemeld met aandeel", any("stemmen verwijderd" in s for s in steps), steps)

mix = (engine + voice).astype(np.float32)
st = np.stack([mix, mix], 1)
y2, steps2 = AC.clean(st, sr, voice=True, denoise=0.5, separator=FakeSep(voice.astype(np.float32)))
check("stereo: vorm blijft (n, 2)", y2.shape == st.shape)
check("stereo: beide stappen", len(steps2) >= 2, steps2)
check("piek begrensd onder 1", float(np.max(np.abs(y2))) <= 0.99 + 1e-6)

# 3. andere samplerate (48 kHz) gaat via 44,1 kHz voor de scheider en komt terug op 48 kHz
sr48 = 48000
t48 = np.arange(sr48 * 2) / sr48
m48 = (0.3 * np.sin(2 * np.pi * 100 * t48)).astype(np.float32)
seen = {}


def sep48(x):
    seen["n"] = x.shape[1]
    return {"vocals": np.zeros_like(x), "other": x}


y3, _ = AC.clean(m48, sr48, voice=True, denoise=0, separator=sep48)
check("48 kHz: scheider krijgt 44,1 kHz", abs(seen["n"] - 2 * 44100) <= 2, seen)
check("48 kHz: zelfde lengte terug", y3.shape == m48.shape)
check("48 kHz: inhoud blijft", float(np.corrcoef(y3, m48)[0, 1]) > 0.99)

# 4. fouten
for name, kw in (("te kort", dict(audio=np.zeros(1000, np.float32), sr=sr, voice=False, denoise=0.5)),
                 ("stem zonder scheider", dict(audio=mix, sr=sr, voice=True, denoise=0, separator=None))):
    try:
        AC.clean(**kw)
        check(f"fout: {name}", False)
    except ValueError:
        check(f"fout: {name}", True)

# 5. worker-endpoint /audio/clean (torch en spandrel nagebootst: geen GPU nodig)
import io  # noqa: E402
import json  # noqa: E402
import types  # noqa: E402

import soundfile as sf  # noqa: E402

torch = types.ModuleType("torch")
torch.inference_mode = lambda: (lambda f: f)
torch.cuda = types.SimpleNamespace(is_available=lambda: False, OutOfMemoryError=type("OOM", (RuntimeError,), {}),
                                   empty_cache=lambda: None)
sp = types.ModuleType("spandrel")
sp.ModelLoader = object
sys.modules.setdefault("torch", torch)
sys.modules.setdefault("spandrel", sp)
import app as W  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

W._demucs = FakeSep(np.zeros(sr * 4, np.float32))
W._demucs.model = None
wc = TestClient(W.app)
b = io.BytesIO()
sf.write(b, np.stack([mix, mix], 1), sr, subtype="PCM_16", format="WAV")
r = wc.post("/audio/clean", files={"audio": ("a.wav", b.getvalue(), "audio/wav")}, data={"voice": "1", "denoise": "0.5"})
check("worker: 200 + WAV", r.status_code == 200 and r.content[:4] == b"RIFF", r.text[:200])
d, sr2 = sf.read(io.BytesIO(r.content))
check("worker: zelfde samplerate, lengte en kanalen", sr2 == sr and d.shape == (mix.size, 2), d.shape)
check("worker: stappen in X-Steps", len(json.loads(r.headers["X-Steps"])) >= 2, r.headers.get("X-Steps"))
check("worker: scheider gebruikt", W._demucs.calls == 1)
r = wc.post("/audio/clean", files={"audio": ("a.wav", b.getvalue(), "audio/wav")}, data={"voice": "0", "denoise": "0.3"})
check("worker: zonder stem geen scheider", r.status_code == 200 and W._demucs.calls == 1)
check("worker: geen audio -> 400", wc.post("/audio/clean", files={"audio": ("a.wav", b"nope", "audio/wav")}).status_code == 400)
check("worker: denoise > 1 -> 400", wc.post("/audio/clean", files={"audio": ("a.wav", b.getvalue(), "audio/wav")},
                                           data={"denoise": "3"}).status_code == 400)
h = wc.get("/health").json()
check("worker: health meldt audio-onderdelen", "audio" in h and "audio_loaded" in h, h)
check("worker: versie en sleutelstatus in health", "version" in h and h["auth"] is False, h)
W.TOKEN = "geheim123"
check("sleutel: /health blijft open", wc.get("/health").status_code == 200)
check("sleutel: zonder sleutel 401", wc.get("/models").status_code == 401)
check("sleutel: verkeerde sleutel 401", wc.get("/models", headers={"Authorization": "Bearer fout"}).status_code == 401)
check("sleutel: juiste sleutel ok", wc.post("/audio/clean", headers={"Authorization": "Bearer geheim123"},
      files={"audio": ("a.wav", b.getvalue(), "audio/wav")}, data={"voice": "0", "denoise": "0.3"}).status_code == 200)
check("sleutel: niet in foutmelding", "geheim123" not in wc.get("/models").text)
W.TOKEN = ""
import os  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plugins import ai_core  # noqa: E402
os.environ.pop("MODLAB_AI_WORKER_TOKEN", None)
check("ModLab: zonder sleutel geen header", ai_core.worker_headers() == {})
os.environ["MODLAB_AI_WORKER_TOKEN"] = " abc "
check("ModLab: sleutel als Bearer-header", ai_core.worker_headers() == {"Authorization": "Bearer abc"})
os.environ.pop("MODLAB_AI_WORKER_TOKEN")
txt = "".join((Path(__file__).resolve().parents[1] / "upscaler" / f).read_text() for f in ("compose.yml", "Dockerfile"))
check("publieke compose/Dockerfile: geen interne IP's of latest-tag",
      not re.search(r"192\.168|10\.\d+\.\d+\.\d+|\.151|:latest", txt) and "modlab-ai-worker:${WORKER_VERSION:-1.0.0}" in txt)

print()
print("ALLES OK" if not fails else f"{len(fails)} FOUT(EN): {fails}")
sys.exit(1 if fails else 0)
