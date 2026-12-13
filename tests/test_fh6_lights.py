"""Test voor plugins/fh6_lights_build.py en plugins/fh6_lights.py (FH6 Lichten, deel 1: lichtregeling).

    python tests/test_fh6_lights.py

Gebruikt een zelfgemaakte DefaultLightControllers.xml met dezelfde opbouw als die van de game (geen gamebestanden
in de repo). Met FH6_LIGHTCONTROLLERS=<pad naar het origineel> test hij ook het echte bestand."""
import io
import os
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from plugins import fh6_lights_build as B  # noqa: E402

XML = """<LightControllers>
<!--
    Instructions: mov, mulc, max, lerp, sgc ...
    slew = 0.0 is instant, like an LED
-->
    <Constant name="IndicatorOnTime" value="0.36" />
    <Constant name="IndicatorOffTime" value="0.33" />
    <Constant name="SeqIndT1" value="0.12" />
    <Constant name="SeqIndT2" value="0.24" />

    <!-- Offset_BrakeLightAmount -->
    <LightController output="Offset_BrakeLightAmount" slew="0.0">
        <Output>
            <Instruction op="mov" d="output" p0="Brake" />
        </Output>
    </LightController>
    <LightController output="Offset_ReverseLightAmount" slew="0.0">
        <Output>
            <Instruction op="mov" d="output" p0="Reverse" />
        </Output>
    </LightController>
    <LightController output="Offset_HeadlightAmount" slew="0.0">
        <Output>
            <Instruction op="mov" d="output" p0="Headlight" />
        </Output>
    </LightController>
    <LightController output="Offset_HighBeamAmount" slew="0.0">
        <Output>
            <Instruction op="mulc" d="t0" p0="Headlight" c="1.0" />
            <Instruction op="mulc" d="t1" p0="Highbeam" c="2.0" />
            <Instruction op="max" d="output" p0="t0" p1="t1" />
        </Output>
    </LightController>
    <LightController output="Offset_RightTurnLightAmount" slew="0.0">
        <Sequence output="seq0" loop="true">
            <Trigger input="IndicatorR" />
            <Trigger input="Hazard" />
            <Step duration="IndicatorOnTime" value="1.0"/>
            <Step duration="IndicatorOffTime" value="0.0"/>
        </Sequence>
        <Output>
            <Instruction op="mov" d="output" p0="seq0" />
        </Output>
    </LightController>
    <LightController output="Offset_TaillightAmount" slew="0.0">
        <Output>
            <Instruction op="mov" d="output" p0="Headlight" />
        </Output>
    </LightController>
    <LightController output="Offset_Brakepulse" slew="0.0">
        <Sequence output="seq0" loop="true">
            <Trigger input="BrakeAmount" level="0.9"/>
            <Step duration="0.1" value="1.0"/>
            <Step duration="0.1" value="0.0"/>
        </Sequence>
        <Output>
            <Instruction op="sgc" d="t0" p0="BrakeAmount" c="0.9" />
            <Instruction op="sgc" d="t1" p0="Speed" c="1.0" />
            <Instruction op="mul" d="t0" p0="t0" p1="t1" />
            <Instruction op="lerp" d="output" p0="Brake" p1="seq0" p2="t0" />
        </Output>
    </LightController>
    <LightController output="Offset_DayTimeRLAmountDay" slew="0.0">
        <Output>
            <Instruction op="slc" d="t0" p0="Headlight" c="0.5" />
            <Instruction op="mul" d="output" p0="DaytimeRL" p1="t0" />
        </Output>
    </LightController>
    <LightController output="Offset_DRLBrakeIndicatorLeft" slew="0.0">
        <Sequence output="seq0" loop="true">
            <Trigger input="IndicatorL" />
            <Trigger input="Hazard" />
            <Step duration="IndicatorOnTime" value="1.0"/>
            <Step duration="IndicatorOffTime" value="0.0"/>
        </Sequence>
        <Output>
            <Instruction op="mulc" d="t0" p0="DaytimeRL" c="0.5" />
            <Instruction op="max" d="t0" p0="t0" p1="Brake" />
            <Instruction op="max" d="t1" p0="IndicatorL" p1="Hazard" />
            <Instruction op="lerp" d="output" p0="t0" p1="seq0" p2="t1" />
        </Output>
    </LightController>
    <LightController output="Offset_TailBrakeLight" slew="0.0">
        <Output>
            <Instruction op="mulc" d="t0" p0="Headlight" c="0.125" />
            <Instruction op="mulc" d="t1" p0="Brake" c="1.0" />
            <Instruction op="max" d="output" p0="t0" p1="t1" />
        </Output>
    </LightController>
</LightControllers>
""".replace("\n", "\r\n")


