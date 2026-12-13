"""Test voor de handling-uitbreiding: back-up op de game-pc vóór schrijven, diff-preview, overzicht per auto
(plugins/fh6_handling_overview.py) en het tuning-blad (plugins/fh6_tuning.py).

    python tests/test_fh6_handling_game.py

Start de hele app met een nep-game-map (MODLAB_GAME_REF, lokaal), dus back-ups gaan naar data/backups/full."""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_fh6_handling import FFB, SURF, packet  # noqa: E402
from plugins import fh6_tuning as T  # noqa: E402


def test_pure():
    s = {"car": {"drivetrain": "RWD"}, "samples": 1000, "corner_samples": {"entry": 200, "mid": 300, "exit": 200},
         "understeer": {"entry": 0, "mid": 0.6, "exit": 0}, "oversteer": {"entry": 0, "mid": 0, "exit": 0.3},
         "wheelspin": 0.2, "lockup_front": 0.1, "lockup_rear": 0, "bottoming_front": 0.02, "bottoming_rear": 0,
         "tire_temp_avg_c": [90, 90, 80, 80]}
    a = T.tuning_advice(s)
    # mid-onderstuur (-3) + warme voorbanden (-1); achter: +2 en -2 heffen elkaar op -> geen advies
    assert a["arb_f"]["delta"] == -3 - 1 and "arb_r" not in a, a
    assert a["diff_acc_r"]["delta"] == -5 - 5 and "diff_acc_f" not in a, "RWD: geen voor-diff"
    assert "center" not in a, "koppelverdeling alleen bij AWD"
    assert a["final_drive"]["rel"] and a["final_drive"]["delta"] == -3
    assert a["brake_press"]["delta"] == -5 and a["brake_bal"]["delta"] == -2
    assert a["spring_f"]["delta"] == -5 + 8 and a["ride_f"]["delta"] == 0.5
    assert a["tire_f"]["delta"] == -1.0 and any("onderstuur" in w for w in a["arb_f"]["why"])
    assert T.tuning_advice(None) == {} and T.tuning_advice({"car": {}, "corner_samples": {}}) == {}
    # AWD: koppelverdeling en beide diffs
    a2 = T.tuning_advice({**s, "car": {"drivetrain": "AWD"}, "understeer": {"entry": 0, "mid": 0, "exit": 0.5},
                          "oversteer": {"entry": 0, "mid": 0, "exit": 0}})
    assert a2["center"]["delta"] == 5 and a2["diff_acc_f"]["delta"] == -5 - 5 and a2["diff_acc_r"]["delta"] == -5
    # basis + advies: afronden op de stap en binnen de grenzen
    v = T.apply_advice({"arb_f": 20, "spring_f": 100, "final_drive": 3.55, "tire_f": 15.2, "toe_r": 4.95},
                       {"arb_f": {"delta": -4, "rel": False}, "spring_f": {"delta": 3, "rel": True},
                        "final_drive": {"delta": -3, "rel": True}, "tire_f": {"delta": -1, "rel": False},
                        "toe_r": {"delta": 0.1, "rel": False}, "camber_f": {"delta": -0.2, "rel": False}})
    assert v == {"arb_f": 16, "spring_f": 103, "final_drive": 3.44, "tire_f": 15, "toe_r": 5}, v
    assert T.describe("final_drive", {"delta": -3, "rel": True}) == "−3%"
    assert T.describe("tire_f", {"delta": 0.5, "rel": False}) == "+0.5psi"
    try:
        T.clean_values({"arb_f": "99"})
        raise AssertionError("buiten bereik moet geweigerd worden")
    except Exception as e:
        assert "buiten" in str(getattr(e, "detail", e))
    assert T.clean_values({"tire_f": "28,5", "x": 1, "arb_r": ""}) == {"tire_f": 28.5}
    print("OK   tuning-advies (pure functies)")


