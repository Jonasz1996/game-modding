"""Rooktest voor ModLab: start de app in-process met een tijdelijke data-map en controleert de belangrijkste paden.

    python tests/smoke_test.py

Bouwt een synthetische motor met fh6synth, maakt daar een 'methode 22'-kopie van (zoals originele game-zips)
en controleert dat gewone zips uitgepakt worden en methode 22 een nette melding geeft in plaats van een crash.
"""
import json
import os
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "vendor" / "fh6synth"
TMP = Path(tempfile.mkdtemp(prefix="modlab_test_"))
os.environ["MODLAB_DATA"] = str(TMP / "data")
os.environ["MODLAB_TOOL"] = str(TOOL)
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
import app as modlab  # noqa: E402

client = TestClient(modlab.app)
fails = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FOUT ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        fails.append(name)


def as_method22(data):
    """Zet de compressiemethode in lokale en centrale headers op 22, zoals bij de originele game-zips."""
    b = bytearray(data)
    for sig, off in ((b"PK\x03\x04", 8), (b"PK\x01\x02", 10)):
        i = b.find(sig)
        while i >= 0:
            struct.pack_into("<H", b, i + off, 22)
            i = b.find(sig, i + 4)
    return bytes(b)


def run_tool(*args, cwd):
    return subprocess.run([sys.executable, str(TOOL / "fh6synth.py"), *args], cwd=cwd, capture_output=True, text=True)


# 1. synthetische motor bouwen met de CLI
work = TMP / "synth"
r = run_tool("synth-test", str(work), cwd=TMP)
check("synth-test", r.returncode == 0, r.stderr[-300:])
r = run_tool("build", "config.json", cwd=work)
check("build", r.returncode == 0, r.stderr[-300:])
zips = list(work.glob("out/mediapc/Audio/EngineSynth/*.zip"))
check("build maakt een zip", len(zips) == 1)
good = zips[0]
bad = TMP / "game" / good.name
bad.parent.mkdir()
bad.write_bytes(as_method22(good.read_bytes()))
with zipfile.ZipFile(bad) as z:
    check("testzip heeft methode 22", {i.compress_type for i in z.infolist()} == {22})

# 2. CLI: extract werkt op een gewone zip, nette fout op methode 22
r = run_tool("extract", str(good), str(TMP / "ext"), cwd=TMP)
check("extract gewone zip", r.returncode == 0 and any((TMP / "ext").glob("*.wav")), r.stderr[-300:])
r = run_tool("extract", str(bad), str(TMP / "ext22"), cwd=TMP)
check("extract methode 22: nette melding, geen traceback",
      r.returncode != 0 and "methode 22" in r.stderr and "Traceback" not in r.stderr, r.stderr[-300:])

# 2b. in-game afwerking (standaard in build): meten met refcompare zoals tegen de RST-motoren
sys.path.insert(0, str(TOOL))
import refcompare  # noqa: E402
import ingame  # noqa: E402

prof = refcompare.zip_profile(str(good))
sm = prof.get("summary", {})
acc, dec = sm.get("Acc", {}), sm.get("Dec", {})
check("ingame: loops zonder herhalingspatroon", max(acc.get("rep_excess_max", 1), dec.get("rep_excess_max", 1)) < 0.15,
      f"Acc {acc.get('rep_excess_max')} Dec {dec.get('rep_excess_max')}")
check("ingame: niveau stijgt met toerental", (acc.get("lufs_slope_krpm") or 0) > 0, str(acc.get("lufs_slope_krpm")))
check("ingame: Dec zachter dan Acc", (sm.get("dec_minus_acc_db") or 0) < -1, str(sm.get("dec_minus_acc_db")))
check("ingame: idle onder de laagste Acc-loops", (sm.get("idle", {}).get("rel_acc_low_db") or 0) < -5,
      str(sm.get("idle")))
check("ingame: sweeps oplopend", all(v.get("ascending_pct") == 100.0 for v in prof.get("sweeps", {}).values()),
      str({k: v.get("ascending_pct") for k, v in prof.get("sweeps", {}).items()}))
cfgc = json.loads((work / "config.json").read_text())
for ch in cfgc["channels"].values():
    ch["ingame"] = False
