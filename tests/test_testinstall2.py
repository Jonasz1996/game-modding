"""Testinstallatie ronde 2 (14-12): punt 3 (datamap-rechten via entrypoint), 4 (verse installatie in het Engels),
5 (geen homelab-standaarden/interne adressen) en 6 (ReShade game/status zonder game-bron = nette lege status)."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FAILS: list[str] = []


def check(name, cond, detail=""):
    print(("OK   " if cond else "FOUT ") + name + ("" if cond else f"  -> {detail}"))
    if not cond:
        FAILS.append(name)


# --- punt 3: entrypoint
df = (ROOT / "Dockerfile").read_text()
check("Dockerfile: entrypoint, geen vaste USER", "ENTRYPOINT" in df and "docker-entrypoint.sh" in df
      and not re.search(r"(?m)^USER ", df))
ep = ROOT / "docker-entrypoint.sh"
if os.geteuid() == 0 and shutil.which("setpriv"):
    with tempfile.TemporaryDirectory() as td:
        d = Path(td) / "data"
        d.mkdir()
        os.chmod(td, 0o755)
        r = subprocess.run(["sh", str(ep), "sh", "-c", 'id -u; touch "$MODLAB_DATA/x" && echo schrijfbaar'],
                           env=dict(os.environ, MODLAB_DATA=str(d)), capture_output=True, text=True)
        check("entrypoint: root-map wordt van 10001 en app draait als 10001",
              r.returncode == 0 and r.stdout.split() == ["10001", "schrijfbaar"] and d.stat().st_uid == 10001,
              r.stdout + r.stderr)
        r2 = subprocess.run(["sh", str(ep), "true"], env=dict(os.environ, MODLAB_DATA=str(d)),
                            capture_output=True, text=True)
        check("entrypoint: tweede start zonder chown", r2.returncode == 0 and "chown" not in r2.stderr, r2.stderr)
else:
    print("OVERGESLAGEN entrypoint-run (niet als root of geen setpriv)")

# --- punt 4: standaardtaal Engels
i18n = (ROOT / "ui/i18n.js").read_text()
check("i18n: zonder opgeslagen keuze Engels", "saved === 'en' || saved === 'nl' ? saved : 'en'" in i18n)

# --- punt 5: geen interne adressen / homelab-namen in code, UI en docs
bad = re.compile(r"192\.168\.|\.151\b|\bCT ?1\d\d\b|CT151|AI-box|AI box|3060 Ti|pikaosz")
hits = []
for p in list(ROOT.glob("plugins/*.py")) + list(ROOT.glob("ui/*.*")) + list(ROOT.glob("upscaler/*.*")) + \
        [ROOT / "README.md", ROOT / "README.nl.md", ROOT / "app.py", ROOT / "compose.yaml"]:
    for n, line in enumerate(p.read_text(errors="replace").splitlines(), 1):
        if bad.search(line):
            hits.append(f"{p.relative_to(ROOT)}:{n}")
check("geen interne adressen/homelab-namen", not hits, hits[:10])

from plugins import ai_core  # noqa: E402

check("Ollama-standaard neutraal", "host.docker.internal" in ai_core.DEFAULT_OLLAMA or os.environ.get("MODLAB_OLLAMA_URL"),
      ai_core.DEFAULT_OLLAMA)

# --- punt 6: ReShade game/status zonder game-bron
from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from plugins import reshade_ingame as R  # noqa: E402

tmp = Path(tempfile.mkdtemp())


class C:
    DATA = tmp / "data"

    @staticmethod
    def game_fs():
        raise HTTPException(400, "game-bron niet ingesteld")


(C.DATA / "reshade").mkdir(parents=True)
app = FastAPI()
R.register(app, C)
c = TestClient(app)
r = c.get("/api/reshade/game/status")
j = r.json()
check("game/status zonder bron: 200 + configured False", r.status_code == 200 and j.get("configured") is False
      and j.get("presets") == [] and j.get("preset_path") is None, (r.status_code, j))
ui = (ROOT / "ui/reshade-ingame.html").read_text()
check("reshade-ingame toont de reden", "ST.configured===false" in ui)

print()
if FAILS:
    print(f"{len(FAILS)} FOUT: {FAILS}")
    sys.exit(1)
print("alle testinstallatie-2-tests geslaagd")
