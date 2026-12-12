"""Toerentalcurve van een opname, zonder dat je het toerental vooraf hoeft te weten.

Waarom dit apart staat van analysis.rpm_curve (dat blijft ongewijzigd voor de build):
  * De vorm van de curve is met autocorrelatie goed te volgen, maar de *absolute schaal* is bij blind volgen
    een octaaf onbepaald: een cyclus (720 graden) en een halve cyclus klinken bij gelijke cilinders bijna
    hetzelfde. Daarom wordt de curve eerst vrij gevolgd en daarna wordt de octaaf apart gekozen op basis van
    wat bij het motortype past (idle-bereik, maximaal toerental). Geen vaste startprior meer: die zette
    uitgeknipte stukken (bv. een Dec die op 4500 rpm begint) de eerste seconden op ~1000 rpm.
  * Curve (stap 03) en segment-analyse gebruiken dezelfde curve, dus dezelfde getallen.
"""
import math

import numpy as np
from scipy.ndimage import uniform_filter1d

import analysis as an

SR = an.SR
K = an.K

# idle-bereik (rpm) per motortype; het maximum komt uit het veld 'Max RPM analyse'
ENGINE_TYPES = {
    "petrol": {"label": "Benzine", "idle": (500, 1300)},
    "diesel": {"label": "Diesel", "idle": (450, 1000)},
    "highrev": {"label": "Hoogtoerig / race", "idle": (700, 1800)},
}
OCTAVES = (-2, -1, 0, 1, 2)


