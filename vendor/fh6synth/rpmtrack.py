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


# =============================================================================== versie 2: lijnenmodel
# Waarom een tweede tracker. De oude volgt de vorm van de curve goed, maar kiest de schaal achteraf op basis van
# het laagste toerental. Zonder stationair in de opname, of als het laagste stuk geen stationair is, zit hij er
# dan 1-3 octaven naast (meting op RST-sweeps met exact bekend toerental: 77 % van de tijd een octaaffout).
#
# curve2 kijkt naar de lijnen in het spectrum. Een viertakt met N cilinders geeft sterke lijnen op veelvouden
# van de ontstekingsfrequentie (N x toerental / 120 Hz) en zwakkere op veelvouden van de cyclusfrequentie
# (toerental / 120 Hz), met daartussen dalen. Per frame wordt voor elk toerental gemeten hoe goed dat patroon
# past (lijnen hoog, tussenposities laag). Het patroon ligt vast in absolute zin: bij de helft of het dubbele
# van het echte toerental valt een deel van de tanden in dalen. Daarna kiest Viterbi een vloeiend pad, met
# ruimte voor snelle toerentalsprongen (gas geven in vrij: ~5x per seconde).
from scipy.signal import resample_poly, butter as _butter, sosfiltfilt as _sosfiltfilt  # noqa: E402

FS2 = 16000
HOP2 = 320                 # 20 ms
F_LO, F_HI = 20.0, 5000.0
BPO = 96                   # bins per octaaf, voor spectrum en toerentalrooster (0,72 % per bin)
DEFAULT_MAX = {"petrol": 9000, "diesel": 5500, "highrev": 12000}
SCALES = (0.5, 2.0, 1 / 3, 3.0, 0.25, 4.0)


def _prep16(x):
    y = resample_poly(np.asarray(x, dtype=float), 1, 3)
    y = _sosfiltfilt(_butter(2, 18.0, btype="high", fs=FS2, output="sos"), y)
    return y / (np.std(y) + 1e-9)


