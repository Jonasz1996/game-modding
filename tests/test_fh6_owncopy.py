"""Test voor plugins/fh6_owncopy.py ('Eigen kopie per auto') zonder Docker of game: python tests/test_fh6_owncopy.py

Deel 1: pure functies (naamgeving, plan, botsingen, versleuteling herkennen, samenvatting).
Deel 2: hele app met een nep-game-map: preview, dry-run, toepassen, idempotent opnieuw, originelen onaangeroerd,
zipmanifest, terugzetten."""
import hashlib
import io
import json
import os
import struct
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "vendor" / "fh6synth"))

from plugins import fh6_owncopy as O  # noqa: E402


def rst_zip(base, ch="Exh"):
    """Leesbare (Deflate) bank zoals een RST-mod."""
    files = {f"{ch}_Acc_{base}.txt": f"Loop,1000,Acc_01_Acc_1000_ADPCM.wav,4\r\n{base}\r\n".encode(),
             f"{ch}_Dec_{base}.txt": f"Loop,900,Idle_Dec_900_ADPCM.wav,4\r\n{base}\r\n".encode(),
             f"{ch}_Acc_{base}_Acc_Sweep_GS.dat": b"\0" * 16,
             "Acc_01_Acc_1000_ADPCM.wav": b"RIFF" + b"\0" * 60,
             "Idle_Dec_900_ADPCM.wav": b"RIFF" + b"\0" * 60}
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in files.items():
            z.writestr(n, b)
    return bio.getvalue()


def enc_zip(base, ch="Eng"):
    """Nagemaakte 'versleutelde' game-zip: methode 22 in lokale en centrale headers."""
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_STORED) as z:
        z.writestr(f"{ch}_Acc_{base}.txt", b"x" * 40)
        z.writestr("Acc_01_Acc_1000_ADPCM.wav", b"y" * 80)
    d = bytearray(bio.getvalue())
    i = 0
    while True:
        i = d.find(b"PK\x03\x04", i)
        if i < 0:
            break
        struct.pack_into("<H", d, i + 8, 22)
        i += 4
    i = 0
    while True:
        i = d.find(b"PK\x01\x02", i)
        if i < 0:
            break
        struct.pack_into("<H", d, i + 10, 22)
        i += 4
    return bytes(d)


def car_xml(eng, exh, intk):
    def ch(name, v):
        return f'    <Channel Name="{name}" Stock="{v[0]}" Street="{v[0]}" Sport="{v[1]}" Race="{v[2]}" />'
    return ("﻿" + "\r\n".join([
        "<?xml version='1.0' encoding='utf-8'?>", "<ModularCar>", "  <GranularEngine>",
        ch("Engine", eng), ch("Exhaust", exh), ch("Intake", intk),
        '    <Channel Name="Turbo" Profile="RST_TBO_I6V6" />', "  </GranularEngine>", "  <Properties>",
        '    <Property Name="Backfire" Value="RST_BF_X" />', '    <Property Name="Limiter" Value="Limiter_Modern" />',
        "  </Properties>", "</ModularCar>", ""])).encode("utf-8")


