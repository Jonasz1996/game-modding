"""Tests voor de bugfixes uit testronde 2 (N2-N14, zonder N1/N8 die elders zitten).

    python tests/test_testronde2_fixes.py

N2  toerentalschaal x1/3..x3, grenzen uit de basisbank (idle_hint, rpm_max), keuze idle/Acc
N3  Eng/Int: eigen xml en afgeleid klankprofiel als ze dezelfde knipsels als Exh gebruiken
N4  vergelijken per onderdeel (niet alfabetisch Eng tegen de Exh-bank)
N5  Acc/Dec-niveau bij herbouwen (per onderdeel)
N7  leesbare melding als de game-pc niet bereikbaar is (SMB)
N9  naamcontrole noemt alle aangevinkte onderdelen
N10 installeren/terugzetten weigert als forzahorizon6.exe draait
N11 turbo/atmosferisch uit de auto-xml i.p.v. de banknaam
N13 Dec-log 'van laag naar hoog' is uitgelegd
N14 YouTube zoeken met tijdslimiet"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import wave
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "vendor" / "fh6synth"
TMP = Path(tempfile.mkdtemp(prefix="modlab_t2_"))
os.environ["MODLAB_DATA"] = str(TMP / "data")
os.environ["MODLAB_YT_SEARCH_S"] = "1"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TOOL))

from fastapi.testclient import TestClient  # noqa: E402

import app as modlab  # noqa: E402
import carindex  # noqa: E402
import refcompare  # noqa: E402
import rpmtrack  # noqa: E402
from plugins import fh6_gamefiles as G  # noqa: E402
from plugins.fh6_cars import fs_error  # noqa: E402

client = TestClient(modlab.app)
DATA, JOBS = modlab.C.DATA, modlab.C.JOBS
SR = 48000
fails = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FOUT ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        fails.append(name)


def write_wav(path, x, sr=SR):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((np.asarray(x) / (np.max(np.abs(x)) + 1e-9) * 20000).astype("<i2").tobytes())


def engine_like(rpm_curve, cyl, seed=1, var=0.05):
    """Zelfde testmotor als in smoke_test: ontsteking per cilinder met een vaste klankkleur."""
    rng = np.random.default_rng(seed)
    phase = np.cumsum(np.asarray(rpm_curve) / 60.0 / SR) * 360.0
    ev = np.floor(phase / (720.0 / cyl))
    idx = np.nonzero(np.diff(ev) > 0)[0] + 1
    amps = 1 + var * rng.standard_normal(cyl)
    t = np.arange(int(0.04 * SR)) / SR
    base = sum(a * np.sin(2 * np.pi * f * t) * np.exp(-d * t) for f, d, a in
               ((110, 30, 1.0), (240, 60, 0.6), (520, 120, 0.35), (1300, 300, 0.2), (2600, 600, 0.1)))
    out = np.zeros(len(rpm_curve) + len(t))
    for i in idx:
        out[i:i + len(t)] += amps[int(ev[i]) % cyl] * base
    return out[:len(rpm_curve)] + 0.01 * rng.standard_normal(len(rpm_curve))


def harmonic(rpm, cyl=6, sec=0.5, seed=0):
    """Kort stationair stuk: ontstekingsorde + boventonen (voor preview- en bank-samples)."""
    t = np.arange(int(sec * SR)) / SR
    f0 = rpm / 60.0 * cyl / 2
    rng = np.random.default_rng(seed)
    return sum(np.sin(2 * np.pi * f0 * k * t + rng.uniform(0, 6)) / k for k in range(1, 12)) + 0.01 * rng.standard_normal(len(t))


# ---------------------------------------------------------------- N2: schaalkeuze
P = rpmtrack.parse_scale
check("N2 schaal: automatisch/leeg = geen vaste schaal", P("auto") is None and P("") is None and P(None) is None)
check("N2 schaal: oude waarden -2..2 blijven machten van 2", P("-2") == 0.25 and P("0") == 1.0 and P("1") == 2.0 and P(2) == 4.0)
check("N2 schaal: x3, x1.5, x0.333 en x0,667 kiesbaar", P("x3") == 3.0 and P("x1.5") == 1.5 and P("x0.333") == 1 / 3
      and P("x0,667") == 2 / 3)
try:
    P("x9")
    out_of_range = False
except ValueError:
    out_of_range = True
check("N2 schaal: buiten 0,2..5 geweigerd", out_of_range)
check("N2 schaal: labels", rpmtrack.scale_label(1 / 3) == "x1/3" and rpmtrack.scale_label(1.5) == "x1.5"
      and rpmtrack.scale_label(3.0) == "x3")

# ---------------------------------------------------------------- N2: idle en Acc kiezen (curve zoals de Speedhaus-video)
# 0-1 s vals stationair op 469 (2/3 van het echte), tik 469->5459 in 1,3 s, terugval, lang stationair op 692 met twee
# korte stoten, dan een rustige sweep 700->7000 in 4 s, terugval en weer stationair.
dt = 0.02
tt = np.arange(0, 90, dt)
kt = [0, 1.0, 2.3, 4.5, 20, 20.5, 22, 40, 40.5, 42, 60, 64, 68, 90]
kr = [469, 469, 5459, 692, 692, 6500, 692, 692, 6500, 692, 700, 7000, 760, 692]
rr = np.interp(tt, kt, kr) * np.exp(0.003 * np.random.default_rng(3).standard_normal(len(tt)))
cf, lv = np.full(len(tt), 0.8), np.full(len(tt), -18.0)
for hint in (None, 692, 850):
    rg = rpmtrack.detect_regions2(tt, rr, cf, lv, "petrol", idle_hint=hint)
    idle, acc = rg["idle"] or {}, rg["acc"] or {}
    check(f"N2 idle: lang stationair (692), niet het korte valse stuk (hint {hint})",
          650 <= idle.get("rpm", 0) <= 740 and idle.get("start", 0) >= 4, str(idle))
    check(f"N2 Acc: rustige sweep van 4 s wint van de korte tik (hint {hint})",
          59 <= acc.get("start", 0) <= 61.5 and acc.get("rpm_end", 0) > 6000, str(acc))

# ---------------------------------------------------------------- N2: curve2 met grenzen uit de basisbank
seg = lambda r0, r1, sec, p=1.0: r0 + (r1 - r0) * np.linspace(0, 1, int(sec * SR), endpoint=False) ** p  # noqa: E731
truth = np.concatenate([np.full(5 * SR, 700.0), seg(700, 6500, 0.8, 1.3), seg(6500, 760, 1.6, 0.6), np.full(4 * SR, 700.0)])
xr = engine_like(truth, 6, seed=4)
# korte tik (0,8 s omhoog): instelling "snel gas geven" (method blip; de standaard is afgesteld op sweeps)
BLIP = dict(dechirp=2, refine=0, B=4.0)
c_auto = rpmtrack.curve2(xr, 6, "petrol", rpm_max=7800, idle_hint=700, **BLIP)
tr = np.interp(c_auto["times"], np.arange(len(truth)) / SR, truth)
ok3 = float(np.mean(np.abs(1200 * np.log2(c_auto["rpms"] / tr)) < 51))
check("N2 curve2 met idle_hint/rpm_max: binnen 3 %", ok3 > 0.85, f"{100 * ok3:.0f} %")
check("N2 curve2: grenzen in de uitvoer", c_auto["idle_hint"] == 700 and c_auto["rpm_max"] == 7800 and c_auto["scale"] == 1.0
      and float(np.max(c_auto["rpms"])) < 7800 * 1.12, f"{c_auto['idle_hint']} {c_auto['rpm_max']} {np.max(c_auto['rpms']):.0f}")
check("N2 curve2: bij een goede curve geen x3/x1.5-voorstel", (c_auto["scale_check"] or {}).get("factor") == 1.0,
      str((c_auto["scale_check"] or {}).get("factor")))
c1 = rpmtrack.curve2(xr, 6, "petrol", rpm_max=7800, octave="0", idle_hint=700, **BLIP)
c15 = rpmtrack.curve2(xr, 6, "petrol", rpm_max=7800, octave="x1.5", idle_hint=700, **BLIP)
check("N2 curve2: handmatig x1.5 = curve x 1,5", c15["scale"] == 1.5 and c15["octave_confidence"] == "handmatig"
      and np.allclose(c15["rpms"], 1.5 * c1["rpms"]) and "x1.5" in c15["octave_note"], c15["octave_note"])
revp = DATA / "uploads" / "rev_t2.wav"
write_wav(revp, xr)
res = client.get("/api/audio/rpm-curve", params={"path": str(revp), "cyl": 6, "rpm_max": "7800", "engine": "petrol",
                                                  "octave": "x3", "idle_hint": "700"})
d = res.json() if res.status_code == 200 else {}
check("N2 API rpm-curve: x3 en idle_hint doorgegeven", res.status_code == 200 and d.get("scale") == 3.0
      and d.get("idle_hint") == 700 and d.get("octave_confidence") == "handmatig", res.text[:300])
res = client.get("/api/audio/rpm-curve", params={"path": str(revp), "cyl": 6, "octave": "x9"})
check("N2 API rpm-curve: ongeldige schaal = nette fout", res.status_code in (400, 422) and "Traceback" not in res.text, res.text[:200])

# ---------------------------------------------------------------- N11: aanzuiging uit de auto-xml
CH = '<Channel Name="Engine" Stock="G_I6TM_European_Sport_3_Eng" /><Channel Name="Exhaust" Stock="G_I6TM_European_Sport_3_Exh" />'
A = carindex.car_aspiration
px = carindex.parse_car_xml
check("N11 turbobank zonder turboprofiel in de auto-xml = atmosferisch",
      A(px(CH + '<Channel Name="Turbo" />'), "turbo") == "atmosferisch" and A(px(CH), "turbo") == "atmosferisch")
check("N11 turboprofiel = turbo (biturbo als de bank dat zegt)",
      A(px(CH + '<Channel Name="Turbo" Profile="RST_TBO_I6V6" />'), "atmosferisch") == "turbo"
      and A(px(CH + '<Channel Name="Turbo" Profile="RST_TBO_I6V6" />'), "biturbo") == "biturbo")
check("N11 SuperDSC-profiel = compressor; compressor-bank blijft compressor",
      A(px(CH + '<Channel Name="SuperDSC" Profile="DSC_X" />'), "turbo") == "compressor" and A(px(CH), "compressor") == "compressor")
check("N11 zonder kanalen blijft de banknaam gelden", A(px(""), "turbo") == "turbo")
game = TMP / "game"
mc = game / "media" / "Audio" / "ModularCars"
mc.mkdir(parents=True)
(mc / "BMW_M3_97-Engine.xml").write_text(f"<ModularCar><GranularEngine>{CH}<Channel Name=\"Turbo\" /></GranularEngine></ModularCar>")
(mc / "BMW_M3_21-Engine.xml").write_text("<ModularCar><GranularEngine>"
                                         '<Channel Name="Exhaust" Stock="G_I6RST_BMW_S55_Race_1_Exh" />'
                                         '<Channel Name="Turbo" Profile="RST_TBO_I6V6" /></GranularEngine></ModularCar>')
idx = {c["code"]: c for c in carindex.build_index(str(game))}
check("N11 index: E36-achtige auto atmosferisch, M3 21 turbo",
      idx["BMW_M3_97"]["aspiration"] == "atmosferisch" and idx["BMW_M3_97"]["bank_aspiration"] == "turbo"
      and idx["BMW_M3_21"]["aspiration"] == "turbo", str({k: (v["aspiration"], v["bank_aspiration"]) for k, v in idx.items()}))

# ---------------------------------------------------------------- N7: SMB niet bereikbaar
e = fs_error(ValueError("Failed to connect to '192.168.10.101:445': [Errno 113] No route to host"))
check("N7 game-pc onbereikbaar: leesbare melding", e.status_code == 502 and e.detail.startswith(
    "Game-pc niet bereikbaar via SMB (192.168.10.101:445)") and "firewall" in e.detail, e.detail)

# ---------------------------------------------------------------- N10: niet installeren/terugzetten als de game draait
ref = DATA / "ref"
(ref / "media" / "Audio").mkdir(parents=True)
(ref / "mediapc" / "Audio" / "EngineSynth").mkdir(parents=True)
jid = "a1b2c3d4e5f6"
zp = JOBS / jid / "cfg" / "out" / "mediapc" / "Audio" / "EngineSynth" / "G_I6NM_ModLabT2_Test_1_Exh.zip"
zp.parent.mkdir(parents=True)
with zipfile.ZipFile(zp, "w") as z:
    z.writestr("Acc_01_Acc_1000_ADPCM.wav", b"RIFF")
target = ref / "mediapc" / "Audio" / "EngineSynth" / zp.name
orig_running = G.game_running
try:
    G.game_running = lambda fs: True
    res = client.post("/api/game/install", json={"job_id": jid, "dry_run": True, "manifest": False})
    check("N10 proefrun meldt dat de game draait", res.status_code == 200 and res.json().get("game_running") is True, res.text[:200])
    res = client.post("/api/game/install", json={"job_id": jid, "dry_run": False, "manifest": False})
    check("N10 installeren geweigerd terwijl de game draait", res.status_code == 409 and "Sluit de game" in res.text
          and not target.exists(), res.text[:200])
    G.game_running = lambda fs: None  # lokale bron: niet te bepalen -> gewoon doorgaan
    res = client.post("/api/game/install", json={"job_id": jid, "dry_run": False, "manifest": False})
    bid = res.json().get("backup") if res.status_code == 200 else None
    check("N10 installeren gaat door als de game niet draait", res.status_code == 200 and target.is_file(), res.text[:200])
    G.game_running = lambda fs: True
    res = client.post("/api/game/restore", json={"id": bid})
    check("N10 terugzetten geweigerd terwijl de game draait", res.status_code == 409 and target.is_file(), res.text[:200])
    G.game_running = lambda fs: None
    res = client.post("/api/game/restore", json={"id": bid})
    check("N10 terugzetten gaat door als de game niet draait", res.status_code == 200 and not target.exists(), res.text[:200])
finally:
    G.game_running = orig_running

# ---------------------------------------------------------------- N9: naamcontrole voor alle onderdelen
res = client.get("/api/workbench/name-check", params={"name": "G_I6NM_ModLabT2_Test_1", "part": "Exh", "parts": "Exh,Eng,Int"})
d = res.json() if res.status_code == 200 else {}
check("N9 naamcontrole: Exh, Eng en Int met zip en xml", d.get("parts") == ["Exh", "Eng", "Int"] and len(d.get("files", [])) == 6
      and "G_I6NM_ModLabT2_Test_1_Int.xml" in d["files"], res.text[:300])
res = client.get("/api/workbench/name-check", params={"name": "G_I6NM_ModLabT2_Test_1", "part": "Exh"})
check("N9 naamcontrole: zonder parts alleen het eigen onderdeel", res.status_code == 200 and res.json().get("parts") == ["Exh"])

# ---------------------------------------------------------------- N4: vergelijken per onderdeel
banks = DATA / "audio-workbench" / "banks"
rbid = "0123456789ab"
rows = []
for grp in ("Acc", "Dec"):
    for i, rpm in enumerate((1500, 3000, 4500, 6000), 1):
        nm = f"{grp}_{i:02d}_{grp}_{rpm}_ADPCM.wav"
        write_wav(banks / rbid / "audio" / nm, harmonic(rpm, seed=i))
        rows.append({"name": nm, "group": grp.lower(), "rpm": rpm, "kind": "loop"})
(banks / rbid / "meta.json").write_text(json.dumps({"id": rbid, "name": "G_I6NM_ModLabRef_Sport_1_Exh", "cyl": 6,
                                                    "rows": rows, "created": time.time()}))
jr = "b1b2b3b4b5b6"
for part in ("Exh", "Eng"):
    for grp in ("Acc", "Dec"):
        for i, rpm in enumerate((1500, 3000, 4500, 6000), 1):
            write_wav(JOBS / jr / "cfg" / "out" / "preview" / f"G_I6NM_ModLabT2_Test_1_{part}" / f"{grp}_{i:02d}_{grp}_{rpm}.wav",
                      harmonic(rpm, seed=10 + i))
(JOBS / jr / "cfg" / "config.json").write_text(json.dumps({"name": "G_I6NM_ModLabT2_Test_1", "main_part": "Exh",
                                                           "channels": {"Eng": {}, "Exh": {"ref_bank": rbid}}}))
res = client.post("/api/workbench/review-build", json={"job_id": jr, "bank_id": rbid, "cyl": 6})
d = res.json() if res.status_code == 200 else {}
check("N4 vergelijken: standaard het hoofdonderdeel (Exh), niet alfabetisch Eng",
      d.get("part") == "Exh" and sorted(d.get("parts", [])) == ["Eng", "Exh"] and d.get("ref_note") is None
      and len(d.get("built", [])) == 8 and all(r.get("d_db") is not None for r in d["built"]), res.text[:300])
res = client.post("/api/workbench/review-build", json={"job_id": jr, "bank_id": rbid, "cyl": 6, "part": "Eng"})
d = res.json() if res.status_code == 200 else {}
check("N4 vergelijken: Eng tegen de Exh-bank zonder niveau-oordeel en met uitleg",
      d.get("part") == "Eng" and d.get("ref_part") == "Exh" and "Eng" in (d.get("ref_note") or "")
      and all(r.get("d_db") is None for r in d.get("built", [])) and not any("niveau wijkt af" in r.get("flags", []) for r in d.get("built", []))
      and not any((a.get("fix") or {}).get("param") in ("acc_db", "dec_db") for a in d.get("advice", [])), res.text[:300])
res = client.post("/api/workbench/review-build", json={"job_id": jr, "bank_id": rbid, "part": "Int"})
check("N4 vergelijken: onderdeel dat niet gebouwd is = 400", res.status_code == 400, res.text[:200])

# ---------------------------------------------------------------- N5 + N3 + N13: herbouwen met Acc/Dec-niveau, afgeleide Eng
r = subprocess.run([sys.executable, str(TOOL / "fh6synth.py"), "synth-test", str(TMP / "synth")], capture_output=True, text=True)
check("synth-test", r.returncode == 0, r.stderr[-300:])
jb = "c1c2c3c4c5c6"
src = JOBS / jb / "cfg"
src.mkdir(parents=True)
cfg = json.loads((TMP / "synth" / "config.json").read_text())
for f in ("acc_sweep.wav", "dec_sweep.wav", "idle.wav"):
    (src / f).write_bytes((TMP / "synth" / f).read_bytes())
exh = cfg["channels"]["Exh"]
cfg["channels"]["Eng"] = {**json.loads(json.dumps(exh)), "derive_from": "Exh"}
cfg["main_part"] = "Exh"
(src / "config.json").write_text(json.dumps(cfg))
orig_run_cli = modlab.C.run_cli


async def no_run(*a, **k):  # de build zelf draait hieronder met de CLI
    return None


modlab.C.run_cli = no_run
try:
    res = client.post("/api/workbench/rebuild", json={"job_id": jb, "gain_part": "Int", "dec_db": 6})
    check("N5 herbouwen: onbekend onderdeel = 400", res.status_code == 400, res.text[:200])
    res = client.post("/api/workbench/rebuild", json={"job_id": jb, "dec_db": 30})
    check("N5 herbouwen: niveau buiten -24..24 dB = 400", res.status_code == 400, res.text[:200])
    res = client.post("/api/workbench/rebuild", json={"job_id": jb, "gain_part": "Exh", "dec_db": 6})
    nj = res.json().get("id") if res.status_code == 200 else None
    ncfg = json.loads((JOBS / nj / "cfg" / "config.json").read_text()) if nj else {}
    check("N5 herbouwen: Dec +6 dB alleen op Exh", res.status_code == 200 and ncfg["channels"]["Exh"].get("gain_db") == {"Dec": 6.0}
          and "gain_db" not in ncfg["channels"]["Eng"], res.text[:200])
    # testronde 8: 'Dec luider' uit stap 04 gaat per bron mee in de build (kanaalconfig gain_db, zoals bij herbouwen)
    veh = "TST_Dec_20"
    ad = DATA / "audio-workbench" / "assets" / veh
    ad.mkdir(parents=True, exist_ok=True)
    (ad / "engine_xml.xml").write_text('<EngineSynthParameters MasterVolume="1" MinRPM="900" />')
    (ad / "car_xml.xml").write_text('<ModularCar><GranularEngine /></ModularCar>')
    up = DATA / "uploads"
    up.mkdir(parents=True, exist_ok=True)
    for f in ("acc_sweep.wav", "dec_sweep.wav"):
        (up / f"t8_{f}").write_bytes((TMP / "synth" / f).read_bytes())
    src8 = {"Acc": {"path": str(up / "t8_acc_sweep.wav"), "rpm_start": 1500, "rpm_end": 6000, "num_loops": 4},
            "Dec": {"path": str(up / "t8_dec_sweep.wav"), "rpm_start": 6000, "rpm_end": 1500, "num_loops": 4, "gain_db": 6}}
    b8 = {"name": "G_I6NM_ModLabT8_Dec_1", "reference_id": rbid, "vehicle": veh, "part": "Exh", "sources": src8}
    res = client.post("/api/workbench/build", json=b8)
    j8 = res.json().get("id") if res.status_code == 200 else None
    c8 = json.loads((JOBS / j8 / "cfg" / "config.json").read_text()) if j8 else {}
    check("T8 Dec luider: +6 dB uit stap 04 in de kanaalconfig (Acc ongemoeid)",
          res.status_code == 200 and c8["channels"]["Exh"].get("gain_db") == {"Dec": 6.0}, res.text[:300])
    src8["Dec"]["gain_db"] = 0
    res = client.post("/api/workbench/build", json=b8)
    j8 = res.json().get("id") if res.status_code == 200 else None
    c8 = json.loads((JOBS / j8 / "cfg" / "config.json").read_text()) if j8 else {}
    check("T8 Dec luider 0 dB = zoals de maatstaf (geen gain_db)", res.status_code == 200 and "gain_db" not in c8["channels"]["Exh"],
          res.text[:300])
    src8["Dec"]["gain_db"] = 30
    res = client.post("/api/workbench/build", json=b8)
    check("T8 Dec luider buiten -12..+18 dB = 400 met uitleg", res.status_code == 400 and "Dec" in res.text and "dB" in res.text,
          res.text[:200])
    # automatische audiomod: spektakellaag in de build, herbouwen met andere idle + spektakel
    src8["Dec"]["gain_db"] = 6
    res = client.post("/api/workbench/build", json={**b8, "spectacle": "dec"})
    j8 = res.json().get("id") if res.status_code == 200 else None
    c8 = json.loads((JOBS / j8 / "cfg" / "config.json").read_text()) if j8 else {}
    check("Spektakel bij gas los in de build (alleen hoofdonderdeel)", res.status_code == 200
          and c8["channels"]["Exh"].get("spectacle", {}).get("pop_density") == 3.5, res.text[:300])
    res = client.post("/api/workbench/build", json={**b8, "spectacle": "boem"})
    check("Spektakel: onbekende waarde = 400", res.status_code == 400, res.text[:200])
    # ronde 9: build van 'Herbouwen met huidige versie' (automatische audiomod) = versie van de oorspronkelijke build
    res = client.post("/api/workbench/build", json={**b8, "rebuilt_from": {"job": jb, "how": "autoaudio",
                                                                          "autoaudio": "0123456789ab"}})
    j9 = res.json().get("id") if res.status_code == 200 else None
    c9 = json.loads((JOBS / j9 / "cfg" / "config.json").read_text()) if j9 else {}
    check("R9 build met rebuilt_from: versie van de oorspronkelijke build", c9.get("rebuilt_from") == {
        "job": jb, "root": jb, "how": "autoaudio", "autoaudio": "0123456789ab"}, str(c9.get("rebuilt_from")))
    res = client.post("/api/workbench/build", json={**b8, "rebuilt_from": {"job": "../../etc", "how": "x"}})
    j9 = res.json().get("id") if res.status_code == 200 else None
    c9 = json.loads((JOBS / j9 / "cfg" / "config.json").read_text()) if j9 else {}
    check("R9 ongeldige rebuilt_from genegeerd", res.status_code == 200 and "rebuilt_from" not in c9, res.text[:200])
    (up / "t9_cold.wav").write_bytes((TMP / "synth" / "idle.wav").read_bytes())
    res = client.post("/api/workbench/rebuild", json={"job_id": jb, "spectacle": "dec",
                                                      "idle_source": {"path": str(up / "t9_cold.wav"), "rpm": 850}})
    n9 = res.json().get("id") if res.status_code == 200 else None
    c9 = json.loads((JOBS / n9 / "cfg" / "config.json").read_text()) if n9 else {}
    check("Herbouwen: idle vervangen (alle onderdelen) + spektakel", res.status_code == 200
          and all(c9["channels"][p]["Idle"]["rpm"] == 850 and (JOBS / n9 / "cfg" / c9["channels"][p]["Idle"]["file"]).read_bytes()
                  == (up / "t9_cold.wav").read_bytes() for p in ("Exh", "Eng"))
          and c9["channels"]["Exh"]["spectacle"]["crackle"] == 0.5 and "spectacle" not in c9["channels"]["Eng"], res.text[:300])
    res = client.post("/api/workbench/rebuild", json={"job_id": n9, "spectacle": "off"}) if n9 else None
    c10 = json.loads((JOBS / res.json()["id"] / "cfg" / "config.json").read_text()) if res is not None and res.status_code == 200 else {}
    check("Herbouwen: spektakel weer uit", c10 and "spectacle" not in c10["channels"]["Exh"], getattr(res, "text", "")[:200])
    res = client.post("/api/workbench/rebuild", json={"job_id": jb, "idle_source": {"path": str(up / "bestaatniet.wav"), "rpm": 850}})
    check("Herbouwen: ontbrekende idle-opname = 400", res.status_code == 400, res.text[:200])
    res = client.post("/api/workbench/rebuild", json={"job_id": jb, "idle_source": {"path": str(up / "t9_cold.wav"), "rpm": 90}})
    check("Herbouwen: idle-toerental buiten 300-3000 = 400", res.status_code == 400, res.text[:200])
finally:
    modlab.C.run_cli = orig_run_cli
if nj:
    wd = JOBS / nj / "cfg"
    r = subprocess.run([sys.executable, str(TOOL / "fh6synth.py"), "build", "config.json", "--wav-preview"], cwd=wd,
                       capture_output=True, text=True)
    log = r.stdout + r.stderr
    check("N5 build met niveau per rol", r.returncode == 0 and "[Exh] extra niveau per rol: Dec +6.0 dB" in log
          and "[Eng] extra niveau" not in log, log[-500:])
    check("N3 afgeleide Eng krijgt een eigen klankprofiel", "[Eng] klankprofiel afgeleid kanaal" in log
          and "[Exh] klankprofiel afgeleid" not in log, log[-500:])
    check("N13 Dec-log legt 'van laag naar hoog' uit", "dit is geen fout" in log, log[-500:])
    zips = {p.stem.rsplit("_", 1)[-1]: p for p in (wd / "out" / "mediapc" / "Audio" / "EngineSynth").glob("*.zip")}
    if {"Exh", "Eng"} <= set(zips):
        pe, pg = refcompare.zip_profile(str(zips["Exh"])), refcompare.zip_profile(str(zips["Eng"]))
        de = (pe.get("summary") or {}).get("dec_minus_acc_db")
        dg = (pg.get("summary") or {}).get("dec_minus_acc_db")
        check("N5 Dec t.o.v. Acc: Exh ~6 dB luider dan normaal (-3,3), Eng ongemoeid",
              de is not None and dg is not None and de > 0.5 and dg < -2, f"Exh {de} Eng {dg}")

        def low_share(part):
            ws = sorted((wd / "out" / "preview").glob(f"*_{part}/Acc_0[4-8]_*.wav"))
            out = []
            for w in ws:
                with wave.open(str(w)) as f:
                    x = np.frombuffer(f.readframes(f.getnframes()), "<i2").astype(float)
                X = np.abs(np.fft.rfft(x)) ** 2
                fr = np.fft.rfftfreq(len(x), 1 / SR)
                out.append(X[fr < 150].sum() / X.sum())
            return float(np.mean(out)) if out else None
        le, lg = low_share("Exh"), low_share("Eng")
        check("N3 afgeleide Eng heeft minder laag dan Exh uit dezelfde knipsels", le is not None and lg is not None and lg < le,
              f"Exh {le} Eng {lg}")
    else:
        check("N3/N5 zips van Exh en Eng gebouwd", False, str(list(zips)))

# ---------------------------------------------------------------- N14: YouTube zoeken met tijdslimiet
fake = types.ModuleType("yt_dlp")
release = threading.Event()


class SlowYDL:
    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, *a, **k):
        release.wait(10)
        return {"entries": []}


fake.YoutubeDL = SlowYDL
sys.modules["yt_dlp"] = fake
t0 = time.time()
res = client.get("/api/youtube/search", params={"q": "bmw m3 revving"})
dur = time.time() - t0
release.set()
check("N14 YouTube zoeken: afgebroken na de tijdslimiet met uitleg", res.status_code == 504 and dur < 5
      and "afgebroken" in res.text, f"{res.status_code} {dur:.1f}s {res.text[:200]}")

print("\nAlles OK" if not fails else f"\n{len(fails)} FOUT: " + "; ".join(fails))
sys.exit(1 if fails else 0)