def order_salience(y, cyl, r_lo, r_hi, B=5.0, hop_s=0.02, H=6, Af=1.0, Dm=0.5, Bn=0.3, P=0.5, low_gap=6.0,
                   clip=(-15.0, 30.0), local_floor=True, rate=None):
    """Past-score per frame en toerental, berekend in het ordedomein.

    Het toerentalrooster wordt in banden van een halve octaaf verdeeld. Per band wordt het signaal herbemonsterd
    naar een samplerate die evenredig is met het toerental van de band, en wordt een venster van B motorcycli
    genomen. Zo is de resolutie overal 1/B orde: een lijn en de positie halverwege twee lijnen zijn bij elke
    frequentie even goed te onderscheiden (bij een vast venster in Hz lukt dat alleen bij lage tonen).

    Score per toerental r, met j in eenheden van de cyclusfrequentie r/120 (alles in dB boven de mediaan):
      + Af x gewogen gemiddelde op de ontstekingslijnen j = N*h (h = 1..H, gewicht 1/sqrt(h));
      - Dm x gemiddelde halverwege twee cycluslijnen (j + 0,5, tot 2N): daar hoort een dal te liggen;
      + Bn x gemiddelde op de overige lijnen j = 3..2N (halve ordes; bij V8/V12 sterk, bij lijnmotoren zwak);
      - P x hoeveel de lijnen j = 1, 2 (orde 0,5 en 1) minder dan low_gap dB onder de sterkste lijn blijven.
    Is j = 1 de sterkste lijn, dan is de schaal meestal N keer te hoog (ontsteking aangezien voor de cyclus).

    rate (optioneel, 1/s per frame): hoe snel het toerental daar verandert (d ln rpm / dt, bv. uit een eerste
    ronde). Elk venster wordt dan zo herbemonsterd dat het toerental erin constant wordt ("dechirp"), zodat de
    lijnen ook tijdens snel optrekken of terugvallen scherp blijven. Een snelheid is schaalvrij: ook als de
    eerste ronde een octaaf naast zat, klopt de snelheid."""
    from fractions import Fraction
    N = max(1, int(cyl))
    J = max(N * H, 2 * N + 2)
    n = len(y)
    nfr = max(1, int(n / FS2 / hop_s) + 1)
    times = np.arange(nfr) * hop_s
    M = int(np.ceil(BPO * np.log2(r_hi / r_lo))) + 1
    rpm = r_lo * 2.0 ** (np.arange(M) / BPO)
    S = np.zeros((nfr, M), np.float32)
    band = BPO // 2
    fire_j = N * np.arange(1, H + 1)
    fire_w = 1.0 / np.sqrt(np.arange(1, H + 1))
    other_j = np.array([j for j in range(3, 2 * N + 1) if j % N])
    mid_j = np.arange(0, 2 * N + 1) + 0.5
    low_j = np.array([j for j in (1, 2) if j < N])
    hi_j = np.array([j for j in range(3, 2 * N + 1)]) if N > 2 else np.array([N])
    for m_a in range(0, M, band):
        m_b = min(M, m_a + band)
        rb = rpm[m_a:m_b]
        fc_c = float(np.sqrt(rb[0] * rb[-1])) / 120.0
        f_need = min((J + 1) * rb[-1] / 120.0 * 1.05, FS2 * 0.45)
        ratio = Fraction(min(1.0, 2.5 * f_need / FS2)).limit_denominator(64)
        if ratio <= 0:
            ratio = Fraction(1, 64)
        sr_b = FS2 * ratio.numerator / ratio.denominator
        yb = resample_poly(y, ratio.numerator, ratio.denominator) if ratio != 1 else y
        W = int(max(64, B * sr_b / fc_c))
        nfft = 1 << int(np.ceil(np.log2(2 * W)))
        yp = np.pad(yb, (W // 2, W))
        win = np.hanning(W)
        cen = np.minimum((times * sr_b).astype(int), len(yb) - 1)
        view = np.lib.stride_tricks.sliding_window_view(yp, W)
        fcs = rb / 120.0
        bpo_w = max(9, int(4 * fc_c * nfft / sr_b) | 1)  # ~4 ordes in bins
        k_lo = int(0.5 * fcs[0] * nfft / sr_b)
        k_hi = int(min((J + 1) * fcs[-1], sr_b / 2 * 0.98) * nfft / sr_b)
        lim = nfft / 2 - 2

        def positions(jj):
            pos = np.asarray(jj, float)[None, :] * fcs[:, None] * nfft / sr_b
            return pos, pos < lim

        P_f, V_f = positions(fire_j)
        P_o, V_o = positions(other_j) if len(other_j) else (None, None)
        P_m, V_m = positions(mid_j)
        P_l, V_l = positions(low_j) if len(low_j) else (None, None)
        P_h, V_h = positions(hi_j)
        kk = np.arange(W) - W // 2
        for s0 in range(0, nfr, 512):
            fr_idx = cen[s0:s0 + 512]
            if rate is None:
                frames = view[fr_idx]
            else:
                rho = np.clip(np.asarray(rate[s0:s0 + 512], float), -1.6 * sr_b / W, 1.6 * sr_b / W)[:, None]
                with np.errstate(divide="ignore", invalid="ignore"):
                    tau = np.where(np.abs(rho) > 1e-6, np.log1p(rho * kk[None, :] / sr_b) / np.where(np.abs(rho) > 1e-6, rho, 1.0),
                                   kk[None, :] / sr_b)
                pos = np.clip(fr_idx[:, None] + W // 2 + tau * sr_b, 0, len(yp) - 2)
                i0 = np.floor(pos).astype(int)
                fr_ = pos - i0
                frames = yp[i0] * (1 - fr_) + yp[i0 + 1] * fr_
            X = 20 * np.log10(np.abs(np.fft.rfft(frames * win, nfft, axis=1)) + 1e-6)
            if local_floor:
                # vloer per positie: gemiddelde over ~4 ordes rond die positie, zodat een stuk met wind of
                # ruis (lage tonen) alleen zichzelf vlakker maakt en de lijnen elders niet wegdrukt
                Xw = np.clip(X - uniform_filter1d(X, bpo_w, axis=1, mode="nearest"), clip[0], clip[1])
            else:
                med = np.median(X[:, k_lo:max(k_lo + 8, k_hi)], axis=1, keepdims=True)
                Xw = np.clip(X - med, clip[0], clip[1])

            def gather(pos, valid):
                p = np.where(valid, pos, 0.0)
                i0 = np.floor(p).astype(int)
                f = p - i0
                v = Xw[:, i0] * (1 - f) + Xw[:, i0 + 1] * f
                return np.where(valid[None], v, np.nan)

            fv = gather(P_f, V_f)
            wv = np.where(np.isnan(fv), 0.0, fire_w[None, None, :])
            sc = Af * np.nansum(np.nan_to_num(fv) * wv, axis=2) / np.maximum(wv.sum(axis=2), 1e-6)
            sc = sc - Dm * np.nanmean(gather(P_m, V_m), axis=2)
            if P_o is not None:
                sc = sc + Bn * np.nanmean(gather(P_o, V_o), axis=2)
            if P_l is not None:
                gap = np.nanmax(gather(P_l, V_l), axis=2) - np.nanmax(gather(P_h, V_h), axis=2)
                sc = sc - P * np.maximum(0.0, np.nan_to_num(gap, nan=-99.0) + low_gap)
            S[s0:s0 + 512, m_a:m_b] = np.nan_to_num(sc, nan=0.0)
    return times, rpm, S


def _viterbi2(E, dmax, cost):
    T, M = E.shape
    d = np.arange(-dmax, dmax + 1)
    pen = cost * (d / dmax) ** 2
    back = np.zeros((T, M), np.int16)
    prev = E[0].astype(np.float64)
    pad = np.full(M + 2 * dmax, -1e18)
    rows = np.arange(M)
    for t in range(1, T):
        pad[dmax:dmax + M] = prev
        cand = np.lib.stride_tricks.sliding_window_view(pad, 2 * dmax + 1) - pen[None, :]
        k = np.argmax(cand, axis=1)
        back[t] = k - dmax
        prev = cand[rows, k] + E[t]
    path = np.zeros(T, dtype=int)
    path[-1] = int(np.argmax(prev))
    for t in range(T - 1, 0, -1):
        path[t - 1] = path[t] + back[t, path[t]]
    return path


def curve2(x, cyl, engine="petrol", rpm_max=None, octave="auto", max_rate=7.0, move_cost=3.0, prior_w=1.5,
           hop_s=0.02, dechirp=True, return_debug=False, **sal_kw):
    """Toerentalcurve volgens het lijnenmodel (zie order_salience). Zelfde uitvoer als curve() plus 'conf'
    (0..1 per punt), 'alternatives' (hoe goed dezelfde curve x factor zou passen) en 'margin' (dB)."""
    rpm_max = int(rpm_max or DEFAULT_MAX.get(engine, 9000))
    rpm_max = max(2000, min(rpm_max, 16000))
    idle_lo, idle_hi = ENGINE_TYPES.get(engine, ENGINE_TYPES["petrol"])["idle"]
    y = _prep16(x)
    if len(y) < FS2 * 0.5:
        raise ValueError("opname te kort voor analyse (minstens 0,5 s nodig)")
    r_lo, r_hi = max(200.0, idle_lo * 0.6), rpm_max * 1.12
    g_lo, g_hi = r_lo / 2.05, r_hi * 2.05  # ruimer rooster om x2 en /2 te kunnen beoordelen
    def track_once(rate):
        t, grid, S = order_salience(y, cyl, g_lo, g_hi, hop_s=hop_s, rate=rate, **sal_kw)
        a = int(np.searchsorted(grid, r_lo))
        b = int(np.searchsorted(grid, r_hi))
        med = np.median(S[:, a:b], axis=1, keepdims=True)
        lr = np.log(grid[a:b])
        prior = prior_w * (np.maximum(0, np.log(idle_lo * 0.8) - lr) + np.maximum(0, lr - np.log(rpm_max * 1.02))) / np.log(2)
        dmax = max(1, int(np.ceil(max_rate * hop_s / (np.log(2) / BPO))))
        pi = _viterbi2(S[:, a:b] - med - prior[None, :], dmax, move_cost) + a
        return t, grid, S, a, b, med, pi

    t, grid, S, a, b, med, pi = track_once(None)
    if dechirp:
        from scipy.ndimage import median_filter
        lg = np.log(g_lo) + pi * np.log(2) / BPO
        lg = uniform_filter1d(median_filter(lg, size=max(3, int(0.15 / hop_s) | 1), mode="nearest"),
                              max(1, int(0.2 / hop_s)), mode="nearest")
        rate = np.clip(np.gradient(lg, t), -6.0, 6.0)
        t, grid, S, a, b, med, pi = track_once(rate)
    T = len(t)
    rows = np.arange(T)
    pc = np.clip(pi, 1, S.shape[1] - 2)
    s0, s1, s2 = S[rows, pc - 1], S[rows, pc], S[rows, pc + 1]
    den = s0 - 2 * s1 + s2
    off = np.where(np.abs(den) > 1e-9, 0.5 * (s0 - s2) / np.where(np.abs(den) > 1e-9, den, 1.0), 0.0)
    rpms = g_lo * 2.0 ** ((pc + np.clip(off, -0.5, 0.5)) / BPO)
    # zekerheid per punt: score boven het mediaan van het frame, en alleen waar geluid is
    n = len(y)
    env = np.sqrt(uniform_filter1d(y * y, int(0.04 * FS2), mode="nearest"))[np.minimum((t * FS2).astype(int), n - 1)]
    lvl = 20 * np.log10(env + 1e-6)
    contrast = S[rows, pc] - med[:, 0]
    conf = np.clip(contrast / 6.0, 0, 1) * (lvl > np.percentile(lvl, 95) - 45)
    # andere schalen: hoe goed past dezelfde curve x factor (gemiddeld over de zekere punten)
    w = conf + 1e-3
    alts = []
    for f in SCALES:
        q = pc + BPO * np.log2(f)
        ok = (q >= 0) & (q <= S.shape[1] - 1)
        if ok.mean() < 0.9:
            continue
        qi = np.clip(np.round(q).astype(int), 0, S.shape[1] - 1)
        v = S[rows, qi] - med[:, 0]
        alts.append({"factor": round(f, 3), "score": round(float(np.sum((v - contrast) * w * ok) / np.sum(w * ok)), 2),
                     "rpm_min": round(float(np.percentile(rpms, 3) * f)), "rpm_max": round(float(np.percentile(rpms, 99) * f))})
    alts.sort(key=lambda d: -d["score"])
    best_alt = alts[0] if alts else None
    margin = -best_alt["score"] if best_alt else 9.9
    k = 0
    if octave not in (None, "", "auto"):
        k = int(octave)
        rpms = rpms * 2.0 ** k
        sure, note = "handmatig", "schaal handmatig gekozen"
    elif margin >= 1.5:
        sure = "zeker"
        note = f"lijnenpatroon van {int(cyl)} cilinders past duidelijk het best (marge {margin:.1f} dB)"
    else:
        sure = "onzeker"
        f = best_alt["factor"]
        inside = best_alt["rpm_max"] <= rpm_max * 1.05 and best_alt["rpm_min"] >= idle_lo * 0.7
        note = (f"lijnenpatroon past bijna even goed bij x{f:g} ({best_alt['rpm_min']}-{best_alt['rpm_max']} rpm"
                + ("" if inside else ", buiten het toerentalbereik") + "); controleer cilinders, motortype en max. toerental")
    out = {"times": t, "rpms": rpms, "octave": k, "octave_confidence": sure, "octave_note": note,
           "conf": conf, "alternatives": alts, "margin": round(float(margin), 2), "level_db": lvl}
    if return_debug:
        out.update({"grid": grid, "S": S, "path_bins": pc, "search": (a, b)})
    return out


def _runs(mask, t, gap):
    """Aaneengesloten stukken waar mask waar is; gaten korter dan `gap` s worden overbrugd."""
    idx = np.nonzero(mask)[0]
    if not len(idx):
        return []
    dt = float(np.median(np.diff(t))) if len(t) > 1 else 0.02
    cut = np.nonzero(np.diff(idx) > max(1, int(round(gap / dt))))[0] + 1
    return [b for b in np.split(idx, cut) if len(b)]


def detect_regions2(times, rpms, conf=None, level_db=None, engine="petrol", max_list=5):
    """Idle / Acc / Dec uit een curve van curve2, met de zekerheid per punt.

    Idle: het langste vlakke stuk (>= 0,8 s) onderaan het toerentalbereik dat bij het motortype past.
    Acc / Dec: stukken waarin het toerental duidelijk stijgt of daalt (korte haperingen tot 0,15 s overbrugd).
    Van alle kandidaten wint het stuk met het grootste toerentalbereik dat ook lang genoeg duurt: een rustige
    sweep van 1500 naar 6500 rpm levert veel meer bruikbare cycli op dan een tik op het gas in 0,4 s.
    Naast de beste staan alle kandidaten in acc_all / dec_all (meest bruikbaar eerst)."""
    t = np.asarray(times, dtype=float)
    r = np.asarray(rpms, dtype=float)
    out = {"idle": None, "acc": None, "dec": None, "acc_all": [], "dec_all": []}
    if len(t) < 10:
        return out
    c = np.ones_like(r) if conf is None else np.asarray(conf, dtype=float)
    dt = float(np.median(np.diff(t))) or 0.02
    from scipy.ndimage import median_filter
    lr = uniform_filter1d(median_filter(np.log(np.maximum(r, 1.0)), size=max(3, int(0.1 / dt) | 1), mode="nearest"),
                          max(1, int(0.1 / dt)), mode="nearest")
    rate = np.gradient(lr, t)
    rate = uniform_filter1d(rate, max(1, int(0.15 / dt)), mode="nearest")
    good = c > 0.15
    if good.sum() < 10:
        good = np.ones_like(good)
    lo_ref = float(np.percentile(r[good], 5))
    idle_lo, idle_hi = ENGINE_TYPES.get(engine, ENGINE_TYPES["petrol"])["idle"]

    def info(b, kind):
        e = max(1, int(0.2 / dt))
        d = {"start": round(float(t[b[0]]), 2), "end": round(float(t[b[-1]]), 2)}
        if kind == "idle":
            d["rpm"] = round(float(np.median(r[b])))
        else:
            d["rpm_start"] = round(float(np.median(r[b[:e]])))
            d["rpm_end"] = round(float(np.median(r[b[-e:]])))
        d["conf"] = round(float(np.mean(c[b])), 2)
        return d

    # idle
    flat = (np.abs(rate) < 0.08) & good & (r <= max(lo_ref * 1.3, idle_lo)) & (r <= idle_hi * 1.5)
    cands = [b for b in _runs(flat, t, 0.2) if t[b[-1]] - t[b[0]] >= 0.8]
    if cands:
        b = max(cands, key=lambda b: (t[b[-1]] - t[b[0]]) * (1.0 / (1.0 + np.std(np.log(r[b])) * 20)))
        out["idle"] = info(b, "idle")

    def sweeps(mask, kind):
        res = []
        for b in _runs(mask & good, t, 0.15):
            dur = float(t[b[-1]] - t[b[0]])
            span = abs(float(lr[b[-1]] - lr[b[0]]))
            if dur < 0.35 or span < np.log(1.4):
                continue
            score = span * np.sqrt(min(dur, 8.0)) * float(np.mean(c[b]))
            res.append((score, info(b, kind)))
        res.sort(key=lambda p: -p[0])
        return [d for _, d in res[:max_list]]

    out["acc_all"] = sweeps(rate > 0.12, "acc")
    out["dec_all"] = sweeps(rate < -0.12, "dec")
    out["acc"] = out["acc_all"][0] if out["acc_all"] else None
    out["dec"] = out["dec_all"][0] if out["dec_all"] else None
    return out
