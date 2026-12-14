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
# handmatige schaalkeuze in de webinterface: machten van 2 ('-2'..'2', zoals vroeger) en 'x<factor>' voor 1/3, 2/3,
# 1,5 en 3 (een cyclus wordt soms voor 3 of 1,5 gehouden, bv. bij een I6 met sterke halve ontstekingsorde)
SCALE_CHOICES = (0.25, 1 / 3, 0.5, 2 / 3, 1.0, 1.5, 2.0, 3.0, 4.0)


def parse_scale(octave):
    """'auto'/'' -> None; '-2'..'2' -> 2**k; 'x3', 'x0.333', 'x1.5' -> die factor (afgerond op SCALE_CHOICES)."""
    if octave in (None, "", "auto"):
        return None
    o = str(octave).strip().lower()
    if o.startswith("x") or o.startswith("*"):
        f = float(o[1:].replace(",", "."))
    else:
        f = 2.0 ** int(float(o))
    if not 0.2 <= f <= 5.0:
        raise ValueError(f"RPM-schaal {octave} buiten bereik")
    near = min(SCALE_CHOICES, key=lambda c: abs(math.log(f / c)))
    return near if abs(math.log(f / near)) < 0.03 else f


def scale_label(f):
    return {0.25: "x1/4", 1 / 3: "x1/3", 0.5: "x1/2", 2 / 3: "x2/3"}.get(f, f"x{f:g}")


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
        f = 2.0 ** k
    else:
        f = parse_scale(octave)
        k, sure, note = str(octave), "handmatig", f"schaal handmatig gekozen ({scale_label(f)})"
    return {"times": t, "rpms": raw * f, "octave": k if isinstance(k, str) else int(k), "scale": f,
            "octave_confidence": sure, "octave_note": note}


def level_at(x, times, win=0.04):
    """Niveau (dB, RMS over `win` s) van opname x (48 kHz) op de gegeven tijdstippen."""
    x = np.asarray(x, dtype=float)
    if not len(x):
        return np.full(len(times), -120.0)
    env = np.sqrt(np.maximum(uniform_filter1d(x * x, max(1, int(win * SR)), mode="nearest"), 0.0))
    i = np.clip((np.asarray(times, dtype=float) * SR).astype(int), 0, len(x) - 1)
    return 20 * np.log10(env[i] + 1e-6)


def audible_mask(level_db, ok=None, below=30.0):
    """Punten waar de motor hoorbaar is: niveau hoogstens `below` dB onder het luide deel (p95). Een stille
    staart (einde van een video, motor uit, wegfading) telt zo niet als stationair."""
    if level_db is None:
        return None
    lv = np.asarray(level_db, dtype=float)
    ref = lv[ok] if ok is not None and np.any(ok) else lv
    if not len(ref):
        return None
    return lv >= float(np.percentile(ref, 95)) - below


def detect_regions(times, rpms, level_db=None, engine="petrol"):
    """Idle / Acc / Dec uit de curve. Drempels volgen het bereik van de opname (geen vaste 1200 rpm).

    level_db (optioneel, zie level_at): stille stukken tellen niet mee voor idle. Idle moet ook binnen het
    stationaire bereik van het motortype liggen (ondergrens 0,75 x het laagste idle), anders wint een stille
    staart onderaan de curve (bv. 339 rpm aan het einde van een video terwijl de motor op ~620 rpm draait)."""
    t = np.asarray(times, dtype=float)
    r = np.asarray(rpms, dtype=float)
    if len(t) < 10:
        return {"idle": None, "acc": None, "dec": None}
    dt = float(np.median(np.diff(t))) or 0.05
    sm = uniform_filter1d(r, max(1, int(round(0.25 / dt))), mode="nearest")
    lr = np.log(np.maximum(sm, 1.0))
    rate = uniform_filter1d(np.gradient(lr, t), max(1, int(round(0.5 / dt))), mode="nearest")  # 1/s (log)
    aud = audible_mask(level_db)
    if aud is None or aud.sum() < 10:
        aud = np.ones(len(t), dtype=bool)
    idle_lo, idle_hi = ENGINE_TYPES.get(engine, ENGINE_TYPES["petrol"])["idle"]
    lo, hi = float(np.percentile(sm[aud], 3)), float(np.percentile(sm[aud], 99))

    def blocks(mask, gap=0.3):
        idx = np.where(mask)[0]
        if not len(idx):
            return []
        cut = np.where(np.diff(idx) > max(1, int(gap / dt)))[0] + 1
        return [b for b in np.split(idx, cut) if len(b)]

    idle = None
    lo_i = max(lo, idle_lo * 0.75)
    flat = (np.abs(rate) < 0.04) & aud & (sm >= idle_lo * 0.75) & (sm < lo_i * 1.3 + 50) & (sm <= idle_hi * 1.5)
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
#
# Afstelling op 292 tests uit 25 RST-banken (echte motoren, toerental exact bekend; scenario's sweep/schakelen/
# terugval, storingen schoon/ruis/wind/telefoon): binnen 3 % van het echte toerental
#   oude curve()                                     15 %
#   curve2 Bn 0,6 / Dm 0,8, zonder dechirp, B 5      73 %
#   curve2 Bn 0,6 / Dm 0,8, dechirp 2, B 4           55 %  (beter bij snel gas geven, slechter op V8/V12)
#   curve2 Bn 1,0 / Dm 1,2, dechirp 2, B 4           78 %  (V8 76 %, V12 73 %, wind 60 %)
#   curve2 Bn 1,0 / Dm 1,2, dechirp 0, B 5           87 %  (octaaffout 12 %; korte tikken slechter)
#   idem + 1 verfijningsronde (refine, B 4, band)    86 %  <- standaard (wind 65 %; tikken met bankgrenzen 36 %
#                                                           tegen 37 % voor dechirp 2 / B 4)
# De resterende fouten zitten vooral te laag (x0,5 / x0,25) of zijn stukken van een curve die fout zitten.
from scipy.signal import resample_poly, butter as _butter, sosfilt as _sosfilt, sosfilt_zi as _sosfilt_zi  # noqa: E402
from scipy.signal import sosfiltfilt as _sosfiltfilt  # noqa: E402

FS2 = 16000
HOP2 = 320                 # 20 ms
F_LO, F_HI = 20.0, 5000.0
BPO = 96                   # bins per octaaf, voor spectrum en toerentalrooster (0,72 % per bin)
DEFAULT_MAX = {"petrol": 9000, "diesel": 5500, "highrev": 12000}
SCALES = (0.5, 2.0, 1 / 3, 3.0, 0.25, 4.0)
# Ronde 9 (1.9): lange opnames stuksgewijs. Herbemonsteren, heen-en-terugfilters, de lopende niveaumeting, de
# krukhoek en de Viterbi-invoer werken in blokken van BLOCK samples (of BLOCK_ROWS frames) in plaats van met
# tussenarrays ter grootte van de hele opname. Elke waarde krijgt dezelfde berekening als vroeger in één keer, dus
# dezelfde curve en score (tests/test_autoaudio_ronde9.py vergelijkt dat exact); alleen het piekgeheugen daalt.
BLOCK = 1 << 20
BLOCK_ROWS = 2048


