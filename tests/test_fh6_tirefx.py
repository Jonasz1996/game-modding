"""Test voor plugins/fh6_tirefx.py (FH6 Bandenrook & spray).

    python tests/test_fh6_tirefx.py

Pure functies (herkennen van soort/eigenschap, schalen, kleur mengen) en de hele app met een nep-game-map: preset
toepassen (voorbeeld en opslaan als eigen kopie in mediapc), opnieuw toepassen vanaf het origineel (niet opstapelen),
handmatige waarde, terug naar origineel via Mijn eigen kopieën, community-bestand niet weghalen."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from plugins import fh6_tirefx as F  # noqa: E402

# verzonnen structuur: het echte bestand is niet gedocumenteerd; de plugin mag niet van één vorm afhangen
TIRE = ('<?xml version="1.0" encoding="utf-8"?>\r\n<TireEffects>\r\n'
        '  <!-- asfalt -->\r\n'
        '  <Surface name="Tarmac">\r\n'
        '    <Effect name="TireSmoke" SpawnRate="40" Lifetime="2.50" Size="1.0" Alpha="0.80" Color="0.6, 0.6, 0.6, 1.0"/>\r\n'
        '    <SmokeColour r="0.55" g="0.55" b="0.55"/>\r\n'
        '    <Skidmark Threshold="0.35" Fx="PFX_Skid"/>\r\n'
        '  </Surface>\r\n'
        '  <Surface name="Gravel">\r\n'
        '    <Effect name="Dust" SpawnRate="25" Lifetime="3.0" Size="2.0" Color="#c8b496"/>\r\n'
        '  </Surface>\r\n'
        '  <Surface name="ShallowWater">\r\n'
        '    <Effect name="Spray" EmissionRate="60.0" Lifetime="1.2" Size="0.5"/>\r\n'
        '  </Surface>\r\n'
        '  <Surface name="Snow"><Effect name="Powder" Density="12" Lifetime="2"/></Surface>\r\n'
        '</TireEffects>\r\n')
BREAK = '<BreakEffects>\n  <Object name="Fence" DebrisCount="8" DebrisLifetime="10.0" Mass="20"/>\n</BreakEffects>\n'


def by(fields, path_part, attr):
    return next(x for x in fields if any(path_part in p for p in x["path"]) and x["attr"] == attr)


def test_pure():
    assert F.classify_type("tire", ["TireEffects", "Surface[Tarmac]", "Effect[TireSmoke]"], "SpawnRate") == "smoke"
    assert F.classify_type("tire", ["TireEffects", "Surface[Gravel]", "Effect[Dust]"], "Size") == "dust"
    assert F.classify_type("tire", ["TireEffects", "Surface[ShallowWater]"], "Lifetime") == "spray"
    assert F.classify_type("tire", ["X"], "Foo") == "other"
    assert F.classify_type("break", ["Anything"], "Foo") == "debris"
    assert F.classify_prop("SpawnRate", "int", "40") == ("amount", None)
    assert F.classify_prop("Lifetime", "float", "2.5") == ("lifetime", None)
    assert F.classify_prop("Alpha", "float", "0.8") == ("opacity", None)
    assert F.classify_prop("r", "float", "0.5") == ("color", "r")
    assert F.classify_prop("ColorB", "float", "0.5") == ("color", "b")
    assert F.classify_prop("Color", "text", "0.6, 0.6, 0.6, 1.0") == ("color", None)
    assert F.classify_prop("Fx", "text", "PFX_Skid") == (None, None)
    assert F.classify_prop("Mass", "int", "20") == (None, None)
    assert F.scale_value("40", 2.0, "amount") == "80"
    assert F.scale_value("2.50", 1.5, "lifetime") == "3.75"
    assert F.scale_value("0.80", 2.0, "opacity") == "1.0"            # dekking max 1
    assert F.scale_value("1.2", 1.3, "size") == "1.56"
    assert F.scale_value("40", 0.0, "amount") == "0"
    assert F.tint_composite("0.6, 0.6, 0.6, 1.0", [1.0, 0.0, 0.0], 1.0) == "1.0, 0.0, 0.0, 1.0"
    assert F.tint_composite("#000000", [1.0, 1.0, 1.0], 0.5) == "#808080"
    assert F.tint_composite("100 100 100", [0.0, 0.0, 0.0], 1.0) == "0 0 0"
    assert F.tint_channel("0.5", "g", [0, 1, 0], 1.0) == "1.0"
    try:
        F.check_factor(9)
        raise AssertionError("factor 9 moet geweigerd worden")
    except Exception as e:
        assert "buiten bereik" in str(getattr(e, "detail", e))
    print("pure functies ok")


def test_app():
    tmp = Path(tempfile.mkdtemp(prefix="modlab_tirefx_"))
    game = tmp / "game"
    (game / "media/Physics").mkdir(parents=True)
    (game / "media/Audio").mkdir()
    (game / "mediapc").mkdir()
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    (game / "media/Physics/TireEffectsDefinitions.xml").write_bytes(TIRE.encode())
    (game / "media/Physics/BreakEffects.xml").write_bytes(BREAK.encode())
    os.environ.update(MODLAB_DATA=str(tmp / "data"), MODLAB_GAME_REF=str(game), MODLAB_TELEMETRY_PORT="0",
                      MODLAB_TOOL=str(ROOT / "vendor" / "fh6synth"))
    from fastapi.testclient import TestClient
    import app as modlab
    c = TestClient(modlab.app)

    ov = c.get("/api/tirefx/overview").json()
    t = ov["files"]["tire"]
    assert t["found"] and t["readable"] and t["origin"] == "media" and t["target"] == "mediapc/Physics/TireEffectsDefinitions.xml"
    assert t["counts"]["smoke"]["amount"] == 1 and t["counts"]["smoke"]["color"] == 4, t["counts"]
    assert t["counts"]["dust"]["color"] == 1 and t["counts"]["spray"]["amount"] == 1 and t["counts"]["snow"]["amount"] == 1
    assert ov["files"]["break"]["counts"] == {"debris": {"amount": 1, "lifetime": 1}}
    assert any(p["id"] == "nosmoke" for p in ov["presets"])

    # voorbeeld schrijft niets
    drift = next(p for p in ov["presets"] if p["id"] == "drift")
    pv = c.post("/api/tirefx/apply", json={"factors": drift["factors"]}).json()
    assert pv["dry_run"] and pv["changes"] == 4 and pv["files"]["break"].get("nothing"), pv
    assert not (game / "mediapc/Physics/TireEffectsDefinitions.xml").exists()

    # opslaan: eigen kopie in mediapc, media ongemoeid, CRLF en commentaar blijven
    r = c.post("/api/tirefx/apply", json={"factors": drift["factors"], "dry_run": False})
    assert r.status_code == 200, r.text
    own = (game / "mediapc/Physics/TireEffectsDefinitions.xml").read_bytes().decode()
    assert 'SpawnRate="80"' in own and 'Lifetime="4.0"' in own and 'Alpha="0.92"' in own and "\r\n" in own
    assert "<!-- asfalt -->" in own and 'SpawnRate="25"' in own, "stof blijft origineel"
    assert (game / "media/Physics/TireEffectsDefinitions.xml").read_bytes().decode() == TIRE

    # opnieuw toepassen gaat uit van het ORIGINEEL (niet 80 x 2)
    sub = next(p for p in ov["presets"] if p["id"] == "subtle")
    r = c.post("/api/tirefx/apply", json={"factors": sub["factors"], "dry_run": False}).json()
    own = (game / "mediapc/Physics/TireEffectsDefinitions.xml").read_text()
    assert 'SpawnRate="22"' in own and 'Alpha="0.80"' in own and 'SpawnRate="14"' in own, own

    # kleur + handmatig
    ov2 = c.get("/api/tirefx/overview").json()
    f2 = ov2["files"]["tire"]
    assert f2["origin"] == "mediapc" and f2["orig_source"] == "media"
    thr = by(f2["fields"], "Skidmark", "Threshold")
    assert thr["prop"] is None, "Threshold wordt niet geschaald (geen preset-eigenschap)"
    r = c.post("/api/tirefx/apply", json={"factors": {}, "tint": {"smoke": ["#ff0000", 1.0]},
                                          "manual": {"tire": {thr["key"]: "0.2"}}, "dry_run": False})
    assert r.status_code == 200, r.text
    own = (game / "mediapc/Physics/TireEffectsDefinitions.xml").read_text()
    assert 'Color="1.0, 0.0, 0.0, 1.0"' in own and 'r="1.0" g="0.0" b="0.0"' in own and 'Threshold="0.2"' in own, own
    assert 'SpawnRate="40"' in own, "zonder factoren weer de originele hoeveelheid"
    assert c.post("/api/tirefx/apply", json={"factors": {"smoke": {"amount": 9}}}).status_code == 400
    assert c.post("/api/tirefx/apply", json={"factors": {"hack": {"amount": 1}}}).status_code == 400

    # brokstukken
    deb = next(p for p in ov["presets"] if p["id"] == "debris")
    c.post("/api/tirefx/apply", json={"factors": deb["factors"], "dry_run": False})
    assert 'DebrisCount="14"' in (game / "mediapc/Physics/BreakEffects.xml").read_text()

    # Mijn eigen kopieën + terug naar origineel
    mc = {i["id"] for i in c.get("/api/mycopies").json()["items"] if i["kind"] == "preset"}
    assert mc == {"mediapc/Physics/TireEffectsDefinitions.xml", "mediapc/Physics/BreakEffects.xml"}, mc
    dry = c.post("/api/tirefx/revert", json={}).json()
    assert dry["dry_run"] and len(dry["files"]) == 2 and (game / "mediapc/Physics/BreakEffects.xml").exists()
    rv = c.post("/api/tirefx/revert", json={"dry_run": False})
    assert rv.status_code == 200, rv.text
    assert not (game / "mediapc/Physics/TireEffectsDefinitions.xml").exists()
    assert not (game / "mediapc/Physics/BreakEffects.xml").exists()
    assert [i for i in c.get("/api/mycopies").json()["items"] if i["kind"] == "preset"] == []

    # een community-versie in mediapc (niet van ModLab) wordt niet weggehaald
    (game / "mediapc/Physics/BreakEffects.xml").write_text(BREAK.replace('"8"', '"0"'))
    rv = c.post("/api/tirefx/revert", json={"dry_run": False}).json()
    assert rv["files"][0]["skipped"] and (game / "mediapc/Physics/BreakEffects.xml").exists()
    ov3 = c.get("/api/tirefx/overview").json()
    assert ov3["files"]["break"]["origin"] == "mediapc"
    assert c.get("/api/settings/file", params={"id": "game:Physics/Other.xml"}).status_code == 400
    assert c.get("/api/settings/files", params={"group": "effecten"}).json()["files"][0]["rel"] == "Physics/BreakEffects.xml"
    print("app ok")


if __name__ == "__main__":
    test_pure()
    test_app()
    print("\nalle FH6 Bandenrook & spray-tests geslaagd")
