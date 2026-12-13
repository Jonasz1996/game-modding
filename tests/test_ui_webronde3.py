"""UI-test webronde 3 (audio-pagina's): start ModLab met testdata en draait tests/ui_webronde3.js met Playwright (Node).

    python tests/test_ui_webronde3.py

Punt 5  Motorgeluid-werkbank: banken met alleen XML apart, dubbele banken opruimen.
Punt 6  Geluid per auto: mods in mediapc apart van geplande wijzigingen, controle van de game-map bij openen.
Punt 8  FH6 Audio past op een scherm van 1400 px (lange bestandsnamen) en bewaart de sessie alleen bij een wijziging.
Punt 14 Oudere audiotools op de FH6-hub, Nederlands in NL en Engels in EN.

Wordt overgeslagen (exit 0) als node of het Node-pakket playwright ontbreekt.
"""
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if not shutil.which("node") or subprocess.run(["node", "-e", "require('playwright')"], capture_output=True).returncode:
    print("OVERGESLAGEN: node + playwright niet gevonden")
    sys.exit(0)
TMP = Path(tempfile.mkdtemp(prefix="modlab_uiw3_"))
DATA = TMP / "data"
SR = 48000


def write_wav(path, x):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((x * 32767).astype("<i2").tobytes())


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


curve = np.concatenate([np.full(8 * SR, 800.0), np.geomspace(800, 6500, 4 * SR), np.full(SR // 2, 6500.0),
                        np.geomspace(6500, 1200, 3 * SR), np.geomspace(1200, 800, SR // 2), np.full(6 * SR, 800.0)])
x = engine_like(curve, 8, var=0.08)
# YouTube-bestandsnaam zonder spaties: maakte de pagina 1650 px breed
wav = TMP / ("Toyota_Supra_MK4_RZ_2JZ-GTE_onboard_POV_full_throttle_acceleration_sound_AutoTopNL_" + "x" * 30 + ".wav")
write_wav(wav, 0.5 * x / np.max(np.abs(x)))


def pcm(f, dur=0.12):
    t = np.arange(int(dur * SR)) / SR
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((0.3 * np.sin(2 * np.pi * f * t) * 32767).astype("<i2").tobytes())
    return b.getvalue()


bank = TMP / "G_V8NM_Tst_Stock_1_Exh.zip"
with zipfile.ZipFile(bank, "w", zipfile.ZIP_DEFLATED) as z:
    for grp in ("Acc", "Dec"):
        lines = [f"ThrottleLevel,{grp}"]
        for i, rpm in enumerate((1000, 2000, 3000, 4000, 5000)):
            n = f"{grp}_{i + 1:02d}_{grp}_{rpm}.wav"
            z.writestr(n, pcm(rpm / 60 * 4))
            lines.append(f"Loop,{rpm},{n},8")
        z.writestr(f"Exhaust_{grp}_G_V8NM_Tst_Stock_1.txt", "\r\n".join(lines))
# autolijst: één auto met een mod in mediapc, één zonder
(DATA / "cars").mkdir(parents=True)
(DATA / "cars" / "index.json").write_text(json.dumps({
    "scanned": time.time() - 7200, "source": "lokaal: test", "engsynth": {},
    "cars": [{"code": "TST_Car_20", "source": "mediapc", "Exhaust_Stock": "G_V8NM_Tst_Stock_1_Exh", "props": {}},
             {"code": "TST_Other_10", "source": "media", "Exhaust_Stock": "G_I4NM_Oth_Stock_1_Exh", "props": {}}]}))
s = socket.socket()
s.bind(("127.0.0.1", 0))
port = s.getsockname()[1]
s.close()
env = {**os.environ, "MODLAB_DATA": str(DATA), "MODLAB_TOOL": str(ROOT / "vendor" / "fh6synth")}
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
    r = subprocess.run(["node", str(ROOT / "tests" / "ui_webronde3.js")],
                       env={**os.environ, "MODLAB_URL": url, "WAV": str(wav), "BANKZIP": str(bank), "DATA": str(DATA)})
    code = r.returncode
finally:
    srv.terminate()
    srv.wait(10)
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(code)