def sim(text, name, **inp):
    return B.simulate(B.parse(text), name, inp)


def test_build():
    assert B.build(XML, B.preset("original")) == XML, "origineel = ongewijzigd"
    # dubbel: alles x2, grootlicht x3, logica blijft
    x = B.build(XML, B.preset("double"))
    assert "\r\n" in x and x.count("ModLab Lichten") == 1 and x.startswith("<LightControllers>")
    assert sim(x, "Offset_BrakeLightAmount", Brake=1) == 2.0
    assert sim(x, "Offset_HeadlightAmount", Headlight=1) == 2.0
    assert sim(x, "Offset_HighBeamAmount", Headlight=1, Highbeam=1) == 6.0
    assert sim(x, "Offset_TaillightAmount", Headlight=1) == 2.0
    assert sim(x, "Offset_TailBrakeLight", Headlight=1, Brake=0) == 0.25
    # dagrijlicht dimmen bij koplampen aan: vergelijking blijft op de echte invoer
    assert sim(x, "Offset_DayTimeRLAmountDay", DaytimeRL=1, Headlight=0) == 2.0
    assert sim(x, "Offset_DayTimeRLAmountDay", DaytimeRL=1, Headlight=1) == 0.0
    assert sim(x, "Offset_RightTurnLightAmount", IndicatorR=1) == 2.0
    # opnieuw bouwen vanaf de eigen uitvoer stapelt de markering niet
    assert B.build(x, B.preset("double")).count("ModLab Lichten") == 1
    # alleen remlicht x3, de rest gelijk
    c = B.default_config()
    c["brightness"]["brake"] = 3
    y = B.build(XML, c)
    assert sim(y, "Offset_BrakeLightAmount", Brake=1) == 3.0 and sim(y, "Offset_HeadlightAmount", Headlight=1) == 1.0
    assert sim(y, "Offset_TailBrakeLight", Headlight=1, Brake=1) == 3.0
    assert sim(y, "Offset_DRLBrakeIndicatorLeft", DaytimeRL=1, Brake=1) == 3.0
    # gloeilamp: slew apart voor lampen en knipperlichten; knippertijd met SeqInd mee
    c = B.preset("bulb")
    c["blink"] = {"on": 0.5, "off": 0.4}
    z = B.parse(B.build(XML, c))
    sl = {k.get("output"): k.get("slew") for k in B.controllers(z)}
    assert sl["Offset_BrakeLightAmount"] == "0.12" and sl["Offset_RightTurnLightAmount"] == "0.15"
    consts = {k.get("name"): k.get("value") for k in z if k.tag == "Constant"}
    assert consts["IndicatorOnTime"] == "0.5" and consts["IndicatorOffTime"] == "0.4"
    assert abs(float(consts["SeqIndT1"]) + float(consts["SeqIndT2"]) - 0.5) < 1e-3
    # noodremlicht uit / afstellen / overal
    import difflib
    txt = B.build(XML, B.preset("nopulse"))
    changed = [l for l in difflib.unified_diff(XML.splitlines(), txt.splitlines(), lineterm="", n=0)
               if l[:1] in "+-" and not l.startswith(("+++", "---"))]
    assert len(changed) == 9, changed   # markering + 4 regels Brakepulse, de rest letterlijk gelijk
    assert "Instructions: mov, mulc" in txt and "<!-- Offset_BrakeLightAmount -->" in txt
    off = B.parse(txt)
    assert B.simulate(off, "Offset_Brakepulse", {"Brake": 1, "BrakeAmount": 1, "Speed": 30}, {"seq0": 0}) == 1.0
    d = B.describe(B.build(XML, B.preset("nopulse")))
    assert d["pulse_works"] is False and B.describe(XML)["pulse_works"] is True
    e = B.build(XML, B.preset("emergency"))
    ez = B.parse(e)
    for name in ("Offset_BrakeLightAmount", "Offset_TailBrakeLight", "Offset_DRLBrakeIndicatorLeft"):
        # hard remmen bij snelheid: knippert (seq uit = 0), zacht remmen: gewoon aan
        on = B.simulate(ez, name, {"Brake": 1, "BrakeAmount": 1, "Speed": 30}, {"seq0": 0, "seq1": 0})
        soft = B.simulate(ez, name, {"Brake": 1, "BrakeAmount": 0.4, "Speed": 30}, {"seq0": 0, "seq1": 0})
        slow = B.simulate(ez, name, {"Brake": 1, "BrakeAmount": 1, "Speed": 2}, {"seq0": 0, "seq1": 0})
        assert on == 0.0 and soft == 1.0 and slow == 1.0, (name, on, soft, slow)
    ctrl = next(k for k in B.controllers(ez) if k.get("output") == "Offset_DRLBrakeIndicatorLeft")
    assert [s.get("output") for s in ctrl.findall("Sequence")] == ["seq0", "seq1"], "eigen sequentie naast de knipper"
    assert B.describe(e)["pulse_everywhere"] == 3
    # noodremlicht overal + remlicht x2
    c = B.preset("emergency")
    c["brightness"]["brake"] = 2
    ez = B.parse(B.build(XML, c))
    assert B.simulate(ez, "Offset_BrakeLightAmount", {"Brake": 1, "BrakeAmount": 0.3, "Speed": 30}) == 2.0
    for bad in ({"brightness": {"brake": 50}}, {"brakepulse": {"mode": "x"}}, {"blink": {"on": 0}},
                {"slew": {"lamps": 5}}, None, {"brightness": []}):
        try:
            B.validate(bad)
            raise AssertionError(f"ongeldig recept geaccepteerd: {bad}")
        except B.BuildError:
            pass
    try:
        B.build("<Other/>", B.preset("double"))
        raise AssertionError("verkeerde root geaccepteerd")
    except B.BuildError:
        pass
    real = os.environ.get("FH6_LIGHTCONTROLLERS")
    if real:
        t = Path(real).read_bytes().decode("utf-8-sig")
        for p in B.PRESETS:
            out = B.build(t, B.preset(p))
            B.parse(out)
            assert not [m for m in B.build_log(t, B.preset(p)) if "overgeslagen" in m["nl"]], p
        print("OK   echt bestand:", B.describe(t))
    print("OK   opbouw (helderheid, slew, knippertijd, noodremlicht, validatie)")


