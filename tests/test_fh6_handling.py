"""Test voor plugins/fh6_handling.py zonder Docker of game: python tests/test_fh6_handling.py

Bouwt een nep-game-map met kleine, zelfgemaakte bestanden (geen game-data), en controleert telemetrie-parsing,
de analyse, de ondergrond- en FFB-editor (incl. back-up en terugzetten) en het inpakken van een automap."""
import io
import struct
import sys
import tempfile
import zipfile
from pathlib import Path


def raw_text(p):
    """Tekst zonder regeleinde-omzetting (Path.read_text(newline=) bestaat pas vanaf Python 3.13)."""
    with open(p, encoding="utf-8", newline="") as f:
        return f.read()

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from plugins import fh6_handling as H  # noqa: E402
from plugins.fh6_cars import LocalFS  # noqa: E402

SURF = """<?xml version="1.0" ?>\r
<Root>\r
\t<SurfaceCategories><Car /></SurfaceCategories>\r
\t<SurfaceTypes>\r
\t\t<Asphalt Category="HardWorld">\r
\t\t\t<Friction ><FrictionScale value="1" /><OffRoadness value="0" />\r
\t\t\t<VelDepFriction ><VelPeak0 value="0" /><VelPeak value="8" /></VelDepFriction>\r
\t\t\t<CarWorldCollFricMods><FrictionScale0 value="1.0" /></CarWorldCollFricMods></Friction>\r
\t\t\t<SteerTorque ><FrictionTorqueScale value="1.0" /></SteerTorque>\r
\t\t\t<SkidData ><ColorRed value="0" /></SkidData><DebugColor ><ColorRed value="80" /></DebugColor>\r
\t\t</Asphalt>\r
\t\t<Dirt Category="SoftWorld">\r
\t\t\t<Friction ><FrictionScale value="0.8" /><OffRoadness value="1" /></Friction>\r
\t\t\t<SteerTorque ><FrictionTorqueScale value="0.5" /></SteerTorque>\r
\t\t</Dirt>\r
\t</SurfaceTypes>\r
</Root>\r
"""
FFB = "DynFFBScale 0.42\r\nDynFFBMaxForce 1\r\nSteerTorqueShouldSmooth false\r\n"
WHEEL = "VendorProduct 0x046dc266\r\nFriendlyName LogitechG923 PS4\r\nDynFFBScale 1.0\r\nRoadFeelScaleAsphalt 0.6\r\n"


def packet(**over):
    vals = {name: (0.0 if t == "f" else 0) for name, t in H.FIELDS}
    vals.update(IsRaceOn=1, CarOrdinal=1234, CarClass=3, CarPerformanceIndex=700, DrivetrainType=1,
                NumCylinders=6, Speed=30.0, CurrentEngineRpm=5000.0, EngineMaxRpm=7500.0, Gear=3)
    for w in H._W:
        vals[f"TireTemp{w}"] = 180.0
        vals[f"SuspNorm{w}"] = 0.5
    vals.update(over)
    return H.PACKET.pack(*[vals[n] for n, _ in H.FIELDS]) + b"\x00"