def track(x, cyl, rpm_lo=300.0, rpm_hi=16000.0, hop_sec=0.05, nbins=420, hp=801, fire_w=0.5, max_rate=2.5, oc=0.0, move_cost=0.06):
    """Vrij gevolgde curve: (tijden in s, toerental dat tot een octaaf na klopt)."""
    y = an._prep(x)
    dur = len(y) / SR
    hop_sec = max(hop_sec, dur / 1500.0)
    Pmin, Pmax = K / rpm_hi, K / rpm_lo
    lags = np.exp(np.linspace(np.log(Pmin), np.log(Pmax), nbins))
    win = int(Pmax * 2.2)
    nfft = 1 << int(np.ceil(np.log2(2 * win)))
    hop = int(hop_sec * SR)
    centers = np.arange(win // 2, len(y) - win // 2, hop)
    if len(centers) < 3:
        raise ValueError(f"opname te kort voor analyse (minstens {2 * win / SR:.1f} s nodig)")
    w = np.hanning(win)
    norm = np.maximum(1e-3, 1 - np.arange(win) / win)
    li = np.floor(lags).astype(int)
    fr = lags - li
    div = max(1.0, cyl / 2.0)
    fl = lags / div
    fi = np.floor(fl).astype(int)
    ff = fl - fi
    S = np.zeros((len(centers), nbins))
    for i, c in enumerate(centers):
        seg = y[c - win // 2:c - win // 2 + win] * w
        F = np.fft.rfft(seg, nfft)
        ac = np.fft.irfft(F * np.conj(F))[:win]
        ac = ac / (ac[0] + 1e-9)
        ac = np.maximum(ac - uniform_filter1d(ac, hp, mode="nearest"), 0.0) / norm  # alleen echte pieken
        base = ac[li] * (1 - fr) + ac[li + 1] * fr
        S[i] = (1 - fire_w) * base + fire_w * (ac[fi] * (1 - ff) + ac[fi + 1] * ff)
    if oc:
        S = S - oc * np.log2(lags / Pmin)  # kleine bonus voor de korste periode: houdt één octaaf door de hele opname
    step = np.log(Pmax / Pmin) / (nbins - 1)
    k = max(1, int(np.ceil(max_rate * hop_sec / step)))
    pen = move_cost * (np.arange(-k, k + 1) ** 2) / k ** 2
    D = S[0].copy()
    back = np.zeros((len(centers), nbins), dtype=np.int32)
    idx = np.arange(nbins)
    for i in range(1, len(centers)):
        best = np.full(nbins, -np.inf)
        arg = np.zeros(nbins, dtype=np.int32)
        for j, d in enumerate(range(-k, k + 1)):
            src = np.roll(D, d) - pen[j]
            if d > 0:
                src[:d] = -np.inf
            elif d < 0:
                src[d:] = -np.inf
            better = src > best
            best[better] = src[better]
            arg[better] = (idx - d)[better]
        D = best + S[i]
        back[i] = arg
    path = np.zeros(len(centers), dtype=np.int32)
    path[-1] = int(np.argmax(D))
    for i in range(len(centers) - 1, 0, -1):
        path[i - 1] = back[i, path[i]]
    return centers / SR, K / lags[path]


def resolve_octave(rpm, engine="petrol", rpm_max=12000):
    """Kies de octaaf-factor 2**k waarmee de gevolgde curve bij het motortype past.

    Geeft (k, zekerheid, uitleg). zekerheid: 'idle' (stationair past in het idle-bereik), 'max' (alleen het
    maximum bepaalt de keuze, dus controleer het) of 'onbekend'."""
    rpm = np.asarray(rpm, dtype=float)
    lo, hi = ENGINE_TYPES.get(engine, ENGINE_TYPES["petrol"])["idle"]
    mid = math.sqrt(lo * hi)
    p5, p99 = float(np.percentile(rpm, 5)), float(np.percentile(rpm, 99))
    valid = [k for k in OCTAVES if p99 * 2.0 ** k <= rpm_max * 1.05 and p5 * 2.0 ** k >= 300]
    if not valid:
        return 0, "onbekend", "geen schaal past binnen 300 rpm en het ingestelde maximum; controleer 'Max RPM analyse'"
    fits = [k for k in valid if lo * 0.8 <= p5 * 2.0 ** k <= hi * 1.25]
    if len(fits) >= 1:
        k = min(fits, key=lambda k: (abs(math.log(p5 * 2.0 ** k / mid)), abs(k)))
        return k, "idle", f"laagste toerental ~{p5 * 2.0 ** k:.0f} rpm past bij stationair van dit motortype"
    # geen idle in de opname (of onbekend motortype): neem de hoogste schaal die onder het maximum blijft niet blind;
    # kies de schaal waarvan het laagste toerental het dichtst bij een normaal idle ligt
    k = min(valid, key=lambda k: (abs(math.log(p5 * 2.0 ** k / mid)), abs(k)))
    return k, "max", "geen stationair herkend; schaal gekozen op basis van het maximumtoerental, controleer het"


def despike(rpms, win=11, tol=0.25):
    """Haal losse pieken uit een RPM-curve (bv. een enkel meetpunt op 25000 rpm): elk punt dat meer dan
    `tol` afwijkt van de lopende mediaan (venster `win`) wordt door die mediaan vervangen.
    Echte, snelle toerentalstijgingen blijven behouden omdat de mediaan die volgt."""
    from scipy.ndimage import median_filter
    r = np.asarray(rpms, float)
    if r.size < 3:
        return r
    m = median_filter(r, size=min(win, r.size | 1), mode="nearest")
    bad = np.abs(r - m) > tol * np.maximum(m, 1.0)
    return np.where(bad, m, r)


def curve(x, cyl, engine="petrol", rpm_max=12000, octave="auto", **track_kw):
    """Volledige curve met octaaf-correctie. octave: 'auto' of een geheel getal (-2..2)."""
    rpm_max = max(2000, min(int(rpm_max), 16000))
    t, raw = track(x, cyl, rpm_lo=300.0, rpm_hi=rpm_max * 2.1, **track_kw)  # ruimte voor een octaaf erboven
    raw = despike(raw)
    if octave in (None, "", "auto"):
        k, sure, note = resolve_octave(raw, engine, rpm_max)
    else:
        k, sure, note = int(octave), "handmatig", "schaal handmatig gekozen"
    return {"times": t, "rpms": raw * 2.0 ** k, "octave": int(k), "octave_confidence": sure, "octave_note": note}


def detect_regions(times, rpms):
    """Idle / Acc / Dec uit de curve. Drempels volgen het bereik van de opname (geen vaste 1200 rpm)."""
    t = np.asarray(times, dtype=float)
    r = np.asarray(rpms, dtype=float)
    if len(t) < 10:
        return {"idle": None, "acc": None, "dec": None}
    dt = float(np.median(np.diff(t))) or 0.05
    sm = uniform_filter1d(r, max(1, int(round(0.25 / dt))), mode="nearest")
    lr = np.log(np.maximum(sm, 1.0))
    rate = uniform_filter1d(np.gradient(lr, t), max(1, int(round(0.5 / dt))), mode="nearest")  # 1/s (log)
    lo, hi = float(np.percentile(sm, 3)), float(np.percentile(sm, 99))

    def blocks(mask, gap=0.3):
        idx = np.where(mask)[0]
        if not len(idx):
            return []
        cut = np.where(np.diff(idx) > max(1, int(gap / dt)))[0] + 1
        return [b for b in np.split(idx, cut) if len(b)]

    idle = None
    flat = (np.abs(rate) < 0.04) & (sm < lo * 1.3 + 50)
    for b in sorted(blocks(flat), key=len, reverse=True):
        if (t[b[-1]] - t[b[0]]) >= 0.5:
            idle = {"start": round(float(t[b[0]]), 2), "end": round(float(t[b[-1]]), 2),
                    "rpm": round(float(np.median(r[b])))}
        break

    def region(mask):
        bl = [b for b in blocks(mask) if (t[b[-1]] - t[b[0]]) >= 1.0]
        if not bl:
            return None
        b = max(bl, key=lambda b: abs(lr[b[-1]] - lr[b[0]]))
        e = max(1, int(0.3 / dt))
        return {"start": round(float(t[b[0]]), 2), "end": round(float(t[b[-1]]), 2),
                "rpm_start": round(float(np.median(r[b[:e]]))), "rpm_end": round(float(np.median(r[b[-e:]])))}

    big = hi > lo * 1.5
    return {"idle": idle, "acc": region(rate > 0.05) if big else None, "dec": region(rate < -0.05) if big else None}


def segment_rpm(times, rpms, start, end, edge=0.3):
    """Begin-, eind- en mediaantoerental van een tijdsstuk, uit dezelfde curve als stap 03."""
    t = np.asarray(times, dtype=float)
    r = np.asarray(rpms, dtype=float)
    a, b = float(start), float(end)
    m = (t >= a) & (t <= b)
    if m.sum() < 3:
        v = float(np.interp((a + b) / 2, t, r))
        return {"rpm_start": round(v), "rpm_end": round(v), "rpm_median": round(v), "points": int(m.sum())}
    ts, rs = t[m], r[m]
    e = max(1, int(round(len(ts) * min(0.15, edge / max(1e-6, (ts[-1] - ts[0]))))))
    return {"rpm_start": round(float(np.median(rs[:e]))), "rpm_end": round(float(np.median(rs[-e:]))),
            "rpm_median": round(float(np.median(rs))), "points": int(m.sum())}