cfgc["out"] = "out_classic"
(work / "config_classic.json").write_text(json.dumps(cfgc))
r = run_tool("build", "config_classic.json", cwd=work)
check("klassieke bouw (ingame: false) werkt nog", r.returncode == 0 and any(work.glob("out_classic/mediapc/Audio/EngineSynth/*.zip")),
      r.stderr[-300:])
r = run_tool("ingame", str(good), "--cyl", "8", "--out", str(TMP / "rework"), cwd=TMP)
check("ingame-commando herwerkt een mod-zip", r.returncode == 0 and any((TMP / "rework").glob("mediapc/Audio/EngineSynth/*.zip")),
      (r.stdout + r.stderr)[-300:])
r = run_tool("ingame", str(bad), "--cyl", "8", "--out", str(TMP / "rework22"), cwd=TMP)
check("ingame-commando methode 22: nette melding", r.returncode != 0 and "Traceback" not in r.stderr
      and "methode 22" in (r.stdout + r.stderr), (r.stdout + r.stderr)[-300:])
xml = ('<EngineSynthParameters MasterVolume="1" MinRPM="900" LoopRPMRate="1000" GranularRPMRate="1100" '
       'MaxXFadeRPMRange="10000"><GranularBalanceMinCurve><Point Key="0" Value="0" /></GranularBalanceMinCurve>'
       '</EngineSynthParameters>')
xe = ingame.xml_ingame(xml, dec_sweep_lo=2500, idle_rpm=None, cylinders=8, channel="Exh")
xg = ingame.xml_ingame(xml, dec_sweep_lo=2500, idle_rpm=None, cylinders=8, channel="Eng", layout=ingame.layout_of("G_V8TTM_X"))
xi = ingame.xml_ingame(xml, dec_sweep_lo=2500, idle_rpm=None, cylinders=8, channel="Int")
x6 = ingame.xml_ingame(xml, dec_sweep_lo=2500, idle_rpm=None, cylinders=6, channel="Exh")
x6i = ingame.xml_ingame(xml, dec_sweep_lo=2500, idle_rpm=None, cylinders=6, channel="Exh", layout=ingame.layout_of("G_I6TM_X"))
check("xml: MasterVolume per motortype voor Exh/Eng, Int ongemoeid",
      'MasterVolume="1.69"' in xe and 'MasterVolume="1.69"' in xg and 'MasterVolume="1"' in xi
      and 'MasterVolume="1"' in x6 and 'MasterVolume="1.3"' in x6i)
check("xml: MinRPM blijft zonder idle_rpm", 'MinRPM="900"' in xe and 'Key="2500" Value="1"' in xe and 'LoopRPMRate="600"' in xe)

# 3. API: review-bank uit zip
up = client.post("/api/uploads", files={"file": (good.name, good.read_bytes())}).json()
res = client.post("/api/banks", json={"source": {"type": "zip", "path": up["path"]}})
check("bank uit gewone zip", res.status_code == 200 and res.json()["wavs"] > 0, res.text[:300])
bid = res.json().get("id")
up22 = client.post("/api/uploads", files={"file": ("orig.zip", bad.read_bytes())}).json()
n_before = len(list((TMP / "data" / "banks").iterdir()))
res = client.post("/api/banks", json={"source": {"type": "zip", "path": up22["path"]}})
check("bank uit methode 22 -> 422 met uitleg", res.status_code == 422 and "methode 22" in res.json()["detail"], res.text[:300])
check("geen halve bank achtergelaten", len(list((TMP / "data" / "banks").iterdir())) == n_before)

# 4. workbench-import van methode 22
res = client.post("/api/workbench/banks", files={"file": ("orig.zip", bad.read_bytes())})
check("workbench methode 22 -> 422", res.status_code == 422, res.text[:300])

# 5. padtraversal
rev = client.get(f"/api/banks/{bid}/review").json()
name = rev["rows"][0]["name"]
check("bank-audio leesbaar", client.get(f"/api/banks/{bid}/audio", params={"name": name}).status_code == 200)
check("bank-audio ../ geweigerd",
      client.get(f"/api/banks/{bid}/audio", params={"name": "../meta.json"}).status_code == 400)
