"""UI-test webcheck vóór online (14-12): start ModLab met testdata en draait tests/ui_webcheck.js met Playwright (Node).

    python tests/test_ui_webcheck.py

Punt 2  Gezondheidscheck: kapotte NatalSurfaceTypes.xml met knop naar "herstel uit media" op Handling → Ondergrond.
Punt 5  Startpagina: oude mislukte jobs standaard verborgen, met vinkje om ze te tonen.
Punt 6  Back-up: uitleg waarom 'Back-up maken' (nog) niet kan.
Punt 7  Screenshotmodus ?mask=1: IP's gemaskeerd, schrijfacties tegengehouden, ?mask=0 zet uit.
Punt 8  NL/EN-knop op elke pagina op dezelfde plek.
Punt 9  Versie naast de taalknop.

Wordt overgeslagen (exit 0) als node of het Node-pakket playwright ontbreekt.
"""
import os
import shutil
import socket
import sqlite3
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
TMP = Path(tempfile.mkdtemp(prefix="modlab_uiwc_"))
DATA = TMP / "data"
game = TMP / "game"
for d in ("media/Physics", "mediapc/Physics", "media/Audio", "mediapc/Audio"):
    (game / d).mkdir(parents=True)
(game / "forzahorizon6.exe").write_bytes(b"MZ")
(game / "media/Physics/NatalSurfaceTypes.xml").write_text("<SurfaceTypes/>")
(game / "mediapc/Physics/NatalSurfaceTypes.xml").write_text('<SurfaceTypes><Dirt a="0.00 /></SurfaceTypes>')
s = socket.socket()
s.bind(("127.0.0.1", 0))
port = s.getsockname()[1]
s.close()
env = {**os.environ, "MODLAB_DATA": str(DATA), "MODLAB_TOOL": str(ROOT / "vendor" / "fh6synth"),
       "MODLAB_GAME_REF": str(game), "MODLAB_TELEMETRY_PORT": "0", "MODLAB_VERSION": "abc1234-test"}
srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--port", str(port)], cwd=ROOT, env=env,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    url = f"http://127.0.0.1:{port}"
    for _ in range(60):
        try:
            urllib.request.urlopen(url + "/api/version", timeout=2)
            break
        except OSError:
            time.sleep(0.5)
    with sqlite3.connect(DATA / "modlab.db") as c:   # één oude mislukte job, één recente
        c.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?)", ("old00001", "fh6_audio", "build", "failed", "[]", 1,
                                                             time.time() - 10 * 86400))
        c.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?)", ("new00001", "fh6_audio", "build", "failed", "[]", 1,
                                                             time.time() - 600))
    r = subprocess.run(["node", str(ROOT / "tests" / "ui_webcheck.js")], env={**os.environ, "MODLAB_URL": url})
    code = r.returncode
finally:
    srv.terminate()
    srv.wait(10)
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(code)
