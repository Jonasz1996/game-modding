"""Test voor plugins/fh6_settings.py (FH6 Game-instellingen).

    python tests/test_fh6_settings.py

Pure functies (scannen/bewerken met behoud van opmaak) en de hele app met een nep-game-map (MODLAB_GAME_REF)."""
import json
import os
import sys
import tempfile
from pathlib import Path


def raw_text(p):
    """Tekst zonder regeleinde-omzetting (Path.read_text(newline=) bestaat pas vanaf Python 3.13)."""
    with open(p, encoding="utf-8", newline="") as f:
        return f.read()

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from plugins import fh6_settings as S  # noqa: E402

UC = ('<UserConfig Version="52" HardwareHash="0">\r\n  <settings>\r\n'
      '    <HoodFOV value="66.000000"/>\r\n'
      '    <MirrorResolution isDynamic="0" dynamicValue="Default" name="Default" value="320"/>\r\n'
      '    <CarReflectionLOD isDynamic="1" dynamicValue="High"/>\r\n'
      '  </settings>\r\n  <selections>\r\n'
      '    <option id="ShadowQuality" value="3"/>\r\n    <option id="VSync" value="1"/>\r\n'
      '  </selections>\r\n</UserConfig>')
WEATHER = ('﻿<?xml version="1.0"?>\r\n<Presets>\r\n<!-- CLEAR WEATHER -->\r\n'
           '<Preset name="Clear" severity="Clear" cloudScape="Clear" lighting="Clear" />\r\n'
           '<AllowedTransition preset1="Clear" chance="1.0" preset2="CloudyA"/>\r\n'
           '<RainDefinition RainNormalFX = "WATER_Rain" TorrentialRainThreshold = "1.0" />\r\n</Presets>\r\n'
           '<!-- made by someone -->')
BLUR = ('<DatabaseFile path="">\n  <Data path="MotionBlur.Params" type="MotionBlurParams">\n'
        '    <property id="QualitySettings" type="X">\n      <property id="Supported" value="true" />\n'
        '      <property id="Amount" value="1.0"/>\n    </property>\n  </Data>\n</DatabaseFile>\n')
TOD = '<posteffects>\n  <bloom a="1.0" w="1.000" w="1.000"/>\n  <brightness value="0.500000"/>\n</posteffects>\n'


def by(fields, last, attr="value"):
    return next(f for f in fields if f["path"][-1] == last and f["attr"] == attr)


def test_pure():
    f = S.scan(UC)
    hood, shadow = by(f, "HoodFOV"), by(f, "option[ShadowQuality]")
    assert hood["kind"] == "float" and shadow["kind"] == "int" and shadow["path"][-2] == "selections"
    assert not any(x["attr"] in ("id", "name") for x in f), "sleutel-attributen zijn niet bewerkbaar"
    new, ch = S.apply_edits(UC, {hood["key"]: "75", shadow["key"]: "4"})
    assert '<HoodFOV value="75.000000"/>' in new and '<option id="ShadowQuality" value="4"/>' in new
    assert new.count("\r\n") == UC.count("\r\n") and len(ch) == 2 and S.parse_check(new) is None
    assert S.apply_edits(UC, {hood["key"]: "66.000000"})[1] == [], "zelfde waarde = geen wijziging"
    for bad in ("abc", "1<2"):
        try:
            S.apply_edits(UC, {hood["key"]: bad})
            raise AssertionError("ongeldige waarde moet geweigerd worden")
        except Exception as e:
            assert getattr(e, "status_code", 0) == 400, e
    meta = S.userconfig_meta(f)
    assert meta[shadow["key"]]["nl"] == "Schaduwen" and meta[shadow["key"]]["en"] == "Shadows"
    assert meta[shadow["key"]]["choices"]["4"] == "Extreme|Extreme" and meta[shadow["key"]]["help_en"]
    assert meta[hood["key"]]["group"] == "cam" and meta[hood["key"]]["min"] == 30 and "FOV" in meta[hood["key"]]["en"]
    assert meta[by(f, "CarReflectionLOD", "dynamicValue")["key"]]["choices"]["High"] == "High"

    # BOM, spaties rond '=', commentaar en tekst na het root-element blijven staan
    raw = S.encode(WEATHER.lstrip("﻿"), True)
    text, bom = S.decode(raw)
    assert bom and S.encode(text, bom) == raw
    w = S.scan(text)
    tr, rain = by(w, "AllowedTransition[Clear → CloudyA]", "chance"), by(w, "RainDefinition", "TorrentialRainThreshold")
    assert tr["section"] == "CLEAR WEATHER" and rain["value"] == "1.0"
    new, _ = S.apply_edits(text, {tr["key"]: "0,5", rain["key"]: "0.38"})
    assert 'chance="0.5"' in new and 'TorrentialRainThreshold = "0.38"' in new and new.endswith("<!-- made by someone -->")

    b = S.scan(BLUR)
    sup = by(b, "property[Supported]")
    assert sup["kind"] == "bool" and sup["path"][:2] == ["DatabaseFile", "Data[MotionBlur.Params]"]
    new, _ = S.apply_edits(BLUR, {sup["key"]: "FALSE", by(b, "property[Amount]")["key"]: "0"})
    assert 'id="Supported" value="false"' in new and 'id="Amount" value="0.0"' in new

    # bestand dat al ongeldig is (dubbel attribuut, zoals TimeOfDay.xml van de Vortex-mod) blijft bewerkbaar
    t = S.scan(TOD)
    assert S.parse_check(TOD) and len([x for x in t if x["attr"] == "w"]) == 2
    assert 'value="0.7"' in S.apply_edits(TOD, {by(t, "brightness")["key"]: "0.7"})[0]
    assert S.decode(b"\x8a\x13\x00\x00binary") == (None, None) and S.decode(b"PK\x03\x04") == (None, None)
    from plugins import fh6_settings_info as I
    d = I.describe("Rendering/MotionBlur.xml", by(b, "property[Amount]"))
    assert d["known"] and d["simple"] and d["en"] == "Amount" and d["max"] == 1.5
    assert I.describe("Rendering/FilmGrain.xml", {"path": ["DatabaseFile", "Data[FilmGrain.Parameters]",
                                                           "property[Enabled]"], "attr": "value"})["nl"] == "Filmkorrel aan"
    assert I.describe("TimeOfDay/TimeOfDay.xml", by(t, "brightness"))["en"] == "Brightness"
    u = I.describe("Rendering/X.xml", {"path": ["DatabaseFile", "property[ShadowCascadeMaxDistance]"], "attr": "value"})
    assert not u["known"] and u["nl"] == "Schaduw cascade max afstand" and u["en"] == "Shadow cascade max distance", u
    assert I.file_info("Weather/Presets.xml")["topic"] == "lucht" and I.file_info("Rendering/Nieuw.xml")["topic"] == "techniek"
    assert I.mod_notes(WEATHER) == ["made by someone"]
    print("OK   scannen en bewerken (pure functies)")