check("bank-patch ../ geweigerd",
      client.delete(f"/api/banks/{bid}/patch", params={"name": "../meta.json"}).status_code == 400)
job = client.post("/api/jobs", json={"plugin": "fh6_audio", "op": "inspect", "params": {"zip": up["path"]}}).json()
check("job-bestand ../ geweigerd",
      client.get(f"/api/jobs/{job['id']}/file", params={"path": "../../modlab.db"}).status_code == 400)
res = client.post("/api/freesound/fetch", json={"id": "1", "preview": "https://example.com/x.mp3"})
check("freesound: vreemde preview-link geweigerd", res.status_code == 400, res.text[:200])

# 6. stream: stuk vanaf 0 s knippen
wav = next((TMP / "ext").glob("*.wav"))
check("stream buiten data-map geweigerd", client.get("/api/audio/stream", params={"path": str(wav)}).status_code == 400)
src = TMP / "data" / "uploads" / "t.wav"; src.write_bytes(wav.read_bytes())
res = client.get("/api/audio/stream", params={"path": str(src), "start": 0, "end": 0.5})
check("stream 0-0.5 s geknipt", res.status_code == 200 and len(res.content) < 0.6 * 48000 * 2 + 1000, str(len(res.content)))

# 7. ReShade-bestandsbeheer
check("reshade: nieuwe map maken", client.post("/api/reshade/mkdir", json={"path": "presets/fh6"}).status_code == 200)
check("reshade: ini opslaan", client.post("/api/reshade/ini", json={"path": "presets/fh6/a.ini", "content": "x=1"}).status_code == 200)
check("reshade: ini lezen", client.get("/api/reshade/ini", params={"path": "presets/fh6/a.ini"}).json().get("content") == "x=1")
check("reshade: ../ geweigerd", client.post("/api/reshade/ini", json={"path": "../x.ini", "content": ""}).status_code == 400)
check("reshade: map verwijderen", client.delete("/api/reshade/file", params={"path": "presets/fh6"}).status_code == 200)

# 8. toerentalherkenning (rpmtrack.curve2) en cycli knippen langs de curve
import numpy as np  # noqa: E402
import rpmtrack  # noqa: E402
import buildsrc  # noqa: E402
import core as fcore  # noqa: E402


def engine_like(rpm_curve, cyl, sr=48000, seed=1, var=0.05):
    """Eenvoudige maar realistische testmotor: gelijkmatige ontsteking, verschillen per cilinder (var), en een
    vaste klankkleur (gedempte resonanties) per ontsteking. Zo liggen de lijnen zoals bij een echte motor.
    Echte motoren hebben duidelijke lijnen tussen de ontstekingslijnen (RST-ordeprofielen: bij een I4 staat orde 1
    maar ~2 dB onder de ontstekingslijn); met var 0,05 zijn die hier veel zwakker dan in het echt."""
    rng = np.random.default_rng(seed)
    phase = np.cumsum(np.asarray(rpm_curve) / 60.0 / sr) * 360.0
    ev = np.floor(phase / (720.0 / cyl))
    idx = np.nonzero(np.diff(ev) > 0)[0] + 1
    amps = 1 + var * rng.standard_normal(cyl)
    t = np.arange(int(0.04 * sr)) / sr
    base = sum(a * np.sin(2 * np.pi * f * t) * np.exp(-d * t) for f, d, a in
               ((110, 30, 1.0), (240, 60, 0.6), (520, 120, 0.35), (1300, 300, 0.2), (2600, 600, 0.1)))
    out = np.zeros(len(rpm_curve) + len(t))
    for i in idx:
        out[i:i + len(t)] += amps[int(ev[i]) % cyl] * base
    return out[:len(rpm_curve)] + 0.01 * rng.standard_normal(len(rpm_curve))