def test_app():
    tmp = Path(tempfile.mkdtemp(prefix="modlab_lights_"))
    game = tmp / "game"
    for d in ("media/Audio", "media/Cars/_library", "mediapc"):
        (game / d).mkdir(parents=True)
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    raw = XML.encode("ascii")
    (game / "media/Cars/_library/DefaultLightControllers.xml").write_bytes(raw)
    os.environ.update(MODLAB_DATA=str(tmp / "data"), MODLAB_GAME_REF=str(game), MODLAB_TELEMETRY_PORT="0",
                      MODLAB_TOOL=str(ROOT / "vendor" / "fh6synth"))
    from fastapi.testclient import TestClient
    import app as modlab
    c = TestClient(modlab.app)
    rel = "Cars/_library/DefaultLightControllers.xml"
    own = game / "mediapc" / rel

    st = c.get("/api/lights/status").json()
    assert st["error"] is None and not st["installed"] and not st["files"][rel]["mediapc"], st
    assert st["current"]["pulse_works"] and st["current"]["levels"]["brake"] == 1.0
    cf = c.get("/api/lights/config").json()
    assert set(cf["presets"]) == set(B.PRESETS) and "brake" in cf["groups"]

    pv = c.post("/api/lights/preview", json={"config": B.preset("double")}).json()
    assert pv["files"][rel]["action"] == "create" and pv["diff"] and pv["after"]["levels"]["brake"] == 2.0, pv
    assert not own.exists(), "voorbeeld schrijft niets"
    assert c.post("/api/lights/preview", json={"config": {"brightness": {"brake": 99}}}).status_code == 400

    r = c.post("/api/lights/install", json={"config": B.preset("double")})
    assert r.status_code == 200, r.text
    assert own.is_file() and b"ModLab Lichten" in own.read_bytes()
    assert (game / "media" / rel).read_bytes() == raw, "media blijft origineel"
    st = c.get("/api/lights/status").json()
    assert st["installed"] and st["files"][rel]["is_installed"] and st["current"]["levels"]["brake"] == 2.0

    # opnieuw met een andere preset: vanaf de basis, niet gestapeld
    r = c.post("/api/lights/install", json={"config": B.preset("bright")})
    assert r.status_code == 200, r.text
    assert c.get("/api/lights/status").json()["current"]["levels"]["brake"] == 1.5

    # 'origineel' installeren = eigen kopie weg (basis kwam uit media/)
    r = c.post("/api/lights/install", json={"config": B.preset("original")})
    assert r.status_code == 200 and not own.exists(), r.text

    # iets anders (Vortex) zet een versie neer -> weigeren tot nieuwe basis
    vortex = XML.replace('p0="Brake" />', 'p0="Brake" /><!-- vortex -->', 1).encode("ascii")
    own.write_bytes(vortex)
    r = c.post("/api/lights/install", json={"config": B.preset("double")})
    assert r.status_code == 409 and "basis" in r.json()["detail"]["nl"], r.text
    r = c.post("/api/lights/install", json={"config": B.preset("double"), "rebase": True})
    assert r.status_code == 200, r.text
    assert b"ModLab Lichten" in own.read_bytes()
    r = c.post("/api/lights/uninstall")
    assert r.status_code == 200 and own.read_bytes() == vortex, r.text

    bl = c.get("/api/lights/backups").json()
    assert len(bl) >= 4 and all(b["auto"] for b in bl)
    assert c.post("/api/lights/restore", json={"id": "../x"}).status_code == 400
    r = c.post("/api/lights/restore", json={"id": bl[-1]["id"]})
    assert r.status_code == 200 and not own.exists(), r.text

    # licht-mod uit een zip
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mediapc/Cars/_library/DefaultLightControllers.xml", vortex)
        z.writestr("Permissions.txt", "Do not reupload")
    data = buf.getvalue()
    ins = c.post("/api/lights/modzip/inspect", files={"file": ("lights.zip", data)}).json()
    assert [f["rel"] for f in ins["files"]] == ["mediapc/Cars/_library/DefaultLightControllers.xml"], ins
    assert not ins["problems"] and ins["notes"][0]["text"] == "Do not reupload"
    bad = io.BytesIO()
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("mediapc/Cars/_library/../../evil.xml", b"x")
        z.writestr("Cars/_library/hack.dll", b"x")
        z.writestr("Weather/DefaultLightControllers.xml", b"<LightControllers/>")
    pr = c.post("/api/lights/modzip/inspect", files={"file": ("bad.zip", bad.getvalue())}).json()["problems"]
    assert len(pr) == 4, pr
    r = c.post("/api/lights/modzip/install", files={"file": ("lights.zip", data)})
    assert r.status_code == 200 and own.read_bytes() == vortex, r.text
    assert c.post("/api/lights/install", json={"config": B.preset("double")}).status_code == 409
    r = c.post("/api/lights/modzip/uninstall")
    assert r.status_code == 200 and not own.exists(), r.text
    print("OK   app: voorbeeld, installeren, nieuwe basis, verwijderen, back-ups, zip-mod")
    (game / "media/Cars").mkdir(exist_ok=True)
    test_carlights_app(c, game)