def test_app():
    tmp = Path(tempfile.mkdtemp(prefix="modlab_settings_"))
    game = tmp / "game"
    for d in ("media/Audio", "media/Weather", "media/TimeOfDay", "mediapc/Rendering", "mediapc/Weather",
              "Users/test/AppData/Local/ForzaHorizon6/LocalStorage_Shared/ForzaUserConfigSelections"):
        (game / d).mkdir(parents=True)
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    uc = game / "Users/test" / S.USERCONFIG_TAIL
    uc.write_text(UC, newline="")
    (game / "media/Weather/Presets.xml").write_bytes(S.encode(WEATHER.lstrip("﻿"), True))
    (game / "media/Weather/WindField.bin").write_bytes(b"\x00\x01")
    (game / "media/Weather/Secret.xml").write_bytes(b"\x8a\x13\x00\x00\x99encrypted")
    (game / "media/TimeOfDay/TimeOfDay.xml").write_text(TOD, newline="")
    (game / "mediapc/Rendering/MotionBlur.xml").write_text(BLUR, newline="")
    (game / "media/Rendering.zip").write_bytes(b"PK\x03\x04encrypted")
    os.environ.update(MODLAB_DATA=str(tmp / "data"), MODLAB_GAME_REF=str(game), MODLAB_TELEMETRY_PORT="0",
                      MODLAB_TOOL=str(ROOT / "vendor" / "fh6synth"))
    from fastapi.testclient import TestClient
    import app as modlab
    c = TestClient(modlab.app)

    st = c.get("/api/settings/status").json()
    assert st["userconfig"] == "Users/test/" + S.USERCONFIG_TAIL, st

    # ---- grafisch: lezen, voorbeeld, opslaan met back-up
    g = c.get("/api/settings/file", params={"id": "userconfig"}).json()
    hood = by(g["fields"], "HoodFOV")
    assert g["meta"][hood["key"]]["group"] == "cam"
    body = {"id": "userconfig", "sha": g["sha"], "edits": {hood["key"]: "80"}}
    pv = c.post("/api/settings/preview", json=body).json()
    assert pv["changes"][0]["new"] == "80.000000" and "+    <HoodFOV value=\"80.000000\"/>" in pv["diff"]
    assert raw_text(uc) == UC, "voorbeeld schrijft niets"
    r = c.post("/api/settings/save", json=body)
    assert r.status_code == 200, r.text
    assert 'HoodFOV value="80.000000"' in uc.read_text() and "\r\n" in raw_text(uc)
    bid = r.json()["backup"]
    r2 = c.post("/api/settings/save", json=body)
    assert r2.status_code == 409, "oude sha moet geweigerd worden"

    # ---- weer: origineel uit media -> eigen versie in mediapc; media blijft ongemoeid
    lst = c.get("/api/settings/files", params={"group": "weer"}).json()["files"]
    names = {x["rel"]: x for x in lst}
    assert "Weather/WindField.bin" not in names and names["Weather/Secret.xml"]["readable"] is False
    assert names["Weather/Presets.xml"]["media"] and not names["Weather/Presets.xml"]["mediapc"]
    assert c.get("/api/settings/file", params={"id": "game:Weather/Secret.xml"}).json()["readable"] is False
    w = c.get("/api/settings/file", params={"id": "game:Weather/Presets.xml"}).json()
    assert w["origin"] == "media" and w["target"] == "mediapc/Weather/Presets.xml"
    rain = by(w["fields"], "RainDefinition", "TorrentialRainThreshold")
    r = c.post("/api/settings/save", json={"id": w["id"], "sha": w["sha"], "edits": {rain["key"]: "0.4"}})
    assert r.status_code == 200 and r.json()["new_file"], r.text
    own = (game / "mediapc/Weather/Presets.xml").read_bytes()
    assert own.startswith(b"\xef\xbb\xbf") and b'TorrentialRainThreshold = "0.4"' in own
    assert b'"1.0" />' in (game / "media/Weather/Presets.xml").read_bytes()
    w2 = c.get("/api/settings/file", params={"id": "game:Weather/Presets.xml"}).json()
    assert w2["origin"] == "mediapc" and w2["orig_source"] == "media" and w2["mod_notes"] == ["made by someone"]
    r2 = by(w2["fields"], "RainDefinition", "TorrentialRainThreshold")
    assert r2["value"] == "0.4" and r2["orig"] == "1.0" and r2["info"]["known"]
    assert w["orig_source"] == "self"
    mb = c.get("/api/settings/file", params={"id": "game:Rendering/MotionBlur.xml"}).json()
    assert mb["orig_source"] == "encrypted" and "orig" not in mb["fields"][0] and mb["info"]["topic"] == "beeld"
    weer_bid = r.json()["backup"]

    # ---- V3 Mijn eigen kopieën: de eigen versie staat erin (userconfig niet: geen kopie van media/)
    mc = c.get("/api/mycopies").json()["items"]
    assert [(i["kind"], i["id"]) for i in mc] == [("preset", "mediapc/Weather/Presets.xml")], mc
    assert mc[0]["actions"] == ["revert"] and mc[0]["size"] > 0 and mc[0]["origin"] == "instellingen: 1 wijziging(en)", mc
    dry = c.post("/api/mycopies/revert", json={"kind": "preset", "id": mc[0]["id"]}).json()
    assert dry["dry_run"] and dry["files"] == ["mediapc/Weather/Presets.xml"]
    assert (game / "mediapc/Weather/Presets.xml").exists()
    rv = c.post("/api/mycopies/revert", json={"kind": "preset", "id": mc[0]["id"], "dry_run": False})
    assert rv.status_code == 200 and not (game / "mediapc/Weather/Presets.xml").exists(), rv.text
    assert (game / "media/Weather/Presets.xml").exists() and c.get("/api/mycopies").json()["items"] == []
    assert any(b["id"] == rv.json()["backup"] for b in c.get("/api/settings/backups").json()), "met back-up"

    # ---- rendering en paden buiten de toegestane mappen
    rl = c.get("/api/settings/files", params={"group": "rendering"}).json()["files"]
    assert [x["rel"] for x in rl] == ["Rendering/MotionBlur.xml"] and rl[0]["info"]["known"]
    for bad in ("game:../forzahorizon6.exe", "game:Audio/x.xml", "game:Weather/../../x.xml", "game:Physics/A.xml",
                "x"):
        assert c.get("/api/settings/file", params={"id": bad}).status_code in (400, 404), bad

    # ---- back-ups en herstel
    bl = c.get("/api/settings/backups").json()
    assert {b["id"] for b in bl} >= {bid, weer_bid}
    wb = next(b for b in bl if b["id"] == weer_bid)
    assert wb["absent"] == ["mediapc/Weather/Presets.xml"] and wb["files"] == []
    r = c.post("/api/settings/restore", json={"id": weer_bid})
    assert r.status_code == 200, r.text
    assert not (game / "mediapc/Weather/Presets.xml").exists(), "nieuw bestand wordt bij herstel weer verwijderd"
    r = c.post("/api/settings/restore", json={"id": bid})
    assert r.status_code == 200 and raw_text(uc) == UC, r.text
    assert any(b["auto"] for b in c.get("/api/settings/backups").json())
    assert c.post("/api/settings/restore", json={"id": "../x"}).status_code == 400

    # ---- ingesteld pad
    assert c.post("/api/settings/userconfig_path", json={"path": "Users/x/evil.txt"}).status_code == 400
    st = c.post("/api/settings/userconfig_path", json={"path": "Users/test/" + S.USERCONFIG_TAIL}).json()
    assert st["userconfig_note"] == "ingesteld"
    assert json.loads((tmp / "data/fh6_settings.json").read_text())["userconfig"].endswith("UserConfigSelections")
    print("OK   app: grafisch, weer, rendering, back-up en herstel")


if __name__ == "__main__":
    test_pure()
    test_app()
    print("alles OK")
