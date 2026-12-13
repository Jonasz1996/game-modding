"""In-game afwerking: van ruw opgenomen motorgeluid naar loops/sweeps die zich gedragen als de RST-motoren.

Waarom (gemeten met refcompare.py op 25 leesbare RST-zips t.o.v. de _Mod_-zips, december 2026):
  * Loops: oude bouw herhaalde 6 granules -> hoorbaar 'ratelend' patroon met periode 6
    (herhaling 'extra' 0,37-0,83; RST 0,005-0,02). Hier: zoveel mogelijk VERSCHILLENDE cycli rond het
    doeltoerental, in tijdsvolgorde, met korte willekeurige runs als er te weinig zijn; niveau per cyclus gladgestreken.
  * Sweep: RST-sweeps lopen netjes oplopend (85-98 %), ~350-600 granules, lengte-jitter 0,1-0,4 %.
    Een ruwe opname (M8: 101 s, 35 % oplopend) wordt hier opnieuw opgebouwd: granules gesorteerd op toerental,
    slechte (verkeerd geknipte) granules eruit, elke granule exact op zijn doel-rpm geresampled, met crossfades.
    RST zet in de xml GranularBalanceMin op 1 boven het begin van de Dec-sweep: boven dat toerental hoor je
    in-game vooral de sweep. Een schone sweep is dus het belangrijkste.
  * Niveau: RST wordt luider met het toerental (Exh mediaan +1,2 dB/1000 rpm, Eng +2,5), Dec ~3 dB (Exh)
    tot 7 dB (Eng) zachter dan Acc, idle ~11 dB onder de laagste Acc-loops. De oude bouw: dalend, grillig,
    idle 7-12 dB BOVEN Acc. Hier: één vloeiende doelcurve voor loops en sweeps samen.
  * Klank: RST heeft bijna geen energie onder 80 Hz (mediaan 0,3 %), de mods 15-57 % (wind/rumble/handling).
    Hier: hoogdoorlaat onder de vuurfrequentie en een helling-correctie (dB/octaaf) naar de RST-mediaan per kanaal.

Alles is circulair voor loops (naad blijft naadloos). De .dat/.txt-structuur blijft zoals FH6 verwacht.
"""
import math
import os

import numpy as np
from scipy.signal import resample
from scipy.ndimage import median_filter, uniform_filter1d

import analysis as an
import refcompare as rc

SR = 48000
K = 120 * SR

# RST-medianen en -spreiding (refcompare, 20 Exh- en 5 Eng-referenties). tilt_range = p10..p90 van de helling
# (dB/oct, 100 Hz-8 kHz): binnen dat bereik blijft de klank van de bron onaangeroerd. Eng: maar 5 motoren, dus iets
# ruimer genomen. Int: geen leesbare RST-referentie -> waarden tussen Exh en Eng, bereik = beide samen.
PROFILE = {
    'Exh': {'tilt': {'Acc': -2.7, 'Dec': -5.3, 'Idle': -6.9},
            'tilt_range': {'Acc': (-4.6, -0.8), 'Dec': (-7.2, -2.4), 'Idle': (-8.9, -4.9)},
            'slope': (0.4, 1.8), 'slope_med': 1.15, 'dec_db': -3.3, 'idle_db': -10.7},
    'Eng': {'tilt': {'Acc': -2.0, 'Dec': -1.1, 'Idle': -4.4},
            'tilt_range': {'Acc': (-3.0, -1.0), 'Dec': (-3.0, -0.5), 'Idle': (-6.4, -2.4)},
            'slope': (1.0, 3.2), 'slope_med': 2.5, 'dec_db': -7.3, 'idle_db': -12.1},
    'Int': {'tilt': {'Acc': -2.3, 'Dec': -3.0, 'Idle': -5.5},
            'tilt_range': {'Acc': (-4.6, -0.8), 'Dec': (-7.2, -0.5), 'Idle': (-8.9, -2.4)},
            'slope': (0.7, 2.5), 'slope_med': 1.8, 'dec_db': -5.0, 'idle_db': -11.0},
}
TARGET_LUFS = -15.0     # luidste Acc-loop (RST-mediaan Exh -15,5, Eng -13,6)
CEIL = 32767 * 10 ** (-1.0 / 20)
# MasterVolume zoals RST, per motortype uit de motornaam (G_V8..., G_I6...). Nagemeten op 20 Exh- en 5 Eng-xml's:
# Exh en Eng van dezelfde motor hebben steeds dezelfde waarde; Int niet te controleren (geen RST-Int) en blijft dus
# zoals de template. Zonder motortype alleen op cilinderaantal waar dat eenduidig is (4 = F4 of I4, 6 = I6 of V6).
MASTER_VOLUME_LAYOUT = {'F4': '1', 'I4': '1.22', 'I5': '1', 'I6': '1.3', 'V6': '1', 'V8': '1.69', 'V10': '1.35', 'V12': '1.35'}
MASTER_VOLUME_CYL = {5: '1', 8: '1.69', 10: '1.35', 12: '1.35'}
MASTER_VOLUME_CHANNELS = ('Exh', 'Eng')


def layout_of(name):
    """Motortype uit een motornaam zoals G_V8TTM_BMW_M8_20_Mod_2 -> 'V8' (of None)."""
    import re
    m = re.match(r'^[A-Z]_(?P<layout>[VIWFR]\d+)', os.path.basename(str(name or '')))
    return m.group('layout').upper() if m else None


def master_volume_for(layout=None, cylinders=None):
    if layout and layout.upper() in MASTER_VOLUME_LAYOUT:
        return MASTER_VOLUME_LAYOUT[layout.upper()]
    if cylinders and int(cylinders) in MASTER_VOLUME_CYL:
        return MASTER_VOLUME_CYL[int(cylinders)]
    return None


class IngameError(ValueError):
    """Bronmateriaal onbruikbaar voor de in-game afwerking (melding is bedoeld voor de gebruiker)."""

