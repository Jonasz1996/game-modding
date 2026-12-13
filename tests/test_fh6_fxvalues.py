"""Test voor plugins/fh6_pkfx.py en plugins/fh6_fxvalues.py (Effecten, PopcornFX).

    python tests/test_fh6_fxvalues.py

Gebruikt zelfgemaakte .pkfx-bestanden met dezelfde opbouw als die van de game (geen gamebestanden in de repo).
Met FH6_FMOD_DEVSET=<map met pkfx/**/*.pkfx> test hij ook echte effecten (lezen, getal aanpassen, lengte gelijk)."""
import io
import os
import struct
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from plugins import fh6_pkfx as P  # noqa: E402


def sstr(s):
    b = s.encode()
    return (bytes([0x80 | (len(b) >> 8), len(b) & 0xFF]) if len(b) > 127 else bytes([len(b)])) + b


def make_pkfx(values=(0.25, 1.5, 40.0), extra=b""):
    """Mini-.pkfx: header, klassentabel, objectdata met 8-lane-constanten (niet uitgelijnd), stringtabel."""
    classes = ["CParticleEffect", "CLayerCompileCache"]
    names = classes + ["__a_PG_BackFireIntensity", "SpawnCount", "Library/PG/Textures/backfire.tif", "x" * 150]
    body = b"\x20" + struct.pack("<I", 0) + b"\x02\x00\x01\x00"
    body += b"\x13\x00\x00\x00\x20\x01\x00\x00\x00" + b"\x07"   # 1 byte: constanten komen niet uitgelijnd
    for i, v in enumerate(values):
        body += struct.pack("<f", v) * (8 if i % 2 == 0 else 4) + b"\x69\x00\x00\x60" * 20
    body += struct.pack("<f", 9.0) * 3 + extra   # te kort voor een reeks
    table = struct.pack("<II", 1, 1) + struct.pack("<II", 1, 2)
    stroff = 0x20 + len(table) + len(body)
    head = struct.pack("<IIIIII8s", P.MAGIC, 0x01031302, 21110, 2, len(classes), stroff, b"\0" * 8)
    st = struct.pack("<I", len(names)) + b"".join(sstr(n) for n in names)
    return head + table + body + st


def test_format():
    raw = make_pkfx()
    d = P.summary(raw)
    assert d["build"] == 21110 and d["objects"] == 2 and d["class_names"] == ["CParticleEffect", "CLayerCompileCache"]
    assert d["attributes"] == ["PG_BackFireIntensity"] and d["textures"] == ["Library/PG/Textures/backfire.tif"]
    assert d["fields"] == ["SpawnCount"]
    vals = [(c["value"], c["lanes"]) for c in d["constants"]]
    assert vals == [(0.25, 8), (1.5, 4), (40.0, 8)], vals
    c = d["constants"][1]
    new = P.patch(raw, [{"id": c["id"], "from": 1.5, "value": 3.0}])
    assert len(new) == len(raw)
    assert [x["value"] for x in P.constants(new)] == [0.25, 3.0, 40.0]
    diff = [i for i in range(len(raw)) if raw[i] != new[i]]
    assert diff and min(diff) >= c["off"] and max(diff) < c["off"] + 16, "alleen die reeks verandert"
    for bad in ([{"id": c["id"], "from": 2.0, "value": 1}], [{"id": "40:8", "value": 1}],
                [{"id": c["id"], "value": float("nan")}], [{"id": "999999:8", "value": 1}],
                [{"id": c["id"], "value": 1}, {"id": c["id"], "value": 2}]):
        try:
            P.patch(raw, bad)
            raise AssertionError(f"moet weigeren: {bad}")
        except P.PkfxError:
            pass
    for bad in (b"", b"\0" * 64, raw[:40]):
        try:
            P.header(bad)
            raise AssertionError("kapot bestand moet weigeren")
        except P.PkfxError:
            pass
    print("OK   formaat (.pkfx-header, strings, constanten, patch)")