SRr = 48000
seg = lambda r0, r1, sec, p=1.0: r0 + (r1 - r0) * np.linspace(0, 1, int(sec * SRr), endpoint=False) ** p  # noqa: E731
truth = np.concatenate([np.full(3 * SRr, 850.0), seg(850, 6500, 4, 1.3), seg(6500, 900, 5, 0.6), np.full(3 * SRr, 850.0)])
xr = engine_like(truth, 6)
cv = rpmtrack.curve2(xr, 6, "petrol")
tr = np.interp(cv["times"], np.arange(len(truth)) / SRr, truth)
ok3 = float(np.mean(np.abs(1200 * np.log2(cv["rpms"] / tr)) < 51))
check("curve2: idle-sweep-terugval binnen 3 %", ok3 > 0.85, f"{100 * ok3:.0f} %")
check("curve2: zekerheid en schaalcontrole aanwezig", len(cv["conf"]) == len(cv["rpms"]) and cv.get("scale_check") is not None)
rg = rpmtrack.detect_regions2(cv["times"], cv["rpms"], cv["conf"], cv["level_db"], "petrol")
check("detect_regions2: idle, Acc en Dec gevonden",
      rg["idle"] and rg["acc"] and rg["dec"] and 2.0 <= rg["acc"]["start"] <= 4.0 and 6.0 <= rg["dec"]["start"] <= 8.0, str(rg)[:300])
blip = np.concatenate([np.full(SRr, 800.0), seg(800, 5500, 0.45), seg(5500, 800, 1.3, 0.5), np.full(SRr, 800.0)])
xb = engine_like(blip, 4, seed=2, var=0.15)
cb = rpmtrack.curve2(xb, 4, "petrol", dechirp=2, refine=0, B=4.0)  # instelling "snel gas geven" (method blip)
a_, b_ = 1.45, 2.75  # terugval na de tik (1,3 s): de oude cyclusdetectie volgt dit niet
mm = (cb["times"] >= a_ - 0.2) & (cb["times"] <= b_ + 0.2)
offs, sc_, inf = rpmtrack.segment_auto(xb[int(a_ * SRr):int(b_ * SRr)], 4, float(np.interp(a_, cb["times"], cb["rpms"])),
                                       float(np.interp(b_, cb["times"], cb["rpms"])), guide=(cb["times"][mm] - a_, cb["rpms"][mm]))
mid = (offs[:-1] + offs[1:]) // 2 + int(a_ * SRr)
okc = float(np.mean(np.abs(1200 * np.log2((fcore.an.K / np.diff(offs)) / blip[mid])) < 51))
check("cycli langs de curve bij snel terugvallen", okc > 0.8 and inf["mode"] == "curve", f"{100 * okc:.0f} % {inf}")
check("buildsrc: kapotte curve genegeerd", buildsrc.guide_cfg({"t": [0, 1], "r": [800, -5]}) is None
      and buildsrc.guide_cfg({"t": [0, 0.5], "r": [800, 900]}) == {"t": [0.0, 0.5], "r": [800.0, 900.0]})
