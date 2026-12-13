"""Test voor de Audiomod-simulator (stap 7) zonder game, Docker of RST-bestanden: python tests/test_fh6_audiosim.py

Maakt een synthetische EngineSynth-bank (6 cilinders, granules = één motorcyclus met harmonischen per motororde) en
controleert:
  * de emulator speelt het opgelegde toerental af (rpmtrack.curve2 vindt het terug);
  * de vergelijking geeft 100 voor identiek materiaal en lager voor een andere klank/Dec-niveau;
  * de zoeker vindt een geplante klankafwijking (+1,5 dB/oct bij vol gas) en een luidere Dec terug;
  * vertaling naar herbouw-instellingen, ingame tilt_extra/slope_extra;
  * de plugin-API (start, rondes, herbouw die niet beter is -> oude build blijft, A/B-fragmenten, render)."""
import io
import json
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "vendor" / "fh6synth"))

import ingame  # noqa: E402
import msadpcm  # noqa: E402
import rpmtrack  # noqa: E402
import sim  # noqa: E402

SR, K, CYL = 48000, 120 * 48000, 6
XML = """<?xml version="1.0" encoding="utf-8"?>
<EngineSynthParameters>
  <Channel MasterVolume="1.3" ControlParameter="EngineRPM" LoopRPMRate="700" GranularRPMRate="900" MaxXFadeRPMRange="1900"
   RPMBufferZone="500" RPMSmoothing="10" GranuleXFade="0.05" MinRPM="900" MaxRPM="7500" GranularHoldWalkHalfLength="2" />
  <VolumeCurves>
    <VolumeCurve InputType="Throttle"><Point Key="0" Value="0.5" /><Point Key="1" Value="0.8" /></VolumeCurve>
    <VolumeCurve InputType="NormEngineRPM"><Point Key="0" Value="1" /><Point Key="1" Value="1" /></VolumeCurve>
  </VolumeCurves>
</EngineSynthParameters>
"""


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("ok ", msg)


def cycle(rpm, rng, bright=0.0):
    """Eén motorcyclus (720 graden) met ordes 0,5..12; vuurorde (3 bij I6) en veelvouden sterk."""
    n = int(round(K / rpm))
    t = np.arange(n) / SR
    f_rot = rpm / 60
    y = np.zeros(n)
    for o in np.arange(0.5, 12.01, 0.5):
        a = (1.0 if abs(o / (CYL / 2) - round(o / (CYL / 2))) < 1e-9 else 0.25) / o ** (0.7 - 0.1 * bright)
        y += a * np.cos(2 * np.pi * o * f_rot * t + rng.uniform(0, 0.3))
    y += rng.normal(0, 0.02, n)
    return (y / np.max(np.abs(y)) * 0.5).astype(np.float32)


def sweep(lo, hi, rng, bright=0.0, step=1.006):
    rpms, r = [], lo
    while r < hi:
        rpms.append(r)
        r *= step
    gr = [cycle(r, rng, bright) for r in rpms]
    offs = np.concatenate([[0], np.cumsum([len(g) for g in gr])])
    return np.concatenate(gr), offs


