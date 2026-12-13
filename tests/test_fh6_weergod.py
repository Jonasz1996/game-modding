"""Test voor plugins/fh6_ppr.py, plugins/fh6_weergod_build.py en plugins/fh6_weergod.py (Weergod).

    python tests/test_fh6_weergod.py

Gebruikt een zelfgemaakte WeatherManager.ppr met dezelfde opbouw als die van de game (geen gamebestanden in de
repo). Met FH6_WEATHERMANAGER=<pad naar het origineel> test hij ook het echte bestand (parse + dump = identiek)."""
import io
import json
import os
import struct
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from plugins.fh6_ppr import Ppr, PprError, Block, Field, encode_curve, scale_curve  # noqa: E402
from plugins import fh6_weergod_build as B  # noqa: E402


def make_ppr():
    """Klein WeatherManager-achtig bestand: Summer + 3 seizoen-overrides + 3 bliksemsoorten."""
    doc = Ppr(3, [], 0, [])
    S = doc.string_index
    guid = iter(range(10 ** 6))

    def g():
        return S("%08x-0000-4000-8000-%012x" % (0xabc, next(guid)))

    def f(kind, name, raw):
        return Field(kind, S(name), g(), raw)

    lin = lambda *ys: encode_curve([{"cubic": False, "keys": [[i / max(1, len(ys) - 1), y] for i, y in enumerate(ys)]}])
    cub = encode_curve([{"cubic": True, "keys": [[0, 0, 0, 0, 0.1, 0], [0.5, 1, 0.4, 0.2, 0.6, -0.2], [1, 0, 0.9, 0, 1, 0]]}])
    fl = lambda v: struct.pack("<f", v)
    S("WeatherManager")
    summer = Block(S("WeatherManager"), 0, 60, S("Summer"))
    summer.fields = [f(2, "Chances.Clear", fl(90)), f(2, "Chances.Cloudy", fl(0)), f(2, "Chances.Threatening", fl(10)),
                     f(2, "Chances.Storm", fl(0)), f(0, "EnvironmentWetness.ForceWetness", struct.pack("<i", 0)),
                     f(5, "Rain.ParticleEmissionRate", lin(1, 1)), f(5, "Rain.ParticleOpacity", lin(1, 1)),
                     f(5, "Rain.MistOpacity", lin(1, 1)),
                     f(5, "WindField.GlobalNoise.Speed", lin(0.6, 1)), f(5, "WindField.GlobalNoise.Ranges", lin(0.1, 0.7)),
                     f(5, "WindField.PerlinNoise.Intensity", lin(0.6, 0.6)),
                     f(5, "WindField.GustNoise.Intensities", lin(0, 0.1)),
                     f(4, "Lightning.ChangeDelay", struct.pack("<2f", 10, 180))]
    for k in ("None", "Light", "Moderate", "Severe"):
        summer.fields.append(f(2, f"Lightning.Chances.{k}", fl(0)))
    for t in ("Lightning.RumbleTimer", "Lightning.StrikeTimer"):
        summer.fields += [f(5, t + ".TriggerDelay", lin(10, 1, 0)), f(5, t + ".NumberSpawned", lin(0, 1, 3)),
                          f(5, t + ".DelayBetweenSpawns", lin(0.1, 0.03, 0))]
    summer.fields += [f(2, "Storm.Probability", fl(0)), f(4, "Storm.ChangingDelay", struct.pack("<2f", 300, 600))]
    doc.root = S("WeatherManager")
    doc.blocks.append(summer)
    for s in ("Autumn", "Winter", "Spring"):
        b = Block(S("WeatherGeneralSeasonOverride"), 0, 60, S(s))
        b.fields = [f(3, "ID", struct.pack("<H", S(s))), f(2, "Chances.Clear", fl(89)), f(2, "Chances.Cloudy", fl(7)),
                    f(2, "Chances.Threatening", fl(4)), f(2, "Chances.Storm", fl(0)),
                    f(5, "Rain.ParticleEmissionRate", lin(1, 1)), f(2, "Storm.Probability", fl(0))]
        doc.blocks.append(b)
    for name in ("Rumble_Small_Intense_Mask2", "Strike_Wide_Mask2_Strong", "Strike_Thin_Mask2"):
        b = Block(S("LightningRumble"), 1.1, 7.8, S(name))
        b.fields = [f(2, "Chance", fl(25)), f(1, "Mask", struct.pack("<i", 1)), f(4, "Size", struct.pack("<2f", 0.7, 1)),
                    f(5, "SkyIntensity", cub), f(4, "FogLightIntensity", struct.pack("<2f", 0.1, 0.35)),
                    f(4, "DiffuseLightIntensity", struct.pack("<2f", 0.3, 1)),
                    f(3, "StrikeParticle", struct.pack("<H", S("Lightning_Fork" if name.startswith("Strike") else ""))),
                    f(3, "Audio", struct.pack("<H", S("/Master/Weather/AMB_Thunder_Fork"))),
                    f(7, "Tint", struct.pack("<4f", 1, 0.8, 1, 1)), f(7, "LightingTint", struct.pack("<4f", 1, 0.9, 1, 1))]
        doc.blocks.append(b)
    return doc.dump()