# ------------------------------------------------------------------------------------------- deel 2: lichtkleur per auto
def _params(*ps):
    return [[pid, val] for pid, val in ps]


def make_presets():
    import struct
    from plugins import fh6_lightpresets as LP
    v3 = lambda *x: struct.pack("<3f", *x)
    f = lambda x: struct.pack("<f", x)
    presets = [
        {"id": LP.crc("Halogen_Headlight"), "params": _params((0x00, b"\0"), (0x02, v3(1, .7, .4)), (0x0C, b"\1"),
                                                               (0x10, f(15)), (0x11, v3(1, .7, .4)), (0x1D, v3(1, .7, .4)),
                                                               (0x28, v3(1, .7, .4)), (0x31, v3(1, .7, .4))), "pad": b""},
        {"id": LP.crc("Projection_HALOGEN_LEFT"), "params": _params((0x00, b"\1"), (0x01, struct.pack("<I", 1)),
                                                                     (0x02, v3(1, .7, .4)), (0x03, f(45)), (0x04, f(10000)),
                                                                     (0x0B, b"tex.swatchpre\0"), (0x48, f(4000))), "pad": b""},
        {"id": LP.crc("Red_Halogen"), "params": _params((0x0C, b"\1"), (0x10, f(1.5)), (0x11, v3(1, .015, 0)),
                                                         (0x1D, v3(.935, .036, .027))), "pad": b""},
    ]
    return LP.dump_presets({"version": 3, "presets": presets, "tail": b""})