import wave  # noqa: E402
revp = TMP / "data" / "uploads" / "rev.wav"
with wave.open(str(revp), "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(SRr)
    w.writeframes((xr / np.max(np.abs(xr)) * 20000).astype("<i2").tobytes())
res = client.get("/api/audio/rpm-curve", params={"path": str(revp), "cyl": 6, "rpm_max": "", "engine": "petrol"})
d = res.json() if res.status_code == 200 else {}
check("API rpm-curve nieuw: automatisch max. toerental, zekerheid, extra stukken, kwaliteit",
      res.status_code == 200 and d.get("method") == "new" and d.get("rpm_max") == 9000 and len(d.get("conf", [])) == len(d.get("rpms", []))
      and "acc_all" in d.get("regions", {}) and d.get("quality", {}).get("clip_pct") == 0, res.text[:300])
qc = rpmtrack.audio_quality(np.clip(xr / np.max(np.abs(xr)) * 60000, -32000, 32000))
check("kwaliteit: clipping herkend", qc["clip_pct"] > 1 and any("clipt" in w for w in qc["warnings"]), str(qc))
res = client.get("/api/audio/rpm-curve", params={"path": str(revp), "cyl": 6, "rpm_max": "12000", "method": "old"})
check("API rpm-curve oud werkt nog", res.status_code == 200 and res.json().get("method") == "old", res.text[:300])
res = client.post("/api/audio/analyze-region", json={"path": str(revp), "start": 4.0, "end": 4.8, "cyl": 6, "rpm_max": ""})
d = res.json() if res.status_code == 200 else {}
check("API analyze-region: 0,8 s optrekken, cycli langs de curve", res.status_code == 200 and d.get("granules", 0) >= 12
      and d.get("ncc", 0) > 0.5 and d.get("guide", {}).get("t"), res.text[:300])
cfgx = json.loads((work / "config.json").read_text())
cfgx["channels"]["Exh"]["Acc"]["extra_sweeps"] = [{"sweep": "acc_sweep.wav", "end_s": 5.0, "rpm_start": 1500, "rpm_end": 4300}]
cfgx["out"] = "out_extra"
(work / "config_extra.json").write_text(json.dumps(cfgx))
r = run_tool("build", "config_extra.json", cwd=work)
check("build met extra Acc-stuk als bronmateriaal", r.returncode == 0 and "Acc extra 1" in r.stdout
      and any(work.glob("out_extra/mediapc/Audio/EngineSynth/*.zip")), (r.stdout + r.stderr)[-400:])

# 9. bevindingen uit de eindtest (ModLab, 13-12): idle niet op een stille staart, bruikbare cycli, idle-loop
# curve zoals bij de video: idle ~620, optrekken, terugval, idle, en een lange stille staart waar de tracker op
# ~339 rpm blijft hangen (einde van de video). Vroeger koos idle die staart (langste vlakke stuk onderaan).
tt = np.arange(0, 60, 0.05)
rr = np.interp(tt, [0, 5, 5.01, 9, 13, 15, 22, 22.01, 60], [620, 620, 620, 6800, 700, 640, 640, 339, 339])
lv = np.where(tt < 22, -18.0, -62.0)
old_rg = rpmtrack.detect_regions(tt, rr, lv, "petrol")
check("oude detectie: idle niet in de stille staart (339 rpm)", old_rg["idle"] and 550 <= old_rg["idle"]["rpm"] <= 700
      and old_rg["idle"]["end"] <= 22.5, str(old_rg["idle"]))
loud = np.full(len(tt), -18.0)  # zelfs zonder niveauverschil (bv. muziek in de outro): onder het idle-bereik telt niet
new_rg = rpmtrack.detect_regions2(tt, rr, np.full(len(tt), 0.8), loud, "petrol")
check("nieuwe detectie: idle binnen het idle-bereik", new_rg["idle"] and 550 <= new_rg["idle"]["rpm"] <= 700, str(new_rg["idle"]))
lv2 = rpmtrack.level_at(np.r_[np.ones(SRr), np.zeros(SRr)], [0.5, 1.5])
check("level_at: geluid en stilte", lv2[0] > -1 and lv2[1] < -100, str(lv2))
res = client.post("/api/audio/analyze-region", json={"path": str(revp), "start": 3.0, "end": 7.0, "cyl": 6, "rpm_max": ""})
d = res.json() if res.status_code == 200 else {}
u = d.get("usable") or {}
check("analyze-region: bruikbare cycli zoals in de build", res.status_code == 200 and u.get("of") == d.get("granules")
      and 0 < u.get("n", 0) <= u["of"] and u.get("lo") and u.get("hi") and u["lo"] < u["hi"], res.text[:300])
res = client.post("/api/audio/best-idle-loop", json={"path": str(revp), "start": 0, "end": 12.5, "length": 2, "cyl": 6})
d = res.json() if res.status_code == 200 else {}
check("beste idle-loop: rustig stuk zonder waarschuwing", res.status_code == 200 and d.get("warnings") == []
      and (d["end"] <= 3.1 or d["start"] >= 12.0) and d["rpm_spread"] < 0.08, res.text[:300])
res = client.post("/api/audio/best-idle-loop", json={"path": str(revp), "start": 3.0, "end": 8.0, "length": 2, "cyl": 6})
d = res.json() if res.status_code == 200 else {}
check("beste idle-loop: waarschuwing als er geen vast stationair in de selectie zit",
      res.status_code == 200 and any("varieert" in w for w in d.get("warnings", [])), res.text[:300])

print()
print(f"{len(fails)} fout(en)" if fails else "Alles OK")
sys.exit(1 if fails else 0)