STORM = ('﻿<Definitions>\r\n    <EffectBundle Name="TropicalStorm">\r\n        <Effect Name="WTHR_TropicalStorm_Rain_CamAttached">\r\n'
         '            <Conditions>\r\n               <Seasons Allow="Autumn" />\r\n            </Conditions>\r\n'
         '        </Effect>\r\n    </EffectBundle>\r\n    <EffectBundle Name="DustStorm">\r\n'
         '        <Effect Name="WTHR_DustStorm_CamAttached" />\r\n    </EffectBundle>\r\n</Definitions>\r\n<!-- made by someone -->')


def test_ppr():
    raw = make_ppr()
    doc = Ppr.parse(raw)
    assert doc.dump() == raw, "parse + dump moet byte-identiek zijn"
    s = doc.block("Summer")
    assert doc.get(s, "Chances.Clear") == 90 and doc.get(s, "Lightning.ChangeDelay") == [10, 180]
    assert doc.get(s, "EnvironmentWetness.ForceWetness") is False
    w = doc.block("Strike_Thin_Mask2")
    assert doc.get(w, "StrikeParticle") == "Lightning_Fork" and doc.get(w, "Mask") == 1
    n = len(doc.strings)
    doc.set(w, "StrikeParticle", "AMB_Lightning")
    assert len(doc.strings) == n + 1, "nieuwe string achteraan"
    again = Ppr.parse(doc.dump())
    assert again.get(again.block("Strike_Thin_Mask2"), "StrikeParticle") == "AMB_Lightning"
    assert again.get(again.block("Strike_Wide_Mask2_Strong"), "StrikeParticle") == "Lightning_Fork"
    # kubische curve: y en raaklijn-y schalen mee
    ch = scale_curve(doc.get(w, "SkyIntensity"), 0.5)
    assert ch[0]["keys"][1][1] == 0.5 and abs(ch[0]["keys"][1][3] - 0.1) < 1e-6
    for bad in (b"", b"\x04\x00\x00\x00" + raw[4:], raw[:-3], raw + b"\x00"):
        try:
            Ppr.parse(bad)
            raise AssertionError("kapot bestand moet geweigerd worden")
        except PprError:
            pass
    try:
        doc.block("Bestaatniet")
        raise AssertionError
    except PprError:
        pass
    real = os.environ.get("FH6_WEATHERMANAGER")
    if real and Path(real).is_file():
        b = Path(real).read_bytes()
        d = Ppr.parse(b)
        assert d.dump() == b and len(d.blocks_of("LightningRumble")) == 12
        for p in B.PRESETS:
            B.build_manager(b, B.validate(B.preset(p)))
        print("OK   echte WeatherManager.ppr (round-trip + alle presets)")
    print("OK   ppr lezen/schrijven")


