"""Tests voor webronde 3 (audio-pagina's), serverkant.

    python tests/test_webronde3.py

Punt 5  basisbanken niet dubbel: import uit de game, handmatige import en 'alleen XML' hergebruiken een
        bank met dezelfde auto, naam en inhoud; opruimen van oude dubbele banken (review-banken mee, builds
        wijzen naar de bewaarde bank, oude id blijft opvraagbaar, banken met eigen fixes blijven staan).
Punt 6  Geluid per auto: /api/cars/refresh ziet auto-xml's en motorbestanden in mediapc die erbij kwamen,
        veranderden of verdwenen zonder volledige scan; /api/sounds/state telt mods apart.
"""
import io
import json
import os
import shutil
import sys
import tempfile
import time
import uuid
import wave
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "vendor" / "fh6synth"
TMP = Path(tempfile.mkdtemp(prefix="modlab_w3_"))
os.environ["MODLAB_DATA"] = str(TMP / "data")
os.environ["MODLAB_TOOL"] = str(TOOL)
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import app as modlab  # noqa: E402

client = TestClient(modlab.app)
DATA, JOBS = modlab.C.DATA, modlab.C.JOBS
BANKS = DATA / "audio-workbench" / "banks"
REVIEW = DATA / "banks"
SR = 48000
fails = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FOUT ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        fails.append(name)


def wav_bytes(f, dur=0.12):
    t = np.arange(int(dur * SR)) / SR
    x = (0.3 * np.sin(2 * np.pi * f * t) * 32767).astype("<i2")
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(x.tobytes())
    return b.getvalue()


