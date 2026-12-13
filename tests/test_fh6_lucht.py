"""Test voor plugins/fh6_lucht_build.py en plugins/fh6_lucht.py (Lucht & tijd, TimeOfDay_Brio.ppr).

    python tests/test_fh6_lucht.py

Gebruikt een zelfgemaakte TimeOfDay-achtige .ppr (geen gamebestanden in de repo). Met FH6_TIMEOFDAY=<pad naar het
origineel> test hij ook het echte bestand (alle presets bouwen, aantal geraakte velden per schuif)."""
import os
import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from plugins.fh6_ppr import Ppr, Block, Field, encode_curve  # noqa: E402
from plugins import fh6_lucht_build as B  # noqa: E402


def make_tod():
    doc = Ppr(3, [], 0, [])
    S = doc.string_index
    gid = iter(range(10 ** 6))

    def f(kind, name, raw):
        return Field(kind, S(name), S("%08x-0000-4000-8000-%012x" % (0xdef, next(gid))), raw)

    hours = lambda *ys: encode_curve([{"cubic": False, "keys": [[i * 24 / (len(ys) - 1), y] for i, y in enumerate(ys)]}])
    frac = lambda *ys: encode_curve([{"cubic": True, "keys": [[i / (len(ys) - 1), y, 0, 0, 0, 0] for i, y in enumerate(ys)]}])
    colc = encode_curve([{"cubic": False, "keys": [[0, 0.2, 0.2, 0.4, 1], [0.27, 1, 0.8, 0.6, 1], [0.5, 1, 1, 1, 1],
                                                   [0.75, 1, 0.7, 0.5, 1], [1, 0.2, 0.2, 0.4, 1]]}], color=True)
    fl = lambda v: struct.pack("<f", v)
    doc.root = S("TimeOfDay")
    sky = Block(S("Sky"), 0, 0, S("Brio_Sky"))
    sky.fields = [f(5, "SkyIntensity", hours(0.1, 0.1, 1, 1, 0.1)), f(6, "SunColor", colc),
                  f(2, "StarIntensity", fl(1.0)), f(5, "Sun.Intensity", frac(0, 1, 2, 1, 0)),
                  f(7, "HorizonTint", struct.pack("<4f", 0.5, 0.5, 0.5, 1)), f(0, "Enabled", struct.pack("<i", 1))]
    fog = Block(S("Fog"), 0, 0, S("Brio_Fog"))
    fog.fields = [f(2, "Fog.Density", fl(0.02)), f(5, "HeightFogDensity", hours(0.5, 0.5, 0.5)),
                  f(4, "Fog.Range", struct.pack("<2f", 10, 1000))]
    doc.blocks = [sky, fog]
    return doc.dump()


def test_build():
    raw = make_tod()
    assert Ppr.parse(raw).dump() == raw
    out, cnt = B.build(raw, B.validate(B.preset("original")))
    assert out == raw and cnt == {}
    cfg = B.validate(B.preset("dark_nights"))
    out, cnt = B.build(raw, cfg)
    d = Ppr.parse(out)
    sk = d.get(d.block("Brio_Sky"), "SkyIntensity")[0]["keys"]
    assert abs(sk[0][1] - 0.03) < 1e-6 and abs(sk[2][1] - 1.0) < 1e-6 and abs(sk[4][1] - 0.03) < 1e-6, sk  # 0h en 24h ×0,3, 12h niet
    assert abs(d.get(d.block("Brio_Sky"), "StarIntensity") - 1.8) < 1e-6
    assert cnt["night"]["fields"] == 1 and cnt["stars"]["fields"] == 1, cnt
    out, cnt = B.build(raw, B.validate(B.preset("clear")))
    d = Ppr.parse(out)
    assert abs(d.get(d.block("Brio_Fog"), "Fog.Density") - 0.007) < 1e-6
    assert abs(d.get(d.block("Brio_Fog"), "HeightFogDensity")[0]["keys"][1][1] - 0.175) < 1e-6
    assert d.get(d.block("Brio_Fog"), "Fog.Range") == [10, 1000], "Range is geen dichtheid"
    out, cnt = B.build(raw, B.validate(B.preset("golden")))
    d = Ppr.parse(out)
    c = d.get(d.block("Brio_Sky"), "SunColor")[0]["keys"]
    assert abs(c[1][3] - 0.6 * 0.8) < 1e-6 and abs(c[2][3] - 1.0) < 1e-6 and abs(c[3][3] - 0.5 * 0.8) < 1e-6, c  # 6:29 en 18:00 warm, 12:00 niet
    s = d.get(d.block("Brio_Sky"), "Sun.Intensity")[0]["keys"]
    assert abs(s[2][1] - 2.2) < 1e-6, "kubische curve 0..1 schaalt mee"
    # eigen regels
    cfg = B.validate({"rules": [{"field": "HorizonTint", "op": "tint", "value": [1, 0.5, 2]},
                                {"type": "Fog", "field": "fog.range", "op": "mul", "value": 2}]})
    d = Ppr.parse(B.build(raw, cfg)[0])
    assert d.get(d.block("Brio_Sky"), "HorizonTint") == [0.5, 0.25, 1.0, 1.0]
    assert d.get(d.block("Brio_Fog"), "Fog.Range") == [20, 2000]
    for bad in ({"sliders": {"fog": 9}}, {"rules": [{"op": "mul", "value": 2}]}, {"rules": [{"field": "x", "op": "kill"}]},
                {"rules": [{"field": "x", "op": "tint", "value": [1, 2]}]}):
        try:
            B.validate(bad)
            raise AssertionError(bad)
        except B.BuildError:
            pass
    cat = B.catalog(raw)
    assert cat["blocks"] == 2 and {t["type"] for t in cat["types"]} == {"Sky", "Fog"}
    assert B.field_values(raw, "*fog*")[0]["field"] == "Fog.Density"
    real = os.environ.get("FH6_TIMEOFDAY")
    if real and Path(real).is_file():
        b = Path(real).read_bytes()
        assert Ppr.parse(b).dump() == b
        for p in B.PRESETS:
            _, cnt = B.build(b, B.validate(B.preset(p)))
            print(f"     echt bestand, preset {p}: {cnt}")
    print("OK   opbouw (schuifjes, uurvensters, tint, eigen regels, validatie)")


