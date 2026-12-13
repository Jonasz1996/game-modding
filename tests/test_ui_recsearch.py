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
wav = TMP / "motor.wav"
with wave.open(str(wav), "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
    w.writeframes((x * 32767).astype("<i2").tobytes())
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
    r = subprocess.run(["node", str(ROOT / "tests" / "ui_recsearch.js")], env={**os.environ, "MODLAB_URL": url, "WAV": str(wav)})
    sys.exit(r.returncode)
finally:
    srv.terminate()
    srv.wait(10)