DEFAULTS = {
    'sweep_step': 0.0025,     # rpm-stap per granule in de nieuwe sweep (0,25 % ~ RST-dichtheid)
    'loop_tol': 0.02,         # granules binnen ±2 % van het loop-toerental (wordt verbreed als er te weinig zijn)
    'cycle_even': 0.7,        # 0 = niveau per cyclus laten, 1 = elke cyclus even luid
    'tilt_target': 'range',   # 'range': alleen bijsturen als de helling buiten het RST-bereik valt (naar de
                              # dichtste grens, karakter blijft); 'median': altijd naar de RST-mediaan
    'tilt_strength': 1.0,     # 0..1 welk deel van de afstand tot dat doel gecorrigeerd wordt
    'tilt_max': 2.5,          # maximale correctie in dB/octaaf (meer maakt ruis/compressie van YouTube-bronnen hoorbaar)
    'target_lufs': TARGET_LUFS,
    'slope_target': 'auto',   # niveau-helling: 'auto' = bron als die binnen het RST-bereik ligt, anders de
                              # RST-mediaan; 'median' = altijd de mediaan; 'clamp' = naar de dichtste grens
    'hp_factor': 0.45,        # hoogdoorlaat op 0,45 x vuurfrequentie van het laagste toerental in de groep
    'hp_max': 50.0,           # maar nooit hoger dan 50 Hz: RST heeft een vaste bodem (-12 dB rond 45-50 Hz) en laat
                              # de grondtoon erboven door (idles: 70-90 % energie onder 80 Hz)
    'hp_order': 4,            # 4 = 24 dB/oct: steil onder de bodem, zoals RST
    'q_min': 0.5,             # granule-kwaliteit (correlatie met buren) waaronder een granule niet gebruikt wordt
    'tilt_extra': None,       # stap 7 (sim.py): extra klankhelling dB/oct bovenop de correctie, per 'Acc'/'Dec'/'Idle'
    'slope_extra': 0.0,       # stap 7 (sim.py): extra niveau-helling dB per 1000 rpm bovenop het doel
}


def _extra_tilt(o, key):
    te = o.get('tilt_extra') or {}
    try:
        return float(np.clip(float(te.get(key, 0.0)), -3.0, 3.0)) if isinstance(te, dict) else 0.0
    except (TypeError, ValueError):
        return 0.0


# ----------------------------------------------------------------------------- granules
def _shape(x, s, e, m=512):
    g = x[s:e] - np.mean(x[s:e])
    y = resample(g, m)
    n = np.linalg.norm(y)
    return y / n if n > 0 else y