def test_app():
    tmp = Path(tempfile.mkdtemp(prefix="modlab_handling_"))
    game = tmp / "game"
    for d in ("media/Audio", "media/Physics", "mediapc/Physics", "mediapc/Cars", "mediapc/Audio/ModularCars"):
        (game / d).mkdir(parents=True)
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    (game / "media/Physics/NatalSurfaceTypes.xml").write_text(SURF, newline="")
    (game / "media/ControllerFFB.ini").write_text(FFB, newline="")
    (game / "mediapc/Cars/BMW_E46M3_05.zip").write_bytes(b"PK" * 50)
    (game / "mediapc/Cars/BMW_E46M3_05.zip.bak").write_bytes(b"PK")
    (game / "mediapc/Cars/__folder_managed_by_vortex").write_text("")
    (game / "mediapc/Audio/ModularCars/AUD_RS5_11-Engine.xml").write_text("<ModularCar/>")
    (tmp / "data" / "cars").mkdir(parents=True)
    (tmp / "data/cars/index.json").write_text(json.dumps({"cars": [{"code": "AUD_RS5_11"}, {"code": "VW_GolfR_22"}],
                                                          "engsynth": {}}))
    os.environ.update(MODLAB_DATA=str(tmp / "data"), MODLAB_GAME_REF=str(game), MODLAB_TELEMETRY_PORT="0",
                      MODLAB_TOOL=str(ROOT / "vendor" / "fh6synth"))
    from fastapi.testclient import TestClient
    import app as modlab
    c = TestClient(modlab.app)

    # ---- preview met diff, installeren met back-up op de game-pc
    body = {"kind": "surfaces", "edits": {"Asphalt": {"FrictionScale": 1.1}}}
    pv = c.post("/api/handling/preview", json=body).json()
    f0 = pv["files"][0]
    assert f0["exists"] is False and pv["game_running"] is None
    assert '-\t\t\t<Friction ><FrictionScale value="1" />' in f0["diff"] and 'FrictionScale value="1.1"' in f0["diff"], f0["diff"]
    r = c.post("/api/handling/install", json={**body, "dry_run": False}).json()
    assert r["where"] == "game-pc", r
    dst = game / "mediapc/Physics/NatalSurfaceTypes.xml"
    assert 'FrictionScale value="1.1"' in dst.read_text()
    man = json.loads((tmp / "data/backups/full" / r["backup"] / "manifest.json").read_text())
    assert man["kind"] == "partial" and man["absent"] == ["mediapc/Physics/NatalSurfaceTypes.xml"] and not man["files"]
    # tweede install: nu bestaat het bestand, dus de vorige versie zit in de back-up
    first = dst.read_bytes()
    pv2 = c.post("/api/handling/preview", json={"kind": "surfaces", "edits": {"Asphalt": {"FrictionScale": 1.2}}}).json()
    assert 'value="1.1"' in pv2["files"][0]["diff"], "diff is t.o.v. wat de game NU gebruikt"
    r2 = c.post("/api/handling/install", json={"kind": "surfaces", "edits": {"Asphalt": {"FrictionScale": 1.2}},
                                               "dry_run": False}).json()
    man2 = json.loads((tmp / "data/backups/full" / r2["backup"] / "manifest.json").read_text())
    assert len(man2["files"]) == 1 and (tmp / "data/backups/full" / r2["backup"] / "files" /
                                       "mediapc/Physics/NatalSurfaceTypes.xml").read_bytes() == first
    bl = c.get("/api/handling/backups").json()
    assert {b["id"] for b in bl if b["where"] == "game-pc"} >= {r["backup"], r2["backup"]}
    # terugzetten (game-pc): eerst naar de stand van na de eerste install, dan helemaal weg
    rr = c.post("/api/handling/restore", json={"id": r2["backup"], "where": "game-pc"})
    assert rr.status_code == 200, rr.text
    assert dst.read_bytes() == first
    rr = c.post("/api/handling/restore", json={"id": r["backup"], "where": "game-pc"})
    assert rr.status_code == 200 and not dst.exists(), "bestand bestond eerst niet: na terugzetten weer weg"
    # verwijderen van een eigen FFB-versie gaat ook via de game-pc
    c.post("/api/handling/install", json={"kind": "ffb", "profile": "ControllerFFB.ini",
                                          "edits": {"DynFFBScale": "0.5"}, "dry_run": False})
    assert (game / "mediapc/ControllerFFB.ini").exists()
    rm = c.post("/api/handling/remove", json={"kind": "ffb", "profile": "ControllerFFB.ini"}).json()
    assert rm["removed"] and rm["where"] == "game-pc" and not (game / "mediapc/ControllerFFB.ini").exists()

    # ---- R5-5: kapotte NatalSurfaceTypes.xml in mediapc: regel tonen en herstellen uit media
    dst.write_text("<SurfaceTypes>\n<Asphalt>\n<oops\n</SurfaceTypes>\n", newline="")
    st = c.get("/api/handling/surfaces").json()["mediapc"]
    assert st["valid"] is False and st.get("line") and any(l["n"] == st["line"] for l in st["context"]), st
    assert st.get("error_en") and "line" in st["error_en"], st  # R6-8: Engelse melding voor de Engelse pagina
    from plugins import fh6_handling as FHH
    assert FHH.error_en("NatalSurfaceTypes.xml: sluit-tag van Asphalt ontbreekt") == \
        "NatalSurfaceTypes.xml: closing tag of Asphalt is missing"
    assert FHH.error_en("NatalSurfaceTypes.xml: <SurfaceTypes> niet gevonden") == "NatalSurfaceTypes.xml: <SurfaceTypes> not found"
    assert c.post("/api/handling/repair", json={"kind": "surfaces", "dry_run": True}).json()["dry_run"]
    rp = c.post("/api/handling/repair", json={"kind": "surfaces"}).json()
    assert rp["repaired"] and rp["where"] == "game-pc", rp
    assert dst.read_bytes() == (game / "media/Physics/NatalSurfaceTypes.xml").read_bytes()
    assert c.get("/api/handling/surfaces").json()["mediapc"]["valid"] is True
    assert c.post("/api/handling/repair", json={"kind": "surfaces"}).json()["repaired"] is False, "geldig: niets doen"
    dst.unlink()

    # ---- overzicht per auto
    ov = c.get("/api/handling/overview").json()
    rows = {x["code"]: x for x in ov["cars"]}
    assert ov["vortex"] and ov["car_zips"] == 1 and ov["audio_xmls"] == 1 and ov["indexed"]
    assert rows["BMW_E46M3_05"]["car_zip"]["size"] == 100 and rows["BMW_E46M3_05"]["baks"] == 1
    assert not rows["BMW_E46M3_05"]["in_index"] and rows["AUD_RS5_11"]["audio_xml"] and not rows["VW_GolfR_22"]["car_zip"]
    g = {x["path"]: x for x in ov["global"]}
    assert g["mediapc/Physics/NatalSurfaceTypes.xml"]["override"] is False

    # ---- tuning-blad
    tel = modlab.C.telemetry
    for _ in range(300):    # onderstuur midden in de bocht, auto 1234 (RWD)
        tel.feed(packet(AngularVelocityY=0.5, Accel=60, SlipAngleFL=1.2, SlipAngleFR=1.1,
                        SlipAngleRL=0.3, SlipAngleRR=0.3), "test")
    sl = c.get("/api/tuning/sheets").json()
    assert sl[0]["ordinal"] == 1234 and not sl[0]["saved"] and sl[0]["session_samples"] == 300
    s = c.get("/api/tuning/sheet/1234").json()
    assert s["live"] and s["advice_count"] >= 3
    row = {x["key"]: x for x in s["rows"]}
    assert row["arb_f"]["advice"] == "−3" and row["arb_f"]["advised"] is None, "zonder basis alleen de richting"
    s = c.post("/api/tuning/sheet/1234", json={"name": "BMW circuit", "code": "AUD_RS5_11",
                                               "base": {"arb_f": "20", "arb_r": "15", "tire_f": "30"},
                                               "snapshot": True}).json()
    row = {x["key"]: x for x in s["rows"]}
    assert row["arb_f"]["advised"] == 17 and row["arb_r"]["advised"] == 17 and row["tire_f"]["advised"] == 29.5
    assert s["summary_at"] and s["name"] == "BMW circuit"
    s = c.post("/api/tuning/sheet/1234", json={"take_advice": True}).json()
    assert s["own"]["arb_f"] == 17
    assert c.post("/api/tuning/sheet/1234", json={"base": {"arb_f": "abc"}}).status_code == 400
    assert c.post("/api/tuning/sheet/9999", json={"snapshot": True}).status_code == 400
    assert c.get("/api/tuning/sheet/../etc").status_code in (400, 404)
    # na een sessie-reset blijft het advies uit de bewaarde telemetrie komen
    tel.reset()
    s = c.get("/api/tuning/sheet/1234").json()
    assert not s["live"] and s["advice_count"] >= 3
    csv_text = c.get("/api/tuning/sheet/1234/export?fmt=csv").text
    assert csv_text.startswith("﻿groep;instelling") and "ARB voor;;20.0;−3;17" in csv_text, csv_text[:400]
    j = c.get("/api/tuning/sheet/1234/export?fmt=json").json()
    assert j["name"] == "BMW circuit" and j["base"]["arb_f"] == 20
    pr = c.get("/api/tuning/sheet/1234/print").text
    assert "Tuning-blad: BMW circuit" in pr and "<script" not in pr.replace("<button onclick", "")
    assert c.delete("/api/tuning/sheet/1234").json()["deleted"]
    assert not (tmp / "data/tuning/1234.json").exists()
    print("OK   app: back-up op game-pc, diff, herstel, overzicht, tuning-blad")


