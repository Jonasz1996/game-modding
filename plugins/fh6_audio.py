"""Plugin: FH6 Engine Audio (fh6synth). CLI-operaties + alle audio-/automod-endpoints."""
from __future__ import annotations

import asyncio
import json
import math
import difflib
import inspect
import os
import re
import shutil
import subprocess
import sys
import time
import threading
import uuid
import wave
from pathlib import Path

import numpy as np
from scipy.ndimage import median_filter, uniform_filter1d, maximum_filter1d
from fastapi import File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse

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
def read_pcm16(p, block=1 << 20):
    """PCM16-WAV als float32 -1..1 (meerdere kanalen: gemiddelde). Ronde 9 (1.9): in stukken van `block` frames
    ingelezen en omgezet, dus zonder de ruwe bytes en een tweede kopie van de hele opname (15 min: piek 173 i.p.v.
    ~430 MB); dezelfde waarden als in één keer."""
    with wave.open(str(p), "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError("geen PCM16")
        sr, ch, n = w.getframerate(), w.getnchannels(), w.getnframes()
        x = np.empty(n, np.float32)
        i = 0
        while i < n:
            raw = w.readframes(min(int(block), n - i))
            if not raw:
                break
            v = np.frombuffer(raw, dtype="<i2").astype(np.float32)
            v /= 32768.0
            if ch > 1:
                v = v.reshape(-1, ch).mean(axis=1)
            x[i:i + len(v)] = v
            i += len(v)
    return (x if i == n else x[:i].copy()), sr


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
# De toerentalcurve en de segment-analyse delen één tracker (vendor/fh6synth/rpmtrack.py), zodat stap 03 en
# "Analyseer Idle/Acc/Dec" dezelfde getallen geven. De curve wordt per bestand + instellingen onthouden.
# method "new" (standaard) = rpmtrack.curve2 (lijnenpatroon per cilinderaantal, volgt ook snel gas geven) met
# detect_regions2; "old" = de vroegere autocorrelatie (curve + detect_regions), voor vergelijking.
_CURVES = {}
_CURVE_LOCKS = {}  # sleutel -> lock: dezelfde curve nooit twee keer tegelijk berekenen (achtergrond + knop)
_CURVE_LOCKS_GUARD = threading.Lock()
_CURVE_PROGRESS = {}  # R6-3: sleutel -> fractie 0..1 van een lopende berekening (voortgangsbalk)
_CURVE_QUEUED = set()  # R8-2: sleutels die op geheugen wachten (zie AnalysisGate)
_CURVE_ERRORS = {}  # R8-2: sleutel -> foutmelding van een curve die op de achtergrond mislukte (voor de volgende vraag)


class AnalysisGate:
    """R8-2: zware analyses (RPM-curve, snelle ronde van de score) samen binnen een geheugenbudget
    (MODLAB_ANALYSIS_MB, standaard 2000 MB). Korte opnames lopen naast elkaar, lange na elkaar: sinds ronde 9 (1.9,
    stuksgewijs rekenen) piekt een curve van 15 min op ~0,4 GB (was ~1 GB), de snelle ronde op ~0,3 GB. Wie eerst
    aanschuift, gaat eerst (FIFO); een analyse die alleen al groter is dan het budget mag lopen als er niets anders
    loopt."""

    def __init__(self, budget_mb):
        self.budget = float(budget_mb)
        self.used = 0.0
        self.queue = []
        self.cv = threading.Condition()

    def enqueue(self, mb):
        t = {"mb": float(mb), "held": False}
        with self.cv:
            self.queue.append(t)
        return t

    def acquire(self, t, timeout=None):
        with self.cv:
            ok = self.cv.wait_for(lambda: bool(self.queue) and self.queue[0] is t
                                  and (self.used <= 0 or self.used + t["mb"] <= self.budget), timeout)
            if ok:
                self.queue.pop(0)
                self.used += t["mb"]
                t["held"] = True
                self.cv.notify_all()  # de volgende in de rij past misschien ook nog
            return ok

    def release(self, t):
        with self.cv:
            if t in self.queue:
                self.queue.remove(t)
            if t.get("held"):
                self.used = max(0.0, self.used - t["mb"])
                t["held"] = False
            self.cv.notify_all()


def _budget_mb():
    try:
        return max(256.0, float(os.environ.get("MODLAB_ANALYSIS_MB") or 2000))
    except ValueError:
        return 2000.0


GATE = AnalysisGate(_budget_mb())


def analysis_mb(path, quick=False):
    """Geschat piekgeheugen (MB) van een analyse (16-bit-WAV op 48 kHz). Ronde 9 (1.9): gemeten op opnames van 3, 8
    en 15 min (bovenop het proces): curve 144/234/408 MB, snelle ronde met score 93/171/297 MB; met marge 100 MB plus
    0,45 (curve) of 0,35 (snelle ronde) MB per seconde audio. Vroeger 1,05 en 0,9 MB/s. Geen WAV: het hele budget
    (loopt dan alleen)."""
    try:
        with wave.open(str(path), "rb") as w:
            dur = w.getnframes() / float(w.getframerate() or 1)
    except (OSError, EOFError, wave.Error):
        return GATE.budget
    return 100.0 + (0.35 if quick else 0.45) * dur
QUICK_HOP = 0.08  # R6-3: snelle eerste ronde met een kwart van de meetpunten (4 x 20 ms) en zonder verfijningsronde
# met 4 x zo grote stappen mag het pad per stap ook 4 x zo ver springen; bij 7/s (standaard) bijna een octaaf, waardoor
# het begin van een snelle trek op een halve schaal belandde (synthetisch 3 x 22 s: Acc 68 / Dec 63 tegen 82 / 87).
# Met 3,5/s: 79 / 84 (turbo 86 / 85 tegen 88 / 86, rustige trek 89 / 93 tegen 88 / 94)
QUICK_MAX_RATE = 3.5
METHODS = ("new", "blip", "old")  # blip = nieuwe herkenning met de vorige afstelling (dechirp 2, B 4): beter bij korte tikken
IDLE_SPREAD_MAX = 0.08  # p10-p90 van het toerental in een idle-loop; daarboven is het geen vast stationair
# Ronde 9 (1.14): ruis per toerentalbereik in een Acc/Dec-stuk en spraak in de idle-loop
NOISE_BAND_OCT = 1 / 8  # banden van een achtste octaaf (~9 % toerental)
NOISE_DROP_DB = 6.0     # ruisig: zoveel dB onder het schone deel van hetzelfde stuk ...
NOISE_MAX_DB = 6.0      # ... en zelf onder 6 dB (gelijkenis met de buurcyclus onder 0,8)
NOISE_MIN_CYCLES = 3    # een band telt mee vanaf zoveel cycli
NOISE_TOP_BANDS = 2     # ruisige bovenkant: minstens zoveel banden op rij (een kwart octaaf)
IDLE_TALK_W = 8.0       # straf per aandeel spraakvensters bij het kiezen van de idle-loop (spread x 20 ~ 0,4..1,6)
IDLE_TALK_WARN = 0.2    # vanaf dit aandeel spraak in de gekozen loop een waarschuwing


def noise_bands(rpm, q, min_cycles=NOISE_MIN_CYCLES):
    """Ronde 9 (1.14): ruis per toerentalbereik van een Acc/Dec-stuk. q = gelijkenis van elke cyclus met zijn buur
    (granule_table, zoals de build die meet): de motor herhaalt zich van cyclus tot cyclus, wind, rijgeluid en
    stemmen niet, dus q / (1 - q) is een maat voor signaal/ruis. Per band van een achtste octaaf de mediaan in dB;
    ruisig = NOISE_DROP_DB onder het schone deel van hetzelfde stuk (75e percentiel van de banden) en zelf onder
    NOISE_MAX_DB.
    Alleen de bovenkant telt (minstens NOISE_TOP_BANDS ruisige banden op rij tot het hoogste toerental): wind en
    rijgeluid groeien met de snelheid (Hellcat-onboard boven ~4900 rpm), terwijl de onderkant van een snelle trek
    of gas los ook zonder ruis lager scoort (de cyclus verandert daar meer van lengte en de curve is daar minder
    precies; de build laat die cycli zelf al weg). Geeft {bands, clean: [lo, hi], cut: [[lo, hi]] of [], ref_db}
    of None (te weinig cycli)."""
    rpm = np.asarray(rpm, float)
    q = np.clip(np.nan_to_num(np.asarray(q, float)), 0.0, 0.999)
    ok = np.isfinite(rpm) & (rpm > 0)
    if ok.sum() < 2 * min_cycles:
        return None
    r, snr = rpm[ok], 10 * np.log10(np.maximum(q[ok], 1e-3) / (1.0 - q[ok]))
    lo, hi = float(r.min()), float(r.max())
    nb = max(1, int(math.ceil(math.log2(hi / lo) / NOISE_BAND_OCT - 1e-9))) if hi > lo else 1
    edges = lo * 2.0 ** (np.arange(nb + 1) * NOISE_BAND_OCT)
    bands = []
    for k in range(nb):
        m = (r >= edges[k]) & ((r < edges[k + 1]) if k < nb - 1 else (r <= hi))
        if m.sum() >= min_cycles:
            bands.append({"lo": round(float(edges[k])), "hi": round(float(min(edges[k + 1], hi))), "n": int(m.sum()),
                          "snr_db": round(float(np.median(snr[m])), 1), "noisy": False})
    if not bands:
        return None
    ref = float(np.percentile([b["snr_db"] for b in bands], 75))
    k = len(bands)
    while k > 0 and bands[k - 1]["snr_db"] < ref - NOISE_DROP_DB and bands[k - 1]["snr_db"] < NOISE_MAX_DB:
        k -= 1
    cut = []
    if len(bands) - k >= NOISE_TOP_BANDS and k > 0:   # nooit het hele stuk: dan is het geen rand
        for b in bands[k:]:
            b["noisy"] = True
        cut = [[bands[k]["lo"], round(hi)]]
    clean = [round(lo), bands[k]["lo"] if cut else round(hi)]
    return {"bands": bands, "clean": clean, "cut": cut, "ref_db": round(ref, 1)}


def noise_warning(nz):
    """Korte melding (NL, EN) bij ruisige toerentalbereiken, of (None, None)."""
    if not nz or not nz.get("cut"):
        return None, None
    worst = min(b["snr_db"] for b in nz["bands"] if b["noisy"])
    rng = ", ".join(f"{a}-{b}" for a, b in nz["cut"])
    keep = nz.get("clean")
    return (f"ruisig bij {rng} rpm (signaal/ruis {worst:g} dB tegen {nz['ref_db']:g} dB in het schone deel)"
            + (f": gebruik dit stuk alleen voor {keep[0]}-{keep[1]} rpm of vul aan met een schonere opname" if keep else ""),
            f"noisy at {rng} rpm (signal/noise {worst:g} dB against {nz['ref_db']:g} dB in the clean part)"
            + (f": use this part only for {keep[0]}-{keep[1]} rpm or fill in with a cleaner recording" if keep else ""))


def engine_start(x, ct, cr, conf=None, sr=SR, t0=0.0):
    """Motorstart in een cold start-opname (ronde 9, 1.5): het eerste moment waarop het niveau minstens 12 dB boven
    de stilste 1,5 s ervoor springt en hoog blijft, met een motorsignaal erna (zekerheid van de toerentalcurve).
    De piek is het hoogste toerental in de 5 s erna (opflakkering); 'settle' het eerste moment daarna waarop het
    toerental binnen 10 % van het koude stationair (mediaan 5-20 s na de start) komt. Tijden in seconden op de
    tijdas van ct (x begint op t0). None als er geen start in zit (motor draait al vanaf het begin)."""
    hop = int(0.05 * sr)
    n = len(x) // hop
    if n < 60:
        return None
    fr = np.asarray(x[: n * hop], np.float32).reshape(n, hop)
    # randen herhalen i.p.v. nullen: anders lijkt het begin stiller (of luider) en ziet het een valse start op 0,5 s
    db = np.convolve(np.pad(10 * np.log10(np.mean(fr * fr, axis=1) + 1e-12), 2, mode="edge"), np.ones(5) / 5, mode="valid")
    ct, cr = np.asarray(ct, float), np.asarray(cr, float)
    cf = np.asarray(conf, float) if conf is not None and len(conf) == len(ct) else np.ones_like(ct)
    i = 10
    while i < n - 40:
        quiet = float(np.min(db[max(0, i - 30): i]))
        if db[i] - quiet >= 12 and float(np.median(db[i: i + 60])) - quiet >= 8:
            on = t0 + i * 0.05
            w1 = (ct >= on) & (ct <= on + 5)
            w2 = (ct > on + 5) & (ct <= on + 20)
            if w1.sum() >= 5 and w2.sum() >= 5 and float(np.median(cf[w1 | w2])) >= 0.2:
                k = int(np.argmax(np.where(w1, cr, -1.0)))
                peak_t, peak_r = float(ct[k]), float(cr[k])
                base = float(np.median(cr[w2]))
                settle = on + 1.0
                if peak_r >= base * 1.1:
                    calm = (ct > peak_t) & (ct <= on + 20) & (cr <= base * 1.1)
                    settle = float(ct[calm][0]) if calm.any() else peak_t + 1.5
                return {"onset": round(on, 2), "peak": round(peak_t, 2), "settle": round(max(settle, on + 0.5), 2),
                        "peak_rpm": round(peak_r), "rpm_after": round(base)}
            i += 20
        else:
            i += 1
    return None


def rpm_max_arg(v):
    """'Max RPM analyse': leeg of 0 = automatisch per motortype (rpmtrack.DEFAULT_MAX), anders 2000-16000."""
    try:
        v = int(float(v or 0))
    except (TypeError, ValueError):
        raise ValueError("max. toerental moet een getal zijn")
    return 0 if v <= 0 else max(2000, min(v, 16000))


def idle_hint_arg(v):
    """Stationair toerental van de basisbank (stap 02) als hulp voor de schaal: leeg/0 = geen."""
    try:
        v = int(float(v or 0))
    except (TypeError, ValueError):
        return 0
    return v if 300 <= v <= 2500 else 0


def curve_key(path, cyl, engine="petrol", rpm_max=0, octave="auto", method="new", idle_hint=0):
    """Sleutel van een curve: bestand (met tijdstempel en grootte) + alle instellingen."""
    p = Path(path)
    st = p.stat()
    method = method if method in METHODS else "new"
    return (str(p), st.st_mtime_ns, st.st_size, int(cyl), engine, int(rpm_max or 0), str(octave), method,
            idle_hint_arg(idle_hint))


def curve_state(key):
    """R6-3: staat van een curve: {'state': 'done'} (in het geheugen), {'state': 'running', 'pct': ..},
    {'state': 'queued'} (wacht op geheugen, R8-2) of None (niet bezig)."""
    if key in _CURVES:
        return {"state": "done", "pct": 100.0}
    if key in _CURVE_QUEUED:
        return {"state": "queued", "pct": 0.0}
    f = _CURVE_PROGRESS.get(key)
    if f is not None:
        return {"state": "running", "pct": round(100.0 * f, 1)}
    return None


def get_curve(core, rt, path, cyl, engine="petrol", rpm_max=0, octave="auto", method="new", idle_hint=0):
    key = curve_key(path, cyl, engine, rpm_max, octave, method, idle_hint)
    p, method, idle_hint = Path(path), key[7], key[8]
    hit = _CURVES.get(key)
    if hit:
        return hit
    with _CURVE_LOCKS_GUARD:
        lock = _CURVE_LOCKS.setdefault(key, threading.Lock())
    with lock:  # loopt dezelfde berekening al (bv. op de achtergrond na de download)? Dan wachten op dat resultaat.
        hit = _CURVES.get(key)
        if hit:
            return hit
        _CURVE_PROGRESS[key] = 0.0
        try:
            return _compute_curve(core, rt, p, key, cyl, engine, rpm_max, octave, method, idle_hint)
        finally:
            _CURVE_PROGRESS.pop(key, None)
            with _CURVE_LOCKS_GUARD:
                _CURVE_LOCKS.pop(key, None)


def _accepts(fn, name):
    try:
        return name in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


def curve_new(rt, x, cyl, engine="petrol", rpm_max=0, octave="auto", method="new", idle_hint=0, quick=False,
              progress=None, y16=None):
    """curve2 + detect_regions2 zoals stap 03 ze gebruikt (method new of blip). quick=True (R6-3): een kwart van
    de meetpunten (QUICK_HOP) en geen verfijningsronde, ongeveer 1/5 van de rekentijd, voor een voorlopige score."""
    hint = {"idle_hint": idle_hint} if idle_hint else {}  # stationair uit de basisbank (stap 02), als die er is
    # korte tikken / snel gas geven in vrij: dechirp vanaf de eerste ronde (de vorige standaardafstelling)
    tune = {"dechirp": 2, "refine": 0, "B": 4.0} if method == "blip" else {}
    if quick:  # bij 'blip' (snelle tikken) de volle snelheid houden: die moet de tikken kunnen volgen
        tune = {**tune, "hop_s": QUICK_HOP, "refine": 0, **({} if method == "blip" else {"max_rate": QUICK_MAX_RATE})}
    if progress is not None and _accepts(rt.curve2, "progress"):  # een oudere fh6synth (MODLAB_TOOL) kent dat niet
        tune["progress"] = progress
    if y16 is not None:  # 1.9: 16 kHz-signaal al gemaakt (de 48 kHz-audio is dan al losgelaten)
        tune["y16"] = y16
    c = rt.curve2(x, int(cyl), engine, int(rpm_max or 0) or None, octave, **hint, **tune)
    c["regions"] = rt.detect_regions2(c["times"], c["rpms"], c["conf"], c.get("level_db"), engine, **hint)
    c["rpm_max"] = int(rpm_max or rt.DEFAULT_MAX.get(engine, 9000))
    return c


def load_curve_audio(core, p):
    """Audio voor de curve op int16-schaal. Een 16-bit-WAV op 48 kHz (zoals de YouTube-downloads) als float32: half
    zo groot als core.load_audio (24 min: 276 i.p.v. 553 MB, en zonder de piek van ~1 GB bij het inlezen) met exact
    dezelfde waarden (gehele getallen), dus dezelfde curve. Andere bestanden zoals vroeger via core.load_audio."""
    try:
        x, sr = read_pcm16(p)
        if sr == SR:
            x *= 32768.0
            return x
    except Exception:
        pass
    return core.load_audio(str(p))


def _compute_curve(core, rt, p, key, cyl, engine, rpm_max, octave, method, idle_hint=0):
    ticket = GATE.enqueue(analysis_mb(p))
    _CURVE_QUEUED.add(key)
    try:
        GATE.acquire(ticket)
        _CURVE_QUEUED.discard(key)
        return _compute_curve_now(core, rt, p, key, cyl, engine, rpm_max, octave, method, idle_hint)
    finally:
        _CURVE_QUEUED.discard(key)
        GATE.release(ticket)


def curve_in_background(core, rt, path, cyl, engine="petrol", rpm_max=0, octave="auto", method="new", idle_hint=0):
    """R8-2: curve op de achtergrond starten (als ze nog niet klaar is of loopt). Een fout wordt bewaard en bij de
    volgende vraag gemeld. Geeft de sleutel."""
    key = curve_key(path, cyl, engine, rpm_max, octave, method, idle_hint)
    if key in _CURVES or curve_state(key):
        return key
    _CURVE_ERRORS.pop(key, None)
    _CURVE_PROGRESS.setdefault(key, 0.0)  # meteen 'bezig' (de thread zet het zelf ook)

    def run():
        try:
            get_curve(core, rt, path, cyl, engine, rpm_max, octave, method, idle_hint)
        except Exception as e:
            _CURVE_ERRORS[key] = (str(e.detail) if isinstance(e, HTTPException) else str(e) if isinstance(e, ValueError)
                                  else f"{type(e).__name__}: {e}")
        finally:
            if key not in _CURVE_LOCKS:  # geen andere berekening van dezelfde curve meer bezig: niet 'bezig' laten staan
                _CURVE_PROGRESS.pop(key, None)
    threading.Thread(target=run, daemon=True, name="rpm-curve").start()
    return key


def _prepared_audio(core, rt, p):
    """Ronde 9 (1.9): audio inlezen, de signaaldelen van de kwaliteitscontrole doen en het 16 kHz-signaal voor de
    curve maken; de 48 kHz-audio daarna meteen loslaten (de rondes van de curve hebben alleen het 16 kHz-signaal
    nodig). Geeft (y16, duur in s, kwaliteit zonder zekerheid of None)."""
    x = load_curve_audio(core, p)
    dur = len(x) / SR
    try:
        q = rt.audio_quality(x)
    except Exception:  # alleen informatie: mag de curve niet tegenhouden
        q = None
    y = rt._prep16_raw(x)
    del x
    return rt._prep16_norm(y), dur, q


def _compute_curve_now(core, rt, p, key, cyl, engine, rpm_max, octave, method, idle_hint=0):
    if method != "old" and _accepts(rt.curve2, "y16") and hasattr(rt, "audio_quality_conf"):
        y, dur, q = _prepared_audio(core, rt, p)
        c = curve_new(rt, None, cyl, engine, rpm_max, octave, method, idle_hint,
                      progress=lambda f: _CURVE_PROGRESS.__setitem__(key, f), y16=y)
        del y
        c["method"] = method
        c["dur"] = round(dur, 3)
        try:
            c["quality"] = rt.audio_quality_conf(q, c.get("conf")) if q is not None else None
        except Exception:
            c["quality"] = None
        return _keep_curve(key, c)
    x = core.load_audio(str(p)) if method == "old" else load_curve_audio(core, p)
    if method == "old":
        c = rt.curve(x, int(cyl), engine, int(rpm_max or 12000), octave)
        c["regions"] = rt.detect_regions(c["times"], c["rpms"], rt.level_at(x, c["times"]), engine)
        c["rpm_max"] = int(rpm_max or 12000)
    else:
        c = curve_new(rt, x, cyl, engine, rpm_max, octave, method, idle_hint,
                      progress=lambda f: _CURVE_PROGRESS.__setitem__(key, f))
    c["method"] = method
    c["dur"] = round(len(x) / SR, 3)
    try:
        c["quality"] = rt.audio_quality(x, c.get("conf"))
    except Exception:  # alleen informatie: mag de curve niet tegenhouden
        c["quality"] = None
    return _keep_curve(key, c)


def _keep_curve(key, c):
    if len(_CURVES) >= 6:
        _CURVES.pop(next(iter(_CURVES)))
    _CURVES[key] = c
    return c


# R6-8: Engelse tekst bij de uitleg van de toerentalherkenning (rpmtrack) en de kwaliteitswaarschuwingen, voor de
# Engelse webinterface. Stuk voor stuk vervangen; wat niet herkend wordt, blijft Nederlands (de pagina valt dan terug).
_NUM = r"(-?\d+(?:\.\d+)?)"
NOTE_EN = [(re.compile(a), b) for a, b in (
    (r"schaal handmatig gekozen \((.+?)\)", r"scale chosen manually (\1)"),
    (rf"schaal x{_NUM} toegepast: het ordespectrum over de hele opname past daar beter bij \(marge {_NUM} dB\); "
     rf"de lijnen per venster wezen op {_NUM}-{_NUM} rpm",
     r"scale x\1 applied: the order spectrum over the whole recording fits that better (margin \2 dB); "
     r"the lines per window pointed to \3-\4 rpm"),
    (rf"het ordespectrum over de hele opname past beter bij (\S+) \({_NUM}-{_NUM} rpm, marge {_NUM} dB\); "
     r"controleer cilinders en kies die schaal als dat klopt",
     r"the order spectrum over the whole recording fits \1 better (\2-\3 rpm, margin \4 dB); "
     r"check the cylinders and choose that scale if it is right"),
    (rf"lijnenpatroon van {_NUM} cilinders past duidelijk het best \(marge {_NUM} dB\)",
     r"the line pattern of \1 cylinders clearly fits best (margin \2 dB)"),
    (rf" en het ordespectrum over de hele opname bevestigt de schaal \(marge {_NUM} dB\)",
     r" and the order spectrum over the whole recording confirms the scale (margin \1 dB)"),
    (rf"lijnenpatroon past bijna even goed bij x{_NUM} \({_NUM}-{_NUM} rpm(, buiten het toerentalbereik)?\); "
     r"controleer cilinders, motortype en max\. toerental",
     lambda m: (f"the line pattern fits x{m.group(1)} almost as well ({m.group(2)}-{m.group(3)} rpm"
                + (", outside the rpm range" if m.group(4) else "") + "); check the cylinders, engine type and max. rpm")),
    (r"de lijnen per venster wijzen op deze schaal, maar over de hele opname is het verschil met een andere schaal klein; "
     r"luister of het toerental klopt en kies anders de schaal zelf",
     r"the lines per window point to this scale, but over the whole recording the difference with another scale is small; "
     r"listen whether the rpm is right and otherwise choose the scale yourself"),
    (r"geen schaal past binnen 300 rpm en het ingestelde maximum; controleer 'Max RPM analyse'",
     r"no scale fits between 300 rpm and the set maximum; check 'Max RPM analysis'"),
    (rf"laagste toerental ~{_NUM} rpm past bij stationair van dit motortype", r"lowest rpm ~\1 rpm matches the idle of this engine type"),
    (r"geen stationair herkend; schaal gekozen op basis van het maximumtoerental, controleer het",
     r"no idle detected; scale chosen based on the maximum rpm, check it"),
    (rf"opname clipt \({_NUM} % van de samples in afgevlakte toppen\): kies stukken zonder clipping, anders klinkt het "
     r"in-game vervormd",
     r"recording clips (\1 % of the samples in flattened peaks): choose parts without clipping, otherwise it sounds "
     r"distorted in-game"),
    (rf"{_NUM} % van de energie zit onder 60 Hz: als dat geen stationair is, is het wind of rijgeluid; dat stoort de "
     r"herkenning en de klank",
     r"\1 % of the energy is below 60 Hz: if that is not idle, it is wind or road noise; that disturbs the detection and "
     r"the sound"),
    (rf"de herkenning volgt maar {_NUM} % van de opname duidelijk \(vage stukken in de golfvorm\): controleer daar het "
     r"toerental",
     r"the detection only follows \1 % of the recording clearly (faint parts in the waveform): check the rpm there"),
    (rf"het toerental in de beste loop varieert {_NUM} % \(goed stationair: onder {_NUM} %\): dit stuk is geen vast "
     r"stationair \(koude start, gas geven of verkeerde selectie\)\. Kies bij Idle een stuk waar de motor rustig draait",
     r"the rpm in the best loop varies \1 % (good idle: below \2 %): this part is not a steady idle (cold start, revving "
     r"or wrong selection). For Idle, choose a part where the engine runs smoothly"),
    (rf"maar {_NUM} van {_NUM} cycli bruikbaar", r"only \1 of \2 cycles usable"),
    (rf"de bruikbare cycli dekken {_NUM}-{_NUM} rpm, de curve zegt {_NUM}->{_NUM} rpm",
     r"the usable cycles cover \1-\2 rpm, the curve says \3->\4 rpm"),
    (r"te weinig bruikbare cycli voor de build", r"too few usable cycles for the build"),
    (r"\. De build gebruikt alleen dat stuk: kies een rustiger stuk \(minder knallen/wind\), controleer cilinders en "
     r"RPM-schaal, of laat extra Acc/Dec-stukken meegaan\.",
     r". The build only uses that part: choose a calmer part (less popping/wind), check the cylinders and RPM scale, "
     r"or let extra Acc/Dec parts go along."),
    (rf"er wordt gepraat in deze loop \({_NUM} % van de vensters klinkt als spraak\): kies een stuk zonder stemmen",
     r"there is talking in this loop (\1 % of the windows sound like speech): choose a part without voices"),
    (rf"{_NUM} rpm ligt buiten het gebruikelijke stationair van dit motortype \({_NUM}-{_NUM} rpm\): controleer de "
     r"selectie, het motortype en de RPM-schaal",
     r"\1 rpm is outside the usual idle of this engine type (\2-\3 rpm): check the selection, the engine type and the "
     r"RPM scale"),
)]


def note_en(text):
    """Engelse versie van een uitleg of waarschuwing van de toerentalherkenning (zie NOTE_EN)."""
    out = str(text or "")
    for rx, rep in NOTE_EN:
        out = rx.sub(rep, out)
    return out


def curve_json(c, engine):
    """Curve voor de webinterface: afgeronde getallen, plus zekerheid per punt (new) en de schaalcontrole."""
    out = {"times": [round(float(v), 2) for v in c["times"]], "rpms": [round(float(v)) for v in c["rpms"]],
           "regions": c["regions"], "octave": c["octave"], "octave_confidence": c["octave_confidence"],
           "octave_note": c["octave_note"], "octave_note_en": note_en(c["octave_note"]),
           "engine": engine, "method": c.get("method", "old"),
           "rpm_max": c.get("rpm_max"), "scale": c.get("scale"), "idle_hint": c.get("idle_hint")}
    if c.get("conf") is not None:
        out["conf"] = [round(float(v), 2) for v in np.nan_to_num(c["conf"])]
        out["alternatives"] = c.get("alternatives") or []
        out["margin"] = c.get("margin")
    if c.get("quality"):
        out["quality"] = {**c["quality"], "warnings_en": [note_en(w) for w in c["quality"].get("warnings") or []]}
    sc = c.get("scale_check")
    if sc:
        out["scale_check"] = {"factor": sc.get("factor"), "margin": sc.get("margin"),
                              "scores": {str(k): v for k, v in (sc.get("scores") or {}).items()}}
    return out


# ---------------------------------------------------------------- install-hook
def post_install(cfgdir: Path):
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
    import ziputil  # staat in C.TOOL
    import rpmtrack as rt  # staat in C.TOOL (sys.path via _import_tool)
    import buildsrc
    BANKS = C.DATA / "banks"
    BANKS.mkdir(parents=True, exist_ok=True)

    def bank_dir(bid):
        if not re.fullmatch(r"[0-9a-f]{12}", bid or ""):
            raise HTTPException(400, "bank-id")
        d = BANKS / bid
        if not (d / "meta.json").is_file():
            raise HTTPException(404, "bank bestaat niet")
        return d

    def bank_file(bid, sub, name):
        """Bestand in banks/<id>/<sub>/ zonder dat een naam als '../..' buiten de bank kan wijzen."""
        safe = Path(str(name or "")).name
        if not safe or safe in (".", "..") or safe != str(name):
            raise HTTPException(400, "ongeldige bestandsnaam")
        return bank_dir(bid) / sub / safe

    def tmp_wav(sub):
        """Nieuw tijdelijk wav-pad; ruimt in dezelfde map bestanden ouder dan een uur op."""
        tmp = C.UPLOAD / sub; tmp.mkdir(parents=True, exist_ok=True)
        cutoff = time.time() - 3600
        for old in tmp.glob("*.wav"):
            try:
                if old.stat().st_mtime < cutoff:
                    old.unlink()
            except OSError:
                pass
        return tmp / f"{uuid.uuid4().hex[:8]}.wav"

    def cyl_from_name(name):
        info = carindex.parse_engine_name(str(name) + "_Exh")
        return LAYOUT_CYL.get((info.get("layout") or "").upper(), 8)

    # ---------------------------------------------------------- banks
    @app.post("/api/banks")
    def bank_create(body: dict):
        bid = uuid.uuid4().hex[:12]
        d = BANKS / bid; o = d / "orig"
        try:
            return _bank_fill(bid, d, o, body)
        except BaseException:
            shutil.rmtree(d, ignore_errors=True)  # geen halve bank zonder meta.json achterlaten
            raise

    def _bank_fill(bid, d, o, body):
        o.mkdir(parents=True)
        meta, srcs = {}, []
        src = body.get("source") or {}
        if src.get("type") == "zip":
            zp = C.safe_path(src.get("path", ""))
            try:
                z = core.read_engine_zip(zp)
            except ziputil.EncryptedGameZip as e:
                raise HTTPException(422, str(e))
            except Exception as e:
                raise HTTPException(400, f"Geen leesbare EngineSynth-zip ({type(e).__name__}): {e}")
            for n, ls in z["txt"].items():
                parse_manifest(ls, Path(n).stem, meta)
            for n, b in z["wav"].items():
                w = msadpcm.parse_wav(b)
                out = o / Path(n).name.replace("_ADPCM.wav", ".wav")
                if w["fmt"]["tag"] == 2:
                    write_pcm16(out, msadpcm.decode(b).astype(np.float64) / 32768.0, w["fmt"]["rate"])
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
                    write_pcm16(out, msadpcm.decode(data).astype(np.float64) / 32768.0, w["fmt"]["rate"])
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

    C.review_create = bank_create  # audio_workbench koppelt hiermee een review-bank aan elke geïmporteerde bank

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
        f = bank_file(bid, "patch" if src == "patch" else "orig", name)
        if not f.is_file():
            raise HTTPException(404, "bestand niet gevonden")
        return C.stream(f, request, "audio/wav")

    @app.post("/api/banks/{bid}/fix")
    def bank_fix(bid: str, body: dict):
        d = bank_dir(bid)
        f = bank_file(bid, "patch" if body.get("src") == "patch" else "orig", body.get("name", ""))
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
        f = bank_file(bid, "patch", name)
        if not f.is_file():
            raise HTTPException(404, "geen patch voor dit bestand")
        f.unlink()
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

    @app.get("/api/audio/rpm-curve/progress")
    def audio_rpm_curve_progress(path: str, cyl: int = 8, rpm_max: str = "", engine: str = "petrol",
                                 octave: str = "auto", method: str = "new", idle_hint: str = ""):
        """R6-3: hoe ver de berekening van deze curve is (zelfde parameters als /api/audio/rpm-curve)."""
        try:
            key = curve_key(C.safe_path(path), cyl, engine, rpm_max_arg(rpm_max), octave, method, idle_hint)
        except (OSError, ValueError) as e:
            raise HTTPException(400, str(e))
        return curve_state(key) or {"state": "none", "pct": 0.0}

    @app.get("/api/audio/rpm-curve")
    def audio_rpm_curve(path: str, cyl: int = 8, rpm_max: str = "", engine: str = "petrol", octave: str = "auto",
                        method: str = "new", idle_hint: str = "", bg: int = 0):
        """bg=1 (R8-2): niet wachten. Is de curve klaar, dan de curve; anders 202 met de voortgang ({state, pct}) en
        loopt de berekening op de achtergrond verder: vraag het later opnieuw. Zo duurt geen enkele aanvraag minuten
        (een proxy breekt die af, bv. bij een opname van 24 min)."""
        if engine not in rt.ENGINE_TYPES:
            raise HTTPException(400, "motortype moet petrol, diesel of highrev zijn")
        if not 1 <= int(cyl) <= 16:
            raise HTTPException(400, "cilinders moet tussen 1 en 16 liggen")
        if method not in METHODS:
            raise HTTPException(400, "methode moet new, blip of old zijn")
        try:
            p, rmax = C.safe_path(path), rpm_max_arg(rpm_max)
            if bg:
                key = curve_key(p, cyl, engine, rmax, octave, method, idle_hint)
                hit = _CURVES.get(key)
                if hit is None:
                    err = _CURVE_ERRORS.pop(key, None)
                    if err:
                        raise HTTPException(400, err)
                    curve_in_background(core, rt, p, cyl, engine, rmax, octave, method, idle_hint)
                    return JSONResponse(status_code=202, content=curve_state(key) or {"state": "running", "pct": 0.0})
                return curve_json(hit, engine)
            c = get_curve(core, rt, p, cyl, engine, rmax, octave, method, idle_hint)
        except (OSError, ValueError) as e:
            raise HTTPException(400, str(e))
        return curve_json(c, engine)

    def granules_of(x, offs):
        """Granule-tabel van een stuk (zoals de build), of None."""
        try:
            import ingame
            return ingame.granule_table([(np.asarray(x, float) - float(np.mean(x)), offs)])
        except Exception:
            return None

    def usable_cycles(x, offs, r0, r1, t=None):
        """Hoeveel cycli de in-game afwerking zou gebruiken (zelfde granule-tabel als de build) en welk
        toerentalbereik die dekken, plus een waarschuwing als dat veel minder is dan de curve belooft
        (bv. curve 8611 -> 1039 rpm maar maar 25 van 63 cycli bruikbaar tussen 4159 en 5496 rpm)."""
        try:
            import ingame
            if t is None:
                t = ingame.granule_table([(np.asarray(x, float) - float(np.mean(x)), offs)])
            n, tot = int(t["use"].sum()), int(len(t["use"]))
            lo = hi = None
            if n >= 4:
                lo, hi = ingame.usable_range(t)
            out = {"n": n, "of": tot, "pct": round(100.0 * n / max(1, tot)),
                   "lo": round(lo) if lo else None, "hi": round(hi) if hi else None, "warning": None}
            want = sorted(v for v in (r0, r1) if v)
            why = []
            if tot >= 6 and n < 0.5 * tot:
                why.append(f"maar {n} van {tot} cycli bruikbaar")
            if lo and hi and len(want) == 2 and want[1] > want[0] * 1.3:
                cover = math.log(hi / lo) / math.log(want[1] / want[0])
                if cover < 0.6:
                    why.append(f"de bruikbare cycli dekken {lo:.0f}-{hi:.0f} rpm, de curve zegt {r0}->{r1} rpm")
            if n < 4:
                why.append("te weinig bruikbare cycli voor de build")
            if why:
                out["warning"] = ("; ".join(why) + ". De build gebruikt alleen dat stuk: kies een rustiger stuk (minder "
                                  "knallen/wind), controleer cilinders en RPM-schaal, of laat extra Acc/Dec-stukken meegaan.")
                out["warning_en"] = note_en(out["warning"])
            return out
        except Exception:  # alleen informatie
            return None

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
            rpm_max = rpm_max_arg(body.get("rpm_max"))
            engine = body.get("engine") or "petrol"
            method = body.get("method") or "new"
            if engine not in rt.ENGINE_TYPES:
                raise ValueError("motortype moet petrol, diesel of highrev zijn")
            if method not in METHODS:
                raise ValueError("methode moet new, blip of old zijn")
            if not 1 <= cyl <= 16:
                raise ValueError("cilinders moet tussen 1 en 16 liggen")
            x = core.load_audio(path, start, end)
            min_s = 1.0 if method == "old" else 0.3
            if x.size < SR * min_s:
                raise ValueError(f"selectie is te kort: selecteer minstens {min_s:g} seconde audio")
            # toerental uit dezelfde curve als stap 03 (hele opname, dus met context), niet opnieuw op het stuk
            c = get_curve(core, rt, path, cyl, engine, rpm_max, body.get("octave") or "auto", method,
                          body.get("idle_hint"))
            a = start or 0.0
            b = end if end is not None else c["dur"]
            seg = rt.segment_rpm(c["times"], c["rpms"], a, b)
            r0, r1 = seg["rpm_start"], seg["rpm_end"]
            ct, cr = np.asarray(c["times"], float), np.asarray(c["rpms"], float)
            mm = (ct >= a) & (ct <= b)
            spread = None
            if mm.sum() >= 5:
                lo_, hi_ = np.percentile(cr[mm], [10, 90])
                spread = round(float((hi_ - lo_) / max(float(np.median(cr[mm])), 1.0)), 3)
            if method != "old":
                # cycli langs dezelfde curve (ook bij snel gas geven), vergeleken met de oude methode
                gm = (ct >= a - 0.2) & (ct <= b + 0.2)
                offs, sc, inf = rt.segment_auto(x, cyl, r0, r1, engine, rpm_max or None, guide=(ct[gm] - a, cr[gm]))
                weak, mode = inf["weak"], inf["mode"]
            else:
                offs, sc = an.segment(x, r0, r1, cylinders=cyl)  # met bekende begin/eind-rpm als anker
                weak, mode = an.segment.weak, an.segment.mode
            L = np.diff(offs)
            if not len(L):
                raise ValueError("geen volledige motorcycli gevonden; controleer selectie en cilinder-aantal")
            conf = None
            if c.get("conf") is not None and mm.sum():
                conf = round(float(np.mean(np.asarray(c["conf"], float)[mm])), 2)
            tbl = granules_of(x, offs)
            usable = usable_cycles(x, offs, r0, r1, tbl)
            noise = None
            if tbl is not None:  # ronde 9 (1.14): ruis per toerentalbereik (wind boven ~5000 rpm in een onboard-video)
                try:
                    noise = noise_bands(tbl["rpm_s"], tbl["q"])
                except Exception:  # alleen informatie
                    noise = None
                if noise:
                    noise["warning"], noise["warning_en"] = noise_warning(noise)
            return {"rpm_start": r0, "rpm_end": r1, "rpm_median": seg["rpm_median"],
                    "granule_rpm_start": round(an.len_to_rpm(L[0])), "granule_rpm_end": round(an.len_to_rpm(L[-1])),
                    "granules": int(len(L)), "ncc": round(float(np.mean(sc)), 2),
                    "weak": int(weak), "dur": round(len(x) / SR, 2), "mode": mode, "method": c.get("method"),
                    "octave": c["octave"], "octave_confidence": c["octave_confidence"],
                    "rpm_spread": spread, "conf": conf, "usable": usable, "noise": noise,
                    "guide": {"t": [round(float(v), 3) for v in ct[mm] - a], "r": [round(float(v)) for v in cr[mm]]}}
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(400, f"audio-analyse mislukt ({type(e).__name__}): {e}")

    @app.post("/api/audio/best-idle-loop")
    def best_idle_loop(body: dict):
        """Zoek in een (lange) idle-opname het stuk met het meest constante toerental waarvan begin en eind
        het best op elkaar aansluiten, zodat de loop zonder hoorbare naad herhaalt."""
        try:
            path = C.safe_path(body.get("path", ""))
            start = float(body.get("start") or 0.0)
            end = body.get("end")
            end = float(end) if end not in (None, "") else None
            length = max(1.0, min(float(body.get("length") or 6.0), 20.0))
            cyl = int(body.get("cyl", 8))
            if not 1 <= cyl <= 16:
                raise ValueError("cilinders moet tussen 1 en 16 liggen")
            engine = body.get("engine") or "petrol"
            if engine not in rt.ENGINE_TYPES:
                raise ValueError("motortype moet petrol, diesel of highrev zijn")
            c = get_curve(core, rt, path, cyl, engine, rpm_max_arg(body.get("rpm_max")),
                          body.get("octave") or "auto", body.get("method") or "new", body.get("idle_hint"))
            b = end if end is not None else c["dur"]
            ct, cr = np.asarray(c["times"], float), np.asarray(c["rpms"], float)
            after = None
            if body.get("after_start"):
                # ronde 9 (1.5): cold start-video: eerst het stuk direct na de startpiek (Mustang: 5-20 s na het
                # starten ~1250 rpm), niet een rustiger stuk minuten later
                after = engine_start(core.load_audio(path, start, min(b, start + 120.0)), ct, cr, c.get("conf"), t0=start)
                if not after:
                    raise ValueError("geen motorstart gevonden in deze opname (koude start): kies het idle-stuk zelf")
                start = after["settle"] + 0.3
                b = min(b, max(after["onset"] + 20.0, start + length + 1.0))
            if b - start < length + 0.5:
                length = max(1.0, b - start - 0.2)
            if b - start < 1.0:
                raise ValueError("de zoekrange is te kort; kies in Idle een langer stuk (liefst 5 sec of meer)")
            x = core.load_audio(path, start, b)
            n, e = int(length * SR), int(0.3 * SR)
            win = np.hanning(e)

            def spec(seg):
                m = np.abs(np.fft.rfft(seg[:e] * win)) + 1e-9
                edges = np.unique(np.geomspace(4, len(m) - 1, 40).astype(int))
                return np.array([20 * np.log10(np.mean(m[i:j + 1])) for i, j in zip(edges[:-1], edges[1:])])
            idle_lo, idle_hi = rt.ENGINE_TYPES[engine]["idle"]

            def outside(med):  # hoe ver (in octaven) buiten het stationaire bereik van het motortype
                return max(0.0, math.log2(idle_lo * 0.8 / med), math.log2(med / (idle_hi * 1.25)))
            # ronde 9 (1.14): spraak in de loop zwaar afstraffen (vensters van 2 s met het ritme van lettergrepen,
            # zelfde maat als de opnamescore); zonder spraak verandert er niets aan de keuze
            tw = None
            try:
                from plugins.fh6_recsearch import share_in, talk_windows
                mt = (ct >= start) & (ct <= b)
                tw = talk_windows(x, ct[mt] - start, cr[mt])
            except Exception:  # alleen een extra maat
                tw = None
            best = None
            t = 0.0
            while t + length <= (b - start) + 1e-6:
                seg = x[int(t * SR): int(t * SR) + n]
                if len(seg) < n:
                    break
                a_, b_ = start + t, start + t + length
                mm = (ct >= a_) & (ct <= b_)
                if mm.sum() >= 5:
                    lo_, hi_ = np.percentile(cr[mm], [10, 90])
                    med = float(np.median(cr[mm]))
                    spread = float((hi_ - lo_) / max(med, 1.0))
                    seam = float(np.mean(np.abs(spec(seg) - spec(seg[-e:]))))
                    talk = share_in(tw, t, t + length) if tw is not None else 0.0
                    score = spread * 20 + seam / 3.0 + outside(med) * 10 + talk * IDLE_TALK_W
                    if best is None or score < best[0]:
                        best = (score, a_, b_, med, spread, seam, talk)
                t += 0.25
            if best is None:
                raise ValueError("geen bruikbaar stuk gevonden; controleer cilinders en RPM-schaal")
            warnings = []
            if best[4] > IDLE_SPREAD_MAX:
                warnings.append(f"het toerental in de beste loop varieert {best[4] * 100:.0f} % (goed stationair: onder "
                                f"{IDLE_SPREAD_MAX * 100:.0f} %): dit stuk is geen vast stationair (koude start, gas geven of "
                                "verkeerde selectie). Kies bij Idle een stuk waar de motor rustig draait")
            if outside(best[3]) > 0:
                warnings.append(f"{best[3]:.0f} rpm ligt buiten het gebruikelijke stationair van dit motortype "
                                f"({idle_lo}-{idle_hi} rpm): controleer de selectie, het motortype en de RPM-schaal")
            if best[6] >= IDLE_TALK_WARN:
                warnings.append(f"er wordt gepraat in deze loop ({best[6] * 100:.0f} % van de vensters klinkt als spraak): "
                                "kies een stuk zonder stemmen")
            return {"start": round(best[1], 2), "end": round(best[2], 2), "rpm_median": round(best[3]),
                    "rpm_spread": round(best[4], 3), "seam_db": round(best[5], 1), "length": round(length, 2),
                    "talk": round(best[6], 2), "warnings": warnings, "warnings_en": [note_en(w) for w in warnings],
                    "after_start": after}
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(400, f"beste loop zoeken mislukt ({type(e).__name__}): {e}")

    @app.get("/api/audio/stream")
    def audio_stream(path: str, request: Request, start: float = 0, end: float = 0):
        p = Path(C.safe_path(path))
        if start < 0 or end < 0:
            raise HTTPException(400, "start/end mogen niet negatief zijn")
        if end > start:  # ook een stuk vanaf 0 s knippen (vroeger alleen bij start > 0)
            out = tmp_wav("_trim")
            r = subprocess.run(["ffmpeg", "-y", "-ss", str(start), "-to", str(end), "-i", p,
                                "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", str(out)],
                               capture_output=True, text=True)
            if r.returncode:
                raise HTTPException(400, r.stderr[-500:])
            return C.stream(out, request, "audio/wav")
        if p.suffix.lower() == ".wav":
            return C.stream(p, request, "audio/wav")
        out = tmp_wav("_conv")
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

    @app.post("/api/audio/clean")
    def clean_recording(body: dict):
        """Ruwe opname opschonen: DC-offset weg, rumble onder 20 Hz weg, stilte aan de randen weg en
        optioneel milde ruisonderdrukking (ruisprofiel uit het stilste half seconde). Het origineel blijft ongemoeid."""
        try:
            from scipy import signal
            path = C.safe_path(body.get("path", ""))
            x = np.asarray(core.load_audio(path, 0.0, None), dtype=np.float64)
            if len(x) < SR:
                raise ValueError("opname is te kort (minder dan 1 seconde)")
            steps = []
            x = x - float(np.mean(x)); steps.append("DC-offset verwijderd")
            sos = signal.butter(4, 20.0, "highpass", fs=SR, output="sos")
            x = signal.sosfiltfilt(sos, x); steps.append("rumble onder 20 Hz verwijderd")
            if body.get("denoise"):
                f, t, Z = signal.stft(x, fs=SR, nperseg=2048)
                mag = np.abs(Z)
                e = mag.mean(axis=0)
                k = max(3, int(0.5 * SR / 1024))
                i0 = int(np.argmin(np.convolve(e, np.ones(k) / k, mode="valid")))
                prof = mag[:, i0:i0 + k].mean(axis=1, keepdims=True)
                gain = np.clip((mag - 1.2 * prof) / np.maximum(mag, 1e-12), 0.15, 1.0)
                gain = signal.medfilt2d(gain, (1, 5))
                _, x = signal.istft(Z * gain, fs=SR, nperseg=2048)
                steps.append("milde ruisonderdrukking")
            if body.get("trim", True):
                env = np.abs(x)
                win = int(0.05 * SR)
                env = np.convolve(env, np.ones(win) / win, mode="same")
                thr = float(np.max(env)) * 10 ** (-50 / 20)
                idx = np.where(env > thr)[0]
                if len(idx):
                    a = max(0, int(idx[0]) - int(0.1 * SR)); b = min(len(x), int(idx[-1]) + int(0.1 * SR))
                    if a > 0 or b < len(x):
                        steps.append(f"stilte aan de randen weggeknipt ({a / SR:.1f} s begin, {(len(x) - b) / SR:.1f} s eind)")
                    x = x[a:b]
            pk = float(np.max(np.abs(x))) or 1.0
            x = x / pk * 0.89
            dest = C.UPLOAD / f"clean_{uuid.uuid4().hex[:8]}.wav"
            write_pcm16(dest, x)
            return {"path": str(dest), "steps": steps, "dur": round(len(x) / SR, 2), "metrics": wav_metrics(dest)}
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(400, f"opschonen mislukt ({type(e).__name__}): {e}")

    @app.post("/api/audio/idle-resynth")
    def idle_resynth(body: dict):
        """Bouw een lange, niet-herhalend klinkende idle-loop uit de motorcycli (granules) van een stabiel
        opnamestuk. Cycli worden in een volgorde gerijgd waarin elke overgang goed aansluit; het einde
        sluit aan op het begin. Alleen materiaal uit de opname zelf; er wordt niets verzonnen."""
        try:
            path = C.safe_path(body.get("path", ""))
            start = float(body.get("start") or 0.0)
            end = float(body.get("end"))
            rpm = float(body.get("rpm") or 0) or None
            cyl = int(body.get("cyl", 8))
            target = max(4.0, min(float(body.get("seconds") or 12.0), 30.0))
            if end <= start or end - start < 1.5:
                raise ValueError("kies in Idle een stabiel stuk van minstens 2 seconden")
            if not 1 <= cyl <= 16:
                raise ValueError("cilinders moet tussen 1 en 16 liggen")
            x = core.load_audio(path, start, end)
            if not rpm:
                raise ValueError("vul eerst het idle-toerental in (Analyseer Idle of Beste loop zoeken)")
            offs, sc = an.segment(x, rpm, rpm, cylinders=cyl)
            offs = [int(o) for o in offs]
            gr = [np.asarray(x[a:b], dtype=np.float64) for a, b in zip(offs[:-1], offs[1:]) if b - a > 50]
            n = len(gr)
            if n < 8:
                raise ValueError(f"te weinig volledige motorcycli gevonden ({n}); kies een langer of stabieler stuk")
            ln = np.array([len(g) for g in gr], float)
            rms = np.array([float(np.sqrt(np.mean(g * g))) + 1e-9 for g in gr])
            sd = float(np.median(rms))
            K = 24

            def tail(g):
                return float(g[-1]), float(g[-1] - g[-K])

            def head(g):
                return float(g[0]), float(g[K] - g[0])

            def cost(i, j):
                t0, t1 = tail(gr[i]); h0, h1 = head(gr[j])
                c = (abs(t0 - h0) + 0.5 * abs(t1 - h1)) / sd
                c += 3.0 * abs(np.log(ln[j] / ln[i])) + 2.0 * abs(np.log(rms[j] / rms[i]))
                return c
            C_ = np.array([[cost(i, j) if i != j else 1e9 for j in range(n)] for i in range(n)])
            rng = np.random.default_rng(int(body.get("seed") or 1))
            N = max(8, int(round(target * SR / float(np.mean(ln)))))
            seq = [0]
            recent = [0]
            for _ in range(N - 1):
                cur = seq[-1]
                nat = cur + 1 if cur + 1 < n else None
                cand = np.argsort(C_[cur])[:6]
                cand = [j for j in cand if j not in recent[-max(3, n // 3):]]
                if nat is not None and nat not in recent[-3:] and rng.random() < 0.35:
                    j = nat
                elif cand:
                    w = np.array([1.0 / (0.2 + C_[cur][j]) for j in cand]); j = int(rng.choice(cand, p=w / w.sum()))
                else:
                    j = int(np.argmin(C_[cur]))
                seq.append(j); recent.append(j)
            # sluit de loop: laatste cycli kiezen zodat de overgang terug naar het begin klopt
            tailn = min(12, N - 2)
            best_j = min(range(n), key=lambda j: C_[j][seq[0]] + C_[seq[-tailn - 1]][j])
            seq[-1] = best_j
            xf = 48
            fade = np.linspace(0.0, 1.0, xf)
            out = gr[seq[0]].copy()
            for j in seq[1:]:
                g = gr[j]
                if len(out) > xf and len(g) > xf:
                    out[-xf:] = out[-xf:] * (1 - fade) + g[:xf] * fade
                    out = np.concatenate([out, g[xf:]])
                else:
                    out = np.concatenate([out, g])
            pk = float(np.max(np.abs(out))) or 1.0
            out = out / pk * min(pk, 0.98)
            dest = C.UPLOAD / f"idle_resynth_{uuid.uuid4().hex[:8]}.wav"
            write_pcm16(dest, out)
            uniq = len(set(seq))
            return {"path": str(dest), "cycles": len(seq), "dur": round(len(out) / SR, 2),
                    "granules_used": uniq, "granules_source": n, "metrics": wav_metrics(dest)}
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(400, f"idle samenstellen mislukt ({type(e).__name__}): {e}")

    # ---------------------------------------------------------- freesound
    @app.get("/api/freesound/status")
    def fs_status():
        k = fsmod.api_key()
        return {"has_key": bool(k), "key_len": len(k) if k else 0}

    @app.get("/api/freesound/search")
    def fs_search(q: str, min_dur: int = 3, max_dur: int = 300, pages: int = 1):
        k = fsmod.api_key()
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
        k = fsmod.api_key()
        if not k:
            raise HTTPException(400, "FREESOUND_API_KEY ontbreekt")
        if not body.get("preview") or not body.get("id"):
            raise HTTPException(400, "preview/id ontbreekt")
        # id wordt een bestandsnaam en de API-sleutel gaat mee in de request: alleen een getal en een Freesound-url
        try:
            body["id"] = int(body["id"])
        except (TypeError, ValueError):
            raise HTTPException(400, "ongeldige Freesound-id")
        from urllib.parse import urlparse
        u = urlparse(str(body["preview"]))
        host = (u.hostname or "").lower()
        if u.scheme != "https" or not (host == "freesound.org" or host.endswith(".freesound.org")):
            raise HTTPException(400, "preview-link moet een https-link van freesound.org zijn")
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

    # ---------------------------------------------------------- YouTube (zoeken + audio als WAV)
    def _yt():
        try:
            import yt_dlp
            return yt_dlp
        except ImportError:
            raise HTTPException(501, "yt-dlp is niet geïnstalleerd in de container. Voeg 'yt-dlp' toe aan requirements.txt "
                                     "en bouw opnieuw (docker compose up -d --build).")

    # tijdslimieten (s) voor zoeken, downloaden en per netwerkverbinding; aan te passen met MODLAB_YT_SEARCH_S enz.
    YT_SEARCH_S, YT_FETCH_S, YT_SOCKET_S = (int(os.environ.get(f"MODLAB_YT_{k}_S", d))
                                           for k, d in (("SEARCH", 60), ("FETCH", 240), ("SOCKET", 30)))

    def with_deadline(fn, seconds, what):
        """Voer fn uit met een harde tijdslimiet: YouTube/yt-dlp kan blijven hangen (trage verbinding, captcha)."""
        import concurrent.futures as cf
        ex = cf.ThreadPoolExecutor(max_workers=1)
        fut = ex.submit(fn)
        try:
            return fut.result(timeout=seconds)
        except cf.TimeoutError:
            raise HTTPException(504, f"{what} duurde langer dan {seconds} s en is afgebroken. Controleer de "
                                     "internetverbinding van de server of probeer het zo nog eens.")
        finally:
            ex.shutdown(wait=False)  # de achtergrondpoging stopt zelf door socket_timeout

    @app.get("/api/youtube/search")
    def yt_search(q: str, n: int = 10):
        ydl_mod = _yt()
        q = q.strip()
        if not q:
            raise HTTPException(400, "Vul een zoekopdracht in.")
        opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True,
                "socket_timeout": YT_SOCKET_S}

        def run():
            with ydl_mod.YoutubeDL(opts) as ydl:
                return ydl.extract_info(f"ytsearch{max(1, min(n, 20))}:{q}", download=False)
        try:
            info = with_deadline(run, YT_SEARCH_S, "YouTube zoeken")
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(502, f"YouTube zoeken mislukt: {type(e).__name__}: {str(e)[:200]}")
        out = []
        for e in (info or {}).get("entries") or []:
            vid = e.get("id") or ""
            if not re.fullmatch(r"[\w-]{11}", vid):
                continue
            out.append({"id": vid, "title": e.get("title"), "channel": e.get("channel") or e.get("uploader"),
                        "dur": e.get("duration"), "url": f"https://www.youtube.com/watch?v={vid}"})
        return {"query": q, "count": len(out), "results": out}

    @app.post("/api/youtube/fetch")
    def yt_fetch(body: dict):
        """Download de audio van één video en zet hem om naar mono 48 kHz WAV (zoals Freesound-previews)."""
        ydl_mod = _yt()
        vid = str(body.get("id") or "")
        if body.get("url"):
            m = re.match(r"^https?://(?:www\.|m\.|music\.)?(?:youtube\.com/(?:watch\?(?:[^#]*&)?v=|shorts/|embed/|live/)|youtu\.be/)([\w-]{11})(?![\w-])",
                         str(body["url"]).strip())
            if not m:
                raise HTTPException(400, "Dit is geen geldige YouTube-link (watch, shorts, youtu.be).")
            vid = m.group(1)
        if not re.fullmatch(r"[\w-]{11}", vid):
            raise HTTPException(400, "Ongeldige video-id.")
        max_min = 30
        tmp = C.UPLOAD / "youtube"; tmp.mkdir(parents=True, exist_ok=True)
        opts = {"quiet": True, "no_warnings": True, "format": "bestaudio/best", "noplaylist": True,
                "socket_timeout": YT_SOCKET_S,
                "outtmpl": str(tmp / f"yt{vid}.%(ext)s"), "match_filter": ydl_mod.utils.match_filter_func(f"duration <= {max_min * 60}")}

        def run():
            for attempt in range(3):  # YouTube geeft soms een tijdelijke 403 op de audiostream: opnieuw lukt meestal
                try:
                    with ydl_mod.YoutubeDL(opts) as ydl:
                        inf = ydl.extract_info(f"https://www.youtube.com/watch?v={vid}", download=True)
                        return inf, (ydl.prepare_filename(inf) if inf else None)
                except Exception as e:
                    if attempt == 2 or "403" not in str(e):
                        raise
                    time.sleep(1.5 * (attempt + 1))
        try:
            info, src = with_deadline(run, YT_FETCH_S, "YouTube downloaden")
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(502, f"YouTube downloaden mislukt: {type(e).__name__}: {str(e)[:200]}")
        if not src or not Path(src).is_file():
            raise HTTPException(400, f"Niet gedownload (video langer dan {max_min} min of niet beschikbaar).")
        out = C.UPLOAD / f"yt{vid}.wav"
        try:
            r = subprocess.run(["ffmpeg", "-y", "-i", src, "-vn", "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", str(out)],
                               capture_output=True, text=True, timeout=180)
        except subprocess.TimeoutExpired:
            raise HTTPException(504, "Omzetten naar WAV duurde langer dan 180 s en is afgebroken.")
        finally:
            try:
                Path(src).unlink()
            except OSError:
                pass
        if r.returncode:
            raise HTTPException(400, r.stderr[-600:])
        return {"path": str(out), "title": (info or {}).get("title"), "url": f"https://www.youtube.com/watch?v={vid}",
                "channel": (info or {}).get("channel") or (info or {}).get("uploader"), "metrics": wav_metrics(out)}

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
            g = buildsrc.guide_cfg(s.get("guide"))
            if g:
                chan[role]["guide"] = g  # dezelfde curve als in stap 03: cycli knippen langs die curve
            try:
                ex = buildsrc.extra_sweeps(s.get("extra"), cfg, role.lower(), C.safe_path)
            except ValueError as e:
                raise HTTPException(400, f"{role}: {e}")
            if ex:
                chan[role]["extra_sweeps"] = ex
        if srcs.get("Idle") and srcs["Idle"].get("path"):
            s = srcs["Idle"]
            shutil.copyfile(C.safe_path(s["path"]), cfg / "idle.wav")
            try:
                igain = float(s.get("gain") or 2.0)
            except (TypeError, ValueError):
                raise HTTPException(400, "Ongeldige idle-versterking")
            if not 0.25 <= igain <= 8:
                raise HTTPException(400, "Idle-versterking moet tussen 0,25 en 8 liggen")
            chan["Idle"] = {"file": "idle.wav", "rpm": int(s.get("rpm") or 850),
                            "cycles": int(s.get("cycles") or 32), "gain": igain}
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

    # game-koppeling (SMB/lokaal), autolijst en installeren in de game
    try:
        from plugins import fh6_cars
        fh6_cars.register(app, C, carindex, fsmod)
    except Exception as e:  # de audio-tool werkt ook zonder game-koppeling
        print(f"[fh6_audio] fh6_cars niet geladen: {type(e).__name__}: {e}")
