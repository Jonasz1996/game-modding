"""Rooktest voor ModLab: start de app in-process met een tijdelijke data-map en controleert de belangrijkste paden.

    python tests/smoke_test.py

Bouwt een synthetische motor met fh6synth, maakt daar een 'methode 22'-kopie van (zoals originele game-zips)
en controleert dat gewone zips uitgepakt worden en methode 22 een nette melding geeft in plaats van een crash.
"""
import os
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "vendor" / "fh6synth"
TMP = Path(tempfile.mkdtemp(prefix="modlab_test_"))
os.environ["MODLAB_DATA"] = str(TMP / "data")
os.environ["MODLAB_TOOL"] = str(TOOL)
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
import app as modlab  # noqa: E402

client = TestClient(modlab.app)
fails = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FOUT ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        fails.append(name)


def as_method22(data):
    """Zet de compressiemethode in lokale en centrale headers op 22, zoals bij de originele game-zips."""
    b = bytearray(data)
    for sig, off in ((b"PK\x03\x04", 8), (b"PK\x01\x02", 10)):
        i = b.find(sig)
        while i >= 0:
            struct.pack_into("<H", b, i + off, 22)
            i = b.find(sig, i + 4)
    return bytes(b)


def run_tool(*args, cwd):
    return subprocess.run([sys.executable, str(TOOL / "fh6synth.py"), *args], cwd=cwd, capture_output=True, text=True)


# 1. synthetische motor bouwen met de CLI
work = TMP / "synth"
r = run_tool("synth-test", str(work), cwd=TMP)
check("synth-test", r.returncode == 0, r.stderr[-300:])
r = run_tool("build", "config.json", cwd=work)
check("build", r.returncode == 0, r.stderr[-300:])
zips = list(work.glob("out/mediapc/Audio/EngineSynth/*.zip"))
check("build maakt een zip", len(zips) == 1)
good = zips[0]
bad = TMP / "game" / good.name
bad.parent.mkdir()
bad.write_bytes(as_method22(good.read_bytes()))
with zipfile.ZipFile(bad) as z:
    check("testzip heeft methode 22", {i.compress_type for i in z.infolist()} == {22})

# 2. CLI: extract werkt op een gewone zip, nette fout op methode 22
r = run_tool("extract", str(good), str(TMP / "ext"), cwd=TMP)
check("extract gewone zip", r.returncode == 0 and any((TMP / "ext").glob("*.wav")), r.stderr[-300:])
r = run_tool("extract", str(bad), str(TMP / "ext22"), cwd=TMP)
check("extract methode 22: nette melding, geen traceback",
      r.returncode != 0 and "methode 22" in r.stderr and "Traceback" not in r.stderr, r.stderr[-300:])

# 3. API: review-bank uit zip
up = client.post("/api/uploads", files={"file": (good.name, good.read_bytes())}).json()
res = client.post("/api/banks", json={"source": {"type": "zip", "path": up["path"]}})
check("bank uit gewone zip", res.status_code == 200 and res.json()["wavs"] > 0, res.text[:300])
bid = res.json().get("id")
up22 = client.post("/api/uploads", files={"file": ("orig.zip", bad.read_bytes())}).json()
n_before = len(list((TMP / "data" / "banks").iterdir()))
res = client.post("/api/banks", json={"source": {"type": "zip", "path": up22["path"]}})
check("bank uit methode 22 -> 422 met uitleg", res.status_code == 422 and "methode 22" in res.json()["detail"], res.text[:300])
check("geen halve bank achtergelaten", len(list((TMP / "data" / "banks").iterdir())) == n_before)

# 4. workbench-import van methode 22
res = client.post("/api/workbench/banks", files={"file": ("orig.zip", bad.read_bytes())})
check("workbench methode 22 -> 422", res.status_code == 422, res.text[:300])

# 5. padtraversal
rev = client.get(f"/api/banks/{bid}/review").json()
name = rev["rows"][0]["name"]
check("bank-audio leesbaar", client.get(f"/api/banks/{bid}/audio", params={"name": name}).status_code == 200)
check("bank-audio ../ geweigerd",
      client.get(f"/api/banks/{bid}/audio", params={"name": "../meta.json"}).status_code == 400)
check("bank-patch ../ geweigerd",
      client.delete(f"/api/banks/{bid}/patch", params={"name": "../meta.json"}).status_code == 400)
job = client.post("/api/jobs", json={"plugin": "fh6_audio", "op": "inspect", "params": {"zip": up["path"]}}).json()
check("job-bestand ../ geweigerd",
      client.get(f"/api/jobs/{job['id']}/file", params={"path": "../../modlab.db"}).status_code == 400)
res = client.post("/api/freesound/fetch", json={"id": "1", "preview": "https://example.com/x.mp3"})
check("freesound: vreemde preview-link geweigerd", res.status_code == 400, res.text[:200])

# 6. stream: stuk vanaf 0 s knippen
wav = next((TMP / "ext").glob("*.wav"))
check("stream buiten data-map geweigerd", client.get("/api/audio/stream", params={"path": str(wav)}).status_code == 400)
src = TMP / "data" / "uploads" / "t.wav"; src.write_bytes(wav.read_bytes())
res = client.get("/api/audio/stream", params={"path": str(src), "start": 0, "end": 0.5})
check("stream 0-0.5 s geknipt", res.status_code == 200 and len(res.content) < 0.6 * 48000 * 2 + 1000, str(len(res.content)))

# 7. ReShade-bestandsbeheer
check("reshade: nieuwe map maken", client.post("/api/reshade/mkdir", json={"path": "presets/fh6"}).status_code == 200)
check("reshade: ini opslaan", client.post("/api/reshade/ini", json={"path": "presets/fh6/a.ini", "content": "x=1"}).status_code == 200)
check("reshade: ini lezen", client.get("/api/reshade/ini", params={"path": "presets/fh6/a.ini"}).json().get("content") == "x=1")
check("reshade: ../ geweigerd", client.post("/api/reshade/ini", json={"path": "../x.ini", "content": ""}).status_code == 400)
check("reshade: map verwijderen", client.delete("/api/reshade/file", params={"path": "presets/fh6"}).status_code == 200)

print()
print(f"{len(fails)} fout(en)" if fails else "Alles OK")
sys.exit(1 if fails else 0)