def main():
    tmp = Path(tempfile.mkdtemp())
    game = tmp / "share" / "Games" / "FH6"
    (game / "media" / "Audio").mkdir(parents=True)
    (game / "media" / "Physics").mkdir(parents=True)
    (game / "mediapc" / "Physics").mkdir(parents=True)
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    (game / "media" / "Physics" / "NatalSurfaceTypes.xml").write_text(SURF, newline="")
    (game / "mediapc" / "Physics" / "NatalSurfaceTypes.xml").write_text(SURF.replace("<Dirt Category", "0.00 />"), newline="")
    (game / "media" / "ControllerFFB.ini").write_text(FFB, newline="")
    with zipfile.ZipFile(game / "media" / "wheeltunablesettingspc.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("ControllerFFB-0X046DC266.ini", WHEEL)
    car = tmp / "share" / "mods" / "BMW_E46M3_05"
    (car / "materials").mkdir(parents=True)
    (car / "empty").mkdir()
    (car / "BMW_E46M3_05.carbin").write_bytes(b"carbin")
    (car / "materials" / "a.materialbin").write_bytes(b"m" * 100)

    class C:
        DATA = tmp / "data"
        game_fs = staticmethod(lambda: LocalFS(game))
        share_fs = staticmethod(lambda: LocalFS(tmp / "share"))
        game_path = staticmethod(lambda: "Games/FH6")

    import os
    os.environ["MODLAB_TELEMETRY_PORT"] = "0"
    app = FastAPI()
    H.register(app, C)
    c = TestClient(app)

    # ---- telemetrie
    assert H.PACKET.size == 323
    t = C.telemetry
    for _ in range(300):   # onderstuur midden in de bocht: voor slipt veel meer
        t.feed(packet(AngularVelocityY=0.5, Accel=60, SlipAngleFL=1.2, SlipAngleFR=1.1,
                      SlipAngleRL=0.3, SlipAngleRR=0.3), "test")
    for _ in range(200):   # wielspin bij gas (RWD)
        t.feed(packet(Accel=255, SlipRatioRL=1.6, SlipRatioRR=1.5), "test")
    t.feed(b"kort", "test")
    live = c.get("/api/handling/telemetry/live").json()
    assert live["car"]["drivetrain"] == "RWD" and live["gear"] == 3, live
    assert abs(live["wheels"]["FL"]["temp_c"] - 82.2) < 0.1
    a = c.get("/api/handling/telemetry/analysis").json()["summary"]
    assert a["understeer"]["mid"] > 0.9, a["understeer"]
    assert a["wheelspin"] > 0.9
    titles = [x["title"] for x in a["advice"]]
    assert any("Onderstuur midden" in x for x in titles) and any("Wielspin" in x for x in titles), titles
    assert c.get("/api/handling/telemetry/status").json()["bad_packets"] == 1
    c.post("/api/handling/telemetry/record", json={"on": True})
    t.feed(packet(), "test")
    t._hist_t = 0
    t.feed(packet(), "test")
    c.post("/api/handling/telemetry/record", json={"on": False})
    recs = c.get("/api/handling/telemetry/recordings").json()
    assert recs and c.get("/api/handling/telemetry/recordings/" + recs[0]["name"]).text.startswith("t,speed_kmh")

    # ---- ondergrond
    s = c.get("/api/handling/surfaces").json()
    assert s["mediapc"]["exists"] and s["mediapc"]["valid"] is False, s["mediapc"]
    names = {x["name"]: x for x in s["surfaces"]}
    assert names["Dirt"]["params"]["FrictionScale"] == 0.8
    assert c.post("/api/handling/preview", json={"kind": "surfaces", "edits": {"Dirt": {"FrictionScale": 9}}}).status_code == 400
    assert c.post("/api/handling/preview", json={"kind": "surfaces", "edits": {"Dirt": {"ColorRed": 1}}}).status_code == 400
    body = {"kind": "surfaces", "edits": {"Dirt": {"FrictionScale": 0.9}, "Asphalt": {"FrictionTorqueScale": 1.25}}}
    pv = c.post("/api/handling/preview", json=body).json()
    assert len(pv["files"][0]["changes"]) == 2
    r = c.post("/api/handling/install", json={**body, "dry_run": False}).json()
    out = (game / "mediapc" / "Physics" / "NatalSurfaceTypes.xml").read_bytes().decode()
    assert '<FrictionScale value="0.9" />' in out and '<FrictionTorqueScale value="1.25" />' in out
    assert '<FrictionScale0 value="1.0" />' in out and "\r\n" in out and H.validate_xml(out) is None
    assert c.get("/api/handling/surfaces").json()["mediapc"]["valid"] is True
    z = zipfile.ZipFile(io.BytesIO(c.post("/api/handling/download", json=body).content))
    assert "mediapc/Physics/NatalSurfaceTypes.xml" in z.namelist()
    # terugzetten: de (kapotte) oude versie komt terug
    c.post("/api/handling/restore", json={"id": r["backup"]})
    assert "0.00 />" in (game / "mediapc" / "Physics" / "NatalSurfaceTypes.xml").read_text()
    rm = c.post("/api/handling/remove", json={"kind": "surfaces"}).json()
    assert rm["removed"] and not (game / "mediapc" / "Physics" / "NatalSurfaceTypes.xml").exists()

    # ---- FFB
    prof = c.get("/api/handling/ffb").json()["profiles"]
    assert [p["id"] for p in prof] == ["ControllerFFB.ini", "ControllerFFB-0X046DC266.ini"]
    assert prof[1]["name"] == "LogitechG923 PS4"
    body = {"kind": "ffb", "profile": "ControllerFFB-0X046DC266.ini", "edits": {"RoadFeelScaleAsphalt": "0.8"}}
    c.post("/api/handling/install", json={**body, "dry_run": False}).raise_for_status()
    w = raw_text((game / "mediapc" / "wheeltunablesettingspc" / "ControllerFFB-0X046DC266.ini"))
    assert "RoadFeelScaleAsphalt 0.8\r\n" in w and "DynFFBScale 1.0\r\n" in w
    assert c.post("/api/handling/preview", json={"kind": "ffb", "profile": "ControllerFFB.ini",
                                                 "edits": {"SteerTorqueShouldSmooth": "ja"}}).status_code == 400
    g = c.get("/api/handling/ffb/ControllerFFB-0X046DC266.ini").json()
    assert g["override"] and any(p["current"] == "0.8" for p in g["params"])

    # ---- automap inpakken
    d = c.post("/api/handling/pack", json={"source": "mods/BMW_E46M3_05"}).json()
    assert d["dry_run"] and d["files"] == 2 and d["carbin"] and not d["exists"], d
    for i in range(3):
        r = c.post("/api/handling/pack", json={"source": "mods/BMW_E46M3_05", "dry_run": False})
        assert r.status_code == 200, r.text
    cars = game / "mediapc" / "Cars"
    assert sorted(p.name for p in cars.iterdir()) == ["BMW_E46M3_05.zip", "BMW_E46M3_05.zip.bak", "BMW_E46M3_05.zip.bak.1"]
    zn = zipfile.ZipFile(cars / "BMW_E46M3_05.zip").namelist()
    assert "BMW_E46M3_05.carbin" in zn and "materials/a.materialbin" in zn and "empty/" in zn, zn
    assert c.post("/api/handling/pack", json={"source": "mods/../x"}).status_code == 400
    assert c.post("/api/handling/pack", json={"source": "Games/FH6/mediapc/Cars"}).status_code == 400
    br = c.post("/api/handling/pack/browse", json={"path": "mods/BMW_E46M3_05"}).json()
    assert br["looks_like_car"] and br["dirs"] == ["empty", "materials"]

    # ---- back-ups
    assert len(c.get("/api/handling/backups").json()) >= 3
    print("OK: alle fh6_handling-tests geslaagd")


if __name__ == "__main__":
    main()