def test_devset():
    d = os.environ.get("FH6_FMOD_DEVSET")
    if not d:
        print("--   echte effecten overgeslagen (zet FH6_FMOD_DEVSET)")
        return
    files = sorted(Path(d).glob("pkfx/**/*.pkfx"))
    assert files
    for f in files:
        raw = f.read_bytes()
        s = P.summary(raw)
        if s["constants"]:
            c = s["constants"][len(s["constants"]) // 2]
            new = P.patch(raw, [{"id": c["id"], "from": c["value"], "value": c["value"] * 1.5}])
            assert len(new) == len(raw) and sum(a != b for a, b in zip(raw, new)) <= 4 * c["lanes"]
            assert P.summary(new)["strings_at"] == s["strings_at"]
        print(f"OK   {f.name}: {s['objects']} objecten, {len(s['constants'])} getallen, {s['blocks']} blokken")


def test_app():
    tmp = Path(tempfile.mkdtemp(prefix="modlab_fxv_"))
    game = tmp / "game"
    (game / "media/Audio").mkdir(parents=True)
    (game / "mediapc").mkdir()
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    bf, ex = make_pkfx(), make_pkfx((0.5, 2.0, 7.5, 0.05))
    stub = make_pkfx(())[:0] + struct.pack("<IIIIII8s", P.MAGIC, 0x01031302, 21110, 0, 0, 0x24, b"\0" * 8) + b"\0" * 8
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("particles/car/car_backfire.pkfx", bf)
        z.writestr("particles/car/car_exhaust_fire.pkfx", ex)
        z.writestr("library/pg/templates/stub.pkfx", stub)
        z.writestr("PopcornBanks.xml", "<x/>")
    (game / "media/PopcornFX.zip").write_bytes(buf.getvalue())
    os.environ.update(MODLAB_DATA=str(tmp / "data"), MODLAB_GAME_REF=str(game), MODLAB_TELEMETRY_PORT="0",
                      MODLAB_TOOL=str(ROOT / "vendor" / "fh6synth"))
    from fastapi.testclient import TestClient
    import app as modlab
    c = TestClient(modlab.app)

    ls = c.get("/api/fxvalues/list").json()
    assert "effects" in ls, ls
    paths = [e["path"] for e in ls["effects"]]
    assert paths == ["particles/car/car_backfire.pkfx", "particles/car/car_exhaust_fire.pkfx"], paths
    assert all(e["group"] == "car" and e["hint"] for e in ls["effects"])
    assert len(c.get("/api/fxvalues/list", params={"all": True}).json()["effects"]) == 3
    ef = c.get("/api/fxvalues/effect", params={"path": "particles/car/car_backfire.pkfx"}).json()
    cs = ef["info"]["constants"]
    assert [x["value"] for x in cs] == [0.25, 1.5, 40.0] and ef["info"]["attributes"] == ["PG_BackFireIntensity"]
    assert ef["loose"] == "mediapc/PopcornFX/particles/car/car_backfire.pkfx" and not ef["loose_exists"]
    assert c.get("/api/fxvalues/effect", params={"path": "../../x.pkfx"}).status_code == 400
    assert c.get("/api/fxvalues/effect", params={"path": "particles/none.pkfx"}).status_code == 404

    rec = {"edits": [{"id": cs[2]["id"], "from": 40.0, "value": 80.0}]}
    assert c.post("/api/fxvalues/install", json={"path": "particles/car/car_backfire.pkfx", "recipe": {"edits": []}}).status_code == 400
    bad = {"edits": [{"id": cs[2]["id"], "from": 41.0, "value": 80.0}]}
    assert c.post("/api/fxvalues/install", json={"path": "particles/car/car_backfire.pkfx", "recipe": bad}).status_code == 400
    dl = c.post("/api/fxvalues/build", json={"path": "particles/car/car_backfire.pkfx", "recipe": rec})
    assert dl.status_code == 200 and [x["value"] for x in P.constants(dl.content)] == [0.25, 1.5, 80.0]
    r = c.post("/api/fxvalues/install", json={"path": "particles/car/car_backfire.pkfx", "recipe": rec})
    assert r.status_code == 200, r.text
    own = game / "mediapc/PopcornFX/particles/car/car_backfire.pkfx"
    assert own.is_file() and [x["value"] for x in P.constants(own.read_bytes())] == [0.25, 1.5, 80.0]
    assert zipfile.ZipFile(game / "media/PopcornFX.zip").read("particles/car/car_backfire.pkfx") == bf, "media blijft"
    assert c.get("/api/fxvalues/list").json()["effects"][0]["installed"]
    mc = [i for i in c.get("/api/mycopies").json()["items"] if i["kind"] == "effect"]
    assert len(mc) == 1 and mc[0]["id"] == "particles/car/car_backfire.pkfx", mc

    # vervangen door een ander effect (+ getal daarvan aanpassen)
    ecs = P.constants(ex)
    rec2 = {"swap": "particles/car/car_exhaust_fire.pkfx", "edits": [{"id": ecs[0]["id"], "from": 0.5, "value": 0.6}]}
    r = c.post("/api/fxvalues/install", json={"path": "particles/car/car_backfire.pkfx", "recipe": rec2})
    assert r.status_code == 200, r.text
    assert [x["value"] for x in P.constants(own.read_bytes())] == [0.6, 2.0, 7.5, 0.05]

    # terug via Mijn eigen kopieën: losse bestand weg (was er niet vóór ModLab)
    r = c.post("/api/mycopies/revert", json={"kind": "effect", "id": "particles/car/car_backfire.pkfx", "dry_run": False})
    assert r.status_code == 200, r.text
    assert not own.exists()

    # bestaand los bestand van een andere mod komt terug
    own.write_bytes(b"andere mod")
    r = c.post("/api/fxvalues/install", json={"path": "particles/car/car_backfire.pkfx", "recipe": rec})
    assert r.status_code == 200 and own.read_bytes() != b"andere mod"
    assert c.post("/api/fxvalues/revert", json={"path": "particles/car/car_backfire.pkfx"}).status_code == 200
    assert own.read_bytes() == b"andere mod"
    print("OK   app (lijst, effect, bouwen, installeren, vervangen, eigen kopie, terugzetten)")


if __name__ == "__main__":
    test_format()
    test_devset()
    test_app()
    print("alle effecten-tests geslaagd")