def make_bank(path, dec_gain=0.5):
    rng = np.random.default_rng(3)
    z = zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED)
    base = "G_I6TT_TEST_Race_1"
    for lvl, g in (("Acc", 1.0), ("Dec", dec_gain)):
        y, offs = sweep(1000, 7200, rng, bright=1.0 if lvl == "Acc" else 0.0)
        dat = f"Exh_{lvl}_{base}_{lvl}_Sweep_GS.dat"
        wav = dat + "_ADPCM.wav"
        z.writestr(dat, "\r\n".join(str(int(v)) for v in offs) + "\r\n")
        z.writestr(wav, msadpcm.encode((y * g * 32767).astype(np.int16), fast=True))
        lines = [f"ThrottleLevel,{lvl}", f"Granular,{dat},{wav}"]
        if lvl == "Dec":
            idle = np.tile(cycle(900, rng), 32)
            idle = idle[: len(idle) // 128 * 128]
            z.writestr("Idle_Dec_900_ADPCM.wav", msadpcm.encode((idle * 0.3 * 32767).astype(np.int16), fast=True))
            lines.append("Loop,900,Idle_Dec_900_ADPCM.wav,32")
        z.writestr(f"Exh_{lvl}_{base}.txt", "\r\n".join(lines) + "\r\n")
    z.close()


def main():
    tmp = Path(tempfile.mkdtemp())
    zp = tmp / "bank.zip"
    make_bank(zp)
    bank = sim.load_bank(str(zp), XML)
    check(bank["idle"][1] == 900 and bank["xml"]["min_rpm"] == 900, "bank + xml gelezen (idle 900, MinRPM 900)")

    # 1. emulator: toerental terugvinden
    tc = np.arange(0, 8, 1 / 60)
    rc = np.interp(tc, [0, 8], [1300, 6800])
    y = sim.render(bank, tc, rc, np.ones_like(tc))
    c = rpmtrack.curve2(y, CYL, "petrol", 7500)
    tt, rr = np.asarray(c["times"]), np.asarray(c["rpms"])
    ok = np.isfinite(rr) & (rr > 0) & (tt > 0.5) & (tt < 7.5)
    err = np.abs(1200 * np.log2(rr[ok] / np.interp(tt[ok], tc, rc)))
    check(np.mean(err < 51) > 0.85, f"emulator volgt het toerental ({100 * np.mean(err < 51):.0f} % binnen 3 %)")

    # 2. vergelijken: 'opname' = render met bekende afwijking
    trajs = [{"mode": "Acc", "t": tc, "rpm": rc, "thr": np.ones_like(tc)},
             {"mode": "Dec", "t": tc, "rpm": rc[::-1].copy(), "thr": np.zeros_like(tc)},
             {"mode": "Idle", "t": np.array([0, 3.0]), "rpm": np.array([900.0, 900.0]), "thr": np.zeros(2)}]
    same, _ = sim.simulate(bank, trajs)
    c_same = sim.compare(same, same)
    check(c_same["score"] > 99, f"identiek materiaal scoort {c_same['score']}")
    planted = {"tilt_acc": 1.5, "dec_db": 4.0}
    ref, _ = sim.simulate(bank, trajs, planted, seed=11)
    base_cmp = sim.compare(ref, same)
    check(base_cmp["score"] < 90, f"afwijkende 'opname' scoort lager ({base_cmp['score']})")

    # 3. zoeker vindt de geplante afwijking terug
    t0 = time.time()
    res = sim.optimize(bank, ref, trajs, max_evals=60, log=lambda m: None)
    a = res["adj"]
    check(abs(a["tilt_acc"] - 1.5) <= 0.6, f"klankhelling Acc teruggevonden ({a['tilt_acc']:+.2f}, geplant +1.5)")
    check(abs(a["dec_db"] - 4.0) <= 1.5, f"Dec-niveau teruggevonden ({a['dec_db']:+.2f}, geplant +4)")
    check(res["after"]["score"] > res["before"]["score"] + 5,
          f"score {res['before']['score']} -> {res['after']['score']} in {time.time() - t0:.0f} s")

    # 4. vertaling naar herbouw + ingame-opties
    body = sim.to_rebuild({"tilt_acc": 1.0, "tilt_dec": 0.0, "dec_db": 3.0, "idle_db": -6.0, "slope": 0.5})
    check(body["dec_db"] == 3.0 and abs(body["idle_scale"] - 0.501) < 0.01
          and body["ingame_opts"]["Exh"] == {"tilt_extra": {"Acc": 1.0}, "slope_extra": 0.5}, "herbouw-body klopt")
    check(sim.to_rebuild({"tilt_acc": 0.05, "dec_db": 0.1}) == {}, "geen herbouw voor verwaarloosbare wijzigingen")
    check(ingame._extra_tilt({"tilt_extra": {"Acc": 9}}, "Acc") == 3.0 and ingame._extra_tilt({}, "Dec") == 0.0,
          "ingame tilt_extra begrensd")
    ex = sim.explain(base_cmp, res["after"], res["adj"])
    check("gas los luider" in ex["nl"] and "off throttle louder" in ex["en"], "uitleg zonder AI")

    # 5. plugin-API met nep-werkbank
    plugin_api(tmp)
    print("\nalles ok")


def plugin_api(tmp):
    from fastapi import FastAPI, HTTPException
    from fastapi.responses import FileResponse
    from fastapi.testclient import TestClient
    from plugins import fh6_audiosim as P

    data = tmp / "data"
    jobs = data / "jobs"

    def mkbuild(jid, dec_gain=0.5):
        cfg = jobs / jid / "cfg"
        es = cfg / "out" / "mediapc" / "Audio" / "EngineSynth"
        es.mkdir(parents=True)
        make_bank(es / "G_I6TT_TEST_Race_1_Exh.zip", dec_gain)
        (es / "G_I6TT_TEST_Race_1_Exh.xml").write_text(XML)
        rng = np.random.default_rng(5)
        import wave
        for name, (lo, hi), g in (("exh_acc_sweep.wav", (1000, 7000), 1.0), ("exh_dec_sweep.wav", (1000, 7000), 1.0)):
            y, _ = sweep(lo, hi, rng, step=1.004)
            if "dec" in name:
                y = y[::-1].copy()
            with wave.open(str(cfg / name), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
                w.writeframes((y * g * 20000).astype("<i2").tobytes())
        cfgj = {"name": "G_I6TT_TEST_Race_1", "cylinders": CYL, "channels": {"Exh": {
            "Acc": {"sweep": "exh_acc_sweep.wav", "rpm_start": 1000, "rpm_end": 7000},
            "Dec": {"sweep": "exh_dec_sweep.wav", "rpm_start": 7000, "rpm_end": 1000}}}}
        (cfg / "config.json").write_text(json.dumps(cfgj))

    mkbuild("aaaaaaaaaaaa")
    status = {}
    rebuilds = []

    class Ctx:
        DATA, JOBS, TOOL = data, jobs, ROOT / "vendor" / "fh6synth"

        def stream(self, f, request, mime):
            return FileResponse(f, media_type=mime)

    app = FastAPI()

    @app.post("/api/workbench/rebuild")
    async def rebuild(body: dict):
        rebuilds.append(body)
        new = f"{len(rebuilds):012x}"
        mkbuild(new)            # zelfde bank: herbouw wordt niet beter -> oude build moet blijven
        status[new] = "done"
        return {"id": new}

    @app.get("/api/jobs/{jid}")
    def job(jid: str):
        if jid not in status:
            raise HTTPException(404)
        return {"id": jid, "status": status[jid]}

    P.register(app, Ctx())
    with TestClient(app) as c:
        check(c.post("/api/audiosim/start", json={"build_job": "nope"}).status_code == 400, "ongeldige build geweigerd")
        check(c.post("/api/audiosim/start", json={"build_job": "bbbbbbbbbbbb"}).status_code == 404, "onbekende build: 404")
        r = c.post("/api/audiosim/start", json={"build_job": "aaaaaaaaaaaa", "use_ai": False, "max_evals": 25, "rounds": 2})
        check(r.status_code == 200, "simulatie gestart")
        sid = r.json()["id"]
        t0 = time.time()
        while True:
            j = c.get(f"/api/audiosim/jobs/{sid}").json()
            if j["state"] != "running" or time.time() - t0 > 600:
                break
            time.sleep(1)
        check(j["state"] == "done", f"simulatie klaar ({j.get('error')})")
        check(j["score_start"]["score"] > 0 and j["audio"].get("Acc"), "score + A/B-fragmenten")
        check(c.get(f"/api/audiosim/jobs/{sid}/audio/ref_Acc.wav").status_code == 200, "fragment opvraagbaar")
        check(c.get(f"/api/audiosim/jobs/{sid}/audio/..%2Fx.wav").status_code in (400, 404), "padnaam afgeschermd")
        if rebuilds:
            check(j["best"]["build"] == "aaaaaaaaaaaa", "herbouw niet beter -> oorspronkelijke build blijft")
            check(all("job_id" in b for b in rebuilds), "herbouw krijgt job_id")
        lst = c.get("/api/audiosim/jobs?build_job=aaaaaaaaaaaa").json()
        check(len(lst) == 1 and lst[0]["id"] == sid, "lijst per build")
        tr = [[0, 900, 0], [1, 900, 0], [1.2, 1500, 1], [4, 6500, 1], [4.2, 6400, 0], [7, 1000, 0], [8, 900, 0]]
        r = c.post("/api/audiosim/render", json={"build_job": "aaaaaaaaaaaa", "trace": tr})
        check(r.status_code == 200 and r.json()["seconds"] == 8.0, "rijscenario gerenderd")
        check(c.get(r.json()["url"]).status_code == 200, "render opvraagbaar")
        check(c.post("/api/audiosim/render", json={"build_job": "aaaaaaaaaaaa", "trace": [[0, 1000, 0]]}).status_code == 400,
              "te kort traject geweigerd")


if __name__ == "__main__":
    main()