def make_debug(names):
    import struct
    strings = b"".join(n.encode() + b"\0" for n in names)
    offs, o = [], 0
    for n in names:
        offs.append(o)
        o += len(n) + 1
    name_chunk = b"NAME" + struct.pack("<II", 0, len(names)) + struct.pack(f"<{len(names)}I", *offs) + strings
    prst = b"PRST" + struct.pack("<III", 12, 0, 0)
    body = b"LDIB" + struct.pack("<II", 0, 2) + b"car:test_car".ljust(256, b"\0") + prst + name_chunk
    return body


def make_lights():
    import struct
    from plugins import fh6_lightpresets as LP
    models = [b"primarylights\\headlightl_a", b"secondarylights\\taillightl_a"]
    out = struct.pack("<III", 0xDEADBEEF, 1, len(models))
    for m in models:
        out += struct.pack("<I", len(m)) + m + struct.pack("<H", 1)
    lights = [("Halogen_Headlight", 71, 0, 0), ("Projection_HALOGEN_LEFT", 71, 2, 0), ("Red_Halogen", 69, 0, 1)]
    out += struct.pack("<I", len(lights))
    for nm, trig, role, mi in lights:
        out += struct.pack("<IHHI", LP.crc(nm), trig, role, mi) + b"\0" * 64
    return out + b"\0" * 4


def material_record(crc_full, typ, value):
    import struct
    return b"\x03\x04" + struct.pack("<I", crc_full) + b"\x01" + struct.pack("<I", 0x1234) + bytes([typ]) + b"G" * 16 + value


def make_modelbin(tint, intensity):
    import struct
    from plugins import fh6_lightpresets as LP
    return (b"burG\x01\x01" + b"\0" * 40 + b"RPTM\x03" +
            material_record(LP.CRC_EMISSIVE_TINT, 1, struct.pack("<4f", *tint)) +
            material_record(LP.CRC_EMISSIVE_INTENSITY, 2, struct.pack("<f", intensity)) +
            material_record(LP.CRC_EMISSIVE_TRIGGER, 4, struct.pack("<I", 71)) + b"\0" * 32 +
            material_record(LP.CRC_EMISSIVE_TINT, 1, struct.pack("<4f", 0, 0, 0, 1)))


