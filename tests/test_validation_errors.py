"""Ontbrekende of ongeldige parameters geven een leesbare 400 i.p.v. FastAPI's 422-lijst: python tests/test_validation_errors.py"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["MODLAB_DATA"] = tempfile.mkdtemp()
os.environ.setdefault("MODLAB_TELEMETRY_PORT", "0")

from fastapi.testclient import TestClient  # noqa: E402

import app as A  # noqa: E402

fails = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FOUT ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        fails.append(name)


c = TestClient(A.app)
for url, field in (("/api/branding/splash/current.png", "key"), ("/api/branding/texinfo?src=media/x.zip", "path"),
                   ("/api/branding/zip", "src")):
    r = c.get(url)
    d = r.json()
    check(f"{url}: 400 met tekst", r.status_code == 400 and isinstance(d["detail"], str)
          and d["detail"] == f"Ongeldige aanvraag, parameter ontbreekt: {field}", r.text[:200])
r = c.get("/api/branding/preview.png?image=x&w=abc&h=10")
check("ongeldige waarde: leesbaar", r.status_code == 400 and "ongeldige waarde: w" in r.json()["detail"], r.text[:200])
r = c.post("/api/branding/library/upload", json={"upload": "/home/jonas/logo.png"})
check("B-1: pad buiten /data -> uitleg", r.status_code == 400 and "in de container onder" in r.json()["detail"]
      and "Uploaden" in r.json()["detail"], r.text[:300])
r = c.post("/api/branding/library/upload", json={})
check("B-1: geen pad -> uitleg", r.status_code == 400 and "upload ontbreekt" in r.json()["detail"], r.text[:300])
en = (ROOT / "ui" / "i18n-en.js").read_text()
check("Engelse vertaling aanwezig", '"Ongeldige aanvraag, parameter ontbreekt": "Invalid request, missing parameter"' in en)
print()
print("ALLES OK" if not fails else f"{len(fails)} FOUT(EN): {fails}")
sys.exit(1 if fails else 0)