# ============================================================================== deel 1
def test_pure():
    assert O.copy_name("BMW_M3_21", "Engine", "Stock") == "BMW_M3_21_Eng"
    assert O.copy_name("BMW_M3_21", "Engine", "Race") == "BMW_M3_21R_Eng"
    assert O.copy_name("BMW_M3_21", "Intake", "Sport") == "BMW_M3_21S_Int"
    assert O.copy_name("AUD_R8_20", "Exhaust", "Street") == "AUD_R8_20T_Exh"
    for bad in (("x y", "Engine", "Stock"), ("A", "Turbo", "Stock"), ("A", "Engine", "Pro")):
        try:
            O.copy_name(*bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    assert "JB_" not in O.copy_name("BMW_M3_21", "Exhaust", "Stock")

    car = {"code": "BMW_M3_21", "props": {"Backfire": "RST_BF_X"},
           "Engine_Stock": "G_A_1_Eng", "Engine_Street": "G_A_1_Eng", "Engine_Sport": "G_B_1_Eng", "Engine_Race": "G_C_1_Eng",
           "Exhaust_Stock": "G_R_1_Exh", "Exhaust_Street": "G_R_1_Exh", "Exhaust_Sport": "G_R_1_Exh", "Exhaust_Race": "G_R_1_Exh",
           "Intake_Stock": "G_I_1_Int", "Intake_Street": "", "Intake_Sport": "None", "Intake_Race": "G_I_1_Int"}
    assert O.bank_groups(car) == [("Engine", "G_A_1_Eng", ["Stock", "Street"]), ("Engine", "G_B_1_Eng", ["Sport"]),
                                  ("Engine", "G_C_1_Eng", ["Race"]), ("Exhaust", "G_R_1_Exh", LV := list(O.LEVELS)),
                                  ("Intake", "G_I_1_Int", ["Stock", "Race"])]
    es = {n.lower(): {"name": n, "zip": {t: {"file": n + ".zip", "size": 1000}}, "xml": {t: {"file": n + ".xml", "size": 10}}}
          for n, t in (("G_A_1_Eng", "media"), ("G_B_1_Eng", "media"), ("G_C_1_Eng", "media"), ("G_R_1_Exh", "mediapc"),
                       ("G_I_1_Int", "media"))}
    p = O.plan_car(car, es)
    assert p["status"] == "te doen", p
    assert p["changes"] == {f"Exhaust_{lv}": "BMW_M3_21_Exh" for lv in LV}, "standaard alleen leesbare banken"
    assert sum(1 for b in p["banks"] if b["action"] == "niet kopieerbaar") == 4 and p["bytes"] == 1010
    assert p["props"] and "niet kopieerbaar" in p["props"][0]["note"]
    p2 = O.plan_car(car, es, include_encrypted=True)
    assert p2["changes"]["Engine_Stock"] == p2["changes"]["Engine_Street"] == "BMW_M3_21_Eng"
    assert p2["changes"]["Engine_Sport"] == "BMW_M3_21S_Eng" and p2["changes"]["Engine_Race"] == "BMW_M3_21R_Eng"
    assert p2["changes"]["Intake_Race"] == "BMW_M3_21_Int" and "Intake_Street" not in p2["changes"]
    assert p2["bytes"] == 5 * 1010
    # botsing met een bestaande originele naam: auto overslaan en melden
    es2 = dict(es, bmw_m3_21_exh={"name": "BMW_M3_21_Exh", "zip": {"media": {"file": "BMW_M3_21_Exh.zip", "size": 5}}})
    p3 = O.plan_car(car, es2)
    assert p3["status"] == "overgeslagen" and p3["changes"] == {} and "bestaat al" in p3["problems"][0], p3
    # ...maar een eerder door ModLab gemaakte kopie wordt hergebruikt
    p4 = O.plan_car(car, es2, created=["BMW_M3_21_Exh"])
    assert p4["status"] == "te doen" and p4["changes"]["Exhaust_Stock"] == "BMW_M3_21_Exh"
    assert any(b["action"] == "hergebruik" for b in p4["banks"]) and p4["bytes"] == 0
    # auto die al naar zijn eigen kopieën wijst: klaar (idempotent)
    own = {"code": "X_1", **{f"Exhaust_{lv}": "X_1_Exh" for lv in O.LEVELS}}
    assert O.plan_car(own, {"x_1_exh": {"zip": {"mediapc": {"size": 1}}}})["status"] == "klaar"
    s = O.summarize([p, p3, O.plan_car(own, {})])
    assert s["todo"] == 1 and s["skipped"] == 1 and s["done"] == 1 and s["copies"] == 1 and s["conflicts"], s
    # versleuteling herkennen en manifestregel uit bytes
    assert O.is_encrypted_zip(enc_zip("G_C_1")) and not O.is_encrypted_zip(rst_zip("G_R_1"))
    path, line = O.manifest_entry(rst_zip("G_R_1"), "mediapc/audio/enginesynth/BMW_M3_21_Exh.zip")
    assert path == "game:\\mediapc\\audio\\enginesynth\\bmw_m3_21_exh.zip" and 'direntries="5"' in line, line
    # bouw naar eigen kopie: basisnaam per eerste level, herkennen, parts opnieuw opbouwen
    assert O.own_base("MER_AMGGTR_17", ["Stock", "Street", "Sport"]) == "MER_AMGGTR_17"
    assert O.own_base("MER_AMGGTR_17", ["Race"]) == "MER_AMGGTR_17R"
    assert O.own_base("MER_AMGGTR_17", ["Race", "Sport"]) == "MER_AMGGTR_17S", "eerste level in spelvolgorde"
    assert O.is_own_name("MER_AMGGTR_17", "MER_AMGGTR_17R_Exh") and O.is_own_name("MER_AMGGTR_17", "mer_amggtr_17_int")
    assert not O.is_own_name("MER_AMGGTR_17", "G_V8TTM_MER_AMGGTR_17_Mod_1_Exh")
    assert not O.is_own_name("MER_AMGGTR_1", "MER_AMGGTR_17_Exh")
    parts = O.rebuild_parts({"Exhaust_Stock": "A_Exh", "Exhaust_Race": "B_Exh", "Engine_Stock": "A_Exh"})
    assert parts == [{"name": "A_Exh", "channels": ["Engine", "Exhaust"], "levels": ["Stock"]},
                     {"name": "B_Exh", "channels": ["Exhaust"], "levels": ["Race"]}], parts
    print("OK   pure functies (naam, plan, botsing, hergebruik, idempotent, versleuteling, manifest, eigen-kopienaam)")


# ============================================================================== deel 2
def sha(p):
    return hashlib.sha1(p.read_bytes()).hexdigest()


def test_app():
    tmp = Path(tempfile.mkdtemp(prefix="modlab_owncopy_"))
    game = tmp / "game"
    for d in ("media/Audio/ModularCars", "media/Audio/EngineSynth", "mediapc/Audio/ModularCars",
              "mediapc/Audio/EngineSynth"):
        (game / d).mkdir(parents=True)
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    me, pe = game / "media/Audio/EngineSynth", game / "mediapc/Audio/EngineSynth"
    for n in ("G_I6TM_A_1_Eng", "G_I6TM_B_1_Eng", "G_I6TM_I_1_Int"):
        (me / f"{n}.zip").write_bytes(enc_zip(n[:-4], n[-3:]))
        (me / f"{n}.xml").write_text("<EngineSynthParameters/>")
    (pe / "G_I6RST_S55_1_Exh.zip").write_bytes(rst_zip("G_I6RST_S55_1"))
    (pe / "G_I6RST_S55_1_Exh.xml").write_text("<EngineSynthParameters/>")
    # botsing: een originele bank met de naam die CAR_B zou krijgen
    (me / "CAR_B_Exh.zip").write_bytes(enc_zip("CAR_B"))
    (me / "CAR_B_Exh.xml").write_text("<x/>")
    eng = ("G_I6TM_A_1_Eng", "G_I6TM_A_1_Eng", "G_I6TM_B_1_Eng")
    exh = ("G_I6RST_S55_1_Exh",) * 3
    intk = ("G_I6TM_I_1_Int",) * 3
    raw_a = car_xml(eng, exh, intk)
    (game / "media/Audio/ModularCars/CAR_A-Engine.xml").write_bytes(raw_a)          # alleen in media
    (game / "mediapc/Audio/ModularCars/CAR_B-Engine.xml").write_bytes(raw_a)        # al in mediapc
    (game / "mediapc/Audio/ModularCars/CAR_C-Engine.xml").write_bytes(raw_a)
    (game / "zipmanifest.user.xml").write_bytes(b"\xef\xbb\xbf<ZipFiles>\r\n</ZipFiles>\r\n")
    before = {p: sha(p) for p in (game / "media").rglob("*") if p.is_file()}
    before_pc = {p: sha(p) for p in pe.glob("*")}

    os.environ["MODLAB_DATA"] = str(tmp / "data")
    os.environ["MODLAB_GAME_REF"] = str(game)
    os.environ["MODLAB_TOOL"] = str(ROOT / "vendor" / "fh6synth")
    os.environ["MODLAB_TELEMETRY_PORT"] = "0"
    from fastapi.testclient import TestClient
    import app as modlab
    c = TestClient(modlab.app)
    assert c.post("/api/cars/scan").status_code == 200
    for _ in range(100):
        s = c.get("/api/cars/scan").json()
        if s["state"] != "running":
            break
        time.sleep(0.05)
    assert s["state"] == "done" and s["cars"] == 3, s

    pv = c.post("/api/owncopy/preview", json={"scope": "all"}).json()
    sm = pv["summary"]
    assert sm["cars"] == 3 and sm["todo"] == 2 and sm["skipped"] == 1 and sm["copies"] == 2, sm
    assert any("CAR_B" in x and "bestaat al" in x for x in sm["conflicts"]), sm
    pv2 = c.post("/api/owncopy/preview", json={"scope": "codes", "codes": ["CAR_A"], "include_encrypted": True}).json()
    assert pv2["summary"]["copies"] == 4 and pv2["summary"]["encrypted"] == 3, pv2["summary"]
    assert c.post("/api/owncopy/preview", json={"scope": "make", "make": ""}).status_code == 400

    dry = c.post("/api/owncopy/apply", json={"scope": "all"}).json()
    assert dry["dry_run"] and dry["summary"]["todo"] == 2
    assert not list(pe.glob("CAR_*")), "dry-run schrijft niets"

    r = c.post("/api/owncopy/apply", json={"scope": "all", "include_encrypted": True, "dry_run": False}).json()
    assert r["started"], r
    for _ in range(200):
        st = c.get("/api/owncopy/status").json()
        if st["state"] != "running":
            break
        time.sleep(0.05)
    assert st["state"] == "done" and st["cars_done"] == 2, st
    for code in ("CAR_A", "CAR_C"):
        for n in (f"{code}_Eng", f"{code}R_Eng", f"{code}_Exh", f"{code}_Int"):
            assert (pe / f"{n}.zip").exists() and (pe / f"{n}.xml").exists(), n
        x = (game / f"mediapc/Audio/ModularCars/{code}-Engine.xml").read_text(encoding="utf-8-sig")
        assert f'Stock="{code}_Eng" Street="{code}_Eng" Sport="{code}_Eng" Race="{code}R_Eng"' in x, x
        assert f'Race="{code}_Exh"' in x and 'RST_BF_X' in x and "RST_TBO_I6V6" in x
    # leesbare bank: interne namen herschreven; versleutelde: 1-op-1
    zn = zipfile.ZipFile(pe / "CAR_A_Exh.zip").namelist()
    assert "Exh_Acc_CAR_A.txt" in zn and not any("S55" in n for n in zn), zn
    assert (pe / "CAR_A_Eng.zip").read_bytes() == (me / "G_I6TM_A_1_Eng.zip").read_bytes()
    assert not (pe / "CAR_B_Eng.zip").exists(), "auto met naambotsing hoort overgeslagen"
    # originelen onaangeroerd
    for p, h in before.items():
        assert sha(p) == h, f"origineel gewijzigd: {p}"
    for p, h in before_pc.items():
        assert sha(p) == h, f"bestaande mediapc-bank gewijzigd: {p}"
    assert (game / "mediapc/Audio/ModularCars/CAR_B-Engine.xml").read_bytes() == raw_a
    man = (game / "zipmanifest.user.xml").read_text(encoding="utf-8-sig")
    assert man.count("<Zip ") == 8 and "car_ar_eng.zip" in man and man.startswith("<ZipFiles>"), man

    # R4-1: FH6 Audio (auto kiezen) leest 'parts' uit de autolijst: die moet de eigen kopieën al tonen
    idx = json.loads((tmp / "data" / "cars" / "index.json").read_text())
    car_a = next(x for x in idx["cars"] if x["code"] == "CAR_A")
    assert {p["name"] for p in car_a["parts"]} == {"CAR_A_Eng", "CAR_AR_Eng", "CAR_A_Exh", "CAR_A_Int"}, car_a["parts"]

    # bouw naar eigen kopie: naamcontrole in FH6 Audio
    nc = c.get("/api/workbench/name-check", params={"name": "CAR_A", "vehicle": "CAR_A", "part": "Exh", "parts": "Exh,Eng",
                                                    "own": 1, "levels": "Stock,Street,Sport"}).json()
    assert nc["valid"] and nc["own_name"] == "CAR_A" and nc["suggestion"] == "CAR_A", nc
    assert any("vervangt de inhoud van eigen kopie CAR_A_Exh" in w for w in nc["warnings"]), nc
    assert nc["files"][:2] == ["CAR_A_Exh.zip", "CAR_A_Exh.xml"], nc["files"]
    nc = c.get("/api/workbench/name-check", params={"name": "CAR_A", "vehicle": "CAR_A", "own": 1, "levels": "Race"}).json()
    assert not nc["valid"] and nc["own_name"] == "CAR_AR", nc
    nc = c.get("/api/workbench/name-check", params={"name": "CAR_B", "vehicle": "CAR_B", "own": 1, "levels": "Stock"}).json()
    assert not nc["valid"] and any("niet door ModLab gemaakt" in x for x in nc["problems"]), nc
    nc = c.get("/api/workbench/name-check", params={"name": "CAR_A", "vehicle": "CAR_A"}).json()
    assert not nc["valid"], "zonder 'eigen kopie' blijft de G_<indeling>-vorm verplicht"
    assert c.post("/api/workbench/build", json={"name": "CAR_A", "vehicle": "CAR_A", "own_copy": True,
                                                "levels": ["Race"]}).status_code == 400

    # R4-2: installatieplan meldt wat er met eigen kopieën gebeurt (alleen controleren, niets geschreven)
    def fake_job(jid, name, parts, levels, own):
        jc = tmp / "data" / "jobs" / jid / "cfg"
        (jc / "out" / "mediapc" / "Audio" / "EngineSynth").mkdir(parents=True)
        for p_ in parts:
            (jc / "out" / "mediapc" / "Audio" / "EngineSynth" / f"{name}_{p_}.zip").write_bytes(rst_zip(name, p_))
        (jc / "config.json").write_text(json.dumps({"name": name, "channels": {p_: {} for p_ in parts}, "vehicle": "CAR_A",
                                                    "own_copy": own, "car": {"engine_xml": "CAR_A-Engine.xml", "levels": levels}}))
    fake_job("aaaaaaaaaaa1", "CAR_A", ["Exh", "Eng"], ["Stock", "Street", "Sport"], True)
    eff = c.post("/api/game/install", json={"job_id": "aaaaaaaaaaa1", "dry_run": True, "manifest": False}).json()["effect"]
    w = eff["own_copy_warnings"]
    assert eff["own_copy"] and any(x.startswith("vervangt de inhoud van eigen kopie CAR_A_Exh (Stock, Street, Sport)") for x in w), eff
    assert any(x.startswith("vervangt de inhoud van eigen kopie CAR_A_Eng (Stock, Street, Sport)") for x in w), w
    assert not any("CAR_AR_Eng" in x for x in w), "Race is niet gekozen: daar verandert niets"
    fake_job("aaaaaaaaaaa2", "G_I6TM_Test_Mod_1", ["Eng"], ["Stock", "Street", "Sport", "Race"], False)
    eff = c.post("/api/game/install", json={"job_id": "aaaaaaaaaaa2", "dry_run": True, "manifest": False}).json()["effect"]
    # 1.16: de eigen Race-motor CAR_AR_Eng blijft staan, ook al vinkte de build alle 4 levels aan (standaard)
    assert eff["race_kept"] == [{"channel": "Engine", "bank": "CAR_AR_Eng", "level": "Race"}], eff
    assert eff["levels"] == ["Stock", "Street", "Sport"] and eff["merged"] and not eff["replace_own_race"], eff
    assert "Race van motor (Engine) blijft CAR_AR_Eng" in eff["text"] and "keeps CAR_AR_Eng on Race" in eff["text_en"], eff
    assert not any("CAR_AR_Eng" in x for x in eff["own_copy_warnings"]), eff
    # uitdrukkelijk gekozen bij installeren: dan wel vervangen (met de oude melding)
    eff = c.post("/api/game/install", json={"job_id": "aaaaaaaaaaa2", "dry_run": True, "manifest": False,
                                            "replace_own_race": True}).json()["effect"]
    assert any("eigen kopie CAR_AR_Eng (Race) wordt vervangen door G_I6TM_Test_Mod_1_Eng" in x for x in eff["own_copy_warnings"]), eff
    assert "Eigen kopie:" in eff["text"] and not eff["race_kept"] and eff["levels"] == ["Stock", "Street", "Sport", "Race"]
    assert not (pe / "G_I6TM_Test_Mod_1_Eng.zip").exists(), "dry run schrijft niets"

    # R5: echt installeren werkt de autolijst bij (auto-record + engsynth), zonder 'Scan autolijst'
    # 1.16: de auto-xml in de build is oud (andere uitlaat, andere props): installeren past alleen de levels van de
    # build toe op de huidige auto-xml van de game, de rest blijft zoals het nu is
    jc = tmp / "data" / "jobs" / "aaaaaaaaaaa2" / "cfg" / "out" / "mediapc" / "Audio" / "ModularCars"
    jc.mkdir(parents=True)
    (jc / "CAR_A-Engine.xml").write_bytes(car_xml(["G_I6TM_Test_Mod_1_Eng"] * 3, ["G_STALE_1_Exh"] * 3, ["CAR_A_Int"] * 3)
                                          .replace(b"RST_BF_X", b"BF_OUD"))
    cur_xml = (game / "mediapc/Audio/ModularCars/CAR_A-Engine.xml").read_bytes()
    pl = c.post("/api/game/install", json={"job_id": "aaaaaaaaaaa2", "dry_run": True, "manifest": False}).json()
    row = next(f for f in pl["files"] if f["rel"].endswith("CAR_A-Engine.xml"))
    assert "alleen de levels van deze build" in row["note"] and "CAR_AR_Eng" in row["note"] and "note_en" in row, row
    r = c.post("/api/game/install", json={"job_id": "aaaaaaaaaaa2", "dry_run": False, "manifest": False})
    assert r.status_code == 200, r.text
    got = (game / "mediapc/Audio/ModularCars/CAR_A-Engine.xml").read_bytes()
    assert got.startswith(b"\xef\xbb\xbf") and b"\r\n" in got and b"G_STALE" not in got and b"BF_OUD" not in got, got
    assert got == cur_xml.replace(b'Stock="CAR_A_Eng" Street="CAR_A_Eng" Sport="CAR_A_Eng"',
                                  b'Stock="G_I6TM_Test_Mod_1_Eng" Street="G_I6TM_Test_Mod_1_Eng" Sport="G_I6TM_Test_Mod_1_Eng"'), got
    idx = json.loads((tmp / "data" / "cars" / "index.json").read_text())
    car_a = next(x for x in idx["cars"] if x["code"] == "CAR_A")
    assert car_a["Engine_Stock"] == "G_I6TM_Test_Mod_1_Eng" and car_a["Engine_Race"] == "CAR_AR_Eng", car_a
    assert car_a["Exhaust_Race"] == "CAR_A_Exh", "andere kanalen blijven zoals in de game"
    assert "G_I6TM_Test_Mod_1_Eng" in {p["name"] for p in car_a["parts"]}
    assert idx["engsynth"]["g_i6tm_test_mod_1_eng"]["zip"]["mediapc"]["file"] == "G_I6TM_Test_Mod_1_Eng.zip"
    assert c.post("/api/game/restore", json={"id": r.json()["backup"]}).status_code == 200
    assert (game / "mediapc/Audio/ModularCars/CAR_A-Engine.xml").read_bytes() == cur_xml
    # uitdrukkelijk: Race ook naar de nieuwe motor
    r = c.post("/api/game/install", json={"job_id": "aaaaaaaaaaa2", "dry_run": False, "manifest": False,
                                          "replace_own_race": True})
    assert r.status_code == 200, r.text
    idx = json.loads((tmp / "data" / "cars" / "index.json").read_text())
    car_a = next(x for x in idx["cars"] if x["code"] == "CAR_A")
    assert car_a["Engine_Race"] == "G_I6TM_Test_Mod_1_Eng", car_a
    assert c.post("/api/game/restore", json={"id": r.json()["backup"]}).status_code == 200
    idx = json.loads((tmp / "data" / "cars" / "index.json").read_text())
    car_a = next(x for x in idx["cars"] if x["code"] == "CAR_A")
    assert car_a["Engine_Race"] == "CAR_AR_Eng", "terugzetten werkt de autolijst ook bij"
    assert "g_i6tm_test_mod_1_eng" not in idx["engsynth"], "verwijderde bank weg uit de autolijst"

    # idempotent: opnieuw toepassen maakt niets dubbel
    pv3 = c.post("/api/owncopy/preview", json={"scope": "all", "include_encrypted": True}).json()["summary"]
    assert pv3["todo"] == 0 and pv3["done"] == 2 and pv3["skipped"] == 1, pv3
    assert c.post("/api/owncopy/apply", json={"scope": "all", "dry_run": False}).status_code == 400
    n_files = len(list(pe.glob("*")))

    # terugzetten via de bestaande back-uplijst
    bid = st["backup"]
    assert any(b["id"] == bid and b["label"].startswith("eigen kopie") for b in c.get("/api/game/backups").json())
    rr = c.post("/api/game/restore", json={"id": bid})
    assert rr.status_code == 200, rr.text
    assert not list(pe.glob("CAR_*")), "kopieën horen weg na terugzetten"
    assert not (game / "mediapc/Audio/ModularCars/CAR_A-Engine.xml").exists()
    assert (game / "mediapc/Audio/ModularCars/CAR_C-Engine.xml").read_bytes() == raw_a
    assert (game / "zipmanifest.user.xml").read_text(encoding="utf-8-sig").count("<Zip ") == 0
    assert n_files == len(before_pc) + 16
    print("OK   app: preview, dry-run, toepassen, botsing, idempotent, originelen, zipmanifest, terugzetten")


if __name__ == "__main__":
    test_pure()
    test_app()
    print("OK: alle fh6_owncopy-tests geslaagd")
