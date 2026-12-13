"""UI-test FH6 Audio (testronde 2): start ModLab met lege testdata en draait tests/ui_testronde2.js met Playwright (Node).

    python tests/test_ui_testronde2.py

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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not shutil.which("node") or subprocess.run(["node", "-e", "require('playwright')"], capture_output=True).returncode:
    print("OVERGESLAGEN: node + playwright niet gevonden")
    sys.exit(0)
TMP = Path(tempfile.mkdtemp(prefix="modlab_ui2_"))
wav = TMP / "test.wav"
# korte 'motor'-opname: oplopende toon met boventonen, zodat er een RPM-curve uit komt
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                "aevalsrc='0.4*sin(2*PI*(60*t+12*t*t))+0.2*sin(4*PI*(60*t+12*t*t))':s=48000:d=6",
                "-ac", "1", "-c:a", "pcm_s16le", str(wav)], check=True)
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
    r = subprocess.run(["node", str(ROOT / "tests" / "ui_testronde2.js")], env={**os.environ, "MODLAB_URL": url, "WAV": str(wav)})
    sys.exit(r.returncode)
finally:
    srv.terminate()
    srv.wait(10)
