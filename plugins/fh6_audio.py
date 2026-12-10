"""Plugin: FH6 Engine Audio (fh6synth). CLI-operaties + alle audio-/automod-endpoints."""
from __future__ import annotations

import asyncio
import json
import math
import difflib
import re
import shutil
import subprocess
import sys
import uuid
import wave
from pathlib import Path

import numpy as np
from scipy.ndimage import median_filter, uniform_filter1d, maximum_filter1d
from fastapi import File, Form, HTTPException, Request, UploadFile

ID = "fh6_audio"
NAME = "FH6 Engine Audio (fh6synth)"
SCRIPT = "fh6synth.py"

OPS = [
    {"id": "extract", "label": "Uitpakken zip naar PCM16", "cli": "extract",
     "fields": [{"name": "zip", "type": "file", "label": "EngineSynth zip", "required": True}],
     "argv": lambda v, o: [v["zip"], str(o)]},
    {"id": "inspect", "label": "Inspecteer motor-zip", "cli": "inspect",
     "fields": [{"name": "zip", "type": "file", "label": "EngineSynth zip", "required": True}],
     "argv": lambda v, o: [v["zip"]]},
    {"id": "analyze", "label": "Analyseer opname (rpm-curve)", "cli": "analyze",
     "fields": [
         {"name": "audio", "type": "file", "label": "Opname", "required": True},
         {"name": "cyl", "type": "int", "label": "Cilinders", "default": 8, "required": True},
         {"name": "rpm_start", "type": "int", "label": "RPM start", "default": 1500, "required": True},
         {"name": "rpm_end", "type": "int", "label": "RPM eind"},
         {"name": "start_s", "type": "float", "label": "Start (s)"},
         {"name": "end_s", "type": "float", "label": "Eind (s)"}],
     "argv": lambda v, o: [v["audio"], "--cyl", str(v["cyl"]), "--rpm-start", str(v["rpm_start"])]
            + (["--rpm-end", str(v["rpm_end"])] if v["rpm_end"] else [])
            + (["--start", str(v["start_s"])] if v["start_s"] else [])
            + (["--end", str(v["end_s"])] if v["end_s"] else [])},
    {"id": "roundtrip", "label": "Roundtrip (zelftest bestaande motor)", "cli": "roundtrip",
     "fields": [
         {"name": "zip", "type": "file", "label": "EngineSynth zip", "required": True},
         {"name": "cyl", "type": "int", "label": "Cilinders", "default": 8, "required": True}],
     "argv": lambda v, o: [v["zip"], "--cyl", str(v["cyl"]), "--out", str(o)]},
    {"id": "synth_test", "label": "Synthetische testmotor + config", "cli": "synth-test",
     "fields": [{"name": "cyl", "type": "int", "label": "Cilinders", "default": 8}],
     "argv": lambda v, o: [str(o), "--cyl", str(v["cyl"])]},
    {"id": "build_project", "label": "Bouw uit project-zip (config + opnames)", "cli": "build",
     "pre": "unzip",
     "fields": [{"name": "project", "type": "file",
                 "label": "Project-zip (config.json + wav's)", "required": True}],
     "argv": lambda v, o: [v["project"]]},
    {"id": "index", "label": "Motor-index uit game-map (alleen lezen)", "cli": "index",
     "fields": [
         {"name": "game", "type": "dir", "label": "Game-map onder /data/ref", "required": True},
         {"name": "make", "type": "text", "label": "Filter merk (--make)"}],
     "argv": lambda v, o: ["--game", v["game"], "--out", str(o)]
            + (["--make", v["make"]] if v["make"] else [])},
    {"id": "zoek", "label": "Freesound-kandidaten via groups.json", "cli": "zoek", "cwd": "out",
     "fields": [
         {"name": "groups", "type": "file", "label": "groups.json", "required": True},
         {"name": "group", "type": "text", "label": "Groep-ID"},
         {"name": "top", "type": "int", "label": "Top N", "default": 15},
         {"name": "previews", "type": "bool", "label": "Download previews"}],
     "argv": lambda v, o: [v["groups"], "--top", str(v["top"] or 15)]
            + (["--group", v["group"]] if v["group"] else [])
            + (["--download-previews"] if v["previews"] else [])},
]

SR = 48000
LAYOUT_CYL = {"V8": 8, "V6": 6, "V10": 10, "V12": 12, "I6": 6, "I5": 5, "I4": 4,
              "I3": 3, "I8": 8, "W12": 12, "W16": 16, "F4": 4, "F6": 6, "F12": 12, "R2": 2}


def _import_tool(C):
    if str(C.TOOL) not in sys.path:
        sys.path.insert(0, str(C.TOOL))
    import core, analysis as an, msadpcm, carindex, zipmanifest, freesound
    return core, an, msadpcm, carindex, zipmanifest, freesound


