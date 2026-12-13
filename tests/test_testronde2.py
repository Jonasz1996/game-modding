"""Tests voor de verbetervoorstellen uit testronde 2 (S1, S2, U4, U8-server).

    python tests/test_testronde2.py

S2: een build met Eng/Exh/Int parallel geeft byte-gelijke zips als na elkaar bouwen.
S1: dezelfde RPM-curve wordt nooit twee keer tegelijk berekend (achtergrond + knop).
U4: werksessie op de server bewaren, ophalen en wissen.
U8: import-car bewaart de EngineSynth-xml bij elke bank (elk onderdeel zijn eigen xml).
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "vendor" / "fh6synth"
TMP = Path(tempfile.mkdtemp(prefix="modlab_t2_"))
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


def run_tool(*args, cwd, env=None):
    return subprocess.run([sys.executable, str(TOOL / "fh6synth.py"), *args], cwd=cwd, capture_output=True, text=True,
                          env={**os.environ, **(env or {})})


# ---------------------------------------------------------------- S2: onderdelen parallel bouwen
work = TMP / "synth"
r = run_tool("synth-test", str(work), cwd=TMP)
check("synth-test", r.returncode == 0, r.stderr[-300:])
cfg = json.loads((work / "config.json").read_text())
first = next(iter(cfg["channels"].values()))
for code in ("Eng", "Int"):
    cfg["channels"].setdefault(code, json.loads(json.dumps(first)))
(work / "config.json").write_text(json.dumps(cfg))
t0 = time.time()
r1 = run_tool("build", "config.json", "--out", "serial", cwd=work, env={"FH6SYNTH_JOBS": "1"})
t_serial = time.time() - t0
t0 = time.time()
r2 = run_tool("build", "config.json", "--out", "parallel", cwd=work, env={"FH6SYNTH_JOBS": "3"})
t_par = time.time() - t0
check("build na elkaar", r1.returncode == 0, r1.stderr[-300:])
check("build parallel", r2.returncode == 0, r2.stderr[-300:])
check("parallel: log meldt de processen", "parallel bouwen (3 processen)" in r2.stdout, r2.stdout[:300])
check("na elkaar: geen parallel-melding", "parallel bouwen" not in r1.stdout)
es = "mediapc/Audio/EngineSynth"
zs = sorted(p.name for p in (work / "serial" / es).glob("*.zip"))
zp = sorted(p.name for p in (work / "parallel" / es).glob("*.zip"))
check("parallel: zelfde 3 zips", zs == zp and len(zs) == 3, f"{zs} / {zp}")
check("parallel: zips byte-gelijk aan na elkaar bouwen",
      all((work / "serial" / es / n).read_bytes() == (work / "parallel" / es / n).read_bytes() for n in zs))
print(f"     (na elkaar {t_serial:.1f} s, parallel {t_par:.1f} s, {os.cpu_count()} CPU's)")
# fout in één onderdeel: build faalt met een duidelijke melding (geen hangend proces)
bad = json.loads(json.dumps(cfg))
bad["channels"]["Int"]["Acc"]["sweep"] = "bestaat_niet.wav"
(work / "config_bad.json").write_text(json.dumps(bad))
r3 = run_tool("build", "config_bad.json", "--out", "bad", cwd=work, env={"FH6SYNTH_JOBS": "3"})
check("parallel: fout in één onderdeel -> build mislukt met naam van het onderdeel",
      r3.returncode != 0 and "Int" in (r3.stdout + r3.stderr), (r3.stdout + r3.stderr)[-300:])

# ---------------------------------------------------------------- S1: curve niet dubbel berekenen
from plugins import fh6_audio  # noqa: E402

calls = []


class FakeRt:
    DEFAULT_MAX = {"petrol": 9000}

    def curve2(self, x, cyl, engine, rpm_max, octave):
        calls.append(1)
        time.sleep(0.4)
        return {"times": [0.0], "rpms": [1000.0], "conf": None, "level_db": None, "octave": 0,
                "octave_confidence": "hoog", "octave_note": ""}

    def detect_regions2(self, *a):
        return {}

    def audio_quality(self, *a):
        return None


class FakeCore:
    @staticmethod
    def load_audio(p):
        import numpy as np
        return np.zeros(4800)


wav = TMP / "curve.wav"
wav.write_bytes(b"x" * 100)
res = []
ths = [threading.Thread(target=lambda: res.append(fh6_audio.get_curve(FakeCore, FakeRt(), str(wav), 8))) for _ in range(3)]
for t in ths:
    t.start()
for t in ths:
    t.join()
check("S1: drie gelijktijdige aanvragen -> één berekening", len(calls) == 1 and len(res) == 3, f"{len(calls)} berekeningen")
check("S1: allemaal hetzelfde resultaat", all(r_ is res[0] for r_ in res))
check("S1: geen achtergebleven locks", not fh6_audio._CURVE_LOCKS)

# ---------------------------------------------------------------- U4: werksessie op de server
r = client.get("/api/workbench/session")
check("U4: lege sessie", r.status_code == 200 and r.json().get("data") is None, r.text[:200])
sess = {"form": {"buildName": "G_V8NM_Test_1"}, "recs": [{"path": "/data/uploads/a.wav", "label": "a", "unused": True}]}
r = client.put("/api/workbench/session", json={"saved": 1234, "data": sess})
check("U4: sessie bewaren", r.status_code == 200 and r.json().get("saved") == 1234, r.text[:200])
r = client.get("/api/workbench/session").json()
check("U4: sessie terug (ander toestel)", r.get("data") == sess and r.get("saved") == 1234, str(r)[:200])
check("U4: ongeldige sessie geweigerd", client.put("/api/workbench/session", json={"data": "x"}).status_code == 400)
check("U4: te grote sessie geweigerd",
      client.put("/api/workbench/session", json={"data": {"x": "a" * 3_100_000}}).status_code == 413)
check("U4: sessie wissen", client.delete("/api/workbench/session").status_code == 200
      and client.get("/api/workbench/session").json().get("data") is None)

# ---------------------------------------------------------------- U8: import-car bewaart engine.xml per bank
gz = sorted((work / "parallel" / es).glob("*_Exh.zip"))[0]
fake = TMP / "fakegame"
fake.mkdir()
(fake / "TST-Engine.xml").write_text('<ModularCar><Channel Name="Exhaust" Stock="G_V8_Tst_Exh"/>'
                                     '<Channel Name="Engine" Stock="G_V8_Tst_Eng"/></ModularCar>')


def fake_export(code, engine=None, tree=None):
    xml = fake / f"{engine}.xml"
    xml.write_text(f'<EngineSynthParameters MasterVolume="1" MinRPM="900" Tag="{engine}"/>')
    readable = engine.endswith("_Exh")
    return {"code": code, "engine": engine, "car_xml": str(fake / "TST-Engine.xml"), "engine_xml": str(xml),
            "engine_zip": str(gz) if readable else None, "zip_tree": "mediapc" if readable else None,
            "tried": [{"tree": "media", "encrypted": True}], "cyl": 8, "suggested_name": None, "xml_tree": "media"}


old_export = getattr(modlab.C, "cars_export_for_base", None)
modlab.C.cars_export_for_base = fake_export
try:
    got = {}
    for eng in ("G_V8_Tst_Eng", "G_V8_Tst_Exh"):
        r = client.post("/api/workbench/import-car", json={"code": "TST", "engine": eng})
        check(f"U8: import-car {eng}", r.status_code == 200, r.text[:300])
        got[eng] = r.json()
    check("U8: Eng is alleen XML, Exh leesbaar", got["G_V8_Tst_Eng"]["xml_only"] and not got["G_V8_Tst_Exh"]["xml_only"])
    banks = TMP / "data" / "audio-workbench" / "banks"
    for eng, g in got.items():
        x = banks / g["bank"]["id"] / "engine.xml"
        check(f"U8: {eng}: eigen EngineSynth-xml bij de bank",
              x.is_file() and f'Tag="{eng}"' in x.read_text(), str(x))
finally:
    modlab.C.cars_export_for_base = old_export

# ---------------------------------------------------------------- R3-8: vastgelopen jobs na een herstart
modlab.C.newjob("0123456789ab", "audio_workbench", "workbench-build", ["X"])
(TMP / "data" / "jobs" / "0123456789ab").mkdir(parents=True, exist_ok=True)
modlab.C.newjob("ba9876543210", "audio_workbench", "workbench-build", ["Y"])
modlab.C.setstatus("ba9876543210", "done", 0)
got = modlab.mark_orphaned_jobs()
js = {j["id"]: j for j in client.get("/api/jobs").json()}
check("R3-8: queued-job na herstart -> onderbroken", "0123456789ab" in got and js["0123456789ab"]["status"] == "interrupted",
      str(js.get("0123456789ab")))
check("R3-8: afgeronde job blijft klaar", js["ba9876543210"]["status"] == "done")
check("R3-8: log meldt de herstart", "onderbroken" in (TMP / "data" / "jobs" / "0123456789ab" / "log.txt").read_text())

# ---------------------------------------------------------------- K6: Dec-sweep tot het redline uit meerdere stukken
sys.path.insert(0, str(TOOL))
import ingame  # noqa: E402
import numpy as np  # noqa: E402
lo, hi = ingame.extend_range(np.r_[np.geomspace(4000, 7200, 80)], 1600, 4300)
check("K6: aansluitend stuk verlengt het bereik", (lo, round(hi)) == (1600, 7200), f"{lo}-{hi}")
lo, hi = ingame.extend_range(np.r_[np.geomspace(5000, 7200, 80)], 1600, 4300)
check("K6: gat (4300 -> 5000) houdt de verlenging tegen", (lo, hi) == (1600, 4300), f"{lo}-{hi}")
src = json.loads((work / "config.json").read_text())
dec = src["channels"]["Exh"]["Dec"]
subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(work / dec["sweep"]), "-ss", "5.3", "-c", "copy", str(work / "dec_lo.wav")], check=True)
subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(work / dec["sweep"]), "-t", "6.0", "-c", "copy", str(work / "dec_hi.wav")], check=True)
k6 = {**src, "channels": {"Exh": src["channels"]["Exh"]}}
k6["channels"]["Exh"]["Dec"] = {**dec, "sweep": "dec_lo.wav", "rpm_start": 4500, "rpm_end": 1300,
                                "extra_sweeps": [{"sweep": "dec_hi.wav", "rpm_start": 7200, "rpm_end": 4000}]}
(work / "k6.json").write_text(json.dumps(k6))
r = run_tool("build", "k6.json", "--out", "k6", cwd=work)
import re as _re  # noqa: E402
m = _re.search(r"\[Exh Dec\].*sweep \d+ granules (\d+)->(\d+) rpm", r.stdout)
check("K6: build met extra Dec-stuk", r.returncode == 0 and "Dec-sweep verlengd" in r.stdout, (r.stdout + r.stderr)[-300:])
check("K6: Dec-sweep loopt tot ~7000 rpm (hoofdstuk alleen tot ~4500)", bool(m) and int(m.group(2)) > 6800, m and m.group(0))

# ---------------------------------------------------------------- R4-7/V5: Acc begint niet onder het stationair
import rpmtrack  # noqa: E402
tt = np.arange(0, 12, 0.02)
rr = np.full_like(tt, 650.0)
m_ = (tt >= 5) & (tt < 5.6); rr[m_] = 470
m_ = (tt >= 5.6) & (tt < 8.6); rr[m_] = 470 * np.exp((tt[m_] - 5.6) / 3 * np.log(5500 / 470))
rr[tt >= 8.6] = 5500 * np.exp(-(tt[tt >= 8.6] - 8.6) / 3.4 * np.log(5500 / 700))
reg = rpmtrack.detect_regions2(tt, rr, idle_hint=651)
check("V5: idle 650 gevonden", reg["idle"] and abs(reg["idle"]["rpm"] - 650) < 20, str(reg["idle"]))
check("V5: Acc begint niet onder 0,75 x idle", reg["acc"] and reg["acc"]["rpm_start"] >= 0.75 * 650, str(reg["acc"]))

print("\n" + ("Alles OK" if not fails else f"{len(fails)} FOUT: {fails}"))
sys.exit(1 if fails else 0)
