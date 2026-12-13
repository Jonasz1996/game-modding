"""UI-test 'Opname zoeken' (FH6 Audio stap 03): start ModLab met lege testdata en draait tests/ui_recsearch.js met
Playwright (Node). YouTube zelf wordt in de test nagebootst (geen internet nodig).

    python tests/test_ui_recsearch.py

Wordt overgeslagen (exit 0) als node of het Node-pakket playwright ontbreekt.
"""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if not shutil.which("node") or subprocess.run(["node", "-e", "require('playwright')"], capture_output=True).returncode:
    print("OVERGESLAGEN: node + playwright niet gevonden")
    sys.exit(0)
TMP = Path(tempfile.mkdtemp(prefix="modlab_uirs_"))
SR = 48000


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


# testopname: 8 s stationair, sweep omhoog, kort vol gas, sweep omlaag, 6 s stationair (8 cilinders)
curve = np.concatenate([np.full(8 * SR, 800.0), np.geomspace(800, 6500, 4 * SR), np.full(SR // 2, 6500.0),
                        np.geomspace(6500, 1200, 3 * SR), np.geomspace(1200, 800, SR // 2), np.full(6 * SR, 800.0)])
x = engine_like(curve, 8, var=0.08)
x = 0.5 * x / np.max(np.abs(x))
def write_wav(path, x):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((x * 32767).astype("<i2").tobytes())


wav = TMP / "motor.wav"
write_wav(wav, x)
# R5-9: volgas-opname van een turbomotor (pas vanaf ~3700 rpm) en een rustige optrekker 1000->3600 rpm
f_ = lambda v, sec: np.full(int(sec * SR), float(v))  # noqa: E731
g_ = lambda a, b, sec: np.geomspace(a, b, int(sec * SR))  # noqa: E731
wavs = {}
for nm, cv, seed in (("turbo", np.concatenate([f_(750, 6), g_(750, 3700, 0.3), g_(3700, 6600, 3), f_(6600, .3), g_(6600, 1500, 3),
                                                g_(1500, 750, .5), f_(750, 5)]), 1),
                     ("gentle", np.concatenate([f_(750, 5), g_(750, 1000, .5), g_(1000, 3600, 8), f_(3600, 1), g_(3600, 1200, 4),
                                                 g_(1200, 750, .5), f_(750, 5)]), 2)):
    y = engine_like(cv, 8, seed=seed, var=0.08)
    wavs[nm] = TMP / f"{nm}.wav"
    write_wav(wavs[nm], 0.5 * y / np.max(np.abs(y)))
# R6-3: lange opname (5 x het patroon van motor.wav, 110 s): vanaf 90 s eerst een snelle, voorlopige score
xl = engine_like(np.concatenate([curve] * 5), 8, seed=4, var=0.08)
wavs["long"] = TMP / "lang.wav"
write_wav(wavs["long"], 0.5 * xl / np.max(np.abs(xl)))
# autolijst met de C63 als biturbo (zoals na 'Scan autolijst')
(TMP / "data" / "cars").mkdir(parents=True, exist_ok=True)
(TMP / "data" / "cars" / "index.json").write_text('{"cars": [{"code": "MER_C63AMGCoupe_16", "aspiration": "biturbo", "layout": "V8", "fuel": "G"}, '
                                                    # R8-1: oude scan: auto-xml zegt compressor, de bank biturbo
                                                    '{"code": "TOY_SupraRZHE_98", "aspiration": "compressor", "layout": "I6", "fuel": "G", '
                                                    '"Exhaust_Stock": "G_I6TTM_JDM_Sport_2_Exh"}]}')
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
env = {**os.environ, "MODLAB_DATA": str(TMP / "data"), "MODLAB_TOOL": str(ROOT / "vendor" / "fh6synth")}
srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--port", str(port)], cwd=ROOT, env=env,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    url = f"http://127.0.0.1:{port}"
    for _ in range(60):
        try:
            urllib.request.urlopen(url + "/api/workbench/session", timeout=2)
            break
        except OSError:
            time.sleep(0.5)
    r = subprocess.run(["node", str(ROOT / "tests" / "ui_recsearch.js")], env={**os.environ, "MODLAB_URL": url, "WAV": str(wav),
                                                                            "WAV_TURBO": str(wavs["turbo"]), "WAV_GENTLE": str(wavs["gentle"]),
                                                                            "WAV_LONG": str(wavs["long"])})
    sys.exit(r.returncode)
finally:
    srv.terminate()
    srv.wait(10)