def make_car_zip():
    names = ["Halogen_Headlight", "Projection_HALOGEN_LEFT", "Red_Halogen", "Xenon_A", "Colour_HALOGEN"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Manifest.xml", "<Manifest/>")
        z.writestr("LightPresets.bin", make_presets())
        z.writestr("LightPresets.bin_debug", make_debug(names))
        z.writestr("Lights.bin", make_lights())
        z.writestr("Scene/PrimaryLights/headlightL_a.modelbin", make_modelbin((1, .665, .418, 1), 2.0))
        z.writestr("Scene/SecondaryLights/taillightL_a.modelbin", make_modelbin((.578, .002, .002, 1), 32.0))
        z.writestr("Scene/body_a.modelbin", b"burG" + b"x" * 500)
        zi = zipfile.ZipInfo("BuildNumber.txt")
        z.writestr(zi, "123", compress_type=zipfile.ZIP_STORED)
    return buf.getvalue()


def test_carlights():
    import struct
    from plugins import fh6_lightpresets as LP
    raw = make_presets()
    doc = LP.parse_presets(raw)
    assert LP.dump_presets(doc) == raw and len(raw) % 4 == 0, "parse + dump = identiek"
    assert doc["version"] == 3 and len(doc["presets"]) == 3
    car = make_car_zip()
    ov = LP.overview(car)
    by = {p["name"]: p for p in ov["presets"]}
    assert set(by) == {"Halogen_Headlight", "Projection_HALOGEN_LEFT", "Red_Halogen"}, by
    assert by["Halogen_Headlight"]["kind"] == "front" and by["Red_Halogen"]["kind"] == "rear"
    for nm, models, kind in (("Projection_Reverse", ["secondarylights\\taillightl_a"], "other"),
                             ("ReverseGlow_Halogen", [], "other"), ("LED_Yellow", ["primarylights\\headlightl_a"], "other"),
                             ("SoftGlow_WHITE_MEDIUM", ["secondarylights\\taillightl_a"], "other"),
                             ("SoftGlow_WHITE_MEDIUM", ["primarylights\\headlightl_a"], "front"),
                             ("LightProjection_TAIL", [], "rear"), ("Projection_Xenon_AILEFT", [], "front"),
                             ("Interior_Driver_Illuminate", [], "other"), ("Projection_Plate_US", [], "other")):
        assert LP.classify(nm, models) == kind, (nm, models)
    assert by["Projection_HALOGEN_LEFT"]["intensity"] == 10000 and by["Projection_HALOGEN_LEFT"]["kelvin"] == 4000
    assert by["Halogen_Headlight"]["lamps"] == ["primarylights\\headlightl_a"]
    em = {e["file"]: e for e in ov["emissive"]}
    assert len(em) == 2 and em["Scene/PrimaryLights/headlightL_a.modelbin"]["front"]
    # niets veranderen = zelfde LightPresets
    assert LP.is_noop(LP.validate({}))
    # xenon voor, achter gelijk; koplampen 2x
    cfg = {"front_colour": "xenon", "front_intensity": 2}
    new, log = LP.rebuild_car_zip(car, cfg)
    z0, z1 = zipfile.ZipFile(io.BytesIO(car)), zipfile.ZipFile(io.BytesIO(new))
    assert [i.filename for i in z0.infolist()] == [i.filename for i in z1.infolist()], "zelfde entries, zelfde volgorde"
    assert all(i.compress_type == j.compress_type for i, j in zip(z0.infolist(), z1.infolist()))
    for n in ("Manifest.xml", "Lights.bin", "Scene/body_a.modelbin", "Scene/SecondaryLights/taillightL_a.modelbin", "BuildNumber.txt"):
        assert z0.read(n) == z1.read(n), n
    ov2 = {p["name"]: p for p in LP.overview(new)["presets"]}
    xen = [round(x, 4) for x in LP.HEAD_COLOURS["xenon"]["rgb"]]
    assert [round(x, 4) for x in ov2["Halogen_Headlight"]["colour"]] == xen
    assert [round(x, 4) for x in ov2["Halogen_Headlight"]["glow_colour"]] == xen
    assert ov2["Halogen_Headlight"]["glow"] == 30 and ov2["Projection_HALOGEN_LEFT"]["intensity"] == 20000
    assert ov2["Red_Halogen"]["glow_colour"] == by["Red_Halogen"]["glow_colour"], "achterlicht blijft rood"
    recs = LP.emissive_records(z1.read("Scene/PrimaryLights/headlightL_a.modelbin"))
    tints = [r["value"] for r in recs if r["what"] == "tint"]
    assert [round(x, 2) for x in tints[0][:3]] == [round(x, 2) for x in xen] and tints[1] == [0, 0, 0, 1], tints
    assert [r["value"] for r in recs if r["what"] == "intensity"] == [4.0]
    assert len(z1.read("Scene/PrimaryLights/headlightL_a.modelbin")) == len(z0.read("Scene/PrimaryLights/headlightL_a.modelbin"))
    assert any("Halogen_Headlight" in l["nl"] for l in log)
    # eigen kleur per preset + achterlichtglas
    pid = f"{LP.crc('Red_Halogen'):08x}"
    new2, _ = LP.rebuild_car_zip(car, {"presets": {pid: {"colour": "#ff0000"}}, "rear_colour": [1, 0, 0], "rear_glass": True})
    ov3 = {p["name"]: p for p in LP.overview(new2)["presets"]}
    assert ov3["Red_Halogen"]["glow_colour"] == [1.0, 0.0, 0.0] and ov3["Halogen_Headlight"]["colour"] == by["Halogen_Headlight"]["colour"]
    tl = LP.emissive_records(zipfile.ZipFile(io.BytesIO(new2)).read("Scene/SecondaryLights/taillightL_a.modelbin"))
    assert tl[0]["value"][:3] == [1.0, 0.0, 0.0]
    for bad in ({"front_colour": "paars"}, {"front_intensity": 99}, {"presets": {"x": 5}}, {"rear_colour": [2, 0, 0]}, None):
        try:
            LP.validate(bad)
            raise AssertionError(f"ongeldig recept geaccepteerd: {bad}")
        except LP.LightError:
            pass
    enc = bytearray(car)
    i = enc.find(b"PK\x03\x04")
    struct.pack_into("<H", enc, i + 8, 22)
    j = enc.find(b"PK\x01\x02")
    struct.pack_into("<H", enc, j + 10, 22)
    try:
        LP.overview(bytes(enc))
        raise AssertionError("versleutelde zip geaccepteerd")
    except LP.LightError:
        pass
    print("OK   lichtkleur per auto: LightPresets.bin, Lights.bin, namen, gloed lampglas, auto-zip herbouwen")
    real = os.environ.get("FH6_CARZIP")
    if real:
        data = Path(real).read_bytes()
        print("OK   echte auto:", [(p["name"], p["kind"]) for p in LP.overview(data)["presets"]])
        LP.rebuild_car_zip(data, {"front_colour": "xenon"})


def test_carlights_app(c, game):
    car = make_car_zip()
    (game / "media/Cars/TST_Car_20.zip").write_bytes(car)
    man = game / "zipmanifest.user.xml"
    man.write_bytes(b'\xef\xbb\xbf<ZipFiles>\r\n  <Zip version="1" path="game:\\mediapc\\x.zip" />\r\n</ZipFiles>\r\n')
    r = c.get("/api/lights/cars").json()
    assert "TST_Car_20" in r["cars"] and "xenon" in r["colours"], r
    info = c.get("/api/lights/car/TST_Car_20").json()
    assert info["source"] == "media" and not info["own_copy"] and len(info["presets"]) == 3, info
    assert c.get("/api/lights/car/..%2Fx").status_code in (400, 404)
    cfg = {"front_colour": "xenon"}
    pv = c.post("/api/lights/car/preview", json={"car": "TST_Car_20", "config": cfg}).json()
    assert pv["basis"] == "media" and pv["log"] and not (game / "mediapc/Cars/TST_Car_20.zip").exists(), pv
    r = c.post("/api/lights/car/install", json={"car": "TST_Car_20", "config": cfg})
    assert r.status_code == 200, r.text
    own = game / "mediapc/Cars/TST_Car_20.zip"
    assert own.is_file() and (game / "media/Cars/TST_Car_20.zip").read_bytes() == car
    m = man.read_bytes()
    assert m.startswith(b"\xef\xbb\xbf") and b"game:\\mediapc\\cars\\tst_car_20.zip" in m and b"x.zip" in m, m
    info = c.get("/api/lights/car/TST_Car_20").json()
    assert info["own_copy"] and info["source"] == "mediapc" and info["original"], info
    # opnieuw: bouwt vanaf media, niet gestapeld
    r = c.post("/api/lights/car/install", json={"car": "TST_Car_20", "config": {"front_colour": "yellow"}})
    assert r.status_code == 200, r.text
    from plugins import fh6_lightpresets as LP
    head = {p["name"]: p for p in LP.overview(own.read_bytes())["presets"]}["Halogen_Headlight"]
    assert [round(x, 3) for x in head["colour"]] == [round(x, 3) for x in LP.HEAD_COLOURS["yellow"]["rgb"]]
    mc = c.get("/api/mycopies").json()
    assert any(x["kind"] == "lights" and x["name"] == "TST_Car_20" for x in mc["items"]), mc
    # terugzetten: kopie weg, manifestregel weg
    r = c.post("/api/lights/car/uninstall", json={"car": "TST_Car_20"})
    assert r.status_code == 200 and not own.exists(), r.text
    assert b"tst_car_20" not in man.read_bytes() and b"x.zip" in man.read_bytes()
    # andere eigen kopie van dezelfde auto (bv. textures) blijft de basis
    other = make_car_zip().replace(b"<Manifest/>", b"<Manifest/>") + b""
    zbuf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(car)) as zi, zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as zo:
        for i in zi.infolist():
            zo.writestr(i.filename, zi.read(i) if i.filename != "Manifest.xml" else b"<Manifest other='1'/>")
    other = zbuf.getvalue()
    own.write_bytes(other)
    r = c.post("/api/lights/car/install", json={"car": "TST_Car_20", "config": cfg})
    assert r.status_code == 200, r.text
    assert zipfile.ZipFile(own).read("Manifest.xml") == b"<Manifest other='1'/>"
    r = c.post("/api/lights/car/uninstall", json={"car": "TST_Car_20"})
    assert r.status_code == 200 and own.read_bytes() == other, r.text
    # iets anders verandert onze kopie -> ModLab weigert terugzetten
    c.post("/api/lights/car/install", json={"car": "TST_Car_20", "config": cfg})
    own.write_bytes(other + b"")
    with zipfile.ZipFile(own, "a") as z:
        z.writestr("extra.txt", "x")
    assert c.post("/api/lights/car/uninstall", json={"car": "TST_Car_20"}).status_code == 409
    assert c.post("/api/lights/car/install", json={"car": "TST_Car_20", "config": cfg}).status_code == 409
    print("OK   app lichtkleur: lijst, preview, installeren, zipmanifest, opnieuw, terugzetten, andere kopie, weigeren")


if __name__ == "__main__":
    test_build()
    test_carlights()
    test_app()
    print("alle FH6 Lichten-tests geslaagd")
