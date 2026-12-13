"""Cyclusdetectie: deelt een opname op in granules van precies één motorcyclus (720° = 2 omwentelingen, 4-takt).

FH6 leidt het toerental van een granule af uit zijn lengte: rpm = 60 * 2 * 48000 / lengte = 5_760_000 / lengte.

Werkwijze:
 1. toerentalcurve: per frame (10 ms) autocorrelatie over mogelijke cyclusperiodes, daarna Viterbi
    (vloeiend pad dat start rond rpm_start en optioneel eindigt rond rpm_end). Dat lost octaaf-/vuurfouten op.
 2. granules: vanaf 0 telkens één cyclus verder, lengte lokaal verfijnd (±tol) met normalized cross-correlation.
"""
import numpy as np
from scipy.signal import butter, sosfiltfilt

SR = 48000
K = 120 * SR  # 5_760_000


def rpm_to_len(rpm):
    return K / rpm


def len_to_rpm(n):
    return K / n


def _prep(x):
    sos = butter(4, [25, 4000], btype='band', fs=SR, output='sos')
    y = sosfiltfilt(sos, np.asarray(x, dtype=np.float64))
    return y / (np.std(y) + 1e-9)


def _ncc(a, b):
    a = a - a.mean(); b = b - b.mean()
    d = np.sqrt((a * a).sum() * (b * b).sum())
    return float((a * b).sum() / d) if d > 0 else 0.0


def rpm_curve(y, rpm_start, rpm_end=None, rpm_min=None, rpm_max=None, hop=480, nbins=400, max_step=0.006, cylinders=None):
    """Viterbi-toerentalcurve. Geeft (frame_centers, cyclusperiode_in_samples).

    Met cylinders wordt de vuurperiode (cyclus / (cyl/2)) gevolgd: die is veel sterker periodiek dan de
    volledige cyclus, zeker bij synthetische/egale opnames."""
    return rpm_curve_multi(y, rpm_start, rpm_end, rpm_min, rpm_max, hop, nbins, max_step, [cylinders])[0]