def bank_zip(path, base="G_V8NM_Tst_Stock_1", ch="Exhaust", shift=0.0):
    """Kleine leesbare EngineSynth-zip: 5 Acc- en 5 Dec-loops (PCM) met manifest."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for grp in ("Acc", "Dec"):
            lines = [f"ThrottleLevel,{grp}"]
            for i, rpm in enumerate((1000, 2000, 3000, 4000, 5000)):
                n = f"{grp}_{i + 1:02d}_{grp}_{rpm}.wav"
                z.writestr(n, wav_bytes(rpm / 60 * 4 + shift))
                lines.append(f"Loop,{rpm},{n},8")
            z.writestr(f"{ch}_{grp}_{base}.txt", "\r\n".join(lines))
    return path


def banks():
    return client.get("/api/workbench/banks").json()


# ================================================================ punt 5: geen dubbele banken
zA = bank_zip(TMP / "G_V8_Tst_Exh.zip")
fake = TMP / "fakegame"
fake.mkdir()
(fake / "TST-Engine.xml").write_text('<ModularCar><Channel Name="Exhaust" Stock="G_V8_Tst_Exh"/>'
                                     '<Channel Name="Engine" Stock="G_V8_Tst_Eng"/><Channel Name="Intake" Stock="G_V8_Tst_Int"/></ModularCar>')
ZIPS = {"G_V8_Tst_Exh": zA}


def fake_export(code, engine=None, tree=None):
    xml = fake / f"{engine}.xml"
    xml.write_text(f'<EngineSynthParameters MasterVolume="1" MinRPM="900" Tag="{engine}"/>')
    z = ZIPS.get(engine)
    return {"code": code, "engine": engine, "car_xml": str(fake / "TST-Engine.xml"), "engine_xml": str(xml),
            "engine_zip": str(z) if z else None, "zip_tree": "mediapc" if z else None,
            "tried": [{"tree": "media", "encrypted": True}], "cyl": 8, "suggested_name": None, "xml_tree": "media"}


old_export = getattr(modlab.C, "cars_export_for_base", None)
modlab.C.cars_export_for_base = fake_export
try:
    imp = lambda eng: client.post("/api/workbench/import-car", json={"code": "TST", "engine": eng})  # noqa: E731
    r1, r2 = imp("G_V8_Tst_Exh"), imp("G_V8_Tst_Exh")
    check("5: import-car Exh twee keer", r1.status_code == 200 and r2.status_code == 200, r1.text[:200] + r2.text[:200])
    b1, b2 = r1.json()["bank"], r2.json()["bank"]
    check("5: tweede import hergebruikt dezelfde bank", b1["id"] == b2["id"] and b2["reused"] and not b1["reused"], f"{b1} / {b2}")
    check("5: maar één Exh-bank in de lijst", sum(1 for b in banks() if b["name"] == "G_V8_Tst_Exh") == 1)
    check("5: review-bank niet dubbel", len(list(REVIEW.glob("*/meta.json"))) == 1)
    x1, x2 = imp("G_V8_Tst_Eng"), imp("G_V8_Tst_Eng")
    check("5: alleen-XML twee keer -> zelfde bank", x1.json()["xml_only"] and x1.json()["bank"]["id"] == x2.json()["bank"]["id"]
          and x2.json()["bank"]["reused"], x2.text[:300])
    # zoals de Automatische audiomod: Exh, Eng, Int en Exh opnieuw, twee runs na elkaar
    for _ in range(2):
        for eng in ("G_V8_Tst_Exh", "G_V8_Tst_Eng", "G_V8_Tst_Int", "G_V8_Tst_Exh"):
            imp(eng)
    bl = banks()
    check("5: twee autoaudio-runs -> nog steeds 3 basisbanken (Exh, Eng, Int)", len(bl) == 3 and
          sorted(b["name"] for b in bl) == ["G_V8_Tst_Eng", "G_V8_Tst_Exh", "G_V8_Tst_Int"], str([b["name"] for b in bl]))
    check("5: lijst kent xml_only per bank", sum(1 for b in bl if b["xml_only"]) == 2)
    check("5: hergebruikte bank staat bovenaan (nieuwste import)", bl[0]["name"] == "G_V8_Tst_Exh", bl[0]["name"])
    check("5: engine.xml bij de hergebruikte bank", (BANKS / b1["id"] / "engine.xml").is_file())
    # andere inhoud onder dezelfde naam (bv. game-update) = nieuwe bank
    ZIPS["G_V8_Tst_Exh"] = bank_zip(TMP / "G_V8_Tst_Exh_v2.zip", shift=3.0)
    r3 = imp("G_V8_Tst_Exh")
    check("5: andere zip-inhoud -> nieuwe bank", r3.status_code == 200 and r3.json()["bank"]["id"] != b1["id"]
          and not r3.json()["bank"]["reused"], r3.text[:200])
    ZIPS["G_V8_Tst_Exh"] = zA
finally:
    modlab.C.cars_export_for_base = old_export

# handmatige import (Engine Workbench / stap 01) van dezelfde zip
zB = bank_zip(TMP / "G_V6_Man_Exh.zip", base="G_V6_Man", shift=1.0)
up = lambda: client.post("/api/workbench/banks", files={"file": ("G_V6_Man_Exh.zip", zB.read_bytes(), "application/zip")},  # noqa: E731
                         data={"name": "Handmatig", "cyl": "6"})
m1, m2 = up(), up()
check("5: handmatige import twee keer -> zelfde bank", m1.status_code == 200 and m1.json()["id"] == m2.json()["id"]
      and m2.json()["reused"], m1.text[:200] + m2.text[:200])
m3 = client.post("/api/workbench/banks", files={"file": ("G_V6_Man_Exh.zip", zB.read_bytes(), "application/zip")},
                 data={"name": "Andere naam", "cyl": "6"})
check("5: andere naam = bewust een aparte bank", m3.status_code == 200 and m3.json()["id"] != m1.json()["id"])
m4 = client.post("/api/workbench/banks", files={"file": ("G_V6_Man_Exh.zip", zB.read_bytes(), "application/zip")},
                 data={"name": "Handmatig", "cyl": "8"})
check("5: hergebruik neemt een opgegeven cilinderaantal over", m4.json()["id"] == m1.json()["id"] and m4.json()["cyl"] == 8,
      m4.text[:200])

# ---------------------------------------------------------------- opruimen van oude dubbele banken
keep_id = b1["id"]
keep_meta = json.loads((BANKS / keep_id / "meta.json").read_text())


def legacy_copy(src_id, age, sha=False):
    """Kopie zoals oudere ModLab-versies die maakten: eigen id, ouder, zonder sha in meta, eigen review-bank."""
    nid = uuid.uuid4().hex[:12]
    shutil.copytree(BANKS / src_id, BANKS / nid)
    m = json.loads((BANKS / nid / "meta.json").read_text())
    m.update(id=nid, created=time.time() - age, review_id=None)
    if not sha:
        m.pop("source_sha256", None)
    (BANKS / nid / "meta.json").write_text(json.dumps(m))
    r = client.post(f"/api/workbench/banks/{nid}/review")
    return nid, r.json().get("review_id")


dup1, rev1 = legacy_copy(keep_id, 3600)
dup2, rev2 = legacy_copy(keep_id, 7200)
pat, revp = legacy_copy(keep_id, 9000)
(REVIEW / revp / "patch").mkdir(parents=True, exist_ok=True)
(REVIEW / revp / "patch" / "Acc_01_Acc_1000.wav").write_bytes(wav_bytes(70))
# xml-only dubbel (zelfde xml)
xml_ids = [b["id"] for b in banks() if b["name"] == "G_V8_Tst_Eng"]
xdup, _ = legacy_copy(xml_ids[0], 5000)
# losse review-bank van een al verwijderde bank (bron source.zip, geen fixes)
orph = client.post("/api/banks", json={"name": "wees", "source": {"type": "zip", "path": str(BANKS / keep_id / "source.zip")}}).json()["id"]
# build die naar een dubbele bank wijst
jid = "ab12cd34ef56"
(JOBS / jid / "cfg").mkdir(parents=True)
(JOBS / jid / "cfg" / "config.json").write_text(json.dumps({"name": "X", "channels": {"Exh": {"ref_bank": dup1}, "Eng": {"ref_bank": "000000000000"}}}))
n_before = len(banks())
d = client.post("/api/workbench/banks/cleanup", json={}).json()
check("5: opruimen proefrun telt (2 dubbel + 1 alleen-XML, 1 met fixes blijft, 1 losse review)",
      d.get("dry_run") and d.get("remove") == 3 and d.get("kept_with_patches") == 1 and d.get("orphan_reviews") == 1
      and d.get("bytes", 0) > 0, str(d))
check("5: proefrun verwijdert niets", len(banks()) == n_before and (BANKS / dup1).is_dir() and (REVIEW / orph).is_dir())
r = client.post("/api/workbench/banks/cleanup", json={"dry_run": False}).json()
check("5: opruimen verwijdert de dubbele banken", not (BANKS / dup1).exists() and not (BANKS / dup2).exists()
      and not (BANKS / xdup).exists() and (BANKS / keep_id / "meta.json").is_file(), str(r)[:300])
check("5: hun review-banken mee weg, die van de bewaarde bank blijft", not (REVIEW / rev1).exists() and not (REVIEW / rev2).exists()
      and (REVIEW / keep_meta["review_id"] / "meta.json").is_file())
check("5: bank met eigen fixes in Bank review blijft staan", (BANKS / pat).is_dir() and (REVIEW / revp / "patch").is_dir())
check("5: losse review-bank opgeruimd", not (REVIEW / orph).exists())
cj = json.loads((JOBS / jid / "cfg" / "config.json").read_text())
check("5: build wijst nu naar de bewaarde bank", cj["channels"]["Exh"]["ref_bank"] == keep_id
      and cj["channels"]["Eng"]["ref_bank"] == "000000000000" and r.get("jobs_updated") == 1, str(cj))
check("5: remap in het antwoord", r.get("remap", {}).get(dup1) == keep_id and r.get("remap", {}).get(dup2) == keep_id)
g = client.get(f"/api/workbench/banks/{dup1}")
check("5: oude id geeft de bewaarde bank terug (FH6 Audio op een ander toestel)", g.status_code == 200 and g.json().get("id") == keep_id,
      g.text[:200])
check("5: verwijderen met een oude id raakt de bewaarde bank niet", client.delete(f"/api/workbench/banks/{dup1}").status_code == 404
      and (BANKS / keep_id).is_dir())
check("5: oude sha-loze banken kregen een sha", json.loads((BANKS / pat / "meta.json").read_text()).get("source_sha256"))
d2 = client.post("/api/workbench/banks/cleanup", json={}).json()
check("5: tweede keer niets meer op te ruimen", d2.get("remove") == 0 and d2.get("orphan_reviews") == 0, str(d2))

# ================================================================ punt 6: autolijst bijwerken zonder volledige scan
ref = DATA / "ref"
mc, es = ref / "media" / "Audio" / "ModularCars", ref / "media" / "Audio" / "EngineSynth"
mc.mkdir(parents=True)
es.mkdir(parents=True)
(ref / "mediapc" / "Audio").mkdir(parents=True)


def car_xml(exh):
    return ('<ModularCar><GranularEngine><Channel Name="Exhaust" Stock="%s" Street="%s" Sport="%s" Race="%s" />'
            '<Channel Name="Engine" Stock="G_V8NM_Aaa_Stock_1_Eng" /></GranularEngine></ModularCar>' % ((exh,) * 4))


(mc / "AAA_Car_20-Engine.xml").write_text(car_xml("G_V8NM_Aaa_Stock_1_Exh"))
(mc / "BBB_Car_10-Engine.xml").write_text(car_xml("G_I4NM_Bbb_Stock_1_Exh"))
for n in ("G_V8NM_Aaa_Stock_1_Exh", "G_V8NM_Aaa_Stock_1_Eng", "G_I4NM_Bbb_Stock_1_Exh", "G_V8NM_Ccc_Race_1_Exh"):
    (es / f"{n}.zip").write_bytes(b"PK")
    (es / f"{n}.xml").write_text("<EngineSynthParameters/>")
check("6: geen autolijst -> 404 met uitleg", client.post("/api/cars/refresh").status_code == 404)
client.post("/api/source", json={"mode": "local", "local_path": str(ref)})
client.post("/api/cars/scan")
for _ in range(100):
    s = client.get("/api/cars/scan").json()
    if s.get("state") != "running":
        break
    time.sleep(0.1)
check("6: scan klaar", s.get("state") == "done", str(s))
idx = json.loads((DATA / "cars" / "index.json").read_text())
check("6: scan bewaart de grootte van elke auto-xml", all(c.get("xml_size") for c in idx["cars"]), str(idx["cars"])[:200])
r = client.post("/api/cars/refresh").json()
check("6: niets veranderd -> niets herlezen", r.get("changed_cars") == 0 and r.get("changed_files") == 0, str(r))
st = client.get("/api/sounds/state").json()
check("6: state telt mods apart", st.get("modded_cars") == 0 and "updated" in st and st.get("changed_cars") == 0, str(st)[:200])
# installatie buiten de autolijst om (Vortex, met de hand of een oudere ModLab): auto-xml in mediapc
pmc = ref / "mediapc" / "Audio" / "ModularCars"
pmc.mkdir(parents=True)
(pmc / "AAA_Car_20-Engine.xml").write_text(car_xml("G_V8NM_Ccc_Race_1_Exh"))
r = client.post("/api/cars/refresh").json()
check("6: nieuwe auto-xml in mediapc gevonden", r.get("changed_cars") == 1, str(r))
st = client.get("/api/sounds/state").json()
car = next(c for c in st["cars"] if c["code"] == "AAA_Car_20")
check("6: Geluid per auto toont de geïnstalleerde mod", car["source"] == "mediapc" and car["current"]["Exhaust_Stock"] == "G_V8NM_Ccc_Race_1_Exh"
      and st["modded_cars"] == 1, str(car)[:300])
check("6: 'bijgewerkt' na de scan", (st.get("updated") or 0) > (st.get("scanned") or 0), str((st.get("updated"), st.get("scanned"))))
check("6: tweede controle: niets meer", client.post("/api/cars/refresh").json().get("changed_cars") == 0)
(pmc / "AAA_Car_20-Engine.xml").write_text(car_xml("G_I4NM_Bbb_Stock_1_Exh") + "\n<!-- andere grootte -->")
r = client.post("/api/cars/refresh").json()
car = next(c for c in client.get("/api/sounds/state").json()["cars"] if c["code"] == "AAA_Car_20")
check("6: gewijzigde auto-xml (andere grootte) opnieuw gelezen", r.get("changed_cars") == 1
      and car["current"]["Exhaust_Stock"] == "G_I4NM_Bbb_Stock_1_Exh", str(r) + str(car["current"])[:200])
pes = ref / "mediapc" / "Audio" / "EngineSynth"
pes.mkdir(parents=True)
(pes / "AAA_Car_20_Exh.zip").write_bytes(b"PK" * 10)
r = client.post("/api/cars/refresh").json()
eng = json.loads((DATA / "cars" / "index.json").read_text())["engsynth"]
check("6: nieuw motorbestand in mediapc in de autolijst", r.get("changed_files") == 1
      and eng.get("aaa_car_20_exh", {}).get("zip", {}).get("mediapc", {}).get("size") == 20, str(r) + str(eng.get("aaa_car_20_exh")))
(pes / "AAA_Car_20_Exh.zip").unlink()
(pmc / "AAA_Car_20-Engine.xml").unlink()
r = client.post("/api/cars/refresh").json()
st = client.get("/api/sounds/state").json()
car = next(c for c in st["cars"] if c["code"] == "AAA_Car_20")
eng = json.loads((DATA / "cars" / "index.json").read_text())["engsynth"]
check("6: verwijderde mod -> weer de media-versie", r.get("changed_cars") == 1 and car["source"] == "media"
      and car["current"]["Exhaust_Stock"] == "G_V8NM_Aaa_Stock_1_Exh" and st["modded_cars"] == 0, str(r) + str(car)[:200])
check("6: verwijderd motorbestand uit de autolijst", "aaa_car_20_exh" not in eng, str(eng.get("aaa_car_20_exh")))
# oude autolijst zonder xml_size: één keer alle mediapc-auto's herlezen, daarna rust
(pmc / "BBB_Car_10-Engine.xml").write_text(car_xml("G_V8NM_Ccc_Race_1_Exh"))
client.post("/api/cars/refresh")
idx = json.loads((DATA / "cars" / "index.json").read_text())
for c in idx["cars"]:
    c.pop("xml_size", None)
(DATA / "cars" / "index.json").write_text(json.dumps(idx))
r1, r2 = client.post("/api/cars/refresh").json(), client.post("/api/cars/refresh").json()
check("6: oude autolijst zonder groottes: één keer herlezen", r1.get("changed_cars") == 1 and r2.get("changed_cars") == 0, f"{r1} {r2}")

shutil.rmtree(TMP, ignore_errors=True)
print("\nALLES OK" if not fails else f"\n{len(fails)} FOUT: {fails}")
sys.exit(1 if fails else 0)