# ---------------------------------------------------------------- audio-helpers
def read_pcm16(p):
    with wave.open(str(p), "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError("geen PCM16")
        sr, ch, n = w.getframerate(), w.getnchannels(), w.getnframes()
        raw = w.readframes(n)
    x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return x, sr


def write_pcm16(p, x, sr=SR):
    y = np.clip(np.nan_to_num(x), -1.0, 1.0)
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes((y * 32767.0).astype("<i2").tobytes())


def arr_metrics(x, sr):
    if x.size == 0:
        return {"playable": False, "dur": 0.0}
    rms = float(np.sqrt(np.mean(x * x))) + 1e-9
    peak = float(np.max(np.abs(x)))
    edge = abs(float(x[0]) - float(x[-1])) / rms
    thr = max(1e-5, 0.01 * peak)
    act = np.abs(x) > thr
    head = int(np.argmax(act)) if act.any() else x.size
    tail = int(x.size - 1 - np.argmax(act[::-1])) if act.any() else 0
    return {"playable": True, "sr": sr, "dur": round(x.size / sr, 3),
            "peak": round(peak, 3), "rms": round(rms, 4), "dc": round(float(x.mean()), 4),
            "loop_click": round(edge, 2), "clipped": bool(peak > 0.999),
            "head_ms": round(head / sr * 1000, 1),
            "tail_ms": round((x.size - 1 - tail) / sr * 1000, 1)}


def wav_metrics(p):
    try:
        x, sr = read_pcm16(p)
    except Exception as e:
        return {"playable": False, "error": f"{type(e).__name__}: {e}"}
    return arr_metrics(x, sr)


NB = 48
EDGES = np.geomspace(40.0, 16000.0, NB + 1)


def spectrum(x, sr, n=4096):
    win = np.hanning(n).astype(np.float32)
    if x.size < n:
        S = np.abs(np.fft.rfft(np.pad(x, (0, n - x.size)) * win))
    else:
        acc = np.zeros(n // 2 + 1); cnt = 0
        for s in range(0, x.size - n + 1, n // 2):
            acc += np.abs(np.fft.rfft(x[s:s + n] * win)); cnt += 1
        S = acc / max(1, cnt)
    return S, np.fft.rfftfreq(n, 1.0 / sr)


def bandvec(S, f):
    P = S ** 2
    b = np.array([P[(f >= EDGES[i]) & (f < EDGES[i + 1])].sum() for i in range(NB)])
    b = np.log1p(b / (b.sum() + 1e-20) * 1e6)
    n = np.linalg.norm(b)
    return b / n if n > 0 else b


def feats(x, sr, rpm=None, cyl=8):
    S, f = spectrum(x, sr)
    P = S ** 2 + 1e-20
    p = P / P.sum()
    centroid = float((f * p).sum())
    flat = float(np.exp(np.mean(np.log(P))) / np.mean(P))
    rms = float(np.sqrt(np.mean(x * x))) + 1e-9
    m = (f >= 40) & (f <= 1500)
    peak_hz = float(f[int(np.argmax(np.where(m, S, 0)))])
    fire = (rpm * cyl / 120.0) if rpm else None
    cents = (1200 * math.log2(peak_hz / fire)) if (fire and peak_hz > 0) else None
    return {"db": round(20 * math.log10(rms), 2), "centroid": round(centroid),
            "flat": round(flat, 4), "peak_hz": round(peak_hz, 1),
            "fire_hz": round(fire, 1) if fire else None,
            "cents": round(cents) if cents is not None else None,
            "bands": [round(float(v), 4) for v in bandvec(S, f)]}


# ---------------------------------------------------------------- manifest
def norm_key(name):
    n = Path(str(name)).name.lower()
    for suf in ("_adpcm.wav", ".wav", "_adpcm"):
        if n.endswith(suf):
            return n[: -len(suf)]
    return n


FN_LOOP = re.compile(r"^(acc|dec|idle|load|cruise)(?:_(\d+))?_(acc|dec|idle)_(\d+)", re.I)


def from_filename(name):
    stem = norm_key(name)
    if "sweep" in stem:
        g = "Acc" if "_acc" in stem else ("Dec" if "_dec" in stem else "?")
        return {"rpm": None, "group": g + " sweep", "kind": "granular"}
    m = FN_LOOP.match(stem)
    if m:
        return {"rpm": int(m.group(4)), "group": m.group(1).capitalize(), "kind": "loop"}
    m2 = re.search(r"_(\d{3,5})$", stem)
    if m2:
        return {"rpm": int(m2.group(1)), "group": stem.split("_")[0].capitalize(), "kind": "loop"}
    return None


def parse_manifest(lines, default_group, meta):
    group = default_group
    for line in lines:
        p = [s.strip() for s in line.split(",")]
        if not p or not p[0]:
            continue
        if p[0] == "ThrottleLevel" and len(p) > 1:
            group = p[1]
        elif p[0] == "Loop" and len(p) >= 3:
            try:
                rpm = int(p[1])
            except ValueError:
                rpm = None
            meta[norm_key(p[2])] = {"rpm": rpm, "group": group, "kind": "loop"}
        elif p[0] == "Granular" and len(p) >= 3:
            meta[norm_key(p[2])] = {"rpm": None, "group": group + " sweep", "kind": "granular"}


def row_info(meta, wname):
    i = meta.get(norm_key(wname))
    if i:
        return {k: i[k] for k in ("rpm", "group", "kind")}, "manifest"
    i = from_filename(wname)
    if i:
        return i, "bestandsnaam"
    return {"rpm": None, "group": "?", "kind": "?"}, "onbekend"


# ---------------------------------------------------------------- DSP-fixes
def declick(x, sr, sens, width_ms, passes, info):
    y = x.copy(); total = 0
    w = max(1, int(sr * width_ms / 1000.0))
    for _ in range(passes):
        resid = y - median_filter(y, size=5, mode="nearest")
        env = np.sqrt(uniform_filter1d(resid * resid, size=257, mode="nearest")) + 1e-9
        bad = np.abs(resid) > sens * env
        if not bad.any():
            break
        bad = maximum_filter1d(bad.astype(np.uint8), size=2 * w + 1, mode="nearest") > 0
        if bad.mean() > 0.25:
            raise HTTPException(400, "te veel samples gemarkeerd — verhoog gevoeligheid")
        good = ~bad
        if good.sum() < 4:
            break
        idx = np.arange(y.size)
        y[bad] = np.interp(idx[bad], idx[good], y[good])
        total += int(bad.sum())
    info["repaired_ms"] = round(total / sr * 1000, 1)
    info["repaired_pct"] = round(100.0 * total / max(1, y.size), 2)
    return y


def apply_fix(x, sr, op, amount, info):
    if op == "declick":
        return declick(x, sr, float(amount or 6.0), 0.8, 2, info)
    if op == "decrackle":
        return declick(x, sr, float(amount or 3.0), 0.4, 3, info)
    if x.size < 4:
        return x
    if op == "dc":
        return x - float(x.mean())
    if op == "trim":
        thr = max(1e-5, float(amount) * float(np.max(np.abs(x))))
        act = np.abs(x) > thr
        if not act.any():
            return x
        a = int(np.argmax(act)); b = int(x.size - np.argmax(act[::-1]))
        return x[a:b] if b > a + 4 else x
    if op == "norm":
        return x * ((10.0 ** (float(amount) / 20.0)) / (float(np.max(np.abs(x))) or 1e-9))
    if op == "loop":
        n = max(1, min(int(sr * float(amount) / 1000.0), x.size // 4))
        w = np.linspace(0.0, 1.0, n, dtype=np.float32)
        y = x[: x.size - n].copy()
        y[:n] = x[:n] * w + x[x.size - n:] * (1.0 - w)
        return y
    if op == "fade":
        n = max(1, min(int(sr * float(amount) / 1000.0), x.size // 2))
        y = x.copy(); w = np.linspace(0.0, 1.0, n, dtype=np.float32)
        y[:n] *= w; y[-n:] *= w[::-1]
        return y
    raise HTTPException(400, f"onbekende fix: {op}")


# ---------------------------------------------------------------- rpm-curve / regio's
def compute_rpm_curve(x, sr, an, cylinders=8, hop_sec=0.15, rpm_max=12000):
    y = an._prep(x)
    hop = int(hop_sec * sr)
    try:
        centers, periods = an.rpm_curve(y, rpm_start=1000, rpm_end=None, rpm_min=400,
                                        rpm_max=max(2000, min(int(rpm_max), 16000)), hop=hop, nbins=300, max_step=0.02,
                                        cylinders=cylinders)
    except ValueError:
        return [], []
    return (centers / sr).tolist(), (an.K / periods).tolist()


def detect_regions(times, rpms):
    if len(times) < 10:
        return {"idle": None, "acc": None, "dec": None}
    t = np.array(times); r = uniform_filter1d(np.array(rpms), size=5, mode="nearest")
    idle_mask = r < 1200
    idle = None
    if idle_mask.sum() > 5:
        idx = np.where(idle_mask)[0]
        blocks = np.split(idx, np.where(np.diff(idx) > 1)[0] + 1)
        lg = max(blocks, key=len)
        if len(lg) >= 3:
            idle = {"start": round(float(t[lg[0]]), 2), "end": round(float(t[lg[-1]]), 2),
                    "rpm": round(float(np.mean(r[lg])))}
    act = np.where(~idle_mask)[0]
    if len(act) < 10:
        return {"idle": idle, "acc": None, "dec": None}
    at, ar = t[act], r[act]
    dt = np.diff(at); dt[dt < 0.01] = 0.01
    slope = uniform_filter1d(np.diff(ar) / dt, size=5, mode="nearest")

    def region(mask):
        if mask.sum() < 5:
            return None
        idx = np.where(mask)[0]
        blocks = np.split(idx, np.where(np.diff(idx) > 3)[0] + 1)
        lg = max(blocks, key=len)
        if len(lg) < 5:
            return None
        oi = act[lg]
        return {"start": round(float(t[oi[0]]), 2), "end": round(float(t[oi[-1]]), 2),
                "rpm_start": round(float(r[oi[0]])), "rpm_end": round(float(r[oi[-1]]))}

    return {"idle": idle, "acc": region(slope > 200), "dec": region(slope < -200)}


# ---------------------------------------------------------------- install-hook
def post_install(cfgdir: Path):
    import zipfile as zf
    es = cfgdir / "out" / "mediapc" / "Audio" / "EngineSynth"
    lines = []
    if es.is_dir():
        import zipmanifest  # staat al in sys.path via _import_tool (C.TOOL)
        for z in sorted(es.glob("*.zip")):
            _, line = zipmanifest.entry(str(z), f"mediapc/audio/enginesynth/{z.name}")
            lines.append(line)
    (cfgdir / "out" / "zipmanifest_snippet.txt").write_text("\n".join(lines) + "\n")


# ---------------------------------------------------------------- register
def register(app, C):
    core, an, msadpcm, carindex, zipmanifest, fsmod = _import_tool(C)
    BANKS = C.DATA / "banks"
    BANKS.mkdir(parents=True, exist_ok=True)

    def bank_dir(bid):
        if not re.fullmatch(r"[0-9a-f]{12}", bid or ""):
            raise HTTPException(400, "bank-id")
        d = BANKS / bid
        if not (d / "meta.json").is_file():
            raise HTTPException(404, "bank bestaat niet")
        return d

    def cyl_from_name(name):
        info = carindex.parse_engine_name(str(name) + "_Exh")
        return LAYOUT_CYL.get((info.get("layout") or "").upper(), 8)

    # ---------------------------------------------------------- banks
    @app.post("/api/banks")
    def bank_create(body: dict):
        bid = uuid.uuid4().hex[:12]
        d = BANKS / bid; o = d / "orig"; o.mkdir(parents=True)
        meta, srcs = {}, []
        src = body.get("source") or {}
        if src.get("type") == "zip":
            zp = C.safe_path(src["path"])
            z = core.read_engine_zip(zp)
            for n, ls in z["txt"].items():
                parse_manifest(ls, Path(n).stem, meta)
            for n, b in z["wav"].items():
                w = msadpcm.parse_wav(b)
                out = o / n.replace("_ADPCM.wav", ".wav")
                if w["fmt"]["tag"] == 2:
                    write_pcm16(out, msadpcm.decode(b).astype(np.float64), w["fmt"]["rate"])
                else:
                    out.write_bytes(b)
            srcs.append(f"zip:{Path(zp).name}")
        elif src.get("type") == "dir":
            root = Path(C.safe_path(src["path"], must_be_dir=True))
            for t in root.rglob("*.txt"):
                parse_manifest(t.read_text(errors="replace").splitlines(), t.stem, meta)
            for f in root.rglob("*.wav"):
                data = f.read_bytes(); w = msadpcm.parse_wav(data)
                out = o / f.name.replace("_ADPCM.wav", ".wav")
                if w["fmt"]["tag"] == 2:
                    write_pcm16(out, msadpcm.decode(data).astype(np.float64), w["fmt"]["rate"])
                elif w["fmt"]["tag"] == 1 and w["fmt"]["channels"] == 1 and w["fmt"]["bits"] == 16:
                    shutil.copyfile(f, out)
                else:
                    r = subprocess.run(["ffmpeg", "-y", "-i", str(f), "-ac", "1", "-ar", "48000",
                                        "-c:a", "pcm_s16le", str(out)], capture_output=True, text=True)
                    if r.returncode:
                        raise HTTPException(400, r.stderr[-500:])
            srcs.append(f"dir:{root.name}")
        else:
            raise HTTPException(400, "source.type moet 'zip' of 'dir' zijn")
        name = body.get("name") or srcs[0].split(":")[-1]
        (d / "meta.json").write_text(json.dumps(
            {"meta": meta, "srcs": srcs, "name": name,
             "cyl": int(body.get("cyl") or cyl_from_name(name))}))
        return {"id": bid, "name": name, "wavs": len(list(o.glob("*.wav")))}

    @app.get("/api/banks")
    def bank_list():
        out = []
        for m in sorted(BANKS.glob("*/meta.json")):
            j = json.loads(m.read_text()); d = m.parent
            out.append({"id": d.name, "name": j.get("name"), "cyl": j.get("cyl"),
                        "srcs": j.get("srcs"), "wavs": len(list((d / "orig").glob("*.wav"))),
                        "patches": len(list((d / "patch").glob("*.wav"))) if (d / "patch").is_dir() else 0})
        return out

    @app.get("/api/banks/{bid}/review")
    def bank_review(bid: str, cyl: int = 0):
        d = bank_dir(bid); o = d / "orig"; pd = d / "patch"
        mj = json.loads((d / "meta.json").read_text())
        cyl = int(cyl) or int(mj.get("cyl") or 8)
        rows = []
        for w in sorted(o.glob("*.wav")):
            info, how = row_info(mj["meta"], w.name)
            try:
                x, sr = read_pcm16(w)
                m = arr_metrics(x, sr)
                f = feats(x, sr, info["rpm"], cyl) if m.get("playable") else {}
            except Exception as e:
                m, f = {"playable": False, "error": str(e)}, {}
            rows.append({"name": w.name, "meta_src": how, **info, **m, **f,
                         "has_patch": (pd / w.name).is_file() if pd.is_dir() else False})
        rows.sort(key=lambda r: (r["group"], -(r["rpm"] or 0)))
        return {"id": bid, "name": mj.get("name"), "cyl": cyl, "rows": rows,
                "meta_sources": mj.get("srcs")}

    @app.get("/api/banks/{bid}/audio")
    def bank_audio(bid: str, name: str, request: Request, src: str = "orig"):
        d = bank_dir(bid)
        return C.stream(d / ("patch" if src == "patch" else "orig") / name, request, "audio/wav")

    @app.post("/api/banks/{bid}/fix")
    def bank_fix(bid: str, body: dict):
        d = bank_dir(bid)
        base = d / ("patch" if body.get("src") == "patch" else "orig")
        f = base / body.get("name", "")
        if not f.is_file():
            raise HTTPException(404)
        x, sr = read_pcm16(f)
        before = arr_metrics(x, sr); info = {}
        for op in body.get("ops", []):
            x = apply_fix(x, sr, op.get("op"), op.get("amount", 0), info)
        pd = d / "patch"; pd.mkdir(exist_ok=True)
        write_pcm16(pd / f.name, x, sr)
        return {"name": f.name, "before": before, "after": arr_metrics(x, sr), "info": info}

    @app.post("/api/banks/{bid}/fixbatch")
    def bank_fixbatch(bid: str, body: dict):
        thr = float(body.get("threshold", 1.5))
        ops = ([{"op": "dc"}, {"op": "declick", "amount": 6.0}, {"op": "loop", "amount": 15}]
               if body.get("mode") == "all" else [{"op": "dc"}, {"op": "loop", "amount": 15}])
        done, skipped = [], 0
        for r in bank_review(bid)["rows"]:
            if not r.get("playable") or r.get("kind") != "loop":
                continue
            if (r.get("loop_click") or 0) <= thr:
                skipped += 1; continue
            bank_fix(bid, {"name": r["name"], "src": "orig", "ops": ops})
            done.append(r["name"])
        return {"fixed": done, "skipped": skipped}

    @app.delete("/api/banks/{bid}/patch")
    def bank_delpatch(bid: str, name: str):
        (bank_dir(bid) / "patch" / name).unlink()
        return {"deleted": name}

    # ---------------------------------------------------------- audio info / curve / split
    @app.get("/api/audio/info")
    def audio_info(path: str):
        p = C.safe_path(path)
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=noprint_wrappers=1:nokey=1", p],
                           capture_output=True, text=True)
        if r.returncode:
            raise HTTPException(400, r.stderr[-500:])
        dur = float(r.stdout.strip())
        try:
            x, sr = read_pcm16(p)
        except Exception:
            x, sr = np.array([]), SR
        if x.size:
            step = max(1, x.size // 2000)
            env = [round(float(np.max(np.abs(x[i:i + step]))), 3) for i in range(0, x.size, step)]
        else:
            env = []
        return {"path": p, "dur": round(dur, 3), "sr": sr, "waveform": env}

    @app.get("/api/audio/rpm-curve")
    def audio_rpm_curve(path: str, cyl: int = 8, rpm_max: int = 12000):
        x, sr = read_pcm16(C.safe_path(path))
        t, r = compute_rpm_curve(x, sr, an, cyl, rpm_max=rpm_max)
        return {"times": [round(v, 2) for v in t], "rpms": [round(v) for v in r],
                "regions": detect_regions(t, r)}

    @app.post("/api/audio/analyze-region")
    def analyze_region(body: dict):
        try:
            path = C.safe_path(body.get("path", ""))
            start = float(body["start"]) if body.get("start") not in (None, "") else None
            end = float(body["end"]) if body.get("end") not in (None, "") else None
            if start is not None and start < 0:
                raise ValueError("starttijd mag niet negatief zijn")
            if end is not None and (start is None or end <= start):
                raise ValueError("eindtijd moet na de starttijd liggen")
            cyl = int(body.get("cyl", 8))
            rpm_max = max(2000, min(int(body.get("rpm_max") or 12000), 16000))
            if not 1 <= cyl <= 16:
                raise ValueError("cilinders moet tussen 1 en 16 liggen")
            x = core.load_audio(path, start, end)
            if x.size < SR:
                raise ValueError("selectie is te kort: selecteer minstens 1 seconde audio")
            y = an._prep(x)
            try:
                _, periods = an.rpm_curve(y, rpm_start=1000, rpm_end=None, rpm_min=400,
                                          rpm_max=rpm_max, hop=480, nbins=200, max_step=0.01,
                                          cylinders=cyl)
                rp = an.K / periods
                r0, r1 = int(np.percentile(rp, 2)), int(np.percentile(rp, 98))
            except ValueError:
                r0, r1 = 1000, 7000
            offs, sc = an.segment(x, r0, r1, cylinders=cyl)
            L = np.diff(offs)
            if not len(L):
                raise ValueError("geen volledige mot cycli gevonden; controleer selectie en cilinder-aantal")
            return {"rpm_start": round(an.len_to_rpm(L[0])), "rpm_end": round(an.len_to_rpm(L[-1])),
                    "granules": int(len(L)), "ncc": round(float(np.mean(sc)), 2),
                    "weak": int(an.segment.weak), "dur": round(len(x) / SR, 2),
                    "mode": an.segment.mode}
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(400, f"audio-analyse mislukt ({type(e).__name__}): {e}")

    @app.get("/api/audio/stream")
    def audio_stream(path: str, request: Request, start: float = 0, end: float = 0):
        p = Path(C.safe_path(path))
        if end > start > 0:
            tmp = C.UPLOAD / "_trim"; tmp.mkdir(parents=True, exist_ok=True)
            out = tmp / f"{uuid.uuid4().hex[:8]}.wav"
            r = subprocess.run(["ffmpeg", "-y", "-ss", str(start), "-to", str(end), "-i", p,
                                "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", str(out)],
                               capture_output=True, text=True)
            if r.returncode:
                raise HTTPException(400, r.stderr[-500:])
            return C.stream(out, request, "audio/wav")
        if p.suffix.lower() == ".wav":
            return C.stream(p, request, "audio/wav")
        tmp = C.UPLOAD / "_conv"; tmp.mkdir(parents=True, exist_ok=True)
        out = tmp / f"{uuid.uuid4().hex[:8]}.wav"
        r = subprocess.run(["ffmpeg", "-y", "-i", p, "-ac", "1", "-ar", "48000",
                            "-c:a", "pcm_s16le", str(out)], capture_output=True, text=True)
        if r.returncode:
            raise HTTPException(400, r.stderr[-500:])
        return C.stream(out, request, "audio/wav")

    @app.post("/api/audio/split")
    def audio_split(body: dict):
        src = C.safe_path(body.get("source", ""))
        segs = body.get("segments", [])
        if not segs:
            raise HTTPException(400, "geen segmenten")
        out_dir = C.UPLOAD / f"split_{uuid.uuid4().hex[:8]}"; out_dir.mkdir(parents=True)
        res = {}
        for s in segs:
            name = re.sub(r"[^A-Za-z0-9._-]", "_", s.get("name", "seg"))
            a, b = float(s.get("start", 0)), float(s.get("end", 0))
            if b <= a:
                raise HTTPException(400, f"segment {name}: end <= start")
            out = out_dir / f"{name}.wav"
            r = subprocess.run(["ffmpeg", "-y", "-ss", str(a), "-to", str(b), "-i", src,
                                "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", str(out)],
                               capture_output=True, text=True)
            if r.returncode:
                raise HTTPException(400, f"ffmpeg {name}: {r.stderr[-500:]}")
            res[name] = {"path": str(out), "metrics": wav_metrics(out)}
        return res

    # ---------------------------------------------------------- freesound
    def freesound_key():
        # Persistente sleutel in /data; valt terug op env/home-config van fh6synth.
        keyfile = C.DATA / "freesound_api_key"
        if keyfile.is_file():
            value = keyfile.read_text(encoding="utf-8", errors="ignore").strip()
            if value:
                return value
        return fsmod.api_key()

    @app.get("/api/freesound/status")
    def fs_status():
        k = freesound_key()
        return {"has_key": bool(k), "key_len": len(k) if k else 0}

    @app.post("/api/freesound/key")
    def fs_save_key(body: dict):
        key = str(body.get("key") or "").strip()
        keyfile = C.DATA / "freesound_api_key"
        if not key:
            keyfile.unlink(missing_ok=True)
            return {"saved": False, "has_key": bool(fsmod.api_key())}
        if len(key) < 20 or len(key) > 200 or not key.isascii() or any(ch.isspace() for ch in key):
            raise HTTPException(400, "Ongeldige API-key. Plak de Freesound API-token zonder spaties.")
        keyfile.write_text(key, encoding="utf-8")
        try:
            keyfile.chmod(0o600)
        except OSError:
            pass
        return {"saved": True, "has_key": True}

    @app.delete("/api/freesound/key")
    def fs_delete_key():
        (C.DATA / "freesound_api_key").unlink(missing_ok=True)
        return {"deleted": True, "has_key": bool(fsmod.api_key())}

    @app.get("/api/freesound/search")
    def fs_search(q: str, min_dur: int = 3, max_dur: int = 300, pages: int = 1):
        k = freesound_key()
        if not k:
            raise HTTPException(400, "FREESOUND_API_KEY ontbreekt in de container")
        try:
            hits = fsmod.search(q, k, min_dur=min_dur, max_dur=max_dur, pages=max(1, min(pages, 3)))
        except Exception as e:
            raise HTTPException(502, f"{type(e).__name__}: {e}")
        out = [{"id": s["id"], "name": s.get("name"), "license": fsmod.license_short(s.get("license")),
                "user": s.get("username"), "url": s.get("url"),
                "dur": round(s.get("duration") or 0, 2), "sr": s.get("samplerate"),
                "score": fsmod.score(s, q.split()),
                "preview": (s.get("previews") or {}).get("preview-hq-mp3")} for s in hits]
        out.sort(key=lambda r: -r["score"])
        return {"query": q, "count": len(out), "results": out}

    @app.post("/api/freesound/fetch")
    def fs_fetch(body: dict):
        k = freesound_key()
        if not k:
            raise HTTPException(400, "FREESOUND_API_KEY ontbreekt")
        if not body.get("preview") or not body.get("id"):
            raise HTTPException(400, "preview/id ontbreekt")
        tmp = C.UPLOAD / "freesound_previews"; tmp.mkdir(parents=True, exist_ok=True)
        try:
            mp3 = fsmod.download_preview(
                {"id": body["id"], "previews": {"preview-hq-mp3": body["preview"]}}, k, str(tmp))
        except Exception as e:
            raise HTTPException(502, f"download mislukt: {type(e).__name__}: {e}")
        if not Path(mp3).is_file():
            raise HTTPException(500, f"mp3 niet gevonden: {mp3}")
        out = C.UPLOAD / f"fs{body['id']}_preview.wav"
        r = subprocess.run(["ffmpeg", "-y", "-i", mp3, "-ac", "1", "-ar", "48000",
                            "-c:a", "pcm_s16le", str(out)], capture_output=True, text=True)
        if r.returncode:
            raise HTTPException(400, r.stderr[-800:])
        return {"path": str(out), "metrics": wav_metrics(out)}

    # ---------------------------------------------------------- automod
    @app.post("/api/automod/build")
    async def am_build(body: dict):
        name = (body.get("name") or "").strip()
        if not re.fullmatch(r"[A-Z]_[A-Z0-9]+_[A-Za-z0-9_]+", name):
            raise HTTPException(400, "Ongeldige motornaam. Gebruik bv. G_V8NM_BMW_S54_Race_1.")
        try:
            cyl = int(body.get("cyl") or 8)
            if not 1 <= cyl <= 16:
                raise ValueError("cilinders moet tussen 1 en 16 liggen")
        except (TypeError, ValueError) as e:
            raise HTTPException(400, f"Ongeldig cilinder-aantal: {e}")
        srcs = body.get("sources") or {}
        missing = [role for role in ("Acc", "Dec")
                   if not isinstance(srcs.get(role), dict) or not srcs[role].get("path")]
        if missing:
            raise HTTPException(400, f"Bronbestand ontbreekt voor: {', '.join(missing)}. Knip en analyseer eerst beide sweeps.")
        for role in ("Acc", "Dec"):
            s = srcs[role]
            try:
                s["path"] = C.safe_path(s["path"])
                s["rpm_start"] = float(s.get("rpm_start") or (1500 if role == "Acc" else 7000))
                s["rpm_end"] = float(s.get("rpm_end") or (7000 if role == "Acc" else 1300))
                s["num_loops"] = int(s.get("num_loops") or 13)
                if s["rpm_start"] <= 0 or s["rpm_end"] <= 0 or s["num_loops"] < 1:
                    raise ValueError("RPM en aantal loops moeten positief zijn")
            except Exception as e:
                raise HTTPException(400, f"Ongeldige {role}-bron: {e}")
        jid = uuid.uuid4().hex[:12]
        cfg = C.JOBS / jid / "cfg"; cfg.mkdir(parents=True)
        (C.JOBS / jid / "out").mkdir(exist_ok=True)
        chan = {}
        for role in ("Acc", "Dec"):
            s = srcs[role]
            dst = cfg / f"{role.lower()}_sweep.wav"
            shutil.copyfile(s["path"], dst)
            chan[role] = {"sweep": dst.name, "rpm_start": s["rpm_start"],
                          "rpm_end": s["rpm_end"],
                          "num_loops": int(s.get("num_loops") or 13)}
        if srcs.get("Idle") and srcs["Idle"].get("path"):
            s = srcs["Idle"]
            shutil.copyfile(C.safe_path(s["path"]), cfg / "idle.wav")
            chan["Idle"] = {"file": "idle.wav", "rpm": int(s.get("rpm") or 850),
                            "cycles": int(s.get("cycles") or 32)}
        c = {"name": name, "cylinders": cyl, "peak_db": float(body.get("peak_db", -3.0)),
             "out": "out", "channels": {"Exh": chan}}
        if body.get("spectacle"):
            c["channels"]["Exh"]["spectacle"] = body["spectacle"]
        if body.get("template_xml"):
            shutil.copyfile(C.safe_path(body["template_xml"]), cfg / "template.xml")
            c["template_xml"] = "template.xml"
        if body.get("car_xml"):
            shutil.copyfile(C.safe_path(body["car_xml"]), cfg / "car.xml")
            c["car"] = {"engine_xml": "car.xml",
                        "levels": body.get("levels") or ["Stock", "Street", "Sport", "Race"]}
        (cfg / "config.json").write_text(json.dumps(c, indent=2))
        (C.JOBS / jid / "log.txt").write_text(f"automod build {name}\n")
        C.newjob(jid, ID, "automod-build", [name])
        asyncio.create_task(C.run_cli(jid, C.TOOL / SCRIPT,
                                      ["build", "config.json", "--wav-preview"], cfg,
                                      append=True, post=post_install))
        return {"id": jid}

 
    # ---------------------------------------------------------- audio library
    LIB = C.DATA / "audio-library"
    LIB.mkdir(parents=True, exist_ok=True)

    def lib_group(value):
        value = re.sub(r"[^A-Za-z0-9._ -]", "_", (value or "").strip()).strip(" .")
        if not value:
            raise HTTPException(400, "Geef een groepsnaam op.")
        return value[:80]

    @app.get("/api/audio-library")
    def audio_library_list():
        groups = {}
        for kind in ("original", "modded"):
            root = LIB / kind
            root.mkdir(parents=True, exist_ok=True)
            for folder in root.iterdir():
                if not folder.is_dir():
                    continue
                rows = groups.setdefault(folder.name, {"group": folder.name, "original": [], "modded": []})
                for f in sorted(folder.iterdir()):
                    if f.is_file() and f.name != "meta.json":
                        rows[kind].append({"name": f.name, "size": f.stat().st_size,
                                           "ext": f.suffix.lower()})
        return {"groups": sorted(groups.values(), key=lambda x: x["group"].lower())}

    @app.post("/api/audio-library/upload")
    async def audio_library_upload(kind: str = Form(...), group: str = Form(...),
                                   file: UploadFile = File(...)):
        if kind not in ("original", "modded"):
            raise HTTPException(400, "Type moet original of modded zijn.")
        group = lib_group(group)
        filename = re.sub(r"[^A-Za-z0-9._ -]", "_", Path(file.filename or "upload.bin").name).strip(" .")
        if not filename or filename in (".", ".."):
            raise HTTPException(400, "Ongeldige bestandsnaam.")
        if Path(filename).suffix.lower() not in (".wav", ".mp3", ".flac", ".ogg", ".m4a", ".xml", ".txt", ".zip"):
            raise HTTPException(400, "Bestandstype niet ondersteund. Gebruik audio, XML, TXT of ZIP.")
        folder = LIB / kind / group
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / filename
        if target.exists():
            target = folder / f"{target.stem}_{uuid.uuid4().hex[:6]}{target.suffix}"
        size = 0
        try:
            with target.open("wb") as out:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    if size > 500 * 1024 * 1024:
                        out.close()
                        target.unlink(missing_ok=True)
                        raise HTTPException(413, "Bestand is groter dan 500 MB.")
                    out.write(chunk)
        finally:
            await file.close()
        return {"kind": kind, "group": group, "name": target.name, "size": size}

    @app.get("/api/audio-library/file")
    def audio_library_file(kind: str, group: str, name: str, request: Request):
        if kind not in ("original", "modded"):
            raise HTTPException(400, "Ongeldig bestandstype.")
        folder = (LIB / kind / lib_group(group)).resolve()
        target = (folder / Path(name).name).resolve()
        if target.parent != folder or not target.is_file():
            raise HTTPException(404, "Bestand niet gevonden.")
        mime = "audio/wav" if target.suffix.lower() == ".wav" else "application/octet-stream"
        return C.stream(target, request, mime)

    @app.post("/api/audio-library/compare")
    def audio_library_compare(body: dict):
        group = lib_group(body.get("group"))
        name = Path(body.get("name") or "").name
        if not name:
            raise HTTPException(400, "Bestandsnaam ontbreekt.")
        left, right = LIB / "original" / group / name, LIB / "modded" / group / name
        if not left.is_file() or not right.is_file():
            raise HTTPException(404, "Voor deze bestandsnaam ontbreken de originele of gemodde versie.")
        result = {"group": group, "name": name, "original": {"size": left.stat().st_size},
                  "modded": {"size": right.stat().st_size}, "text_diff": None}
        if left.suffix.lower() in (".wav", ".mp3", ".flac", ".ogg", ".m4a"):
            result["original"]["metrics"] = wav_metrics(left) if left.suffix.lower() == ".wav" else {"note": "Audio geladen; WAV-metrieken beschikbaar na omzetting naar WAV."}
            result["modded"]["metrics"] = wav_metrics(right) if right.suffix.lower() == ".wav" else {"note": "Audio geladen; WAV-metrieken beschikbaar na omzetting naar WAV."}
        elif left.suffix.lower() in (".xml", ".txt"):
            a = left.read_text(encoding="utf-8-sig", errors="replace").splitlines()
            b = right.read_text(encoding="utf-8-sig", errors="replace").splitlines()
            result["text_diff"] = list(difflib.unified_diff(a, b, fromfile="origineel", tofile="gemod", lineterm=""))[:2000]
        return result

    @app.put("/api/audio-library/file")
    def audio_library_save(body: dict):
        kind = body.get("kind")
        if kind not in ("original", "modded"):
            raise HTTPException(400, "Ongeldig bestandstype.")
        group = lib_group(body.get("group"))
        name = Path(body.get("name") or "").name
        if not name.lower().endswith((".xml", ".txt")):
            raise HTTPException(400, "Alleen XML/TXT kan hier rechtstreeks aangepast worden.")
        folder = (LIB / kind / group).resolve()
        target = (folder / name).resolve()
        if target.parent != folder or not target.is_file():
            raise HTTPException(404, "Bestand niet gevonden.")
        content = body.get("content")
        if not isinstance(content, str) or len(content) > 5_000_000:
            raise HTTPException(400, "Ongeldige of te grote tekstinhoud.")
        backup = target.with_name(target.name + ".bak")
        if not backup.exists():
            shutil.copy2(target, backup)
        target.write_text(content, encoding="utf-8")
        return {"saved": True, "backup": backup.name}
