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
    # R8-1: autolijst van voor R8-1 (alleen het xml-oordeel): de bank van de auto beslist turbo/compressor
    car = {"code": "TOY_SupraRZHE_98", "make_code": "TOY", "model_code": "SupraRZHE_98", "source": "media", "rst_mod": False,
           "fuel": "G", "layout": "I6", "aspiration": "compressor", "bank_aspiration": "biturbo", "era": "modern",
           "family": "JDM_Sport_2", "Exhaust_Stock": "G_I6TTM_JDM_Sport_2_Exh", "Engine_Stock": "", "parts": []}
    na = dict(car, code="BMW_M3_97", make_code="BMW", model_code="M3_97", aspiration="atmosferisch", bank_aspiration="turbo",
              Exhaust_Stock="G_I6TM_European_Sport_3_Exh")
    (tmp / "data" / "cars").mkdir(parents=True, exist_ok=True)
    (tmp / "data" / "cars" / "index.json").write_text(json.dumps({"cars": [car, na], "engsynth": {}}))
    d = c.get("/api/cars", params={"q": "supra"}).json()
    assert [x["aspiration"] for x in d["items"]] == ["biturbo"] and "compressor" not in d["facets"]["aspirations"], d
    assert [x["code"] for x in c.get("/api/cars", params={"asp": "biturbo"}).json()["items"]] == ["TOY_SupraRZHE_98"]
    assert c.get("/api/cars", params={"q": "m3"}).json()["items"][0]["aspiration"] == "atmosferisch"
    print("OK   R8-1 autolijst: bank wint van de xml bij turbo/compressor, atmosferisch blijft (oude scan)")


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