def _tick(progress, frac):
    """Voortgang doorgeven (fractie 0..1); een fout in de voortgangsfunctie mag de analyse niet stoppen."""
    if progress is not None:
        try:
            progress(min(1.0, max(0.0, float(frac))))
        except Exception:
            pass


def _resample_blocks(x, up, down, dtype=None, out=None, block=None):
    """resample_poly(x, up, down) (standaardvenster, padtype constant) van een 1-D signaal, in stukken. Elk stuk begint
    op een veelvoud van down en krijgt aan beide kanten een marge die langer is dan het filter, zodat elke
    uitvoerwaarde exact dezelfde som krijgt als over het hele signaal. dtype: elk stuk eerst naar dit type (zoals
    resample_poly(np.asarray(x, dtype), ...), maar zonder kopie van de hele opname). out: buffer van de juiste lengte."""
    block = int(block or BLOCK)
    g = math.gcd(int(up), int(down))
    up, down = int(up) // g, int(down) // g
    x = np.asarray(x)
    n = len(x)

    def cvt(s):
        return np.asarray(s, dtype=dtype) if dtype is not None else s
    step = max(down, (block // down) * down)
    if up == down == 1 or n <= 2 * step:
        y = resample_poly(cvt(x), up, down)
        if out is None:
            return y
        out[...] = y
        return out
    n_out = -(-n * up // down)
    m = -(-(24 * max(up, down) + 8) // down) * down  # marge in invoersamples, veelvoud van down
    for s in range(0, n, step):
        a, b = max(0, s - m), min(n, s + step + m)
        seg = resample_poly(cvt(x[a:b]), up, down)
        k0 = s * up // down
        k1 = n_out if s + step >= n else (s + step) * up // down
        off = a * up // down
        if out is None:
            out = np.empty(n_out, seg.dtype)
        out[k0:k1] = seg[k0 - off:k1 - off]
    return out


def _sosfiltfilt_blocks(sos, x, inplace=False, block=None):
    """sosfiltfilt(sos, x) (padtype odd, standaard padlen) van een 1-D signaal, in stukken: heen en terug met de
    filtertoestand van stuk tot stuk (sosfilt rekent sample na sample, dus exact dezelfde uitkomst), met één
    uitvoerbuffer in plaats van ~4 kopieën van de hele opname. inplace=True: de uitkomst komt in x zelf (een eigen,
    schrijfbare float64-array)."""
    block = int(block or BLOCK)
    sos = np.atleast_2d(np.asarray(sos))
    x = np.asarray(x)
    n = len(x)
    n_sec = sos.shape[0]
    edge = 3 * (2 * n_sec + 1 - min(int((sos[:, 2] == 0).sum()), int((sos[:, 5] == 0).sum())))
    if x.ndim != 1 or n <= max(edge + 1, 2 * block):
        return _sosfiltfilt(sos, x)
    zi = _sosfilt_zi(sos)
    left = 2 * x[:1] - x[edge:0:-1]  # oneven voortzetting aan beide kanten, zoals sosfiltfilt
    right = 2 * x[-1:] - x[-2:-(edge + 2):-1]
    buf = x if inplace else np.empty(n, np.result_type(sos, x, zi))
    _, z = _sosfilt(sos, left, zi=zi * left[:1])
    for s in range(0, n, block):
        ys, z = _sosfilt(sos, x[s:s + block], zi=z)
        buf[s:s + block] = ys
    yr, z = _sosfilt(sos, right, zi=z)
    _, z = _sosfilt(sos, yr[::-1], zi=zi * yr[-1:])
    for e in range(n, 0, -block):
        s = max(0, e - block)
        yb, z = _sosfilt(sos, buf[s:e][::-1], zi=z)
        buf[s:e] = yb[::-1]
    return buf


def _sq_mean_at(y, size, idx, block=None):
    """uniform_filter1d(y * y, size, mode='nearest')[idx] zonder y * y en de filteruitvoer over de hele opname:
    dezelfde lopende som als scipy.ndimage (beginsom, dan + nieuw - oud per sample, delen bij de uitvoer), met
    cumsum in stukken en de som als overdracht. idx: oplopende sample-indexen."""
    block = int(block or BLOCK)
    y = np.asarray(y)
    n = len(y)
    s1 = size // 2
    idx = np.asarray(idx)

    def sq(lo, hi):
        v = y[np.clip(np.arange(lo, hi) - s1, 0, n - 1)]
        return v * v
    vals = np.empty(len(idx))
    run = np.cumsum(sq(0, size))[-1]
    for a in range(0, n, block):
        b = min(n, a + block)
        if a == 0:
            v = np.cumsum(np.concatenate(([run], sq(size, b - 1 + size) - sq(0, b - 1))))
        else:
            v = np.cumsum(np.concatenate(([run], sq(a - 1 + size, b - 1 + size) - sq(a - 1, b - 1))))[1:]
        run = v[-1]
        i0, i1 = np.searchsorted(idx, a), np.searchsorted(idx, b)
        vals[i0:i1] = v[idx[i0:i1] - a] / size
    return vals


def _prep16_raw(x):
    """48 kHz -> 16 kHz en hoogdoorlaat 18 Hz (heen en terug), in stukken; nog niet genormaliseerd."""
    y = _resample_blocks(x, 1, 3, dtype=float)
    return _sosfiltfilt_blocks(_butter(2, 18.0, btype="high", fs=FS2, output="sos"), y, inplace=True)


def _prep16_norm(y):
    """Normaliseren op de standaardafwijking, in place (zelfde waarden als y / (std + 1e-9))."""
    y /= (np.std(y) + 1e-9)
    return y


def _prep16(x):
    return _prep16_norm(_prep16_raw(x))


def order_salience(y, cyl, r_lo, r_hi, B=5.0, hop_s=0.02, H=6, Af=1.0, Dm=1.2, Bn=1.0, P=0.5, low_gap=6.0,
                   clip=(-15.0, 30.0), local_floor=True, rate=None, progress=None):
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
    eerste ronde een octaaf naast zat, klopt de snelheid.

    progress (optioneel): functie die na elk blok frames de fractie 0..1 van het werk krijgt (voortgangsbalk)."""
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
    n_steps = max(1, -(-M // band) * -(-nfr // 512))
    step = 0
    for m_a in range(0, M, band):
        m_b = min(M, m_a + band)
        rb = rpm[m_a:m_b]
        fc_c = float(np.sqrt(rb[0] * rb[-1])) / 120.0
        f_need = min((J + 1) * rb[-1] / 120.0 * 1.05, FS2 * 0.45)
        ratio = Fraction(min(1.0, 2.5 * f_need / FS2)).limit_denominator(64)
        if ratio <= 0:
            ratio = Fraction(1, 64)
        sr_b = FS2 * ratio.numerator / ratio.denominator
        W = int(max(64, B * sr_b / fc_c))
        nfft = 1 << int(np.ceil(np.log2(2 * W)))
        if ratio != 1:  # 1.9: in stukken herbemonsteren, meteen in de opgevulde buffer (geen losse kopie + np.pad)
            n_b = -(-n * ratio.numerator // ratio.denominator)
            yp = np.zeros(W // 2 + n_b + W, np.result_type(y.dtype, np.float32))
            _resample_blocks(y, ratio.numerator, ratio.denominator, out=yp[W // 2:W // 2 + n_b])
        else:
            n_b = n
            yp = np.pad(y, (W // 2, W))
        win = np.hanning(W)
        cen = np.minimum((times * sr_b).astype(int), n_b - 1)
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
            step += 1
            _tick(progress, step / n_steps)
        # 1.9: de buffer van deze band loslaten vóór de volgende wordt aangemaakt (de view hield hem anders vast:
        # bij de laatste banden 2 x ~115 MB tegelijk bij 15 min)
        del view, yp, frames
    return times, rpm, S


def _viterbi2(E, dmax, cost):
    return _viterbi2_rows(E.shape[0], E.shape[1], lambda i, j: E[i:j], dmax, cost)


def _viterbi2_rows(T, M, rows_of, dmax, cost, block=None):
    """Viterbi over T frames en M toerentalbins; rows_of(i, j) geeft de scores van frames i..j-1 (1.9: per blok
    berekend, zodat de hele scorematrix niet tegelijk in het geheugen hoeft)."""
    block = int(block or BLOCK_ROWS)
    d = np.arange(-dmax, dmax + 1)
    pen = cost * (d / dmax) ** 2
    back = np.zeros((T, M), np.int16)
    E = rows_of(0, min(T, block))
    prev = E[0].astype(np.float64)
    pad = np.full(M + 2 * dmax, -1e18)
    rows = np.arange(M)
    for t in range(1, T):
        if t % block == 0:
            E = rows_of(t, min(T, t + block))
        pad[dmax:dmax + M] = prev
        cand = np.lib.stride_tricks.sliding_window_view(pad, 2 * dmax + 1) - pen[None, :]
        k = np.argmax(cand, axis=1)
        back[t] = k - dmax
        prev = cand[rows, k] + E[t % block]
    path = np.zeros(T, dtype=int)
    path[-1] = int(np.argmax(prev))
    for t in range(T - 1, 0, -1):
        path[t - 1] = path[t] + back[t, path[t]]
    return path


def _smooth_path(r, t, win_s=0.1):
    """Curve zonder losse uitschieters (mediaan in log) en licht gladgestreken."""
    from scipy.ndimage import median_filter
    dt = float(np.median(np.diff(t))) if len(t) > 1 else 0.02
    lr = np.log(np.maximum(np.asarray(r, dtype=float), 1.0))
    lr = median_filter(lr, size=max(3, int(win_s / dt) | 1), mode="nearest")
    return np.exp(uniform_filter1d(lr, max(1, int(0.06 / dt)), mode="nearest"))


SC_FACTORS = (0.25, 1 / 3, 0.5, 1.0, 2.0, 3.0, 4.0)


def order_spectrum(y, t, rpms, conf=None, B_seg=16, S=1024, o_max=48.0, min_w=0.15, overwrite=False):
    """Gemiddeld ordespectrum langs de gevolgde curve ("computed order tracking").

    Het signaal (16 kHz, zoals _prep16) wordt per stuk van B_seg motorcycli herbemonsterd op vaste krukashoek:
    S punten per cyclus van de curve. Elke lijn die met het toerental meeschuift valt dan op een vaste orde, ook
    tijdens optrekken. Per stuk: spectrum in dB min de lokale mediaan (+-1,5 orde), dus hoe ver een lijn boven
    zijn omgeving uitsteekt; daarna gewogen gemiddeld over alle stukken (gewicht = zekerheid van de curve daar).
    Zo telt de hele opname mee, met veel minder ruis dan in een los venster van een paar cycli.

    Geeft (D, B_seg, gewicht): D[b] is de orde b / B_seg. Orde 1 = de cyclusfrequentie van de curve (rpm/120).
    Klopt de curve, dan liggen de lijnen op hele ordes en is het halverwege stil.

    overwrite=True (1.9): y (float64) mag overschreven worden; het laagdoorlaatfilter komt dan in y zelf (geen kopie
    van de hele opname). Zelfde uitkomst."""
    from scipy.ndimage import median_filter
    y = np.asarray(y, dtype=float)
    n = len(y)
    t = np.asarray(t, dtype=float)
    r = _smooth_path(rpms, t)
    c = np.ones_like(r) if conf is None else np.clip(np.nan_to_num(np.asarray(conf, dtype=float)), 0, 1)
    own = bool(overwrite) and y.dtype == np.float64 and y.flags.c_contiguous and y.flags.writeable
    y = _sosfiltfilt_blocks(_butter(4, 4000.0, btype="low", fs=FS2, output="sos"), y, inplace=own)
    # cycli sinds het begin: toerental per sample en de lopende som in stukken (1.9; cumsum met de som als
    # overdracht telt in dezelfde volgorde op, dus dezelfde waarden als over de hele opname)
    theta = np.zeros(max(1, n))
    run = None
    for a in range(0, n - 1, BLOCK):
        b = min(n - 1, a + BLOCK)
        rs = np.interp(np.arange(a, b) / FS2, t, r)
        cs = np.cumsum(rs) if run is None else np.cumsum(np.concatenate(([run], rs)))[1:]
        theta[1 + a:1 + b] = cs
        run = cs[-1]
    theta /= 120.0
    theta /= FS2
    dt = float(np.median(np.diff(t))) if len(t) > 1 else 0.02
    cc = np.concatenate([[0.0], np.cumsum(c)]) * dt  # integraal van de zekerheid, voor het gemiddelde per stuk
    tc = np.concatenate([t, [t[-1] + dt]])
    starts = np.arange(0.0, theta[-1] - B_seg, B_seg / 2)
    if not len(starts):
        return None, B_seg, 0.0
    L = int(B_seg * S)
    win = np.hanning(L)
    nb = int(o_max * B_seg) + 3
    acc = np.zeros(nb)
    wsum = 0.0
    th_off = np.arange(L) / S
    for s0 in range(0, len(starts), 32):
        st = starts[s0:s0 + 32]
        q = st[:, None] + th_off[None, :]
        # samplepositie per krukhoek: np.interp op het stuk van theta dat deze stukken overspant, met de
        # samplenummers als getallen (zelfde uitkomst als met theta en np.arange(n) over de hele opname)
        j0 = max(0, int(np.searchsorted(theta, q[0, 0], side="right")) - 2)
        j1 = min(n, int(np.searchsorted(theta, q[-1, -1], side="right")) + 2)
        pos = np.interp(q, theta[j0:j1], np.arange(j0, j1, dtype=float))
        ta, tb = pos[:, 0] / FS2, pos[:, -1] / FS2
        w = (np.interp(tb, tc, cc) - np.interp(ta, tc, cc)) / np.maximum(tb - ta, 1e-3)
        keep = w >= min_w
        if not keep.any():
            continue
        pos, w = pos[keep], w[keep]
        i0 = np.minimum(pos.astype(int), n - 2)
        f = pos - i0
        seg = y[i0] * (1 - f) + y[i0 + 1] * f
        X = np.abs(np.fft.rfft(seg * win, axis=1))[:, :nb] ** 2
        dB = 10 * np.log10(X + 1e-12)
        D = np.clip(dB - median_filter(dB, size=(1, 3 * B_seg + 1), mode="nearest"), -10.0, 25.0)
        acc += (w[:, None] * D).sum(axis=0)
        wsum += float(w.sum())
    if wsum <= 0:
        return None, B_seg, 0.0
    return acc / wsum, B_seg, wsum


def _at(D, B_seg, orders):
    """Hoogste waarde binnen +-1 bin rond elke orde (een lijn is door kleine curvefouten iets uitgesmeerd)."""
    b = np.clip(np.round(np.asarray(orders, dtype=float) * B_seg).astype(int), 1, len(D) - 2)
    return np.maximum(np.maximum(D[b - 1], D[b]), D[b + 1])


def _prim(c, o_lo, o_hi):
    """Veelvouden k x c met k niet deelbaar door 2 of 3: posities die alleen rooster c verklaart (niet 2c of 3c)."""
    k = np.arange(1, int(o_hi / c) + 2)
    k = k[(k % 2 != 0) & (k % 3 != 0)]
    v = k * c
    return v[(v >= o_lo) & (v <= o_hi)]


def lattice_scores(D, B_seg, cyl, factors=SC_FACTORS, o_lo=0.75, o_hi=40.0, wF=0.0, wP=0.0, wR=2.0, wL=1.0):
    """Hoe goed past 'echt toerental = c x curve' bij het ordespectrum, voor elke factor c (alles in dB).

    Natuurkunde: een viertakt heeft alleen lijnen op veelvouden van zijn cyclusfrequentie, nooit ertussen.
      P  (eigen lijnen): gemiddelde op k x c met k niet deelbaar door 2 of 3. Is c te fijn (toerental te laag),
         dan zijn dat posities tussen de echte lijnen: leeg.
      R  (lijnen eronder): gemiddelde halverwege (k + 1/2) x c of op een derde (k +- 1/3) x c, het hoogste van
         de twee. Is c te grof (toerental te hoog), dan staan daar echte lijnen.
      FC (ontsteking): lijnen op N x c x h sterker dan halverwege N x c x (h - 1/2). Met het aantal cilinders:
         een te hoog toerental mist de oneven ontstekingslijnen.
      LC (rooster): alle veelvouden van c min halverwege (de oude maat).
    G = wF x FC + wP x P - wR x R + wL x LC. Alle factoren over hetzelfde ordebereik.

    Gewichten afgesteld op 980 gevallen uit 49 echte RST-opnames (ware curve x 0,25 / 1/3 / 0,5 / 1 / 2): met
    alleen R en LC (wR 2, wL 1) en de grens uit scale_check kiest dit 100 % van de keren de juiste schaal; de
    vroegere mix met FC en P (1 / 1 / 1,5 / 0,5) haalde 95 % bij een juiste curve en maar 76 % bij x0,25."""
    N = max(1, int(cyl))
    out = {}
    for c in factors:
        kmax = int(o_hi / c) + 1
        lines = np.arange(1, kmax + 1) * c
        mids = (np.arange(0, kmax + 1) + 0.5) * c
        thirds = np.concatenate([(np.arange(0, kmax + 1) + 1 / 3) * c, (np.arange(0, kmax + 1) + 2 / 3) * c])
        lines = lines[(lines >= o_lo) & (lines <= o_hi)]
        mids = mids[(mids >= o_lo) & (mids <= o_hi)]
        thirds = thirds[(thirds >= o_lo) & (thirds <= o_hi)]
        prim = _prim(c, o_lo, o_hi)
        if len(lines) < 2 or len(mids) < 2 or len(prim) < 1:
            continue
        lc = float(np.mean(_at(D, B_seg, lines)) - np.mean(_at(D, B_seg, mids)))
        pp = float(np.mean(_at(D, B_seg, prim)))
        r2 = float(np.mean(_at(D, B_seg, mids)))
        r3 = float(np.mean(_at(D, B_seg, thirds))) if len(thirds) else 0.0
        rr = max(r2, r3)
        h = np.arange(1, int(o_hi / (N * c)) + 2)
        fl = N * c * h
        fm = N * c * (h - 0.5)
        fl = fl[(fl >= o_lo) & (fl <= o_hi)]
        fm = fm[(fm >= o_lo) & (fm <= o_hi)]
        fc = float(np.mean(_at(D, B_seg, fl)) - np.mean(_at(D, B_seg, fm))) if len(fl) and len(fm) else 0.0
        out[c] = {"G": wF * fc + wP * pp - wR * rr + wL * lc, "FC": fc, "P": pp, "R": rr, "LC": lc}
    return out


def _wpct(v, w, q):
    o = np.argsort(v)
    cw = np.cumsum(w[o])
    return float(v[o][min(len(v) - 1, int(np.searchsorted(cw, q / 100.0 * cw[-1])))])


def scale_check(y, t, rpms, conf, cyl, engine="petrol", rpm_max=9000, factors=SC_FACTORS, delta=0.5, idle_hint=None,
                overwrite=False, **kw):
    """Kies de schaal van de hele curve met het ordespectrum langs de curve (zie order_spectrum en
    lattice_scores), plus een zachte grens voor wat bij het motortype past (laagste toerental niet onder
    ~0,75 x idle-ondergrens, hoogste niet ver boven het maximum). Geeft een dict met factor, marge (dB) en de
    scores per factor; factor 1 = curve klopt. Alleen wisselen als dat minstens `delta` dB beter past.
    overwrite=True: y mag overschreven worden (zie order_spectrum)."""
    D, B_seg, wsum = order_spectrum(y, t, rpms, conf, overwrite=overwrite)
    if D is None:
        return {"factor": 1.0, "margin": 0.0, "scores": {}, "weight": 0.0}
    sc = lattice_scores(D, B_seg, cyl, factors, **kw)
    r = np.asarray(rpms, dtype=float)
    w = np.clip(np.nan_to_num(np.asarray(conf, dtype=float)), 0, 1) + 1e-3
    # bovengrens op p99: in een gasstoot-video is het hoogste toerental kort (p95 lag nog op stationair, waardoor
    # x3 'paste' terwijl de stoten dan op 25000 rpm zouden komen)
    p5, p99 = _wpct(r, w, 5), _wpct(r, w, 99)
    idle_lo = ENGINE_TYPES.get(engine, ENGINE_TYPES["petrol"])["idle"][0]
    lo_gate = max(idle_lo * 0.75, float(idle_hint) * 0.6 if idle_hint else 0.0)
    tot = {}
    for c, d in sc.items():
        pen = 6.0 * max(0.0, math.log2(p99 * c / (rpm_max * 1.1))) + 6.0 * max(0.0, math.log2(lo_gate / (p5 * c)))
        d["pen"] = round(pen, 2)
        tot[c] = d["G"] - pen
    if not tot:
        return {"factor": 1.0, "margin": 0.0, "scores": {}, "weight": wsum}
    best = max(tot, key=tot.get)
    if best != 1.0 and 1.0 in tot and tot[best] - tot[1.0] < delta:
        best = 1.0
    others = [v for c, v in tot.items() if c != best]
    margin = tot[best] - max(others) if others else 9.9
    return {"factor": best, "margin": round(float(margin), 2), "weight": round(wsum, 1),
            "scores": {round(c, 3): {k: round(float(v), 2) for k, v in d.items()} for c, d in sc.items()}}


def curve2(x, cyl, engine="petrol", rpm_max=None, octave="auto", max_rate=7.0, move_cost=3.0, prior_w=1.5,
           hop_s=0.02, dechirp=0, scale="check", return_debug=False, idle_hint=None, refine=1, refine_B=4.0,
           band=0.4, band_w=20.0, progress=None, y16=None, **sal_kw):
    """Toerentalcurve volgens het lijnenmodel (zie order_salience). Zelfde uitvoer als curve() plus 'conf'
    (0..1 per punt), 'alternatives' (hoe goed dezelfde curve x factor zou passen) en 'margin' (dB).

    Standaard (sinds testronde 4): eerst een ronde zonder dechirp met vensters van 5 cycli (B), die bepaalt de
    schaal; daarna 1 verfijningsronde (refine) met dechirp en vensters van 4 cycli binnen +-0,4 octaaf van die
    curve. Op de bank van 292 RST-tests 86,3 % binnen 3 % (was 78,2 % met dechirp 2 / B 4); op korte tikken
    (blip, met grenzen uit de basisbank) 36,2 % tegen 37,1 %.

    dechirp: aantal extra rondes (zonder band) waarin elk venster langs de toerentalsnelheid van de vorige ronde
    wordt rechtgetrokken. dechirp=2, refine=0, B=4 = de vorige standaard (beter bij snel gas geven in vrij, maar
    meer octaaffouten op sweeps).

    scale: "check" = na het volgen de schaal van de hele curve nog eens nagaan met het ordespectrum langs de
    curve (scale_check) en alleen 'zeker' melden als dat het eens is; "apply" = bovendien de voorgestelde factor
    toepassen; "off" = niet nakijken. De uitkomst staat in 'scale_check'.

    idle_hint (rpm, optioneel): stationair toerental van de basisbank (zelfde auto). Dan zoekt de curve niet onder
    0,5 x dat toerental en kost alles onder 0,75 x ervan extra (zoals onder het idle-bereik van het motortype):
    een gasstoot-video waarvan het stationair op x1/2 of x2/3 gevolgd wordt, valt dan terug op de juiste schaal.
    Samen met rpm_max uit dezelfde bank (bovengrens van het zoekbereik) beperkt dat de schaalfouten zonder dat de
    herkenning zelf verandert als er geen basisbank is.

    refine: aantal extra dechirp-rondes (met vensters van refine_B cycli) die NA de gewone rondes alleen nog binnen
    +-band octaaf van die curve mogen zoeken (daarbuiten band_w per octaaf straf). Zo bepaalt een rustige ronde
    zonder dechirp de schaal (minder octaaffouten op sweeps) en volgt de verfijning toch snel gas geven.

    progress (optioneel): functie die de fractie 0..1 van het werk krijgt (rondes en schaalcontrole naar hun
    geschatte rekentijd). Verandert niets aan de uitkomst.

    y16 (optioneel, 1.9): het voorbereide 16 kHz-signaal (_prep16(x)) als de aanroeper het al maakte; x mag dan None
    zijn. Zo kan de aanroeper de 48 kHz-audio loslaten voor de zware rondes beginnen (zelfde uitkomst). curve2
    gebruikt y16 aan het eind als werkruimte (het wordt overschreven): geef een eigen kopie mee als je het nog nodig
    hebt."""
    sal_kw.setdefault("B", 5.0)
    rpm_max = int(rpm_max or DEFAULT_MAX.get(engine, 9000))
    rpm_max = max(2000, min(rpm_max, 16000))
    idle_lo, idle_hi = ENGINE_TYPES.get(engine, ENGINE_TYPES["petrol"])["idle"]
    y = _prep16(x) if y16 is None else y16
    if len(y) < FS2 * 0.3:
        raise ValueError("opname te kort voor analyse (minstens 0,3 s nodig)")
    ih = float(idle_hint) if idle_hint and 300 <= float(idle_hint) <= 2500 else None
    r_lo, r_hi = max(200.0, idle_lo * 0.6, ih * 0.5 if ih else 0.0), rpm_max * 1.12
    prior_lo = max(idle_lo * 0.8, ih * 0.75 if ih else 0.0)
    g_lo, g_hi = r_lo / 2.05, r_hi * 2.05  # ruimer rooster om x2 en /2 te kunnen beoordelen
    # voortgang: gewicht per ronde en voor de schaalcontrole, gemeten op een opname van 10 min (ronde ~0,64 ms per
    # frame + 3 ms per seconde audio, rondes met dechirp ~1,35 x; schaalcontrole ~5,3 ms per seconde audio)
    dur_s = len(y) / FS2
    w_round = 0.64e-3 * (dur_s / hop_s + 1) + 3e-3 * dur_s
    n_more = max(0, int(dechirp)) + max(0, int(refine))
    w_scale = 5.3e-3 * dur_s if scale in ("check", "apply") and octave in (None, "", "auto") else 0.0
    w_all = w_round * (1 + 1.35 * n_more) + w_scale
    rounds_done = [0]

    def track_once(rate, kw=None, around=None):
        i = rounds_done[0]
        a0 = 0.0 if i == 0 else w_round * (1 + 1.35 * (i - 1))  # werk van de rondes ervoor
        wi = w_round * (1.35 if i else 1.0)
        cb = None if progress is None else (lambda f: _tick(progress, (a0 + wi * f) / w_all))
        t, grid, S = order_salience(y, cyl, g_lo, g_hi, hop_s=hop_s, rate=rate, progress=cb, **(kw or sal_kw))
        rounds_done[0] += 1
        a = int(np.searchsorted(grid, r_lo))
        b = int(np.searchsorted(grid, r_hi))
        # 1.9: mediaan per frame en de Viterbi-invoer per blok frames (dezelfde getallen als met de hele matrix,
        # die bij 15 min ~200 MB float64 was, plus nog eens zoveel aan tussenarrays)
        med = np.concatenate([np.median(S[i:i + BLOCK_ROWS, a:b], axis=1, keepdims=True)
                              for i in range(0, len(S), BLOCK_ROWS)])
        lr = np.log(grid[a:b])
        prior = prior_w * (np.maximum(0, np.log(prior_lo) - lr) + np.maximum(0, lr - np.log(rpm_max * 1.02))) / np.log(2)
        dmax = max(1, int(np.ceil(max_rate * hop_s / (np.log(2) / BPO))))
        lr32 = lr[None, :].astype(np.float32)

        def rows_of(i, j):
            m = S[i:j, a:b] - med[i:j] - prior[None, :]
            if around is not None:  # verfijnen: dicht bij de curve van de vorige rondes blijven (geen andere schaal)
                dist = np.abs(lr32 - around[i:j, None].astype(np.float32)) / np.float32(np.log(2))
                m -= band_w * np.maximum(0.0, dist - band)
            return m
        pi = _viterbi2_rows(len(S), b - a, rows_of, dmax, move_cost) + a
        return t, grid, S, a, b, med, pi

    from scipy.ndimage import median_filter

    def smooth_lg(pi):
        lg = np.log(g_lo) + pi * np.log(2) / BPO
        return uniform_filter1d(median_filter(lg, size=max(3, int(0.1 / hop_s) | 1), mode="nearest"),
                                max(1, int(0.1 / hop_s)), mode="nearest")

    t, grid, S, a, b, med, pi = track_once(None)
    for _ in range(int(dechirp)):
        rate = np.clip(np.gradient(smooth_lg(pi), t), -6.0, 6.0)
        S = None  # geheugen: de vorige ronde niet vasthouden terwijl de volgende rekent
        t, grid, S, a, b, med, pi = track_once(rate)
    if int(refine) > 0:
        base = smooth_lg(pi)  # schaal van de rustige ronde(s) vasthouden
        kw_r = {**sal_kw, "B": float(refine_B)}
        for _ in range(int(refine)):
            rate = np.clip(np.gradient(smooth_lg(pi), t), -6.0, 6.0)
            S = None
            t, grid, S, a, b, med, pi = track_once(rate, kw_r, around=base)
    T = len(t)
    rows = np.arange(T)
    pc = np.clip(pi, 1, S.shape[1] - 2)
    s0, s1, s2 = S[rows, pc - 1], S[rows, pc], S[rows, pc + 1]
    den = s0 - 2 * s1 + s2
    off = np.where(np.abs(den) > 1e-9, 0.5 * (s0 - s2) / np.where(np.abs(den) > 1e-9, den, 1.0), 0.0)
    rpms = g_lo * 2.0 ** ((pc + np.clip(off, -0.5, 0.5)) / BPO)
    # zekerheid per punt: score boven het mediaan van het frame, en alleen waar geluid is
    n = len(y)
    env = np.sqrt(np.maximum(_sq_mean_at(y, int(0.04 * FS2), np.minimum((t * FS2).astype(int), n - 1)), 0.0))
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
    sc = None
    S_dbg = S if return_debug else None
    S = None  # 1.9: niet meer nodig; de schaalcontrole hieronder heeft het geheugen beter zelf
    _tick(progress, 1.0 - w_scale / w_all)
    if scale in ("check", "apply") and octave in (None, "", "auto"):
        try:
            # y is hierna niet meer nodig: het filter van de schaalcontrole mag erin (1.9, geen kopie)
            sc = scale_check(y, t, rpms, conf, cyl, engine, rpm_max, idle_hint=ih, overwrite=True)
        except Exception as e:  # de controle mag de curve zelf nooit tegenhouden
            sc = {"factor": 1.0, "margin": 0.0, "scores": {}, "error": f"{type(e).__name__}: {e}"}
    _tick(progress, 1.0)
    k = 0
    f_man = parse_scale(octave)
    if f_man is not None:
        k = str(octave)
        rpms = rpms * f_man
        sure, note = "handmatig", f"schaal handmatig gekozen ({scale_label(f_man)})"
    else:
        f_sc = float(sc["factor"]) if sc else 1.0
        lo_r, hi_r = float(np.percentile(rpms, 3)), float(np.percentile(rpms, 99))
        if sc and f_sc != 1.0:
            sure = "onzeker"
            if scale == "apply":
                rpms = rpms * f_sc
                note = (f"schaal x{f_sc:g} toegepast: het ordespectrum over de hele opname past daar beter bij "
                        f"(marge {sc['margin']:.1f} dB); de lijnen per venster wezen op {lo_r:.0f}-{hi_r:.0f} rpm")
            else:
                note = (f"het ordespectrum over de hele opname past beter bij {scale_label(f_sc)} ({lo_r * f_sc:.0f}-{hi_r * f_sc:.0f} rpm, "
                        f"marge {sc['margin']:.1f} dB); controleer cilinders en kies die schaal als dat klopt")
        elif margin >= 1.5 and (sc is None or sc.get("margin", 0.0) >= 3.0):
            sure = "zeker"
            note = f"lijnenpatroon van {int(cyl)} cilinders past duidelijk het best (marge {margin:.1f} dB)"
            if sc:
                note += f" en het ordespectrum over de hele opname bevestigt de schaal (marge {sc['margin']:.1f} dB)"
        else:
            sure = "onzeker"
            f = best_alt["factor"] if best_alt else 2.0
            if margin < 1.5 and best_alt:
                inside = best_alt["rpm_max"] <= rpm_max * 1.05 and best_alt["rpm_min"] >= idle_lo * 0.7
                note = (f"lijnenpatroon past bijna even goed bij x{f:g} ({best_alt['rpm_min']}-{best_alt['rpm_max']} rpm"
                        + ("" if inside else ", buiten het toerentalbereik") + "); controleer cilinders, motortype en max. toerental")
            else:
                note = ("de lijnen per venster wijzen op deze schaal, maar over de hele opname is het verschil met een "
                        "andere schaal klein; luister of het toerental klopt en kies anders de schaal zelf")
    out = {"times": t, "rpms": rpms, "octave": k, "octave_confidence": sure, "octave_note": note,
           "conf": conf, "alternatives": alts, "margin": round(float(margin), 2), "level_db": lvl,
           "scale_check": sc, "scale": f_man or 1.0, "idle_hint": ih, "rpm_max": rpm_max}
    if return_debug:
        out.update({"grid": grid, "S": S_dbg, "path_bins": pc, "search": (a, b)})
    return out


def _runs(mask, t, gap):
    """Aaneengesloten stukken waar mask waar is; gaten korter dan `gap` s worden overbrugd."""
    idx = np.nonzero(mask)[0]
    if not len(idx):
        return []
    dt = float(np.median(np.diff(t))) if len(t) > 1 else 0.02
    cut = np.nonzero(np.diff(idx) > max(1, int(round(gap / dt))))[0] + 1
    return [b for b in np.split(idx, cut) if len(b)]


def detect_regions2(times, rpms, conf=None, level_db=None, engine="petrol", max_list=5, idle_hint=None):
    """Idle / Acc / Dec uit een curve van curve2, met de zekerheid per punt.

    Idle: het langste vlakke stuk (>= 0,8 s) onderaan het toerentalbereik dat bij het motortype past. Stille
    stukken (level_db meer dan 30 dB onder het luide deel) en alles onder 0,75 x het laagste idle van het
    motortype (of 0,6 x idle_hint van de basisbank) tellen niet mee; bij idle_hint wint ook het stuk dat daar
    het dichtst bij ligt. 'Onderaan' wordt bepaald door de stukken van
    minstens 2 s: een los kort vlak stukje op een te laag gevolgd toerental duwt het echte stationair er niet uit.
    Acc / Dec: stukken waarin het toerental duidelijk stijgt of daalt (korte haperingen tot 0,15 s overbrugd).
    Van alle kandidaten wint het stuk met het grootste toerentalbereik dat ook lang genoeg duurt: een rustige
    sweep van 1500 naar 6500 rpm levert veel meer bruikbare cycli op dan een tik op het gas in 0,4 s. Stukken
    korter dan 2 s tellen minder zwaar, en het bereik telt pas vanaf de idle-ondergrens (een stoot die 'op 392 rpm'
    begint is meestal een schaalfout onderaan). Naast de beste staan alle kandidaten in acc_all / dec_all."""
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
    aud = audible_mask(level_db, good)
    if aud is None or (good & aud).sum() < 10:
        aud = np.ones(len(t), dtype=bool)
    idle_lo, idle_hi = ENGINE_TYPES.get(engine, ENGINE_TYPES["petrol"])["idle"]
    ih = float(idle_hint) if idle_hint and 300 <= float(idle_hint) <= 2500 else None
    # met een stationair uit de basisbank: ondergrens 0,6 x dat toerental (de video-auto mag wat lager draaien dan
    # de bank, bv. 692 tegen 850); geen bovengrens uit de bank (koude start draait vaak hoger)
    lo_gate = max(idle_lo * 0.75, ih * 0.6 if ih else 0.0)
    hi_gate = idle_hi * 1.5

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

    # idle: vlak, hoorbaar, en binnen het stationaire bereik van het motortype (ondergrens 0,75 x laagste idle:
    # een stille staart of een half zo hoog gevolgd stuk onderaan de curve is geen stationair)
    flat = (np.abs(rate) < 0.08) & good & aud & (r >= lo_gate) & (r <= hi_gate)
    cands = [b for b in _runs(flat, t, 0.2) if t[b[-1]] - t[b[0]] >= 0.8]
    if cands:
        med = [float(np.median(r[b])) for b in cands]
        longs = [m for b, m in zip(cands, med) if t[b[-1]] - t[b[0]] >= 2.0]
        floor = min(longs) if longs else min(med)
        keep = [b for b, m in zip(cands, med) if m <= max(floor * 1.3 + 50, idle_lo)]
        def idle_score(b):
            sc = min(float(t[b[-1]] - t[b[0]]), 20.0) * (1.0 / (1.0 + np.std(np.log(r[b])) * 20)) * (0.5 + float(np.mean(c[b])))
            if ih:  # dicht bij het stationair van de basisbank
                sc *= 1.0 / (1.0 + 2.0 * abs(math.log(float(np.median(r[b])) / ih)))
            return sc
        b = max(keep or cands, key=idle_score)
        out["idle"] = info(b, "idle")

    llo = math.log(lo_gate)

    # V5: begin en einde van een sweep onder 0,75 x het gevonden stationair (of onder de idle-ondergrens) horen er
    # niet bij: dat is bijna altijd een schaalfout (half toerental) of een launch/koppeling, geen bruikbare cyclus
    floor = max(lo_gate, 0.75 * out["idle"]["rpm"]) if out["idle"] else lo_gate
    rs = np.exp(lr)

    def trim(b):
        i, j = 0, len(b) - 1
        while i <= j and rs[b[i]] < floor:
            i += 1
        while j >= i and rs[b[j]] < floor:
            j -= 1
        return b[i:j + 1]

    def sweeps(mask, kind):
        res = []
        for b in _runs(mask & good, t, 0.15):
            b = trim(b)
            if len(b) < 2:
                continue
            dur = float(t[b[-1]] - t[b[0]])
            span = abs(float(lr[b[-1]] - lr[b[0]]))
            if dur < 0.35 or span < np.log(1.4):
                continue
            span_ok = abs(max(float(lr[b[-1]]), llo) - max(float(lr[b[0]]), llo))  # bereik vanaf de idle-ondergrens
            score = span_ok * np.sqrt(min(dur, 8.0)) * float(np.mean(c[b])) * min(1.0, dur / 2.0) ** 2
            res.append((score, info(b, kind)))
        res.sort(key=lambda p: -p[0])
        return [d for _, d in res[:max_list]]

    out["acc_all"] = sweeps(rate > 0.12, "acc")
    out["dec_all"] = sweeps(rate < -0.12, "dec")
    out["acc"] = out["acc_all"][0] if out["acc_all"] else None
    out["dec"] = out["dec_all"][0] if out["dec_all"] else None
    return out


def segment_auto(x, cyl, rpm_start=None, rpm_end=None, engine="petrol", rpm_max=None, guide=None, compare=True):
    """Granule-grenzen (motorcycli) voor een stuk opname, met de curve van curve2 als gids.

    analysis.segment volgt zelf een curve tussen rpm_start en rpm_end, maar die mag maar ~0,6 per seconde (log)
    veranderen en weigert stukken korter dan 1,1 s: snel gas geven of een korte terugval lukt dan niet. Hier
    volgt de cyclusdetectie de curve van curve2 (of `guide` = (tijden_s vanaf het begin van x, rpms)) en
    verfijnt elke cyclus met NCC. Zijn rpm_start/rpm_end gegeven (bv. nagekeken in stap 03), dan bepalen die
    de schaal: zit de gids er een factor 2, 3 of 4 naast, dan wordt die factor gecorrigeerd.
    compare=True: ook de oude methode proberen (als het stuk lang genoeg is) en de beste nemen: de eerste en
    laatste cycli moeten binnen 25 % van rpm_start/rpm_end liggen, daarna telt de gemiddelde NCC min het aandeel
    zwakke cycli.

    Geeft (offs, ncc, info) met info = {mode, weak, ncc, scale, candidates, note}."""
    x = np.asarray(x, dtype=float)
    info = {"mode": None, "weak": 0, "ncc": 0.0, "scale": 1.0, "candidates": [], "note": ""}
    if guide is None:
        rmax = rpm_max
        if rpm_start:
            rmax = max(int(rpm_max or 0), int(max(rpm_start, rpm_end or rpm_start) * 1.2))
        try:
            c = curve2(x, cyl, engine, rmax, scale="off")
            gt, gr = np.asarray(c["times"], float), np.asarray(c["rpms"], float)
        except ValueError as e:
            gt = gr = None
            info["note"] = f"geen curve: {e}"
    else:
        gt, gr = (np.asarray(v, dtype=float) for v in guide)
    if gt is not None and rpm_start:
        dt = float(np.median(np.diff(gt))) if len(gt) > 1 else 0.02
        e = max(1, int(round(0.2 / dt)))
        refs = [(float(np.median(gr[:e])), float(rpm_start))]
        if rpm_end:
            refs.append((float(np.median(gr[-e:])), float(rpm_end)))
        err = lambda f: max(abs(math.log(max(g, 1.0) * f / r)) for g, r in refs)  # noqa: E731
        f = min((1.0, 2.0, 0.5, 3.0, 1 / 3, 4.0, 0.25), key=err)
        info["scale"] = round(f, 3)
        info["guide_err"] = round(err(f), 3)
        gr = gr * f
    cands = []

    def ends(offs):
        L = np.diff(offs)
        if len(L) < 2:
            return None
        k = 2 if len(L) >= 6 else 1  # de randen zelf: bij snel gas geven verschilt 5 cycli verder al veel
        return float(np.median(K / L[:k])), float(np.median(K / L[-k:]))

    def add(mode, offs, sc, weak):
        L = np.diff(offs)
        if len(L) < 2:
            return
        e2 = ends(offs)
        bad = 0.0
        if rpm_start and e2:
            bad = abs(math.log(e2[0] / float(rpm_start)))
            if rpm_end:
                bad = max(bad, abs(math.log(e2[1] / float(rpm_end))))
        score = float(np.mean(sc)) - 0.5 * weak / len(L)
        cands.append({"mode": mode, "offs": offs, "sc": sc, "weak": int(weak), "ncc": round(float(np.mean(sc)), 3),
                      "score": round(score, 3), "end_err": round(bad, 3), "granules": int(len(L)),
                      "rpm": [round(v) for v in e2] if e2 else None})

    if gt is not None and len(gt) >= 2:
        try:
            offs, sc = an.segment(x, float(rpm_start or np.median(gr[:5])), rpm_end, cylinders=cyl, guide=(gt, gr))
            add("curve", offs, sc, an.segment.weak)
        except Exception as e:
            info["note"] = f"cyclusdetectie langs de curve mislukt: {e}"
    if compare and rpm_start:
        try:
            offs, sc = an.segment(x, float(rpm_start), rpm_end, cylinders=cyl)
            add(an.segment.mode, offs, sc, an.segment.weak)
        except Exception as e:
            info["note"] = (info["note"] + "; " if info["note"] else "") + f"oude cyclusdetectie: {e}"
    if not cands:
        raise ValueError("geen volledige motorcycli gevonden; controleer selectie, toerental en cilinder-aantal"
                         + (f" ({info['note']})" if info["note"] else ""))
    ok = [c for c in cands if c["end_err"] <= math.log(1.25)] or cands
    best = max(ok, key=lambda c: c["score"])
    info.update({"mode": best["mode"], "weak": best["weak"], "ncc": best["ncc"],
                 "candidates": [{k: v for k, v in c.items() if k not in ("offs", "sc")} for c in cands]})
    return best["offs"], best["sc"], info


def _clip_run_samples(x, thr, block=None):
    """Aantal samples in afgevlakte toppen: runs van >= 4 samples op rij met |x| >= thr. In stukken (1.9); een run
    over de grens van een stuk telt als één run, dus hetzelfde getal als np.diff over de hele opname."""
    block = int(block or BLOCK)
    total, run = 0, 0
    for s in range(0, len(x), block):
        seg = x[s:s + block]
        near = (seg >= thr) | (seg <= -thr)
        d = np.diff(near.view(np.int8), prepend=np.int8(0), append=np.int8(0))
        st, en = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
        lens = en - st
        if run:
            if len(st) and st[0] == 0:
                lens[0] += run
            elif run >= 4:
                total += run
            run = 0
        if len(en) and en[-1] == len(seg):  # loopt door in het volgende stuk
            run = int(lens[-1])
            lens = lens[:-1]
        total += int(lens[lens >= 4].sum())
    return total + (run if run >= 4 else 0)


def audio_quality(x, conf=None, sr=48000):
    """Snelle controle van een ruwe opname, met korte waarschuwingen (Nederlands).

    clip_pct: aandeel samples in afgevlakte toppen (>= 4 samples op rij binnen 2 % van de piek). Een opname
    die clipt klinkt in-game vervormd, ook na de afwerking. low_pct: energie onder 60 Hz t.o.v. alles boven
    20 Hz (stationair van een 4/6-cilinder zit daar ook, dus alleen een waarschuwing als het erg veel is).
    clear_pct: hoeveel van de opname de toerentalherkenning duidelijk volgt (zekerheid >= 0,5). Zonder conf alleen
    de signaaldelen; audio_quality_conf(uitkomst, conf) vult clear_pct later aan (1.9: de audio hoeft dan niet tot na
    de curve in het geheugen te blijven), met dezelfde uitkomst als audio_quality(x, conf)."""
    from scipy.signal import welch
    x = np.asarray(x)  # float32 of float64: geen kopie (een opname van 24 min is in float64 al 550 MB)
    if not np.issubdtype(x.dtype, np.floating):
        x = x.astype(float)
    out = {"warnings": []}
    if len(x) < 64:
        return out
    peak = float(max(np.max(x), -np.min(x))) or 1.0
    clip = float(_clip_run_samples(x, 0.98 * peak)) / len(x)  # alleen booleans per stuk, geen kopie van |x|
    out["clip_pct"] = round(100 * clip, 2)
    out["peak_dbfs"] = round(20 * math.log10(peak / 32768.0), 1)
    # Welch in blokken van ~1 min met de halve-segment-overlap erbij: precies dezelfde segmenten als welch() over de
    # hele opname, maar niet allemaal tegelijk in het geheugen (24 min = ~1,7 GB extra in één keer)
    nps = min(8192, len(x))
    hop = max(1, nps // 2)
    blk = hop * max(1, int(60 * sr) // hop)
    if len(x) <= blk + hop:
        f, P = welch(np.asarray(x, dtype=float), sr, nperseg=nps)
    else:
        acc, nseg, f = None, 0, None
        for i in range(0, len(x) - nps + 1, blk):
            seg = np.asarray(x[i:i + blk + hop], dtype=float)
            k = (len(seg) - nps) // hop + 1
            f, Pi = welch(seg, sr, nperseg=nps)
            acc = Pi * k if acc is None else acc + Pi * k
            nseg += k
        P = acc / nseg
    tot = float(P[f >= 20].sum()) or 1.0
    out["low_pct"] = round(100 * float(P[(f >= 20) & (f < 60)].sum()) / tot, 1)
    if out["clip_pct"] >= 0.1:
        out["warnings"].append(f"opname clipt ({out['clip_pct']:g} % van de samples in afgevlakte toppen): kies stukken "
                               "zonder clipping, anders klinkt het in-game vervormd")
    if out["low_pct"] >= 60:
        out["warnings"].append(f"{out['low_pct']:g} % van de energie zit onder 60 Hz: als dat geen stationair is, is het "
                               "wind of rijgeluid; dat stoort de herkenning en de klank")
    return audio_quality_conf(out, conf)


def audio_quality_conf(out, conf):
    """clear_pct (en de waarschuwing erbij) aanvullen in een uitkomst van audio_quality(x) zonder conf."""
    if conf is None or not len(conf) or "low_pct" not in out or "clear_pct" in out:
        return out
    out["clear_pct"] = round(100 * float(np.mean(np.nan_to_num(np.asarray(conf, dtype=float)) >= 0.5)), 1)
    if out["clear_pct"] < 50:
        out["warnings"].append(f"de herkenning volgt maar {out['clear_pct']:g} % van de opname duidelijk (vage stukken in "
                               "de golfvorm): controleer daar het toerental")
    return out