def test_app():
    raw = make_tod()
    tmp = Path(tempfile.mkdtemp(prefix="modlab_lucht_"))
    game = tmp / "game"
    for d in ("media/Audio", "media/TimeOfDay", "mediapc/TimeOfDay"):
        (game / d).mkdir(parents=True)
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    (game / "media/TimeOfDay/TimeOfDay_Brio.ppr").write_bytes(raw)
    os.environ.update(MODLAB_DATA=str(tmp / "data"), MODLAB_GAME_REF=str(game), MODLAB_TELEMETRY_PORT="0",
                      MODLAB_TOOL=str(ROOT / "vendor" / "fh6synth"))
    from fastapi.testclient import TestClient
    import app as modlab
    c = TestClient(modlab.app)
    st = c.get("/api/lucht/status").json()
    assert st["error"] is None and st["media"] and not st["mediapc"] and not st["installed"], st
    cf = c.get("/api/lucht/config").json()
    assert set(cf["presets"]) == set(B.PRESETS) and "fog" in cf["sliders"]
    assert c.get("/api/lucht/catalog").json()["blocks"] == 2
    pv = c.post("/api/lucht/preview", json={"config": B.preset("moody")}).json()
    assert pv["action"] == "create" and pv["count"]["fog"]["fields"] == 2, pv
    assert not (game / "mediapc/TimeOfDay/TimeOfDay_Brio.ppr").exists()
    r = c.post("/api/lucht/install", json={"config": B.preset("moody")})
    assert r.status_code == 200, r.text
    own = game / "mediapc/TimeOfDay/TimeOfDay_Brio.ppr"
    d = Ppr.parse(own.read_bytes())
    assert abs(d.get(d.block("Brio_Fog"), "Fog.Density") - 0.036) < 1e-6
    assert (game / "media/TimeOfDay/TimeOfDay_Brio.ppr").read_bytes() == raw
    assert c.get("/api/lucht/status").json()["installed"]
    # opnieuw: bouwt vanuit de basis (stapelt niet)
    assert c.post("/api/lucht/install", json={"config": B.preset("moody")}).status_code == 200
    d = Ppr.parse(own.read_bytes())
    assert abs(d.get(d.block("Brio_Fog"), "Fog.Density") - 0.036) < 1e-6
    mc = c.get("/api/mycopies").json()
    assert any(i["kind"] == "sky" and i["in_game"] for i in mc["items"]), mc
    # iets anders verandert het bestand -> 409 tot nieuwe basis
    own.write_bytes(raw)
    assert c.post("/api/lucht/install", json={"config": B.preset("clear")}).status_code == 409
    assert c.post("/api/lucht/install", json={"config": B.preset("clear"), "rebase": True}).status_code == 200
    # verwijderen: basis kwam nu uit mediapc -> die komt terug
    assert c.post("/api/lucht/uninstall").status_code == 200
    assert own.read_bytes() == raw
    bl = c.get("/api/lucht/backups").json()
    assert len(bl) >= 4 and bl[-1]["absent"]
    assert c.post("/api/lucht/restore", json={"id": bl[-1]["id"]}).status_code == 200
    assert not own.exists(), "eerste back-up = er stond nog niets in mediapc"
    assert c.post("/api/lucht/preview", json={"config": {"sliders": {"fog": 99}}}).status_code == 400
    print("OK   app: voorbeeld, installeren, basis, nieuwe basis, verwijderen, back-ups, eigen kopieën")


if __name__ == "__main__":
    test_build()
    test_app()
    print("alle Lucht & tijd-tests geslaagd")
