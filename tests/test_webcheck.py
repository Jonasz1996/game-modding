"""Tests voor de webcheck vóór online (14-12), serverkant.

    python tests/test_webcheck.py

Punt 3  Automatische audiomod: 'geen bruikbare video's' noemt de zoektermen en waarom resultaten afgekeurd werden
        (NL en EN).
Punt 4  Dubbele banken met exact dezelfde inhoud (van vóór PR 79) worden bij het opstarten zelf samengevoegd.
Punt 9  /api/version: versie uit MODLAB_VERSION (Docker build-arg), anders uit .git.
(Punt 2 staat in test_fh6_mods.py, punt 5-8 in test_ui_webcheck.py.)
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
import wave
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="modlab_wc_"))
os.environ["MODLAB_DATA"] = str(TMP / "data")
os.environ["MODLAB_TOOL"] = str(ROOT / "vendor" / "fh6synth")
os.environ["MODLAB_TELEMETRY_PORT"] = "0"
os.environ.pop("MODLAB_VERSION", None)
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import app as modlab  # noqa: E402
from plugins import fh6_autoaudio as AA  # noqa: E402

client = TestClient(modlab.app)
BANKS = modlab.C.DATA / "audio-workbench" / "banks"
fails = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FOUT ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        fails.append(name)


# ---------------------------------------------------------------- punt 3
e = AA.no_videos_error({"hits": 12, "short": 9, "long": 3, "failed": ["toyota supra: timeout"],
                        "queries": ["Toyota Supra RZ 1998 exhaust", "toyota supra"]})
check("3: 404 met NL-tekst", e.status_code == 404 and "'Toyota Supra RZ 1998 exhaust'" in e.detail
      and "9 korter dan 1 min" in e.detail and "3 langer dan 15 min" in e.detail and "mislukt" in e.detail, e.detail)
check("3: Engelse tekst erbij", "Searched for 'Toyota Supra RZ 1998 exhaust'" in e.detail_en
      and "9 shorter than 1 min" in e.detail_en and "1 search(es) failed" in e.detail_en, e.detail_en)
e0 = AA.no_videos_error({"hits": 0, "short": 0, "long": 0, "failed": [], "queries": ["x"]})
check("3: zonder treffers geen lege redenen", "0 resultaten." in e0.detail and "korter" not in e0.detail, e0.detail)

# ---------------------------------------------------------------- punt 9
v = client.get("/api/version").json()
check("9: versie uit .git als er geen build-arg is", (v["source"] == "git" and len(v["version"]) >= 7)
      or not (ROOT / ".git").exists(), str(v))
os.environ["MODLAB_VERSION"] = "abc1234-test"
v = client.get("/api/version").json()
check("9: build-arg MODLAB_VERSION wint", v == {"version": "abc1234-test", "source": "build"}, str(v))
os.environ.pop("MODLAB_VERSION")


# ---------------------------------------------------------------- ronde 2: security-headers (standalone zonder NPM)
for path in ("/fh6.html", "/api/version", "/i18n.js"):
    h = client.get(path).headers
    check(f"r2: security-headers op {path}", "frame-ancestors 'self'" in h.get("content-security-policy", "")
          and "object-src 'none'" in h["content-security-policy"] and h.get("x-frame-options") == "SAMEORIGIN"
          and h.get("x-content-type-options") == "nosniff" and h.get("referrer-policy") == "strict-origin-when-cross-origin"
          and "camera=()" in h.get("permissions-policy", ""), str(dict(h))[:300])
check("r2: elke header één keer", all(len(client.get("/fh6.html").headers.get_list(k)) == 1 for k in
                                     ("content-security-policy", "x-frame-options", "x-content-type-options")))


# ---------------------------------------------------------------- punt 4
def wav_bytes(f, sr=48000, dur=0.12):
    t = np.arange(int(dur * sr)) / sr
    x = (0.3 * np.sin(2 * np.pi * f * t) * 32767).astype("<i2")
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(x.tobytes())
    return b.getvalue()


zp = TMP / "G_V8_Dup_Exh.zip"
with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
    for grp in ("Acc", "Dec"):
        lines = [f"ThrottleLevel,{grp}"]
        for i, rpm in enumerate((1000, 2000, 3000)):
            n = f"{grp}_{i + 1:02d}_{grp}_{rpm}.wav"
            z.writestr(n, wav_bytes(rpm / 15))
            lines.append(f"Loop,{rpm},{n},8")
        z.writestr(f"Exhaust_{grp}_G_V8_Dup.txt", "\r\n".join(lines))
r = client.post("/api/workbench/banks", files={"file": (zp.name, zp.read_bytes(), "application/zip")},
                data={"name": "Dup", "cyl": "8"})
check("4: bank geïmporteerd", r.status_code == 200, r.text[:200])
keep = r.json()["id"]
olds = []
for age in (3600, 7200):  # kopieën zoals oudere ModLab-versies ze maakten (eigen id, ouder, zonder sha)
    nid = uuid.uuid4().hex[:12]
    shutil.copytree(BANKS / keep, BANKS / nid)
    m = json.loads((BANKS / nid / "meta.json").read_text())
    m.update(id=nid, created=time.time() - age, review_id=None)
    m.pop("source_sha256", None)
    (BANKS / nid / "meta.json").write_text(json.dumps(m))
    olds.append(nid)
# andere inhoud onder dezelfde naam (bv. origineel en mod) is geen dubbel
other = uuid.uuid4().hex[:12]
shutil.copytree(BANKS / keep, BANKS / other)
with zipfile.ZipFile(BANKS / other / "source.zip", "a") as z:
    z.writestr("extra.txt", "anders")
m = json.loads((BANKS / other / "meta.json").read_text())
m.update(id=other, created=time.time() - 100)
m.pop("source_sha256", None)
(BANKS / other / "meta.json").write_text(json.dumps(m))

code = ("import sys,time,threading;sys.path.insert(0,%r);import app;"
        "[t.join(30) for t in threading.enumerate() if t.name=='bank-dedupe']" % str(ROOT))
p = subprocess.run([sys.executable, "-c", code], env=dict(os.environ), capture_output=True, text=True, timeout=120)
check("4: opstarten lukt", p.returncode == 0, p.stderr[-400:])
left = sorted(d.name for d in BANKS.iterdir() if (d / "meta.json").is_file())
check("4: exacte dubbels bij het opstarten samengevoegd, nieuwste blijft", keep in left and not any(o in left for o in olds),
      f"{left} / {p.stdout[-300:]}")
check("4: zelfde naam met andere inhoud blijft staan", other in left, str(left))
check("4: melding in de log", "dubbele banken samengevoegd: 2" in p.stdout, p.stdout[-300:])
g = client.get(f"/api/workbench/banks/{olds[0]}")
check("4: oude id volgt de alias naar de bewaarde bank", g.status_code == 200 and g.json()["id"] == keep, g.text[:200])
env = dict(os.environ, MODLAB_AUTO_DEDUPE="0")
nid = uuid.uuid4().hex[:12]
shutil.copytree(BANKS / keep, BANKS / nid)
m = json.loads((BANKS / nid / "meta.json").read_text())
m.update(id=nid, created=time.time() - 50)
(BANKS / nid / "meta.json").write_text(json.dumps(m))
p = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120)
check("4: MODLAB_AUTO_DEDUPE=0 zet het uit", p.returncode == 0 and (BANKS / nid).is_dir())

shutil.rmtree(TMP, ignore_errors=True)
print()
print("ALLES OK" if not fails else f"{len(fails)} FOUT(EN): " + "; ".join(fails))
sys.exit(1 if fails else 0)