def granule_table(sources, q_min=0.5, loop_srcs=()):
    """Granule-pool uit een of meer bronnen [(x, offs), ...] (bv. sweep + bestaande loops).

    Per granule: begin/eind in de samengevoegde audio, rpm, gladgestreken rpm, kwaliteit (gelijkenis met
    buren in dezelfde bron) en bruikbaar ja/nee. Een verkeerd geknipte granule (geen hele motorcyclus)
    lijkt na resamplen niet op zijn buren.
    loop_srcs: indexen van bronnen die bestaande loops zijn; daar tellen (bijna) gelijke cycli maar één keer.
    Andere bronnen (opnames/sweeps) die te rommelig zijn voor de drempel (bv. Dec met knallen) krijgen hun
    beste helft, per bron, zodat een goede Acc-sweep een slechte Dec-sweep niet maskeert.
    """
    if isinstance(sources, tuple):
        sources = [sources]
    xs, S, E, RPM, RS, Q, U, SRC, OK, SH = [], [], [], [], [], [], [], [], [], []
    base = 0
    for si, (x, offs) in enumerate(sources):
        offs = np.asarray(offs, dtype=np.int64)
        L = np.diff(offs)
        n = len(L)
        if n < 3:
            base += len(x); xs.append(np.asarray(x, float)); continue
        # echte cyclusperiode per granule (NCC met de volgende cyclus, ±6 %): verkeerd gelabelde of
        # verkeerd geknipte granules krijgen hun echte lengte, anders worden ze niet gebruikt
        xn = np.asarray(x, float)
        ends = offs[1:].copy()
        okp = np.zeros(n, bool)
        for i in range(n):
            s0, Li = int(offs[i]), int(L[i])
            lo, hi = int(Li * 0.94), int(Li * 1.06) + 1
            if s0 + hi + Li > len(xn):
                continue
            cs = an._ncc_scan(xn, s0, Li, lo, hi)
            bi = int(np.argmax(cs))
            if cs[bi] >= 0.5 and 0 < bi < len(cs) - 1:
                ends[i] = s0 + lo + bi
                okp[i] = True
        L = ends - offs[:-1]
        rpm = K / L
        sh = np.stack([_shape(x, int(offs[i]), int(ends[i])) for i in range(n)])
        q = np.zeros(n)
        for i in range(n):
            c = [float(sh[i] @ sh[j]) for j in (i - 1, i + 1) if 0 <= j < n]
            q[i] = max(c) if c else 0.0
        size = min(9, n if n % 2 else n - 1)
        rs = median_filter(rpm, size=max(1, size), mode='nearest')
        dev = np.abs(rpm / rs - 1)
        use = (q >= q_min) & (dev < 0.02) & okp
        use[0] = use[-1] = False  # geen bronmateriaal voor de crossfade
        if si in loop_srcs:
            # (bijna) dubbele cycli weg: een loop die uit een paar herhaalde granules bestaat telt maar één keer
            # (in een echte opname zijn gelijke cycli gewoon stabiel, daar niet)
            for i in range(n):
                if use[i] and any(float(sh[i] @ sh[j]) > 0.99 for j in range(max(0, i - 16), i) if use[j]):
                    use[i] = False
        elif use.sum() < max(8, n // 10) and n > 3:
            use = (q >= np.percentile(q, 50)) & (dev < 0.04) & okp
            use[0] = use[-1] = False
        SH.append(sh)
        S.append(offs[:-1] + base); E.append(ends + base); RPM.append(rpm); RS.append(rs)
        Q.append(q); U.append(use); SRC.append(np.full(n, si)); OK.append(okp)
        xs.append(np.asarray(x, float)); base += len(x)
    if not S:
        raise IngameError('te weinig granules in de bron (minstens 3 nodig): klopt het toerentalbereik en het aantal cilinders?')
    t = {'x': np.concatenate(xs), 's': np.concatenate(S), 'e': np.concatenate(E), 'rpm': np.concatenate(RPM),
         'rpm_s': np.concatenate(RS), 'q': np.concatenate(Q), 'use': np.concatenate(U), 'src': np.concatenate(SRC), 'okp': np.concatenate(OK), 'sh': np.concatenate(SH)}
    return t


def usable_range(t, max_gap=0.06):
    """Laagste en hoogste bruikbare toerental. Geen percentielen: aan de lage kant van een sweep liggen weinig
    granules per 100 rpm, daar zou 1 % van de granules al honderden rpm kosten. Alleen een losse granule die
    meer dan max_gap van de rest ligt valt weg."""
    r = np.sort(t['rpm_s'][t['use']])
    if len(r) < 4:
        raise IngameError('te weinig bruikbare granules (opname te rommelig of verkeerde rpm/cilinders?)')
    a, b = 0, len(r) - 1
    while b - a > 3 and r[a + 1] / r[a] - 1 > max_gap:
        a += 1
    while b - a > 3 and r[b] / r[b - 1] - 1 > max_gap:
        b -= 1
    return float(r[a]), float(r[b])


def extend_range(rpms, lo, hi, max_gap=0.06):
    """Verleng [lo, hi] met de toerentallen van andere sweep-stukken zolang die aansluiten (opeenvolgende
    granules hoogstens max_gap uit elkaar). Een gat (bv. 4300 -> 5000 rpm) houdt de verlenging tegen, zodat
    granules nooit ver van hun eigen toerental gerekt worden."""
    r = np.sort(np.asarray(rpms, dtype=float))
    if len(r) < 4:
        return lo, hi
    up = r[r > hi]
    cur = hi
    for v in up:
        if v / cur - 1 > max_gap:
            break
        cur = v
    hi2 = cur
    down = r[r < lo][::-1]
    cur = lo
    for v in down:
        if cur / v - 1 > max_gap:
            break
        cur = v
    return float(cur), float(hi2)


# ----------------------------------------------------------------------------- stitch
def stitch(x, pieces, xf_ms=3.0):
    """Granules (bron s..e) achter elkaar, elk geresampled naar zijn doellengte, met cosinus-crossfades.

    pieces: lijst (s, e, doellengte). Geeft (signaal, dat) met dat = cumulatieve doellengtes (begint op 0).
    """
    xf = max(8, int(SR * xf_ms / 1000))
    lens = [int(p[2]) for p in pieces]
    dat = np.concatenate([[0], np.cumsum(lens)]).astype(np.int64)
    total = int(dat[-1])
    out = np.zeros(total + 4 * xf)
    wsum = np.zeros(total + 4 * xf)
    for k, (s, e, tl) in enumerate(pieces):
        s, e = int(s), int(e)
        ratio = tl / (e - s)
        a, b = max(0, s - xf), min(len(x), e + xf)
        seg = x[a:b]
        nn = max(4, int(round(len(seg) * ratio)))
        seg = resample(seg, nn)
        lead = int(round((s - a) * ratio))
        tail = nn - lead - tl
        w = np.ones(nn)
        if lead > 0:
            m = min(2 * lead, nn)
            w[:m] = 0.5 - 0.5 * np.cos(np.pi * np.arange(m) / m)
        if tail > 0:
            m = min(2 * tail, nn)
            w[nn - m:] *= 0.5 + 0.5 * np.cos(np.pi * np.arange(m) / m)
        pos = int(dat[k]) - lead + 2 * xf
        lo = max(0, pos)
        out[lo:pos + nn] += (seg * w)[lo - pos:]
        wsum[lo:pos + nn] += w[lo - pos:]
    y = out / np.maximum(wsum, 1e-6)
    return y[2 * xf:2 * xf + total], dat


def rebuild_sweep(t, rpm_lo=None, rpm_hi=None, step=0.0025, seed=0):
    """Nieuwe, strikt oplopende sweep uit de bruikbare granules (gesorteerd op toerental)."""
    rng = np.random.default_rng(seed)
    idx = np.flatnonzero(t['use'])
    rs = t['rpm_s'][idx]
    order = np.argsort(rs, kind='stable')
    idx, rs = idx[order], rs[order]
    lo, hi = usable_range(t)
    lo = max(lo, rpm_lo or lo)
    hi = min(hi, rpm_hi or hi)
    n = int(np.clip(np.log(hi / lo) / np.log(1 + step), 64, 1200))
    targets = lo * (hi / lo) ** (np.arange(n) / max(1, n - 1))
    pos = np.interp(targets, rs, np.arange(len(rs)))
    pieces, prev = [], -1
    for tr, p in zip(targets, pos):
        j = int(np.clip(round(p + rng.uniform(-1.0, 1.0)), 0, len(idx) - 1))
        if j == prev and len(idx) > 1:  # niet twee keer dezelfde granule achter elkaar
            j = j + 1 if j + 1 < len(idx) else j - 1
        prev = j
        g = int(idx[j])
        pieces.append((t['s'][g], t['e'][g], int(round(K / tr))))
    y, dat = stitch(t['x'], pieces)
    return y, dat, targets


# ----------------------------------------------------------------------------- loops
def chain_order(t, idx):
    """Volgorde waarin opeenvolgende cycli zoveel mogelijk op elkaar lijken (gulzige keten), zoals een
    constante opname op de rollenbank: minder ruw/'krassend' dan willekeurige of louter tijdsvolgorde."""
    idx = list(int(i) for i in idx)
    if len(idx) < 3:
        return idx
    sh = t['sh'][idx]
    C = sh @ sh.T
    start = int(np.argmax(C.sum(axis=1)))  # meest 'typische' cyclus eerst
    order, left = [start], set(range(len(idx))) - {start}
    while left:
        cur = order[-1]
        nxt = max(left, key=lambda j: C[cur, j])
        order.append(nxt); left.remove(nxt)
    return [idx[i] for i in order]


def pick_loop_granules(t, rpm, cycles, tol=0.02, seed=0):
    """Granule-volgorde voor een loop: liefst `cycles` verschillende, anders korte runs in willekeurige volgorde."""
    rng = np.random.default_rng(seed)
    use = np.flatnonzero(t['use'])
    rel = np.abs(t['rpm_s'][use] / rpm - 1)
    cand = use[rel <= tol]
    tt = tol
    while len(cand) < min(cycles, 12) and tt < 0.08:
        tt *= 1.5
        cand = use[rel <= tt]
    while len(cand) < min(cycles, 4) and tt < 0.15:
        # een loop uit 1-3 cycli klinkt statisch/zoemend; dan liever wat meer pitch-correctie (max. 15 %)
        tt *= 1.25
        cand = use[rel <= tt]
    if len(cand) == 0:
        cand = use[np.argsort(rel)[:6]]
    cand = np.sort(cand)
    if len(cand) >= cycles:
        # de `cycles` dichtst bij het doel, geordend als vloeiende keten (elke cyclus lijkt op de vorige)
        best = cand[np.argsort(np.abs(t['rpm_s'][cand] / rpm - 1))[:cycles]]
        return chain_order(t, best), float(np.mean(t['rpm_s'][best])), tt
    if len(cand) == 1:
        return [int(cand[0])] * cycles, float(t['rpm_s'][cand[0]]), tt
    # te weinig verschillende cycli: willekeurige wandeling over de keten i.p.v. heen-en-terug (dat gaf een vast
    # patroon met periode 2n-2, hoorbaar als een 'wobbel' van een paar Hz)
    return walk_order(t, cand, cycles, rng), float(np.mean(t['rpm_s'][cand])), tt


def _lag_excess(C, seq, maxlag=12):
    """Zelfde maat als refcompare.cycle_repetition, maar op de vormmatrix: piek-gelijkenis op afstand >= 2 min die
    van buren (circulair, zoals de loop speelt). Geeft (excess, gelijkenis buren)."""
    s = np.asarray(seq)
    lag = [float(np.mean(C[s, np.roll(s, -k)])) for k in range(1, min(maxlag, len(s) - 1) + 1)]
    return (max(lag[1:]) - lag[0] if len(lag) > 1 else 0.0), lag[0]


def _walk_persistent(n, cycles, rng, persist):
    """Elke stap naar een buur in de keten; met kans `persist` dezelfde richting, aan de uiteinden omkeren."""
    pos = int(rng.integers(0, n))
    d = 1 if rng.random() < 0.5 else -1
    seq = [pos]
    for _ in range(cycles - 1):
        if n == 3:
            pos = int(rng.choice([i for i in range(3) if i != pos]))
        else:
            if rng.random() > persist:
                d = -d
            if not 0 <= pos + d < n:
                d = -d
            pos += d
        seq.append(pos)
    return seq


def _walk_sweeps(n, cycles, rng):
    """Eerst de hele keten door (alle cycli gebruikt), daarna heen en weer met keerpunten op een willekeurige plek
    in het buitenste kwart: geen vaste periode, wel elke stap naar een buur."""
    q = max(1, n // 4)
    pos = 0 if rng.random() < 0.5 else n - 1
    d = 1 if pos == 0 else -1
    target = n - 1 if d == 1 else 0
    seq = [pos]
    while len(seq) < cycles:
        if pos == target:
            d = -d
            target = int(rng.integers(0, q)) if d < 0 else int(rng.integers(n - q, n))
            if target == pos:
                target = pos + d
        pos += d
        seq.append(pos)
    return seq


def walk_order(t, cand, cycles, rng, tries=60):
    """Volgorde van `cycles` cycli uit te weinig kandidaten, zonder vaste periode.

    De kandidaten staan als keten (chain_order: buren lijken op elkaar) en elke stap gaat naar een buur (bij 3
    kandidaten mag elke andere). Twee soorten pogingen: een wandeling die soms omkeert, en heen-en-weer met
    willekeurige keerpunten (die gebruikt zeker alle cycli). Winnaar: naad ook een burenstap, (bijna) alle cycli
    gebruikt, kleinste herhaling (zelfde maat als refcompare), dan de meest gelijkende buren."""
    ch = chain_order(t, cand)
    n = len(ch)
    if n == 2:
        return [ch[k % 2] for k in range(cycles)]
    sh = t['sh'][ch]
    C = sh @ sh.T
    persist = float(np.clip(1 - 1.5 / n, 0.6, 0.9))
    best, best_key = None, None
    for k in range(tries):
        seq = _walk_sweeps(n, cycles, rng) if (n >= 5 and k % 2) else _walk_persistent(n, cycles, rng, persist)
        seam_ok = seq[-1] != seq[0] and (n == 3 or abs(seq[-1] - seq[0]) == 1)
        exc, adj = _lag_excess(C, seq)
        deficit = n - len(set(seq))
        key = (not seam_ok, deficit > n // 8, round(exc, 2), deficit, -adj)
        if best_key is None or key < best_key:
            best, best_key = seq, key
    return [ch[i] for i in best]


def build_loop(t, seq, total_len, cycles, xf_ms=4.0):
    """Naadloze loop van `cycles` cycli (granules uit de pool, elk exact op cycluslengte), circulair overlap-add."""
    x = t['x']
    xf = max(8, int(SR * xf_ms / 1000))
    out = np.zeros(total_len)
    wsum = np.zeros(total_len)
    b = np.round(np.arange(cycles + 1) * total_len / cycles).astype(int)
    for k in range(cycles):
        g = seq[k % len(seq)]
        s, e = int(t['s'][g]), int(t['e'][g])
        tl = b[k + 1] - b[k]
        ratio = tl / (e - s)
        a0, b0 = max(0, s - xf), min(len(x), e + xf)
        seg = resample(x[a0:b0], max(4, int(round((b0 - a0) * ratio))))
        lead = int(round((s - a0) * ratio))
        n = len(seg)
        w = np.ones(n)
        tail = n - lead - tl
        if lead > 0:
            m = min(2 * lead, n)
            w[:m] = 0.5 - 0.5 * np.cos(np.pi * np.arange(m) / m)
        if tail > 0:
            m = min(2 * tail, n)
            w[n - m:] *= 0.5 + 0.5 * np.cos(np.pi * np.arange(m) / m)
        pos = (b[k] - lead + np.arange(n)) % total_len
        np.add.at(out, pos, seg * w)
        np.add.at(wsum, pos, w)
    return out / np.maximum(wsum, 1e-6)


def even_cycles(y, cycles, strength=0.7):
    """Niveau per motorcyclus richting het gemiddelde trekken (circulair vloeiend), naad blijft heel."""
    if strength <= 0 or cycles < 2:
        return y
    n = len(y)
    b = np.round(np.arange(cycles + 1) * n / cycles).astype(int)
    r = np.array([np.sqrt(np.mean(y[b[k]:b[k + 1]] ** 2)) + 1e-9 for k in range(cycles)])
    g = (np.exp(np.mean(np.log(r))) / r) ** strength
    centers = (b[:-1] + b[1:]) / 2
    xs = np.concatenate([centers - n, centers, centers + n])
    env = np.interp(np.arange(n), xs, np.concatenate([g, g, g]))
    return y * env


# ----------------------------------------------------------------------------- klank
def _fft_gain(y, gain_fn, circular=True):
    if circular:
        Y = np.fft.rfft(y)
        return np.fft.irfft(Y * gain_fn(np.fft.rfftfreq(len(y), 1 / SR)), len(y))
    pad = min(len(y) - 1, SR // 10)
    z = np.concatenate([y[pad:0:-1], y, y[-2:-pad - 2:-1]])
    Z = np.fft.rfft(z)
    z = np.fft.irfft(Z * gain_fn(np.fft.rfftfreq(len(z), 1 / SR)), len(z))
    return z[pad:pad + len(y)]


def tone_fn(hp_hz, tilt_db_oct, f_lo=100, f_hi=8000, order=4):
    """Nulfase-filter: hoogdoorlaat (standaard 4e orde, 24 dB/oct) + helling (dB/oct, scharnier 1 kHz).

    De helling werkt alleen binnen de band waarin tilt_of meet (100 Hz-8 kHz) en is daarbuiten vlak: boven 8 kHz
    zit in YouTube-bronnen vooral ruis en codec-rommel, onder 100 Hz doet de hoogdoorlaat het werk."""
    def g(f):
        f = np.maximum(f, 1e-3)
        hp = 1.0 / np.sqrt(1 + (hp_hz / f) ** (2 * order)) if hp_hz else 1.0
        fc = np.clip(f, f_lo, f_hi)
        tl = 10 ** (tilt_db_oct * np.log2(fc / 1000) / 20)
        return hp * tl
    return g


# Eng/Int gebouwd uit dezelfde knipsels als Exh (geen eigen opname uit motorruimte of inlaat). De helling gaat dan
# naar de RST-mediaan van dat kanaal (gemeten, zie PROFILE: Eng helderder dan Exh, vooral bij Dec); de laag-shelf
# (minder uitlaatdreun) en de lichte aanwezigheid zijn een SCHATTING (geen RST-Int, weinig Eng/Exh-paren gemeten),
# daarom bewust mild. Een echte opname van dat onderdeel blijft beter.
DERIVED_TONE = {
    'Eng': {'shelf_hz': 150.0, 'shelf_db': -6.0, 'pres_hz': 2000.0, 'pres_db': 2.0, 'pres_oct': 1.2},
    'Int': {'shelf_hz': 200.0, 'shelf_db': -8.0, 'pres_hz': 3000.0, 'pres_db': 3.0, 'pres_oct': 1.0},
}


def derived_fn(ch):
    """Extra klankkleur (amplitude per frequentie) voor een afgeleid Eng/Int-kanaal, of None."""
    d = DERIVED_TONE.get(ch)
    if not d:
        return None

    def g(f):
        f = np.maximum(f, 1e-3)
        db = d['shelf_db'] / (1 + (f / d['shelf_hz']) ** 2)
        db = db + d['pres_db'] * np.exp(-0.5 * (np.log2(f / d['pres_hz']) / d['pres_oct']) ** 2)
        return 10 ** (db / 20)
    return g


def tilt_of(y):
    return rc.spec_feats(y / 32768.0)['tilt_db_oct']


def tilt_correction(cur, prof, key, o):
    """Correctie in dB/oct en het doel. 'range': binnen het RST-bereik niets doen, erbuiten naar de dichtste grens."""
    if o.get('tilt_target', 'range') == 'median':
        target = prof['tilt'][key]
    else:
        lo, hi = prof['tilt_range'][key]
        target = min(max(cur, lo), hi)
    corr = float(np.clip((target - cur) * o['tilt_strength'], -o['tilt_max'], o['tilt_max']))
    return corr, target


# ----------------------------------------------------------------------------- niveau
def loud(y):
    return rc.lufs(y / 32768.0)


def theil_sen(xs, ys):
    xs, ys = np.asarray(xs, float), np.asarray(ys, float)
    s = [(ys[j] - ys[i]) / (xs[j] - xs[i]) for i in range(len(xs)) for j in range(i + 1, len(xs)) if xs[j] != xs[i]]
    m = float(np.median(s)) if s else 0.0
    return m, float(np.median(ys - m * xs))


def granule_env(y, dat, rpms, target_fn, smooth=15):
    """Tijdvariërende gain voor een sweep: K-gewogen niveau per granule glad -> doelcurve."""
    kw = rc.kweight(y / 32768.0)
    e = np.array([np.mean(kw[dat[i]:dat[i + 1]] ** 2) + 1e-20 for i in range(len(dat) - 1)])
    lv = -0.691 + 10 * np.log10(e)
    lv = uniform_filter1d(median_filter(lv, size=min(smooth, len(lv)) | 1, mode='nearest'), smooth, mode='nearest')
    gdb = np.clip(np.array([target_fn(r) for r in rpms]) - lv, -18, 18)
    c = (dat[:-1] + dat[1:]) / 2
    return y * 10 ** (np.interp(np.arange(len(y)), c, gdb) / 20)


# ----------------------------------------------------------------------------- kanaal
def finish(ch, groups, idle=None, cyl=8, opts=None, log=print):
    """Bouw een heel kanaal 'in-game klaar'.

    groups: {'Acc': {'x': audio, 'offs': granulegrenzen, 'loops': [(rpm, cycli), ...]}, 'Dec': {...}}
            (Dec-loops in de volgorde waarin ze in de .txt moeten komen)
    idle:   None of {'y': kant-en-klare idle-loop (float), 'rpm': r, 'cycles': c, 'rel_db': optioneel}
    Geeft {'Acc': {'sweep': y, 'dat': dat, 'loops': [(rpm, cyc, y)]}, 'Dec': ..., 'idle': y|None, 'report': {...}}.
    """
    o = {**DEFAULTS, **(opts or {})}
    prof = PROFILE.get(ch, PROFILE['Exh'])
    res, rep = {}, {'kanaal': ch}
    all_srcs = {k: [(groups[k]['x'], groups[k]['offs'])] + list(groups[k].get('extra', [])) for k in ('Acc', 'Dec')}
    for gi, key in enumerate(('Acc', 'Dec')):
        other = 'Dec' if key == 'Acc' else 'Acc'
        own = all_srcs[key]
        # bron 0 en len(own) zijn de sweeps, de rest bestaande loops / constante opnames
        loop_srcs = set(range(1, len(own))) | set(range(len(own) + 1, len(own) + len(all_srcs[other])))
        t = granule_table(own + all_srcs[other], o['q_min'], loop_srcs)
        mine = t['src'] < len(own)
        tm = {**t, 'use': t['use'] & mine}
        # sweep-bereik uit de sweep-bron zelf; extra sweeps (andere Acc/Dec-stukken) verlengen het bereik zolang
        # ze er zonder gat op aansluiten (K6: Dec tot aan het redline uit meerdere terugvallen)
        lo, hi = usable_range({**t, 'use': t['use'] & (t['src'] == 0)})
        sx_ids = [0] + [int(i) for i in groups[key].get('sweep_extra') or []]
        if len(sx_ids) > 1 and o.get('sweep_union', True):
            lo2, hi2 = extend_range(t['rpm_s'][t['use'] & np.isin(t['src'], sx_ids)], lo, hi)
            if lo2 < lo - 1 or hi2 > hi + 1:
                log(f'     {key}-sweep verlengd met de extra {key}-stukken: {lo:.0f}-{hi:.0f} -> {lo2:.0f}-{hi2:.0f} rpm')
            lo, hi = lo2, hi2
        sweep, dat, trs = rebuild_sweep(tm, lo, hi, step=o['sweep_step'], seed=gi)
        lo, hi = usable_range(tm)
        loops, borrowed = [], []
        for li, (rpm, cyc) in enumerate(groups[key]['loops']):
            seq, got, _ = pick_loop_granules(tm, rpm, cyc, o['loop_tol'], seed=1000 * gi + li)
            if len(set(seq)) < min(cyc, 12):
                # te weinig eigen materiaal: aanvullen met de andere groep (beter dan hoorbaar herhalen)
                seq2, got2, _ = pick_loop_granules(t, rpm, cyc, o['loop_tol'], seed=1000 * gi + li)
                if len(set(seq2)) > len(set(seq)):
                    seq, got = seq2, got2
                    borrowed.append(rpm)
            n = max(128, int(round(cyc * K / rpm / 128)) * 128)
            y = build_loop(t, seq, n, cyc)
            y = even_cycles(y, cyc, o['cycle_even'])
            loops.append([rpm, cyc, y, len(set(seq)), got])
        if borrowed:
            log(f'     {key}-loop(s) {borrowed} aangevuld met {other}-materiaal (te weinig eigen cycli)')
        t = tm
        res[key] = {'sweep': sweep, 'dat': dat, 'rpms': trs, 'loops': loops}
        rep[key] = {'granules_bron': int(mine.sum()), 'bruikbaar': int(t['use'].sum()),
                    'bruikbaar_pct': round(100 * float(t['use'].sum()) / max(1, int(mine.sum())), 1), 'bereik': [round(lo), round(hi)],
                    'sweep_granules': int(len(dat) - 1), 'sweep_rpm': [round(trs[0]), round(trs[-1])]}
        order_note = (' (opgeslagen van laag naar hoog, zoals in RST ook voor Dec: de game kiest de granules op '
                      'toerental, dus dit is geen fout)') if key == 'Dec' else ''
        log(f'  [{ch} {key}] {rep[key]["bruikbaar"]}/{rep[key]["granules_bron"]} granules bruikbaar, '
            f'bereik {lo:.0f}-{hi:.0f} rpm -> sweep {len(dat)-1} granules {trs[0]:.0f}->{trs[-1]:.0f} rpm{order_note}')
        # weinig bruikbaar of veel smaller dan opgegeven: ook als '!'-regel (de webinterface toont die apart)
        decl = sorted(float(v) for v in (groups[key].get('decl') or ()) if v)
        why = []
        if rep[key]['granules_bron'] >= 6 and rep[key]['bruikbaar_pct'] < 50:
            why.append(f'maar {rep[key]["bruikbaar"]} van {rep[key]["granules_bron"]} cycli bruikbaar')
        if len(decl) == 2 and decl[1] > decl[0] * 1.3 and math.log(hi / lo) / math.log(decl[1] / decl[0]) < 0.6:
            why.append(f'bruikbaar bereik {lo:.0f}-{hi:.0f} rpm terwijl de {key}-selectie '
                       f'{decl[0]:.0f}-{decl[1]:.0f} rpm opgeeft')
        if why:
            msg = (f'{ch} {key}: ' + '; '.join(why) + ' (rommelige bron, knallen/wind, of verkeerde cilinders/RPM-schaal)')
            rep[key]['waarschuwing'] = msg
            log(f'     ! {msg}')
        thin = [f'{l[0]}({l[3]})' for l in loops if l[3] < min(l[1], 12)]
        if thin:
            log(f'     ! weinig verschillende cycli voor loop(s) {", ".join(thin)}: bron dun bij dat toerental')
        out_rng = [l[0] for l in loops if not (lo * 0.97 <= l[0] <= hi * 1.03)]
        if out_rng:
            log(f'     ! loop(s) {out_rng} buiten het opgenomen bereik {lo:.0f}-{hi:.0f}: pitch-correctie van een rand-granule')
        if key == 'Acc' and (hi < 3500 or hi / lo < 1.8):
            # RST-motoren beslaan ruwweg 900-7000+ rpm; een smal bereik wijst meestal op een verkeerd aantal
            # cilinders (cyclus 2x te lang/kort gemeten) of een te kort stuk opname
            msg = (f'Acc-bereik {lo:.0f}-{hi:.0f} rpm is verdacht smal: klopt het aantal cilinders ({cyl}) '
                   f'en de begin/eind-rpm van de sweep?')
            rep['waarschuwing'] = msg
            log(f'     ! {msg}')

    # --- klank: hoogdoorlaat + helling per groep (zelfde filter voor loops en sweep: in-game blenden ze).
    # De helling wordt gemeten NA de hoogdoorlaat en alleen bijgestuurd als ze buiten het RST-bereik valt.
    # Afgeleid kanaal (Eng/Int uit de Exh-knipsels): eerst het klankprofiel, dan de helling naar de RST-mediaan.
    f_fire = lambda r: r / 60 * cyl / 2
    extra = derived_fn(ch) if o.get('derived') else None
    if extra is not None:
        o = {**o, 'tilt_target': 'median'}
        dt = DERIVED_TONE[ch]
        log(f'  [{ch}] klankprofiel afgeleid kanaal: laag {dt["shelf_db"]:+.0f} dB onder ~{dt["shelf_hz"]:.0f} Hz, '
            f'{dt["pres_db"]:+.0f} dB rond {dt["pres_hz"] / 1000:g} kHz, helling naar de RST-mediaan voor {ch}')
        rep['afgeleid'] = dict(dt)
    for key in ('Acc', 'Dec'):
        r = res[key]
        lo_rpm = min([l[0] for l in r['loops']] + [float(r['rpms'][0])])
        hp = float(np.clip(o['hp_factor'] * f_fire(lo_rpm), 25, o['hp_max']))
        hp_only0 = tone_fn(hp, 0.0, order=o['hp_order'])
        hp_only = hp_only0 if extra is None else (lambda f, a=hp_only0: a(f) * extra(f))
        if r['loops']:
            cur = float(np.median([tilt_of(_fft_gain(l[2], hp_only)) for l in r['loops']]))
        else:
            cur = tilt_of(_fft_gain(r['sweep'], hp_only, circular=False))
        corr, target = tilt_correction(cur, prof, key, o)
        ex = _extra_tilt(o, key)
        if ex:
            log(f'  [{ch} {key}] stap 7: extra klankhelling {ex:+.2f} dB/oct')
            corr += ex
            target += ex
        fn0 = tone_fn(hp, corr, order=o['hp_order'])
        fn = fn0 if extra is None else (lambda f, a=fn0: a(f) * extra(f))
        r['sweep'] = _fft_gain(r['sweep'], fn, circular=False)
        for l in r['loops']:
            l[2] = _fft_gain(l[2], fn)
        lo_t, hi_t = prof['tilt_range'][key]
        rep[key].update({'hoogdoorlaat_hz': round(hp), 'helling_voor': round(cur, 2), 'helling_correctie': round(corr, 2),
                         'helling_rst_bereik': [lo_t, hi_t]})
        how = 'binnen RST-bereik, ongemoeid' if abs(corr) < 0.05 else f'-> {cur + corr:+.1f}'
        log(f'  [{ch} {key}] klank: hoogdoorlaat {hp:.0f} Hz, helling {cur:+.1f} dB/oct {how} '
            f'(RST {lo_t:+.1f}..{hi_t:+.1f})')
        if abs(target - cur - corr) > 0.5:
            log(f'     ! {key}: helling blijft {cur + corr:+.1f} dB/oct (max. correctie {o["tilt_max"]}); '
                f'de bron is erg {"dof" if cur < target else "scherp"}, een betere opname helpt meer dan EQ')
    idle_y = None
    if idle is not None:
        hp = float(np.clip(o['hp_factor'] * f_fire(idle['rpm']), 25, o['hp_max']))
        y0 = even_cycles(idle['y'], idle['cycles'], o['cycle_even'] * 0.5)
        if extra is not None:
            y0 = _fft_gain(y0, extra)
        cur = tilt_of(_fft_gain(y0, tone_fn(hp, 0.0, order=o['hp_order'])))
        corr, _ = tilt_correction(cur, prof, 'Idle', o)
        corr += _extra_tilt(o, 'Idle')
        idle_y = _fft_gain(y0, tone_fn(hp, corr, order=o['hp_order']))
        rep['idle_klank'] = {'hoogdoorlaat_hz': round(hp), 'helling_voor': round(cur, 2), 'helling_correctie': round(corr, 2)}

    # --- niveau: één doelcurve (dB per 1000 rpm), Dec en idle relatief
    acc = res['Acc']['loops']
    xs = [l[0] / 1000 for l in acc]
    ys = [loud(l[2]) for l in acc]
    slope, icpt = theil_sen(xs, ys) if len(acc) >= 2 else (prof['slope_med'], ys[0] if ys else 0)
    s_lo, s_hi = prof['slope']
    if o['slope_target'] == 'clamp':
        slope_c = float(np.clip(slope, s_lo, s_hi))
    elif o['slope_target'] == 'median' or not s_lo <= slope <= s_hi:
        # buiten het RST-bereik is de helling van een opname bijna altijd een opname-effect (automatische
        # versterking van telefoon/camera, auto die wegrijdt): dan de RST-mediaan, anders die van de bron
        slope_c = float(prof['slope_med'])
    else:
        slope_c = float(slope)
    try:
        sx = float(np.clip(float(o.get('slope_extra') or 0.0), -2.0, 2.0))
    except (TypeError, ValueError):
        sx = 0.0
    if sx:
        log(f'  [{ch}] stap 7: extra niveau-helling {sx:+.2f} dB/krpm')
        slope_c += sx
    top = max(xs) if xs else 6
    base = o['target_lufs'] - slope_c * top
    t_acc = lambda r: base + slope_c * r / 1000
    t_dec = lambda r: t_acc(r) + prof['dec_db']
    rep['niveau'] = {'bron_helling_db_krpm': round(slope, 2), 'doel_helling_db_krpm': round(slope_c, 2),
                     'doel_lufs_max': o['target_lufs'], 'dec_t.o.v._acc_db': prof['dec_db']}
    why = 'bron, binnen RST-bereik' if abs(slope_c - slope) < 1e-9 else f'RST {s_lo:+.1f}..{s_hi:+.1f}'
    log(f'  [{ch}] niveau: bron {slope:+.2f} dB/krpm -> doel {slope_c:+.2f} dB/krpm ({why}), luidste Acc '
        f'{o["target_lufs"]} LUFS, Dec {prof["dec_db"]:+.1f} dB')
    for key, tf in (('Acc', t_acc), ('Dec', t_dec)):
        r = res[key]
        for l in r['loops']:
            gdb = float(np.clip(tf(l[0]) - loud(l[2]), -24, 24))
            l[2], _ = _limit(l[2] * 10 ** (gdb / 20))
        r['sweep'] = granule_env(r['sweep'], r['dat'], r['rpms'], tf)
        r['sweep'], red = _limit(r['sweep'])
        if red > 3:
            log(f'     ! {key}-sweep: limiter {red:.1f} dB (pieken in de bron)')
    if idle_y is not None:
        rel = idle.get('rel_db')
        rel = prof['idle_db'] if rel in (None, '') else float(rel)
        # zelfde referentie als waarmee de RST-waarde gemeten is (refcompare, werkbank): gemiddelde van de 3 laagste
        # Acc-loops, niet alleen de laagste (scheelt bij een steile helling bijna 1 dB)
        ref = float(np.mean([t_acc(r) for r in sorted(l[0] for l in acc)[:3]]))
        gdb = float(np.clip(ref + rel - loud(idle_y), -30, 30))
        idle_y, red = _limit(idle_y * 10 ** (gdb / 20))
        rep['idle_t.o.v._laagste_acc_db'] = rel
        log(f'  [{ch} Idle] {rel:+.1f} dB t.o.v. de 3 laagste Acc-loops{" (limiter %.1f dB)" % red if red > 0.5 else ""}')

    # --- controle per loop: herhaling en pitch (zelfde maten als refcompare)
    bad = []
    for key in ('Acc', 'Dec'):
        for l in res[key]['loops']:
            m = rc.cycle_repetition(l[2], l[1]) or {}
            pe = rc.pitch_error_cents(l[2], l[0])
            l.append({'excess': m.get('excess'), 'adj': m.get('adj'), 'pitch_ct': pe})
            if (m.get('excess') or 0) > 0.15 or (pe is not None and abs(pe) > 15):
                bad.append(f'{key} {l[0]} (herhaling {m.get("excess")}, pitch {pe} ct)')
    rep['loops_twijfel'] = bad
    if bad:
        log(f'  [{ch}] ! {len(bad)} loop(s) nog afwijkend: ' + '; '.join(bad[:6]) + (' ...' if len(bad) > 6 else ''))
    res['idle'] = idle_y
    res['report'] = rep
    return res


def _limit(y):
    import core
    if np.max(np.abs(y)) <= CEIL:
        return y, 0.0
    return core.limit_circular(y, CEIL)


# ----------------------------------------------------------------------------- xml
def xml_ingame(text, dec_sweep_lo=None, idle_rpm=None, cylinders=None, channel=None, layout=None):
    """EngineSynth-xml zoals RST: blend-snelheden, NormEngineRPM-curve, granular-balans, MinRPM en (voor Exh en
    Eng) MasterVolume per motortype. idle_rpm=None laat MinRPM van de template staan."""
    import re
    t = text
    for attr, val in (('LoopRPMRate', '600'), ('GranularRPMRate', '800'), ('MaxXFadeRPMRange', '2000')):
        t = re.sub(fr'{attr}="[^"]*"', f'{attr}="{val}"', t, count=1)
    mv = master_volume_for(layout, cylinders) if channel in MASTER_VOLUME_CHANNELS else None
    if mv:
        t = re.sub(r'MasterVolume="[^"]*"', f'MasterVolume="{mv}"', t, count=1)
    if idle_rpm:
        t = re.sub(r'MinRPM="[^"]*"', f'MinRPM="{int(idle_rpm)}"', t, count=1)
    t = re.sub(r'(<VolumeCurve InputType="NormEngineRPM">).*?(</VolumeCurve>)',
               lambda m: m.group(1) + '\n      <Point Key="0" Value="1.35" />\n      <Point Key="0.05" Value="1" />'
                                      '\n      <Point Key="1" Value="1" />\n    ' + m.group(2), t, count=1, flags=re.S)
    if dec_sweep_lo:
        k = int(dec_sweep_lo)
        t = re.sub(r'(<GranularBalanceMinCurve>).*?(</GranularBalanceMinCurve>)',
                   lambda m: m.group(1) + f'\n    <Point Key="0" Value="0" />\n    <Point Key="{k - 1}" Value="0" />'
                                          f'\n    <Point Key="{k}" Value="1" />\n    <Point Key="10000" Value="1" />\n  '
                                          + m.group(2), t, count=1, flags=re.S)
    return t