def test_build():
    raw = make_ppr()
    assert B.build_manager(raw, B.validate(B.preset("original"))) == raw, "origineel = niets veranderen"
    cfg = B.validate(B.preset("god"))
    new = Ppr.parse(B.build_manager(raw, cfg))
    s = new.block("Summer")
    assert new.get(s, "Chances.Storm") == 28 and new.get(new.block("Winter"), "Chances.Storm") == 28
    assert new.get(s, "Lightning.Chances.None") == 0 and new.get(s, "Lightning.Chances.Severe") == 25
    assert abs(new.get(new.block("Spring"), "Storm.Probability") - 0.45) < 1e-6
    assert new.get(new.block("Strike_Thin_Mask2"), "StrikeParticle") == "AMB_Lightning"
    assert new.get(new.block("Strike_Wide_Mask2_Strong"), "StrikeParticle") == "AMB_LightningStrongWide"
    assert new.get(new.block("Rumble_Small_Intense_Mask2"), "StrikeParticle") == "", "rommel zonder schicht blijft"
    assert new.get(new.block("Strike_Thin_Mask2"), "Mask") == 2
    assert abs(new.get(new.block("Strike_Thin_Mask2"), "Size")[1] - 1.8) < 1e-5
    t = new.get(new.block("Strike_Thin_Mask2"), "Tint")
    assert abs(t[0] - 0xd9 / 255) < 1e-6 and t[3] == 1
    td = new.get(s, "Lightning.StrikeTimer.TriggerDelay")[0]["keys"]
    assert abs(td[0][1] - 10 / 2.4) < 1e-4, td
    assert new.get(s, "Lightning.StrikeTimer.NumberSpawned")[0]["keys"][2][1] == 7  # round(3 * 2.4)
    assert abs(new.get(s, "Rain.ParticleEmissionRate")[0]["keys"][0][1] - 2.0) < 1e-6
    assert new.get(s, "WindField.GlobalNoise.Ranges")[0]["keys"][1][1] <= 1.5
    # flitsen zonder schichten: StrikeParticle blijft
    c2 = B.validate({**B.preset("lively"), "lightning": {**B.preset("lively")["lightning"], "mode": "flash"}})
    n2 = Ppr.parse(B.build_manager(raw, c2))
    assert n2.get(n2.block("Strike_Thin_Mask2"), "StrikeParticle") == "Lightning_Fork"
    off = B.validate({**B.default_config(), "lightning": {"mode": "off"}})
    n3 = Ppr.parse(B.build_manager(raw, off))
    assert n3.get(n3.block("Summer"), "Lightning.Chances.None") == 100
    d = B.describe_manager(B.build_manager(raw, cfg))
    assert d["seasons"]["Autumn"]["storm"] == 28 and d["bolts"]["Strike_Thin_Mask2"] == "AMB_Lightning"
    # StormEffects.xml
    assert B.build_storm(STORM, B.validate(B.preset("thunder"))) == STORM, "zonder speciale storm ongewijzigd"
    x = B.build_storm(STORM, cfg)
    assert x.count("<!-- ModLab Weergod -->") == 2 and "WTHR_" not in x and x.endswith("<!-- made by someone -->")
    assert 'Name="AMB_Cam_DesertCan_BlownSand_01"' in x and '<Seasons Allow="Winter" />' in x and "\r\n" in x
    import xml.etree.ElementTree as ET
    ET.fromstring(x.lstrip("﻿").split("<!-- made")[0])
    # W-3: 'stormen alleen toevoegen' houdt de bestaande effecten
    xa = B.build_storm(STORM, B.validate({**B.preset("god"), "storm_mode": "add"}))
    assert "WTHR_" in xa and xa.count("<!-- ModLab Weergod -->") == 2 and 'Name="AMB_Cam_DesertCan_BlownSand_01"' in xa
    ET.fromstring(xa.lstrip("﻿").split("<!-- made")[0])
    # W-1: onbekende speciale storm; W-2: Engelse tekst zonder Nederlands
    for bad, en in (({"specials": {"lava": {"on": True}}}, "unknown special storm: lava"),
                    ({"rain": 9}, "rain: must be between 0.3 and 3"),
                    ({"storm_mode": "melt"}, "storms: unknown mode")):
        try:
            B.validate(bad)
            raise AssertionError(f"ongeldig recept geaccepteerd: {bad}")
        except B.BuildError as e:
            assert en in e.en, e.en
            assert not any(w in e.en for w in (" moet ", "tussen", "liggen", "onbekend")), e.en
    for bad in ({"lightning": {"chance": 500}}, {"lightning": {"bolt": "x"}}, {"lightning": {"tint": "red"}},
                {"rain": 9}, {"specials": {"sand": {"on": True, "seasons": []}}},
                {"specials": {"sand": {"seasons": ["Moon"]}}}, {"mix": {"on": True, "seasons": {"Summer": {"clear": 0}}}}, None):
        try:
            B.validate(bad)
            raise AssertionError(f"ongeldig recept geaccepteerd: {bad}")
        except B.BuildError:
            pass
    print("OK   opbouw (presets, bliksem, stormen, validatie)")