def test_smb_listdir():
    """SMB-mapoverzicht: de grootte komt uit het overzicht zelf (geen extra stat per bestand; bij mediapc/Cars
    met 700+ zips kostte dat ruim 10 s voor 'Per auto')."""
    import types
    calls = {"stat": 0}

    class Ent:
        def __init__(self, name, size, d=False):
            self.name, self._d = name, d
            self.smb_info = types.SimpleNamespace(end_of_file=size)

        def is_dir(self):
            return self._d

        def stat(self):
            calls["stat"] += 1
            raise AssertionError("stat() per bestand mag niet meer nodig zijn")

    fake = types.ModuleType("smbclient")
    fake.register_session = lambda *a, **k: None
    fake.scandir = lambda path, **k: iter([Ent(".", 0, True), Ent("B.zip", 1234), Ent("a", 0, True), Ent("A.zip.bak", 99)])
    old = sys.modules.get("smbclient")
    sys.modules["smbclient"] = fake
    try:
        from plugins.fh6_cars import SmbFS
        got = SmbFS("server", "c", "u", "p").listdir("mediapc/Cars")
    finally:
        if old is not None:
            sys.modules["smbclient"] = old
        else:
            sys.modules.pop("smbclient", None)
    assert [(e.name, e.is_dir, e.size) for e in got] == [("a", True, 0), ("A.zip.bak", False, 99), ("B.zip", False, 1234)], got
    assert calls["stat"] == 0
    print("OK   SMB-mapoverzicht zonder stat per bestand")


if __name__ == "__main__":
    test_pure()
    test_smb_listdir()
    test_app()
    print("OK: alle handling-game-tests geslaagd")
