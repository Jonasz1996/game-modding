"""Test voor het zoeken op autolijsten: fh6_cars.car_matches, /api/cars/makes en ui/carsearch.js.

    python tests/test_carsearch.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from plugins.fh6_cars import MAKES, car_matches  # noqa: E402


def test_python():
    assert car_matches("", "AUD_R8_V10_19")
    assert car_matches("audi r8", "AUD_R8_V10_19") and car_matches("AUDI", "AUD_R8_V10_19")
    assert car_matches("r8 v10", "AUD_R8_V10_19") and not car_matches("audi m3", "AUD_R8_V10_19")
    assert car_matches("nissan", "NIS_GTR_17") and car_matches("mercedes amg", "MER_AMG_GT_15")
    assert car_matches("v8", "BMW_M3_08", "B_V8_S65") and not car_matches("v12", "BMW_M3_08", "B_V8_S65")
    assert car_matches("pg_bus", "PG_Bus") and car_matches("pg bus", "PG_Bus")
    print("OK   car_matches")


def test_api():
    tmp = Path(tempfile.mkdtemp(prefix="modlab_carsearch_"))
    os.environ.update(MODLAB_DATA=str(tmp / "data"), MODLAB_TELEMETRY_PORT="0",
                      MODLAB_TOOL=str(ROOT / "vendor" / "fh6synth"))
    from fastapi.testclient import TestClient
    import app as modlab
    c = TestClient(modlab.app)
    r = c.get("/api/cars/makes")
    assert r.status_code == 200 and r.json()["AUD"] == "Audi", r.text
    assert c.get("/carsearch.js").status_code == 200
    print("OK   /api/cars/makes en /carsearch.js")


def test_js():
    node = shutil.which("node")
    if not node:
        print("--   node niet gevonden, JS-test overgeslagen")
        return
    js = (ROOT / "ui" / "carsearch.js").read_text()
    prog = ("global.window=global;global.fetch=()=>Promise.reject();" + js +
            f";CarSearch.makes={json.dumps(MAKES)};const t=CarSearch.test.bind(CarSearch);" +
            "const ok=[t('audi r8','AUD_R8_V10_19'),t('','X'),!t('audi m3','AUD_R8_V10_19'),t('pg bus','PG_Bus'),"
            "t('v8','BMW_M3_08','B_V8'),!t('ferrari','AUD_R8')];"
            "if(ok.some(x=>!x)){console.log(JSON.stringify(ok));process.exit(1)}")
    r = subprocess.run([node, "-e", prog], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr
    print("OK   carsearch.js")


if __name__ == "__main__":
    test_python()
    test_api()
    test_js()
    print("alles OK")