def test_app():
    raw = make_ppr()
    tmp = Path(tempfile.mkdtemp(prefix="modlab_weergod_"))
    game = tmp / "game"
    for d in ("media/Audio", "media/Weather", "mediapc/Weather"):
        (game / d).mkdir(parents=True)
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    (game / "media/Weather/WeatherManager.ppr").write_bytes(raw)
    (game / "media/Weather/StormEffects.xml").write_bytes(b"<Definitions/>")
    vortex = STORM.encode("utf-8")
    (game / "mediapc/Weather/StormEffects.xml").write_bytes(vortex)  # andere weer-mod in mediapc
    os.environ.update(MODLAB_DATA=str(tmp / "data"), MODLAB_GAME_REF=str(game), MODLAB_TELEMETRY_PORT="0",
                      MODLAB_TOOL=str(ROOT / "vendor" / "fh6synth"))
    from fastapi.testclient import TestClient
    import app as modlab
    c = TestClient(modlab.app)

    st = c.get("/api/weergod/status").json()
    assert st["error"] is None and not st["installed"], st
    assert st["files"]["Weather/StormEffects.xml"]["mediapc"] and not st["files"]["Weather/WeatherManager.ppr"]["mediapc"]
    assert st["current"]["lightning"]["None"] == 0
    cf = c.get("/api/weergod/config").json()
    assert set(cf["presets"]) == set(B.PRESETS) and "AMB_Lightning" in cf["bolts"]

    god = B.preset("god")
    pv = c.post("/api/weergod/preview", json={"config": god}).json()
    assert pv["files"]["Weather/WeatherManager.ppr"]["action"] == "create", pv["files"]
    assert pv["files"]["Weather/StormEffects.xml"]["action"] == "write" and "ModLab Weergod" in pv["storm_xml"]
    assert pv["after"]["seasons"]["Summer"]["storm"] == 28 and pv["before"]["seasons"]["Summer"]["storm"] == 0
    assert not (game / "mediapc/Weather/WeatherManager.ppr").exists(), "voorbeeld schrijft niets"
    r = c.post("/api/weergod/preview", json={"config": {"rain": 99}})
    assert r.status_code == 400 and "must be between" in r.json()["detail"]["en"], r.text
    r = c.post("/api/weergod/preview", json={"config": {**god, "specials": {**god["specials"], "lava": {"on": True}}}})
    assert r.status_code == 400 and "lava" in r.json()["detail"]["en"], r.text
    assert not any(w.get("vortex") for w in pv["warnings"]), "zonder Vortex-marker geen Vortex-melding"
    (game / "mediapc/Weather/__folder_managed_by_vortex").write_bytes(b"")
    pv = c.post("/api/weergod/preview", json={"config": god}).json()
    vw = [w for w in pv["warnings"] if w.get("vortex")]
    assert len(vw) == 1 and "Vortex-mod" in vw[0]["nl"] and "alleen toevoegen" in vw[0]["nl"] and "Vortex mod" in vw[0]["en"], vw
    assert c.get("/api/weergod/status").json()["files"]["Weather/StormEffects.xml"]["vortex"]
    pva = c.post("/api/weergod/preview", json={"config": {**god, "storm_mode": "add"}}).json()
    assert "WTHR_" in pva["storm_xml"] and "alleen toevoegen" not in [w for w in pva["warnings"] if w.get("vortex")][0]["nl"]

    r = c.post("/api/weergod/install", json={"config": god})
    assert r.status_code == 200, r.text
    own = (game / "mediapc/Weather/WeatherManager.ppr").read_bytes()
    d = Ppr.parse(own)
    assert d.get(d.block("Strike_Thin_Mask2"), "StrikeParticle") == "AMB_Lightning"
    assert (game / "media/Weather/WeatherManager.ppr").read_bytes() == raw, "media blijft origineel"
    assert b"ModLab Weergod" in (game / "mediapc/Weather/StormEffects.xml").read_bytes()
    assert (game / "mediapc/Weather/StormEffects.xml").read_bytes().startswith(b"\xef\xbb\xbf")
    st = c.get("/api/weergod/status").json()
    assert st["installed"] and st["files"]["Weather/WeatherManager.ppr"]["is_installed"] and not st["changed_elsewhere"]

    # opnieuw installeren met andere preset bouwt vanuit de basis (stapelt niet)
    r = c.post("/api/weergod/install", json={"config": B.preset("thunder")})
    assert r.status_code == 200, r.text
    assert (game / "mediapc/Weather/StormEffects.xml").read_bytes() == vortex, "zonder speciale storm: basis terug"
    d = Ppr.parse((game / "mediapc/Weather/WeatherManager.ppr").read_bytes())
    assert d.get(d.block("Summer"), "Chances.Storm") == 18 and abs(d.get(d.block("Strike_Thin_Mask2"), "Size")[1] - 1.4) < 1e-5

    # iets anders verandert een bestand -> weigeren tot 'nieuwe basis'
    (game / "mediapc/Weather/StormEffects.xml").write_bytes(vortex + b"\r\n<!-- vortex update -->")
    assert c.get("/api/weergod/status").json()["changed_elsewhere"] == ["Weather/StormEffects.xml"]
    r = c.post("/api/weergod/install", json={"config": god})
    assert r.status_code == 409 and "basis" in r.json()["detail"]["nl"], r.text
    r = c.post("/api/weergod/install", json={"config": god, "rebase": True})
    assert r.status_code == 200, r.text
    assert b"vortex update" in (game / "mediapc/Weather/StormEffects.xml").read_bytes()

    # verwijderen: eigen kopie van media/ verdwijnt, mediapc-basis komt terug
    r = c.post("/api/weergod/uninstall")
    assert r.status_code == 200, r.text
    assert not (game / "mediapc/Weather/WeatherManager.ppr").exists()
    assert (game / "mediapc/Weather/StormEffects.xml").read_bytes() == vortex + b"\r\n<!-- vortex update -->"
    assert not c.get("/api/weergod/status").json()["installed"]

    # back-ups en herstel
    bl = c.get("/api/weergod/backups").json()
    assert len(bl) >= 4 and all(b["auto"] for b in bl)
    first = bl[-1]
    assert "mediapc/Weather/WeatherManager.ppr" in first["absent"]
    r = c.post("/api/weergod/restore", json={"id": bl[0]["id"]})  # vóór verwijderen = geïnstalleerde staat
    assert r.status_code == 200 and (game / "mediapc/Weather/WeatherManager.ppr").exists(), r.text
    assert c.post("/api/weergod/restore", json={"id": "../x"}).status_code == 400
    c.post("/api/weergod/restore", json={"id": first["id"]})
    assert not (game / "mediapc/Weather/WeatherManager.ppr").exists()

    # weer-mod uit een zip
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mediapc/Weather/WeatherManager.ppr", raw + b"")
        z.writestr("mediapc/TimeOfDay/TimeOfDay_Brio.ppr", b"tod")
        z.writestr("Permissions.txt", "Do not reupload")
    data = buf.getvalue()
    ins = c.post("/api/weergod/modzip/inspect", files={"file": ("bliksem.zip", data)}).json()
    assert [f["rel"] for f in ins["files"]] == ["mediapc/Weather/WeatherManager.ppr", "mediapc/TimeOfDay/TimeOfDay_Brio.ppr"]
    assert not ins["problems"] and ins["notes"][0]["text"] == "Do not reupload"
    bad = io.BytesIO()
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("mediapc/Weather/../../evil.ppr", b"x")
        z.writestr("Weather/hack.dll", b"x")
        z.writestr("Stateflow/pause.xml", b"x")
    pr = c.post("/api/weergod/modzip/inspect", files={"file": ("bad.zip", bad.getvalue())}).json()["problems"]
    assert len(pr) == 4, pr
    assert c.post("/api/weergod/modzip/install", files={"file": ("bad.zip", bad.getvalue())}).status_code == 400
    r = c.post("/api/weergod/modzip/install", files={"file": ("bliksem.zip", data)})
    assert r.status_code == 200, r.text
    assert (game / "mediapc/TimeOfDay/TimeOfDay_Brio.ppr").read_bytes() == b"tod"
    assert c.post("/api/weergod/install", json={"config": god}).status_code == 409, "niet samen met een zip-mod"
    r = c.post("/api/weergod/modzip/uninstall")
    assert r.status_code == 200, r.text
    assert not (game / "mediapc/TimeOfDay/TimeOfDay_Brio.ppr").exists() and not (game / "mediapc/Weather/WeatherManager.ppr").exists()
    print("OK   app: voorbeeld, installeren, nieuwe basis, verwijderen, back-ups, zip-mod")


if __name__ == "__main__":
    test_ppr()
    test_build()
    test_app()
    print("alle Weergod-tests geslaagd")