def rpm_curve_multi(y, rpm_start, rpm_end=None, rpm_min=None, rpm_max=None, hop=480, nbins=400, max_step=0.006,
                    cylinders_list=(None,)):
    """Zoals rpm_curve, maar voor meerdere `cylinders`-varianten tegelijk.

    De autocorrelatie (FFT) per frame is voor alle varianten gelijk en wordt maar één keer berekend;
    de uitkomst per variant is identiek aan een losse rpm_curve-aanroep.
    Geeft een lijst van (frame_centers, cyclusperiode_in_samples), in volgorde van cylinders_list."""
    divs = [(c / 2.0) if c else 1.0 for c in cylinders_list]
    lo_r = rpm_min or min(rpm_start, rpm_end or rpm_start) * 0.6
    hi_r = rpm_max or max(rpm_start, rpm_end or rpm_start) * 1.6
    Pmin, Pmax = rpm_to_len(hi_r), rpm_to_len(lo_r)
    lags = np.exp(np.linspace(np.log(Pmin), np.log(Pmax), nbins))
    win = int(Pmax * 2.2)
    nfft = 1 << int(np.ceil(np.log2(2 * win)))
    centers = np.arange(win // 2, len(y) - win // 2, hop)
    if len(centers) < 3:
        raise ValueError(f'opname te kort voor analyse (minstens {2*win/SR:.2f}s nodig bij dit toerentalbereik)')
    Ss = [np.zeros((len(centers), nbins)) for _ in divs]
    w = np.hanning(win)
    norm = np.maximum(1e-3, 1 - np.arange(win) / win)
    li = np.floor(lags).astype(int); fr = lags - li
    fparts = []
    for div in divs:
        fl = lags / div; fi = np.floor(fl).astype(int); fparts.append((fi, fl - fi))
    for i, c in enumerate(centers):
        seg = y[c - win // 2:c - win // 2 + win] * w
        F = np.fft.rfft(seg, nfft)
        ac = np.fft.irfft(F * np.conj(F))[:win]
        # normaliseer voor overlap-verlies
        ac = ac / (ac[0] + 1e-9) / norm
        base = ac[li] * (1 - fr) + ac[li + 1] * fr
        for S, div, (fi, ff) in zip(Ss, divs, fparts):
            S[i] = base if div == 1.0 else 0.5 * (base + ac[fi] * (1 - ff) + ac[fi + 1] * ff)
    return [_viterbi(S, lags, Pmin, Pmax, rpm_start, rpm_end, max_step, nbins, centers) for S in Ss]


def _viterbi(S, lags, Pmin, Pmax, rpm_start, rpm_end, max_step, nbins, centers):
    step = np.log(Pmax / Pmin) / (nbins - 1)
    k = max(1, int(np.ceil(np.log(1 + max_step) / step)))
    # startprior
    prior = -((np.log(lags / rpm_to_len(rpm_start)) / 0.12) ** 2)
    D = S[0] * 1.0 + prior
    back = np.zeros((len(centers), nbins), dtype=np.int32)
    pen = 0.02 * (np.arange(-k, k + 1) ** 2) / k ** 2
    for i in range(1, len(centers)):
        best = np.full(nbins, -np.inf); arg = np.zeros(nbins, dtype=np.int32)
        for j, d in enumerate(range(-k, k + 1)):
            src = np.roll(D, d) - pen[j]
            if d > 0: src[:d] = -np.inf
            elif d < 0: src[d:] = -np.inf
            better = src > best
            best[better] = src[better]; arg[better] = (np.arange(nbins) - d)[better]
        D = best + S[i]; back[i] = arg
    if rpm_end:
        D = D - ((np.log(lags / rpm_to_len(rpm_end)) / 0.12) ** 2)
    path = np.zeros(len(centers), dtype=np.int32)
    path[-1] = int(np.argmax(D))
    for i in range(len(centers) - 1, 0, -1):
        path[i - 1] = back[i, path[i]]
    return centers, lags[path]


def segment(x, rpm_start, rpm_end=None, cylinders=None, tol=0.04, verbose=False, guide=None):
    """Granule-grenzen voor een sweep/opname. offsets[0]=0, offsets[-1]=einde laatste volledige cyclus.

    Probeert twee volgmethodes (alleen cyclus-periode, en cyclus+vuurperiode met `cylinders`) en kiest
    de variant waarvan begin/eind-rpm het best klopt met de opgegeven waarden, daarna de hoogste NCC.

    guide=(tijden_s, rpms): een toerentalcurve voor dit stuk (bv. van rpmtrack.curve2, tijden vanaf het begin
    van x). Dan wordt die curve gevolgd en per cyclus met NCC verfijnd, in plaats van de eigen tracker. Die
    eigen tracker mag maar ~0,6 per seconde (log) veranderen en kan snel gas geven niet volgen."""
    y = _prep(x)
    if guide is not None:
        gt, gr = (np.asarray(v, dtype=float) for v in guide)
        centers = np.clip(gt * SR, 0, len(y) - 1)
        offs, sc, weak = _segment_with(y, rpm_start, rpm_end, None, tol, curve=(centers, K / np.maximum(gr, 100.0)))
        segment.weak, segment.mode = weak, 'curve'
        if verbose:
            L = np.diff(offs)
            print(f'   modus curve: {len(L)} granules, ncc {np.mean(sc):.2f}, zwak {weak}')
        return offs, sc
    cands = []
    modes = [None, cylinders] if cylinders else [None]
    curves = rpm_curve_multi(y, rpm_start, rpm_end, cylinders_list=modes)  # één FFT-ronde voor beide modi
    for cyl, curve in zip(modes, curves):
        offs, sc, weak = _segment_with(y, rpm_start, rpm_end, cyl, tol, curve=curve)
        L = np.diff(offs)
        err = abs(np.log(len_to_rpm(np.median(L[:5])) / rpm_start))
        if rpm_end:
            err += abs(np.log(len_to_rpm(np.median(L[-5:])) / rpm_end))
        cands.append((round(err, 1), -float(np.mean(sc)), weak, offs, sc, cyl))
        if verbose:
            print(f'   modus {"cyclus+vuur" if cyl else "cyclus"}: {len(L)} granules, {len_to_rpm(L[0]):.0f}->{len_to_rpm(L[-1]):.0f} rpm, ncc {np.mean(sc):.2f}, zwak {weak}')
    cands.sort(key=lambda c: (c[0], c[1]))
    err, _, weak, offs, sc, cyl = cands[0]
    segment.weak = weak
    segment.mode = 'cyclus+vuur' if cyl else 'cyclus'
    if rpm_end:
        got = len_to_rpm(np.median(np.diff(offs[-5:])))
        if abs(got - rpm_end) / rpm_end > 0.15:
            print(f'  ! waarschuwing: eind-rpm gedetecteerd {got:.0f}, verwacht {rpm_end:.0f}')
    return offs, sc


def _ncc_scan(y, pos, W, lo, hi):
    """NCC van y[pos:pos+W] met y[pos+P:pos+P+W] voor alle P in [lo, hi), in één keer.

    Zelfde uitkomst als _ncc per P, maar met één correlatie + lopende sommen i.p.v. hi-lo losse aanroepen."""
    ac = y[pos:pos + W] - y[pos:pos + W].mean()
    saa = float(np.dot(ac, ac))
    n = hi - lo
    seg = y[pos + lo:pos + hi - 1 + W]
    num = np.correlate(seg, ac, 'valid')                 # Σ b·(a-ā) == Σ (b-b̄)(a-ā)
    c1 = np.concatenate(([0.0], np.cumsum(seg)))
    c2 = np.concatenate(([0.0], np.cumsum(seg * seg)))
    s1 = c1[W:W + n] - c1[:n]
    s2 = c2[W:W + n] - c2[:n]
    sbb = np.maximum(s2 - s1 * s1 / W, 0.0)              # Σ (b-b̄)²
    d = np.sqrt(saa * sbb)
    ok = d > 0
    return np.where(ok, num / np.where(ok, d, 1.0), 0.0)


def _segment_with(y, rpm_start, rpm_end, cylinders, tol, curve=None):
    centers, Pc = curve if curve is not None else rpm_curve(y, rpm_start, rpm_end, cylinders=cylinders)
    Pat = lambda pos: float(np.interp(pos, centers, Pc))
    offs, scores, weak = [0], [], 0
    pos = 0
    while True:
        pred = Pat(pos + Pat(pos) / 2)
        lo, hi = int(pred * (1 - tol)), int(pred * (1 + tol)) + 1
        W = int(pred)
        if pos + hi + W > len(y):
            break
        cs = _ncc_scan(y, pos, W, lo, hi)
        bi = int(np.argmax(cs)); sc = float(cs[bi])
        P = lo + bi if sc >= 0.3 else int(round(pred))
        weak += sc < 0.3
        pos += P
        offs.append(pos); scores.append(sc)
    return np.array(offs), np.array(scores), weak


def steady_rpm(x, rpm_guess, cylinders=None, tol=0.25):
    """Toerental van een (bijna) constante opname, bv. stationair. rpm_guess mag ±25% fout zijn."""
    y = _prep(x)
    c, P = rpm_curve(y, rpm_guess, rpm_guess, rpm_min=rpm_guess * (1 - tol), rpm_max=rpm_guess * (1 + tol), max_step=0.005, cylinders=cylinders)
    return len_to_rpm(float(np.median(P)))
