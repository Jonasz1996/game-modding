"""Standaardinstelling van de toerentalherkenning (testronde 4) en de keuze 'snel gas geven' (method blip).

    python tests/test_rpm_default.py

Standaard: eerst een ronde zonder dechirp met vensters van 5 cycli (schaal), daarna 1 verfijningsronde met dechirp
binnen +-0,4 octaaf (bank van 292 RST-tests: 86,3 % binnen 3 % tegen 78,2 % voor de vorige afstelling). De vorige
afstelling (dechirp 2, vensters van 4 cycli) blijft kiesbaar als 'Nieuw, snel gas geven (tikken)'."""
import inspect
import os
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "vendor" / "fh6synth"
TMP = Path(tempfile.mkdtemp(prefix="modlab_rpm_"))
os.environ["MODLAB_DATA"] = str(TMP / "data")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TOOL))

from fastapi.testclient import TestClient  # noqa: E402

import app as modlab  # noqa: E402
import rpmtrack  # noqa: E402

client = TestClient(modlab.app)
SR = 48000
fails = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FOUT ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        fails.append(name)


def engine_like(rpm_curve, cyl, seed=1, var=0.05):
    rng = np.random.default_rng(seed)
    phase = np.cumsum(np.asarray(rpm_curve) / 60.0 / SR) * 360.0
    ev = np.floor(phase / (720.0 / cyl))
    idx = np.nonzero(np.diff(ev) > 0)[0] + 1
    amps = 1 + var * rng.standard_normal(cyl)
    t = np.arange(int(0.04 * SR)) / SR
    base = sum(a * np.sin(2 * np.pi * f * t) * np.exp(-d * t) for f, d, a in
               ((110, 30, 1.0), (240, 60, 0.6), (520, 120, 0.35), (1300, 300, 0.2), (2600, 600, 0.1)))
    out = np.zeros(len(rpm_curve) + len(t))
    for i in idx:
        out[i:i + len(t)] += amps[int(ev[i]) % cyl] * base
    return out[:len(rpm_curve)] + 0.01 * rng.standard_normal(len(rpm_curve))


def ok3(c, truth):
    tr = np.interp(c["times"], np.arange(len(truth)) / SR, truth)
    return float(np.mean(np.abs(1200 * np.log2(c["rpms"] / tr)) < 51))


seg = lambda r0, r1, sec, p=1.0: r0 + (r1 - r0) * np.linspace(0, 1, int(sec * SR), endpoint=False) ** p  # noqa: E731
sig = inspect.signature(rpmtrack.curve2).parameters
check("standaard: dechirp 0 en 1 verfijningsronde (vensters 4 cycli, band 0,4 oct)",
      sig["dechirp"].default == 0 and sig["refine"].default == 1 and sig["refine_B"].default == 4.0 and sig["band"].default == 0.4)
truth = np.concatenate([np.full(3 * SR, 850.0), seg(850, 6500, 4, 1.3), seg(6500, 900, 5, 0.6), np.full(3 * SR, 850.0)])
x = engine_like(truth, 6)
c = rpmtrack.curve2(x, 6, "petrol")
c_same = rpmtrack.curve2(x, 6, "petrol", dechirp=0, refine=1, refine_B=4.0, B=5.0)
check("standaard = vensters van 5 cycli zonder dechirp + verfijning", np.allclose(c["rpms"], c_same["rpms"]))
check("standaard: idle-sweep-terugval binnen 3 % (>= 90 %)", ok3(c, truth) >= 0.9, f"{100 * ok3(c, truth):.0f} %")
blip = np.concatenate([np.full(SR, 800.0), seg(800, 5500, 0.45), seg(5500, 800, 1.3, 0.5), np.full(SR, 800.0)])
xb = engine_like(blip, 4, seed=2, var=0.15)
cb = rpmtrack.curve2(xb, 4, "petrol", dechirp=2, refine=0, B=4.0)
check("snel gas geven (vorige afstelling): korte tik binnen 3 % (>= 80 %)", ok3(cb, blip) >= 0.8, f"{100 * ok3(cb, blip):.0f} %")

src = modlab.C.UPLOAD / "blip.wav"
src.parent.mkdir(parents=True, exist_ok=True)
with wave.open(str(src), "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
    w.writeframes((0.5 * xb / np.max(np.abs(xb)) * 32767).astype("<i2").tobytes())
r = client.get("/api/audio/rpm-curve", params={"path": str(src), "cyl": 4, "method": "blip"})
check("API: method=blip geeft de curve van 'snel gas geven'", r.status_code == 200 and r.json()["method"] == "blip", r.text[:200])
rn = client.get("/api/audio/rpm-curve", params={"path": str(src), "cyl": 4, "method": "new"})
check("API: method=new is de standaard (andere curve dan blip op deze tik)", rn.status_code == 200 and rn.json()["method"] == "new"
      and rn.json()["rpms"] != r.json()["rpms"])
check("API: onbekende methode -> 400", client.get("/api/audio/rpm-curve", params={"path": str(src), "cyl": 4, "method": "x"}).status_code == 400)
ra = client.post("/api/audio/analyze-region", json={"path": str(src), "start": 1.45, "end": 2.75, "cyl": 4, "method": "blip"})
check("analyse van een stuk met method=blip (cycli langs de curve)", ra.status_code == 200 and ra.json()["granules"] >= 10
      and ra.json()["method"] == "blip", ra.text[:300])
rs = client.post("/api/recsearch/score", json={"path": str(src), "cyl": 4, "method": "blip"})
check("score na download werkt ook met method=blip", rs.status_code == 200 and "Acc" in rs.json()["roles"], rs.text[:200])

print()
print("ALLES OK" if not fails else f"{len(fails)} FOUT(EN): " + ", ".join(fails))
sys.exit(1 if fails else 0)
