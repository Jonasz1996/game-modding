"""Plugin: Audiomod-simulator (stap 7 van de automatische audiomod, optioneel).

Speelt een gebouwde EngineSynth-bank offline af over het toerentalverloop van de échte opname (dezelfde knipsels
waaruit de build gemaakt is), vergelijkt per toerentalvak niveau, klank en harmonischen, stuurt de bouwinstellingen
bij en herbouwt (via /api/workbench/rebuild, dus een NIEUWE build; de oude blijft). Daarna wordt de herbouw opnieuw
gemeten; wordt het niet beter, dan blijft de oude build de aanbevolen build. Iteratief: standaard 2 rondes.

Rekenwerk: vendor/fh6synth/sim.py (emulator + metingen + zoeker). De lokale AI (optioneel) schrijft alleen de uitleg;
luisteren/meten doen vaste DSP-metingen. Schrijft NIETS in de game: installeren blijft FH6 Audio → Installeren.
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
import wave
from pathlib import Path

import numpy as np
from fastapi import HTTPException, Request

ID = "fh6_audiosim"
NAME = "Audiomod-simulator"
OPS = []

PARTS = ("Exh", "Eng", "Int")
MAX_ROUNDS = 3
AB_SECONDS = 10.0          # lengte per stuk in de A/B-fragmenten
STEPS = ["laden", "referentie", "simuleren", "bijsturen", "herbouwen", "controle", "uitleg"]
STEP_EN = {"laden": "load", "referentie": "reference", "simuleren": "simulate", "bijsturen": "tune",
           "herbouwen": "rebuild", "controle": "check", "uitleg": "summary"}


class Stop(Exception):
    pass


def write_wav(path: Path, y, sr=48000):
    y = np.asarray(y, np.float64)
    pk = float(np.max(np.abs(y))) if len(y) else 0.0
    if pk > 0:
        y = y / pk * 0.89      # -1 dBFS, per fragment: het gaat om de klank, niet om het niveau
    pcm = np.clip(y * 32767, -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def ai_explain(ask, facts):
    sys_ = ("You explain to a gamer how an automatically tuned engine sound mod compares to the real car recording. "
            "Answer ONLY with JSON: {\"nl\": 2-3 Dutch sentences, \"en\": the same in English}. Use ONLY the facts: "
            "scores (0-100, higher = closer to the recording), what was changed and which part (Acc = full throttle, "
            "Dec = off throttle, Idle) still differs most. No numbers that are not in the facts.")
    raw = json.dumps(facts, ensure_ascii=False)
    j = ask(sys_, raw[:5000])
    if isinstance(j, str):
        m = re.search(r"\{.*\}", j, re.S)
        j = json.loads(m.group(0)) if m else None
    if not isinstance(j, dict) or not j.get("nl"):
        raise ValueError("geen uitleg")
    return {"nl": str(j["nl"])[:700], "en": str(j.get("en") or "")[:700]}


def register(app, C):
    from plugins import fh6_audio as A
    A._import_tool(C)          # zet C.TOOL (vendor/fh6synth) in sys.path
    import core as fcore
    import rpmtrack as rt
    import sim

    root = C.DATA / "audiosim"
    root.mkdir(parents=True, exist_ok=True)
    jobs: dict = {}
    lock = threading.Lock()
    state = {"loop": None}

    def run_async(coro):
        # herbouw start zijn bouwtaak met asyncio.create_task: moet op de lus van de server draaien
        loop = state["loop"]
        if loop is None or loop.is_closed() or not loop.is_running():
            import asyncio
            return asyncio.run(coro)
        import asyncio
        return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=300)

    def fn(path, method="POST"):
        for r in app.routes:
            if getattr(r, "path", None) == path and method in getattr(r, "methods", ()):
                return r.endpoint
        raise HTTPException(503, f"{path} niet beschikbaar")

    def save(j):
        (root / f"{j['id']}.json").write_text(json.dumps(j, indent=1, ensure_ascii=False, default=float))

    def load_job(jid):
        if jid in jobs:
            return jobs[jid]
        if not re.fullmatch(r"[0-9a-f]{12}", jid or ""):
            raise HTTPException(400, "ongeldig id")
        f = root / f"{jid}.json"
        if not f.is_file():
            raise HTTPException(404, "simulatie niet gevonden")
        return json.loads(f.read_text())

    def build_files(bid, part):
        cfgd = C.JOBS / bid / "cfg"
        cf = cfgd / "config.json"
        if not cf.is_file():
            raise HTTPException(404, f"build {bid}: geen bronbestanden (config.json) bewaard")
        config = json.loads(cf.read_text())
        ch = (config.get("channels") or {}).get(part)
        if not ch:
            raise HTTPException(400, f"build {bid} heeft geen onderdeel {part}")
        es = cfgd / "out" / "mediapc" / "Audio" / "EngineSynth"
        zips = sorted(es.glob(f"*_{part}.zip")) if es.is_dir() else []
        if not zips:
            raise HTTPException(404, f"build {bid}: geen {part}-zip gevonden (nog bezig of mislukt?)")
        z = zips[0]
        xml = z.with_suffix(".xml")
        return cfgd, config, ch, z, (xml.read_text(errors="replace") if xml.is_file() else None)

    def segments(cfgd, ch):
        segs = []
        for role in ("Acc", "Dec"):
            c = ch.get(role) or {}
            items = ([c] if c.get("sweep") else []) + list(c.get("extra_sweeps") or [])
            for it in items:
                p = cfgd / it["sweep"]
                if not p.is_file():
                    continue
                y = fcore.load_audio(str(p), it.get("start_s"), it.get("end_s")) / 32768.0
                segs.append({"y": y.astype(np.float32), "mode": role, "rpm_start": float(it["rpm_start"]),
                             "rpm_end": float(it["rpm_end"]), "file": it["sweep"]})
        idle = ch.get("Idle") or {}
        if idle.get("file") and (cfgd / idle["file"]).is_file():
            y = fcore.load_audio(str(cfgd / idle["file"])) / 32768.0
            segs.append({"y": y.astype(np.float32), "mode": "Idle", "rpm": float(idle.get("rpm") or 850),
                         "file": idle["file"]})
        if not any(s["mode"] == "Acc" for s in segs):
            raise HTTPException(400, "geen Acc-opname in deze build: niets om mee te vergelijken")
        return segs

    def ab_audio(d: Path, tag, segs, trajs, bank, adj):
        """A/B-fragmenten: per stand (Acc/Dec/Idle) het eerste stuk, opname en render achter elkaar."""
        out = {}
        for mode in ("Acc", "Dec", "Idle"):
            k = next((i for i, s in enumerate(segs) if s["mode"] == mode), None)
            if k is None:
                continue
            tr = trajs[k]
            n = int(min(AB_SECONDS, tr["t"][-1]) * sim.SR)
            cut = {"t": tr["t"], "rpm": tr["rpm"], "thr": tr["thr"]}
            y = sim.render(bank, cut["t"], cut["rpm"], cut["thr"], adj)[:n]
            if not (d / f"ref_{mode}.wav").is_file():
                write_wav(d / f"ref_{mode}.wav", segs[k]["y"][:n])
            write_wav(d / f"{tag}_{mode}.wav", y)
            out[mode] = {"ref": f"ref_{mode}.wav", tag: f"{tag}_{mode}.wav"}
        return out

    def run(j):
        def step(name, nl, en=None, done=False):
            if j.get("cancel"):
                raise Stop()
            j["step"] = name
            j["log"].append({"t": time.time(), "step": name, "nl": nl, "en": en or nl})
            if done and name not in j["done_steps"]:
                j["done_steps"].append(name)
            save(j)

        def logf(msg):
            j["log"].append({"t": time.time(), "step": j.get("step"), "nl": msg, "en": msg})

        d = root / j["id"]
        d.mkdir(exist_ok=True)
        try:
            part, bid = j["part"], j["build_job"]
            step("laden", f"build {bid} ({part}) laden", f"loading build {bid} ({part})")
            cfgd, config, ch, zp, xml = build_files(bid, part)
            cyl = int(config.get("cylinders") or 8)
            bank = sim.load_bank(str(zp), xml)
            segs = segments(cfgd, ch)
            j["bank"] = {"zip": zp.name, "cyl": cyl, "min_rpm": bank["xml"]["min_rpm"],
                         "acc_rpm": [round(float(bank["rpm"]["Acc"].min())), round(float(bank["rpm"]["Acc"].max()))]}
            step("laden", f"{zp.name}: {len(segs)} opnamestuk(ken), {cyl} cilinders",
                 f"{zp.name}: {len(segs)} recording piece(s), {cyl} cylinders", done=True)

            step("referentie", "toerental van de opname volgen", "tracking rpm of the recording")
            ref, trajs = sim.reference(segs, cyl, j.get("engine") or "petrol", tracker=rt.curve2)
            j["reference"] = [{"file": s["file"], "mode": s["mode"], "how": t["how"],
                               "rpm": [round(float(t["rpm"].min())), round(float(t["rpm"].max()))],
                               "sec": round(float(t["t"][-1]), 1)} for s, t in zip(segs, trajs)]
            step("referentie", " · ".join(f"{r['mode']} {r['rpm'][0]}-{r['rpm'][1]} rpm ({r['how']})" for r in j["reference"]),
                 " · ".join(f"{r['mode']} {r['rpm'][0]}-{r['rpm'][1]} rpm ({r['how']})" for r in j["reference"]), done=True)

            step("simuleren", "bank door hetzelfde toerentalverloop spelen", "playing the bank through the same rpm course")
            s0, _ = sim.simulate(bank, trajs)
            c0 = sim.compare(ref, s0)
            j["score_start"] = c0
            j["audio"] = ab_audio(d, "voor", segs, trajs, bank, None)
            step("simuleren", f"score {c0['score']} (niveau {c0['sub']['level']}, klank {c0['sub']['tone']}, "
                              f"harmonischen {c0['sub']['orders']})",
                 f"score {c0['score']} (level {c0['sub']['level']}, tone {c0['sub']['tone']}, harmonics {c0['sub']['orders']})",
                 done=True)

            cur_bid, cur_bank, cur_cmp = bid, bank, c0
            j["rounds"] = []
            best = {"build": bid, "score": c0["score"]}
            for rnd in range(1, j["max_rounds"] + 1):
                step("bijsturen", f"ronde {rnd}: instellingen zoeken", f"round {rnd}: searching settings")
                # grenzen gelden voor het totaal over alle rondes (bv. Dec nooit meer dan +6 dB t.o.v. de eerste build)
                done_adj = {}
                for r0 in j["rounds"]:
                    if r0.get("accepted"):
                        for k, v in r0["adj"].items():
                            done_adj[k] = done_adj.get(k, 0.0) + v
                knobs = {k: (lo - done_adj.get(k, 0.0), hi - done_adj.get(k, 0.0), st)
                         for k, (lo, hi, st) in sim.KNOBS.items()}
                res = sim.optimize(cur_bank, ref, trajs, max_evals=j["max_evals"], log=logf, knobs=knobs)
                body = sim.to_rebuild(res["adj"], part)
                rinfo = {"round": rnd, "from_build": cur_bid, "adj": res["adj"], "predicted": res["after"]["score"],
                         "before": res["before"]["score"], "rebuild": body}
                j["rounds"].append(rinfo)
                gain = res["after"]["score"] - res["before"]["score"]
                step("bijsturen", f"ronde {rnd}: voorspeld {res['before']['score']} → {res['after']['score']}",
                     f"round {rnd}: predicted {res['before']['score']} → {res['after']['score']}")
                if not body or gain < j["min_gain"]:
                    rinfo["note"] = "geen zinvolle winst meer"
                    break
                if not j["rebuild"]:
                    rinfo["note"] = "herbouwen uitgezet: alleen voorstel"
                    break
                step("herbouwen", f"ronde {rnd}: herbouw van {cur_bid}", f"round {rnd}: rebuilding {cur_bid}")
                r = run_async(fn("/api/workbench/rebuild")({"job_id": cur_bid, **body, "how": "simulator"}))
                nb = r["id"]
                rinfo["build"] = nb
                getjob = fn("/api/jobs/{jid}", "GET")
                t0 = time.time()
                while True:
                    if j.get("cancel"):
                        raise Stop()
                    row = getjob(nb)
                    if row.get("status") not in ("running", "queued", "pending"):
                        break
                    if time.time() - t0 > 1800:
                        raise HTTPException(504, "herbouw duurt langer dan 30 min")
                    time.sleep(3)
                if row.get("status") != "done":
                    raise HTTPException(500, f"herbouw {nb} eindigde met status {row.get('status')}")
                step("herbouwen", f"ronde {rnd}: build {nb} klaar", f"round {rnd}: build {nb} done")
                step("controle", f"ronde {rnd}: herbouw meten", f"round {rnd}: measuring rebuild")
                _, _, _, zp2, xml2 = build_files(nb, part)
                bank2 = sim.load_bank(str(zp2), xml2)
                s2, _ = sim.simulate(bank2, trajs)
                c2 = sim.compare(ref, s2)
                rinfo["measured"] = c2["score"]
                step("controle", f"ronde {rnd}: gemeten {c2['score']} (was {cur_cmp['score']})",
                     f"round {rnd}: measured {c2['score']} (was {cur_cmp['score']})")
                if c2["score"] <= cur_cmp["score"] + 0.3:
                    rinfo["note"] = "herbouw niet beter: vorige build blijft"
                    break
                cur_bid, cur_bank, cur_cmp = nb, bank2, c2
                best = {"build": nb, "score": c2["score"]}
                rinfo["accepted"] = True
            ran = {x["step"] for x in j["log"]}
            j["done_steps"] = [s for s in STEPS if s in j["done_steps"] or (s in ("bijsturen", "herbouwen", "controle") and s in ran)]
            j["best"] = best
            j["score_end"] = cur_cmp
            if best["build"] != bid:
                j["audio_after"] = ab_audio(d, "na", segs, trajs, cur_bank, None)
            elif j["rounds"] and not j["rebuild"]:
                j["audio_after"] = ab_audio(d, "na", segs, trajs, bank, j["rounds"][0]["adj"])

            step("uitleg", "uitleg", "summary")
            if j["rebuild"]:
                tot_adj = {}
                for r in j["rounds"]:
                    if r.get("accepted"):
                        for k, v in r["adj"].items():
                            tot_adj[k] = round(tot_adj.get(k, 0) + v, 2)
                end = cur_cmp
            else:   # alleen voorstel: voorspelde score van ronde 1
                tot_adj = j["rounds"][0]["adj"] if j["rounds"] else {}
                end = {**c0, "score": j["rounds"][0]["predicted"]} if j["rounds"] else c0
                j["proposal"] = j["rounds"][0]["rebuild"] if j["rounds"] else {}
            j["summary"] = sim.explain(c0, end, tot_adj)
            if j["use_ai"]:
                hook = getattr(C, "ai", None)
                ask = getattr(hook, "ask", None) if hook else None
                if ask:
                    try:
                        facts = {"score_before": c0["score"], "score_after": end["score"],
                                 "changes": tot_adj, "by_part_after": end.get("by_mode"),
                                 "rule_summary": j["summary"]["nl"]}
                        j["summary"] = ai_explain(lambda s, u: ask("audio", s, u), facts)
                        j["ai_used"] = True
                    except Exception as e:  # noqa: BLE001 - AI is optioneel
                        logf(f"AI-uitleg niet gebruikt: {str(getattr(e, 'detail', e))[:160]}")
            step("uitleg", "klaar" + (f": beste build {best['build']}" if best["build"] != bid else ": oorspronkelijke build blijft"),
                 "done" + (f": best build {best['build']}" if best["build"] != bid else ": original build stays"), done=True)
            j["state"] = "done"
        except Stop:
            j["state"] = "cancelled"
        except HTTPException as e:
            j["state"], j["error"] = "error", str(e.detail)
        except Exception as e:  # noqa: BLE001
            j["state"], j["error"] = "error", f"{type(e).__name__}: {str(e)[:300]}"
        j["finished"] = time.time()
        save(j)

    @app.post("/api/audiosim/start")
    async def start(body: dict, request: Request):
        import asyncio
        state["loop"] = asyncio.get_running_loop()
        bid = str(body.get("build_job") or body.get("job_id") or "")
        if not re.fullmatch(r"[0-9a-f]{12}", bid):
            raise HTTPException(400, "kies een build (job-id)")
        part = str(body.get("part") or "Exh")
        if part not in PARTS:
            raise HTTPException(400, "onderdeel moet Exh, Eng of Int zijn")
        build_files(bid, part)      # 404/400 meteen, niet pas in de achtergrond
        with lock:
            if any(x.get("state") == "running" for x in jobs.values()):
                raise HTTPException(409, "er loopt al een simulatie")
            jid = uuid.uuid4().hex[:12]
            j = {"id": jid, "build_job": bid, "part": part, "state": "running", "created": time.time(),
                 "rebuild": bool(body.get("rebuild", True)), "use_ai": bool(body.get("use_ai", True)),
                 "max_rounds": max(1, min(int(body.get("rounds") or 2), MAX_ROUNDS)),
                 "max_evals": max(20, min(int(body.get("max_evals") or 60), 150)),
                 "min_gain": 1.0, "engine": str(body.get("engine") or "petrol"),
                 "autoaudio": str(body.get("autoaudio") or "")[:12] or None,
                 "step": None, "done_steps": [], "log": [], "steps": STEPS}
            jobs[jid] = j
        save(j)
        threading.Thread(target=run, args=(j,), daemon=True).start()
        return {"id": jid}

    @app.get("/api/audiosim/jobs")
    def listing(build_job: str = "", autoaudio: str = ""):
        out = []
        for f in sorted(root.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:30]:
            try:
                d = json.loads(f.read_text())
            except (OSError, ValueError):
                continue
            d = jobs.get(d["id"], d)
            if build_job and d.get("build_job") != build_job:
                continue
            if autoaudio and d.get("autoaudio") != autoaudio:
                continue
            out.append({"id": d["id"], "build_job": d.get("build_job"), "part": d.get("part"), "state": d.get("state"),
                        "created": d.get("created"), "score_start": (d.get("score_start") or {}).get("score"),
                        "score_end": (d.get("score_end") or {}).get("score"), "best": d.get("best"),
                        "error": d.get("error"), "autoaudio": d.get("autoaudio")})
        return out

    @app.get("/api/audiosim/jobs/{jid}")
    def get(jid: str):
        return {**load_job(jid), "step_en": STEP_EN}

    @app.post("/api/audiosim/jobs/{jid}/cancel")
    def cancel(jid: str):
        j = load_job(jid)
        if j.get("state") != "running":
            raise HTTPException(400, "simulatie loopt niet")
        j["cancel"] = True
        return {"ok": True}

    @app.get("/api/audiosim/jobs/{jid}/audio/{name}")
    def audio(jid: str, name: str, request: Request):
        load_job(jid)
        if not re.fullmatch(r"(ref|voor|na)_(Acc|Dec|Idle)\.wav", name):
            raise HTTPException(400, "ongeldige naam")
        f = root / jid / name
        if not f.is_file():
            raise HTTPException(404, "fragment niet gevonden")
        return C.stream(f, request, "audio/wav")

    @app.post("/api/audiosim/render")
    async def render_trace(body: dict):
        """Game-scenario: een toerental/gas-verloop (bv. uit Forza Data Out) door een build spelen -> wav-fragment.
        body: {build_job, part, trace: [[t, rpm, throttle0..1], ...]} (max 120 s)."""
        bid = str(body.get("build_job") or "")
        part = str(body.get("part") or "Exh")
        if not re.fullmatch(r"[0-9a-f]{12}", bid) or part not in PARTS:
            raise HTTPException(400, "build_job/part")
        tr = body.get("trace") or []
        try:
            arr = np.array([[float(a), float(b), float(c)] for a, b, c in tr], float)
        except (TypeError, ValueError):
            raise HTTPException(400, "trace moet [[t, rpm, gas], ...] zijn")
        if len(arr) < 2 or arr[-1, 0] - arr[0, 0] > 120 or np.any(np.diff(arr[:, 0]) <= 0):
            raise HTTPException(400, "trace: minstens 2 punten, oplopende tijd, hoogstens 120 s")
        _, _, _, zp, xml = build_files(bid, part)
        bank = sim.load_bank(str(zp), xml)
        t = arr[:, 0] - arr[0, 0]
        import asyncio
        y = await asyncio.to_thread(sim.render, bank, t, np.clip(arr[:, 1], 300, 20000), np.clip(arr[:, 2], 0, 1))
        rid = uuid.uuid4().hex[:12]
        d = root / "renders"
        d.mkdir(exist_ok=True)
        for old in sorted(d.glob("*.wav"), key=lambda p: p.stat().st_mtime)[:-10]:
            old.unlink(missing_ok=True)
        write_wav(d / f"{rid}.wav", y)
        return {"id": rid, "seconds": round(len(y) / sim.SR, 1), "url": f"/api/audiosim/renders/{rid}.wav"}

    @app.get("/api/audiosim/renders/{name}")
    def render_file(name: str, request: Request):
        if not re.fullmatch(r"[0-9a-f]{12}\.wav", name):
            raise HTTPException(400, "ongeldige naam")
        f = root / "renders" / name
        if not f.is_file():
            raise HTTPException(404, "render niet gevonden")
        return C.stream(f, request, "audio/wav")
