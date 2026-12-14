"""UI-test ronde 9: start ModLab (lege datamap) en draait tests/ui_ronde9.js met Playwright (Node).

    python tests/test_ui_ronde9.py

FH6 Audio, Bewaarde mods: een herbouw staat als versie onder de oorspronkelijke build (versie 2, 3 ... met wat er
aangepast is), ook een herbouw van een herbouw; NL en EN.
Automatische audiomod: waarschuwingen, afgewezen video's (ander model/getuned), variant, model/generatie/pk,
toerentalbereik, uitlaten en gas-los-aanvulling worden getoond, NL en EN, zonder fouten in de pagina.

De API-antwoorden voor die twee lijsten komen uit de test (Playwright onderschept ze). Wordt overgeslagen (exit 0) als
node of het Node-pakket playwright ontbreekt.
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
TMP = Path(tempfile.mkdtemp(prefix="modlab_uir9_"))
DATA = TMP / "data"
s = socket.socket()
s.bind(("127.0.0.1", 0))
port = s.getsockname()[1]
s.close()
env = {**os.environ, "MODLAB_DATA": str(DATA), "MODLAB_TOOL": str(ROOT / "vendor" / "fh6synth")}
srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--port", str(port)], cwd=ROOT, env=env,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
code = 1
try:
    url = f"http://127.0.0.1:{port}"
    for _ in range(60):
        try:
            urllib.request.urlopen(url + "/api/workbench/session", timeout=2)
            break
        except OSError:
            time.sleep(0.5)
    r = subprocess.run(["node", str(ROOT / "tests" / "ui_ronde9.js")], env={**os.environ, "MODLAB_URL": url})
    code = r.returncode
finally:
    srv.terminate()
    srv.wait(10)
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(code)
