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


if __name__ == "__main__":
    test_build()
    test_app()
    print("alle FH6 Lichten-tests geslaagd")
