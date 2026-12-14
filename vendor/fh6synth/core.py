"""Kern van fh6synth: opnames -> FH6 EngineSynth-kanaal (loops, sweep, .dat, .txt, zip).

Formaat: zie ../FORMAT.md.
"""
import io
import os
import re
import shutil
import subprocess
import zipfile

import numpy as np
from scipy.signal import resample

import analysis as an
import msadpcm
import ziputil

SR = 48000
BLOCK = 128  # samples per MS-ADPCM-blok bij blockAlign 70


# ----------------------------------------------------------------------------- audio in/uit
def load_audio(path, start=None, end=None):
    """Audiobestand -> float64 mono 48 kHz (schaal int16). start/end in seconden (optioneel).

    WAV (PCM 8/16/24/32-bit, float, of MS-ADPCM) werkt zonder extra programma's.
    Andere formaten (flac, mp3, m4a, ogg ...) hebben ffmpeg nodig (in PATH).
    """
    path = str(path)
    with open(path, 'rb') as f:
        head = f.read(12)
    if head[:4] == b'RIFF' and head[8:12] == b'WAVE':
        data = open(path, 'rb').read()
        w = msadpcm.parse_wav(data)
        if w['fmt']['tag'] == 2:
            if w['fmt']['channels'] != 1:
                raise ValueError(f'{path}: MS-ADPCM stereo wordt niet ondersteund; zet eerst om naar PCM')
            x = msadpcm.decode(data).astype(np.float64)
            return _trim(_resample(x, w['fmt']['rate']), start, end)
        return _trim(_read_pcm_wav(path), start, end)
    if not shutil.which('ffmpeg'):
        raise SystemExit(f'{path}: geen WAV. Installeer ffmpeg (Debian: sudo apt install ffmpeg, '
                         f'Windows: winget install Gyan.FFmpeg) of zet de opname eerst om naar WAV.')
    cmd = ['ffmpeg', '-v', 'error', '-i', path, '-ac', '1', '-ar', str(SR), '-f', 's16le', '-']
    raw = subprocess.run(cmd, check=True, capture_output=True).stdout
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float64)
    return _trim(x, start, end)


def _read_pcm_wav(path):
    from scipy.io import wavfile
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')  # onbekende chunks (LIST, bext ...) zijn ok
        rate, x = wavfile.read(path)
    if x.dtype == np.uint8:
        x = (x.astype(np.float64) - 128) * 256
    elif x.dtype == np.int16:
        x = x.astype(np.float64)
    elif x.dtype == np.int32:  # 24- en 32-bit PCM komen als int32
        x = x.astype(np.float64) / 65536
    else:  # float
        x = x.astype(np.float64) * 32767
    if x.ndim == 2:
        x = x.mean(axis=1)
    return _resample(x, rate)


def _resample(x, rate):
    if rate == SR:
        return x
    from math import gcd
    from scipy.signal import resample_poly
    g = gcd(int(rate), SR)
    return resample_poly(x, SR // g, int(rate) // g)


def _trim(x, start, end):
    a = int(start * SR) if start else 0
    b = int(end * SR) if end else len(x)
    return x[a:b]


def to_int16(x, gain=1.0):
    return np.clip(np.round(x * gain), -32768, 32767).astype(np.int16)


IDLE_GAIN_DEFAULT = 2.0   # stationair standaard x2 (amplitude, = +6 dB) bovenop het niveau van de laagste Acc-loops
IDLE_CEIL_DB = -1.0       # plafond voor de idle na versterken


def limit_circular(y, ceil, lookahead_s=0.005):
    """Zachte look-ahead limiter die rond het loop-punt doorloopt (naad blijft naadloos).

    Geeft (signaal, max. gain-reductie in dB). Pieken boven 'ceil' worden vloeiend naar beneden gebracht in
    plaats van hard afgekapt; zo blijft de idle bij +6 dB schoon.
    """
    from scipy.ndimage import minimum_filter1d, uniform_filter1d
    la = max(1, int(lookahead_s * SR))
    need = np.minimum(1.0, ceil / np.maximum(np.abs(y), 1e-9))
    pad = min(len(y), la * 8)
    ext = np.concatenate([need[-pad:], need, need[:pad]])
    m = uniform_filter1d(minimum_filter1d(ext, size=2 * la + 1), size=2 * la + 1)
    g = m[pad:pad + len(y)]
    out = np.clip(y * g, -ceil, ceil)
    return out, -20 * np.log10(max(g.min(), 1e-6))


# ----------------------------------------------------------------------------- loops
def _piece(x, s, e, target_len, xf):
    """Bronstuk [s-xf, e+xf) zo resamplen dat de kern (s..e) precies target_len samples wordt."""
    a, b = max(0, s - xf), min(len(x), e + xf)
    seg = x[a:b]
    ratio = target_len / (e - s)
    n = max(4, int(round(len(seg) * ratio)))
    out = resample(seg, n)
    lead = int(round((s - a) * ratio))
    return out, lead


def build_loop(x, offs, gran_idx, total_len, cycles, xf_ms=4.0):
    """Maak een naadloze loop van `cycles` cycli en precies `total_len` samples.

    gran_idx: lijst granule-indexen (in offs) die cyclisch herhaald worden. Elke cyclus wordt
    geresampled naar total_len/cycles samples en met een korte cosinus-crossfade circulair
    overlap-geadd (dus ook de naad einde->begin is vloeiend).
    """
    xf = max(8, int(SR * xf_ms / 1000))
    out = np.zeros(total_len)
    wsum = np.zeros(total_len)
    bounds = np.round(np.arange(cycles + 1) * total_len / cycles).astype(int)
    for k in range(cycles):
        g = gran_idx[k % len(gran_idx)]
        s, e = int(offs[g]), int(offs[g + 1])
        tl = bounds[k + 1] - bounds[k]
        seg, lead = _piece(x, s, e, tl, xf)
        # venster: fade-in over de lead, fade-out over de staart
        n = len(seg)
        w = np.ones(n)
        tail = n - lead - tl
        if lead > 0:
            fi = min(2 * lead, n)
            w[:fi] = 0.5 - 0.5 * np.cos(np.pi * np.arange(fi) / fi)
        if tail > 0:
            m = min(2 * tail, n)
            w[n - m:] *= 0.5 + 0.5 * np.cos(np.pi * np.arange(m) / m)
        pos = (bounds[k] - lead + np.arange(n)) % total_len
        np.add.at(out, pos, seg * w)
        np.add.at(wsum, pos, w)
    return out / np.maximum(wsum, 1e-6)


def stitch_reversed(seg, dat, xf_ms=3.0):
    """Granules in omgekeerde volgorde aan elkaar zetten ZONDER klikken.

    Elke granule wordt met een stukje bronmateriaal ervoor/erna verlengd en met een cosinus-crossfade
    over de grens gelegd (overlap-add). Granulelengtes (en dus de .dat) blijven exact gelijk.
    """
    xf = max(8, int(SR * xf_ms / 1000))
    L = np.diff(dat)
    order = list(range(len(L)))[::-1]
    new_dat = np.concatenate([[0], np.cumsum([L[i] for i in order])]).astype(int)
    total = int(new_dat[-1])
    out = np.zeros(total + 2 * xf)
    wsum = np.zeros(total + 2 * xf)
    for k, i in enumerate(order):
        s, e = int(dat[i]), int(dat[i + 1])
        a, b = max(0, s - xf), min(len(seg), e + xf)
        piece = seg[a:b]
        lead, n = s - a, b - a
        w = np.ones(n)
        if lead > 0:
            w[:2 * lead if 2 * lead <= n else n] = 0.5 - 0.5 * np.cos(np.pi * np.arange(min(2 * lead, n)) / (2 * lead))
        tail = b - e
        if tail > 0:
            m = min(2 * tail, n)
            w[n - m:] *= 0.5 + 0.5 * np.cos(np.pi * np.arange(m) / m)
        pos = int(new_dat[k]) - lead + xf
        out[pos:pos + n] += piece * w
        wsum[pos:pos + n] += w
    y = out / np.maximum(wsum, 1e-6)
    return y[xf:xf + total], new_dat


def default_cycles(rpm, rpm_lo, rpm_hi, cmin=32, cmax=64):
    """Zoals de RST-loops: laagste loop ~32 cycli, hoogste 64, lineair daartussen."""
    if rpm_hi <= rpm_lo:
        return cmin
    return int(round(cmin + (cmax - cmin) * (rpm - rpm_lo) / (rpm_hi - rpm_lo)))


def loop_len(rpm, cycles):
    """Looplengte in samples: cycli * cycluslengte, afgerond op hele ADPCM-blokken (128 samples)."""
    return max(BLOCK, int(round(cycles * an.rpm_to_len(rpm) / BLOCK)) * BLOCK)


def pick_granules(offs, rpm, k=6, span=0.0, nmax=None):
    """Granule-indexen voor een loop op `rpm` en het gemiddelde toerental daarvan.

    span=0 (oud gedrag): de k aaneengesloten granules die het dichtst bij rpm liggen; build_loop herhaalt die,
    dus een loop van 32-64 cycli bestaat uit maar k verschillende cycli (hoorbaar als een vast patroon).
    span>0: minstens k, en daarna zoveel aaneengesloten granules als er binnen ±span van rpm liggen (tot nmax),
    in heen-en-terug-volgorde (1..n..2). Zo herhaalt de loop zich pas na 2n-2 cycli en sluit het einde aan op
    het begin zonder sprong in niveau of klank. build_loop zet elke granule op de exacte cycluslengte.
    """
    L = np.diff(offs)
    r = an.K / L
    # eerste en laatste granule overslaan: daar is geen bronmateriaal vóór/na voor de crossfade
    lo, hi = 1, len(L) - 1
    k = max(1, min(k, hi - lo))
    c = int(np.argmin(np.abs(r[lo:hi] - rpm))) + lo
    if span <= 0:
        a = max(lo, min(hi - k, c - k // 2))
        return list(range(a, a + k)), float(np.mean(r[a:a + k]))
    nmax = max(k, int(nmax or k))
    a = b = c
    while b - a + 1 < nmax:
        opts = []
        if a - 1 >= lo:
            opts.append((abs(r[a - 1] - rpm), -1))
        if b + 1 < hi:
            opts.append((abs(r[b + 1] - rpm), 1))
        if not opts:
            break
        dist, side = min(opts)
        if b - a + 1 >= k and dist > span * rpm:
            break  # minimum gehaald en de volgende granule valt buiten het venster
        if side < 0:
            a -= 1
        else:
            b += 1
    run = list(range(a, b + 1))
    seq = run + run[-2:0:-1] if len(run) > 2 else run
    return seq, float(np.mean(r[a:b + 1]))


# ----------------------------------------------------------------------------- kanaal bouwen
class Channel:
    """Eén EngineSynth-kanaal (bv. G_V8NM_Jonas_Race_1_Exh)."""

    def __init__(self, engine, ch, cfg, cylinders, log=print):
        self.engine, self.ch, self.cfg, self.cyl, self.log = engine, ch, cfg, cylinders, log
        self.base = engine  # zonder kanaal-suffix
        self.files = {}     # naam in zip -> bytes
        self.pcm = {}       # naam -> float array (voor normalisatie, vóór encoding)
        self.txt = {}

    # -- analyse van een sweep
    def _segment_src(self, c, label):
        """Audio + granulegrenzen van een sweep-bron. c: {'sweep', 'rpm_start', 'rpm_end', optioneel 'start_s',
        'end_s', 'guide' ({'t', 'r'}: curve uit de webinterface), 'segment' ('auto' | 'old' | 'curve')}.
        'auto' (standaard): cycli langs de toerentalcurve (meegestuurd of opnieuw met curve2) en de oude methode
        allebei proberen, de beste houden (rpmtrack.segment_auto). 'old' = alleen de oude analysis.segment."""
        x = load_audio(c['sweep'], c.get('start_s'), c.get('end_s'))
        r0, r1 = c['rpm_start'], c['rpm_end']
        how = c.get('segment', 'auto')
        g = c.get('guide')
        self.log(f'  [{self.ch} {label}] sweep {len(x)/SR:.1f}s, cyclusdetectie {r0}->{r1} rpm, {self.cyl} cil.'
                 + (', met curve uit de webinterface' if g and how != 'old' else ''))
        if how == 'old':
            offs, sc = an.segment(x, r0, r1, cylinders=self.cyl, verbose=c.get('verbose', False))
            weak, mode, note = an.segment.weak, an.segment.mode, ''
        else:
            import rpmtrack
            guide = (g['t'], g['r']) if isinstance(g, dict) and g.get('t') else None
            offs, sc, inf = rpmtrack.segment_auto(x, self.cyl, r0, r1, guide=guide, compare=(how != 'curve'))
            weak, mode = inf['weak'], inf['mode']
            alt = [f"{d['mode']} ncc {d['ncc']:.2f}" for d in inf['candidates'] if d['mode'] != mode]
            note = (f', vergeleken met {", ".join(alt)}' if alt else '') + (f' ({inf["note"]})' if inf.get('note') else '')
            if inf.get('scale', 1.0) != 1.0:
                note += f', curve x{inf["scale"]:g} geschaald naar de opgegeven rpm'
        L = np.diff(offs)
        self.log(f'     {len(L)} granules, {an.len_to_rpm(L[0]):.0f}->{an.len_to_rpm(L[-1]):.0f} rpm, '
                 f'NCC gem. {np.mean(sc):.2f}, onzeker {weak}, methode {mode}{note}')
        try:
            import rpmtrack
            for w in rpmtrack.audio_quality(x).get('warnings', []):
                if 'clipt' in w:  # de andere waarschuwingen gaan over de herkenning, die staat hierboven al
                    self.log(f'     ! {w}')
        except Exception:
            pass
        return x, offs

    def _sweep(self, key):
        return self._segment_src(self.cfg[key], key)

    def _steady(self, path, rpm, start=None, end=None):
        x = load_audio(path, start, end)
        offs, sc = an.segment(x, rpm, rpm, cylinders=self.cyl)
        return x, offs, sc

    def _loops(self, key, x, offs, rpms):
        c = self.cfg[key]
        steady = c.get('loops_from', {})  # {"3000": "pad.wav"} optioneel: aparte constante opnames
        cyc_over = {int(k): v for k, v in c.get('cycles', {}).items()} if isinstance(c.get('cycles'), dict) else {}
        lo, hi = min(rpms), max(rpms)
        out = []
        for rpm in rpms:
            cyc = cyc_over.get(rpm) or default_cycles(rpm, lo, hi)
            n = loop_len(rpm, cyc)
            if str(rpm) in steady:
                sx, so, sc = self._steady(steady[str(rpm)], rpm)
                # stabielste stuk van k granules
                k = min(8, len(so) - 3)
                best = max(range(1, len(sc) - k), key=lambda i: np.mean(sc[i:i + k]))
                idx, got = list(range(best, best + k)), an.K / np.mean(np.diff(so[best:best + k + 1]))
                y = build_loop(sx, so, idx, n, cyc)
            else:
                gpl = c.get('grains_per_loop', 'auto')
                if gpl == 'auto':  # zoveel mogelijk verschillende cycli (zie pick_granules)
                    idx, got = pick_granules(offs, rpm, 6, span=float(c.get('grain_span', 0.04)), nmax=cyc)
                else:
                    idx, got = pick_granules(offs, rpm, int(gpl))
                y = build_loop(x, offs, idx, n, cyc)
            if abs(got - rpm) / rpm > 0.05:
                self.log(f'     ! loop {rpm} rpm: dichtstbijzijnde bron is {got:.0f} rpm (pitch-correctie {got/rpm:.2f}x)')
            out.append((rpm, cyc, y))
        return out

    def build(self):
        out = self._build_ingame() if self.cfg.get('ingame', True) else self._build_classic()
        self._apply_role_gain(self.cfg.get('gain_db'))
        return out

    def _apply_role_gain(self, gains):
        """Extra niveau per rol uit stap 04 ('Dec luider') of 'Herbouwen' (bv. {"Dec": 6} = Dec-loops en Dec-sweep 6 dB luider).
        Idle (Idle_Dec_...) blijft zoals hij is; bij de in-game bouw vangt de limiter bij het encoderen pieken op."""
        if not isinstance(gains, dict):
            return
        done = []
        for role in ('Acc', 'Dec'):
            try:
                db = float(gains.get(role) or 0.0)
            except (TypeError, ValueError):
                continue
            if abs(db) < 0.05:
                continue
            g = 10 ** (db / 20)
            for k in list(self.pcm):
                if k.startswith(f'{role}_') or f'_{role}_Sweep_GS' in k:
                    self.pcm[k] = self.pcm[k] * g
            done.append(f'{role} {db:+.1f} dB')
        if done:
            self.log(f'  [{self.ch}] extra niveau per rol: ' + ', '.join(done))

    def _build_ingame(self):
        """Zelfde bestanden als _build_classic, maar met de in-game afwerking (ingame.py): schone oplopende
        sweep, loops zonder herhalingspatroon, niveau/klank naar RST-maatstaf. Uit te zetten met "ingame": false."""
        import ingame
        ch, base = self.ch, self.base
        groups = {}
        for key in ('Acc', 'Dec'):
            c = self.cfg[key]
            x, offs = self._sweep(key)
            L = np.diff(offs)
            rlo, rhi = np.percentile(an.K / L, [2, 98])
            rpms = c.get('loops')
            if not rpms:
                n = c.get('num_loops', 13)
                rpms = [int(round(v)) for v in np.linspace(rlo * 1.01, rhi * 0.99, n)]
            rpms = sorted(int(r) for r in rpms)
            if key == 'Dec':
                rpms = rpms[::-1]
            cyc_over = {int(k): v for k, v in c.get('cycles', {}).items()} if isinstance(c.get('cycles'), dict) else {}
            lo, hi = min(rpms), max(rpms)
            extra = []
            for r, path in c.get('loops_from', {}).items():  # constante opnames vullen de pool aan
                sx, so, _ = self._steady(path, int(r))
                extra.append((sx - np.mean(sx), so))
            sweep_extra = []  # bronnummers (0 = hoofdsweep) van de extra sweeps: die mogen het sweepbereik verlengen (K6)
            for i, e in enumerate(c.get('extra_sweeps') or [], 1):  # andere Acc/Dec-stukken: meer verschillende cycli
                try:
                    sx, so = self._segment_src(e, f'{key} extra {i}')
                except Exception as err:
                    self.log(f'     ! extra {key}-stuk {i} overgeslagen: {err}')
                    continue
                extra.append((sx - np.mean(sx), so))
                sweep_extra.append(len(extra))
            groups[key] = {'x': x - np.mean(x), 'offs': offs, 'extra': extra, 'sweep_extra': sweep_extra,
                           'loops': [(r, int(cyc_over.get(r) or default_cycles(r, lo, hi))) for r in rpms],
                           'decl': (c.get('rpm_start'), c.get('rpm_end'))}
        idle = self.cfg.get('Idle')
        idl = None
        if idle:
            rpm = int(idle['rpm'])
            cyc = int(idle.get('cycles', 32))
            sx, so, sc = self._steady(idle['file'], rpm, idle.get('start_s'), idle.get('end_s'))
            k = min(8, len(so) - 3)
            best = max(range(1, len(sc) - k), key=lambda i: np.mean(sc[i:i + k]))
            # idle: zoveel mogelijk verschillende stationaire cycli (zelfde pool-aanpak als de loops)
            t = ingame.granule_table([(sx - np.mean(sx), so)])
            seq, _, _ = ingame.pick_loop_granules(t, rpm, cyc, tol=0.04, seed=7) if t['use'].sum() >= 4 \
                else (list(range(best, best + k)), 0, 0)
            y = ingame.build_loop(t, seq, loop_len(rpm, cyc), cyc) if t['use'].sum() >= 4 \
                else build_loop(sx, so, seq, loop_len(rpm, cyc), cyc)
            rel = idle.get('rel_db')
            rel = None if rel in (None, '') else float(rel)
            if idle.get('gain') not in (None, ''):
                # zoals in de klassieke bouw: 'gain' (x2 = standaard) is een extra factor bovenop de verhouding
                # (rel_db of anders de RST-standaard per kanaal), zodat 'Idle luider/extra' ook hier werkt
                if rel is None:
                    rel = ingame.PROFILE.get(ch, ingame.PROFILE['Exh'])['idle_db']
                rel += 20 * np.log10(max(float(idle['gain']), 1e-3) / IDLE_GAIN_DEFAULT)
            idl = {'y': y - np.mean(y), 'rpm': rpm, 'cycles': cyc, 'rel_db': rel}
        opts = dict(self.cfg.get('ingame_opts') or {})
        if self.cfg.get('derive_from') and self.cfg.get('derive_from') != ch:
            opts['derived'] = True  # zelfde knipsels als een ander onderdeel: klankprofiel van dit kanaal (ingame.DERIVED_TONE)
        res = ingame.finish(ch, groups, idl, cyl=self.cyl, opts=opts, log=self.log)
        lines = {}
        for key in ('Acc', 'Dec'):
            r = res[key]
            prefix = f'{ch}_{key}_{base}'
            datn = f'{prefix}_{key}_Sweep_GS.dat'
            wavn = f'{datn}_ADPCM.wav'
            self.pcm[wavn] = r['sweep']
            self.files[datn] = ('\r\n'.join(str(int(v)) for v in r['dat']) + '\r\n').encode()
            ls = [f'ThrottleLevel,{key}', f'Granular,{datn},{wavn}']
            for i, (rpm, cyc, y, *_) in enumerate(r['loops'], 1):
                fn = f'{key}_{i:02d}_{key}_{rpm}_ADPCM.wav'
                self.pcm[fn] = y
                ls.append(f'Loop,{rpm},{fn},{cyc}')
            lines[key] = [f'{prefix}.txt', ls]
        if idl:
            fn = f'Idle_Dec_{idl["rpm"]}_ADPCM.wav'
            self.pcm[fn] = res['idle']
            self.idle_fn = fn
            lines['Dec'][1].append(f'Loop,{idl["rpm"]},{fn},{idl["cycles"]}')
        for key, (name, ls) in lines.items():
            self.files[name] = ('\r\n'.join(ls) + '\r\n').encode()
        self.idle_rpm = idl['rpm'] if idl else None
        self.dec_sweep_lo = int(res['Dec']['rpms'][0])
        self.ingame_report = res['report']
        self.ingame_done = True
        sp = self.cfg.get('spectacle')
        if sp:
            import spectacle
            for i, k in enumerate(sorted(self.pcm)):
                self.pcm[k] = spectacle.process(k, self.pcm[k], sp, seed=i)
            self.log(f'  [{self.ch}] spektakel: {sp}')
        eq = self.cfg.get('eq')
        if eq:
            self._apply_eq(eq)
        return self

    def _build_classic(self):
        ch, base = self.ch, self.base
        lines = {}
        for key in ('Acc', 'Dec'):
            c = self.cfg[key]
            x, offs = self._sweep(key)
            seg = x[offs[0]:offs[-1]]
            dat = offs - offs[0]
            # In alle onderzochte FH6/RST-sweeps loopt het toerental OPLOPEND (ook bij Dec).
            L = np.diff(dat)
            descending = an.K / L[0] > an.K / L[-1]
            if descending:
                order = c.get('dec_order', 'granules')
                if order == 'granules':
                    # eerste/laatste granule weglaten: daar ontbreekt bronmateriaal voor de crossfade
                    seg, dat = stitch_reversed(seg, dat[1:-1] if len(dat) > 6 else dat)
                elif order == 'audio':
                    seg = seg[::-1]
                    dat = (dat[-1] - dat)[::-1]
                self.log(f'     sweep dalend -> opgeslagen oplopend (dec_order={order})')
            # loops
            rlo, rhi = np.percentile(an.K / L, [2, 98])  # robuust tegen uitschieters aan de randen
            rpms = c.get('loops')
            if not rpms:
                n = c.get('num_loops', 13)
                rpms = [int(round(v)) for v in np.linspace(rlo * 1.01, rhi * 0.99, n)]
            rpms = sorted(int(r) for r in rpms)
            if key == 'Dec':
                rpms = rpms[::-1]
            loops = self._loops(key, x, offs, rpms)
            prefix = f'{ch}_{key}_{base}'
            datn = f'{prefix}_{key}_Sweep_GS.dat'
            wavn = f'{datn}_ADPCM.wav'
            self.pcm[wavn] = seg
            self.files[datn] = ('\r\n'.join(str(int(v)) for v in dat) + '\r\n').encode()
            ls = [f'ThrottleLevel,{key}', f'Granular,{datn},{wavn}']
            for i, (rpm, cyc, y) in enumerate(loops, 1):
                fn = f'{key}_{i:02d}_{key}_{rpm}_ADPCM.wav'
                self.pcm[fn] = y
                ls.append(f'Loop,{rpm},{fn},{cyc}')
            lines[key] = (f'{prefix}.txt', ls)
        # stationair: als laatste Loop-regel in de Dec-index
        idle = self.cfg.get('Idle')
        if idle:
            rpm = int(idle['rpm'])
            cyc = int(idle.get('cycles', 32))
            sx, so, sc = self._steady(idle['file'], rpm, idle.get('start_s'), idle.get('end_s'))
            k = min(8, len(so) - 3)
            best = max(range(1, len(sc) - k), key=lambda i: np.mean(sc[i:i + k]))
            y = build_loop(sx, so, list(range(best, best + k)), loop_len(rpm, cyc), cyc)
            fn = f'Idle_Dec_{rpm}_ADPCM.wav'
            self.pcm[fn] = y
            self.idle_fn = fn
            self.idle_gain = float(idle.get('gain', IDLE_GAIN_DEFAULT))
            self.idle_match = bool(idle.get('match', True))
            rel = idle.get('rel_db')
            self.idle_rel_db = None if rel in (None, '') else float(rel)
            lines['Dec'][1].append(f'Loop,{rpm},{fn},{cyc}')
            self.log(f'  [{ch} Idle] {rpm} rpm, {cyc} cycli, {len(y)/SR:.2f}s')
        for key, (name, ls) in lines.items():
            self.files[name] = ('\r\n'.join(ls) + '\r\n').encode()
        self.idle_rpm = int(idle['rpm']) if idle else None
        sp = self.cfg.get('spectacle')
        if sp:
            import spectacle
            for i, k in enumerate(sorted(self.pcm)):
                self.pcm[k] = spectacle.process(k, self.pcm[k], sp, seed=i)
            self.log(f'  [{self.ch}] spektakel: {sp}')
        eq = self.cfg.get('eq')
        if eq:
            self._apply_eq(eq)
        return self

    def _apply_eq(self, eq):
        """Eenvoudige klankkleur per kanaal, bv. motorruimte (Eng) dof, inlaat (Int) hoger/zachter.

        eq: {"highpass": Hz, "lowpass": Hz, "gain_db": dB}. Loops blijven naadloos (circulair gefilterd).
        """
        from scipy.signal import butter, sosfilt
        sos = []
        if eq.get('highpass'):
            sos.append(butter(2, eq['highpass'], btype='high', fs=SR, output='sos'))
        if eq.get('lowpass'):
            sos.append(butter(4, eq['lowpass'], btype='low', fs=SR, output='sos'))
        g = 10 ** (eq.get('gain_db', 0) / 20)
        for k, v in self.pcm.items():
            y = v
            for so in sos:
                n = min(len(y), SR // 2)
                # circulair: staart ervoor plakken zodat begin en einde van een loop blijven aansluiten
                z = sosfilt(so, np.concatenate([y[-n:], y]))[n:]
                y = z
            self.pcm[k] = y * g
        self.log(f'  [{self.ch}] EQ: {eq}')
        self.eq_gain_db = eq.get('gain_db', 0)

    def encode(self, peak_db=-3.0):
        if getattr(self, 'ingame_done', False):
            # niveaus liggen al vast (LUFS-doelcurve); alleen eq-gain en een zachte limiter op -1 dBFS
            import ingame
            g = 10 ** (getattr(self, 'eq_gain_db', 0) / 20)
            self.log(f'  [{self.ch}] in-game niveaus behouden (geen piek-normalisatie), MS-ADPCM encoderen ...')
            for k, v in self.pcm.items():
                y, _ = ingame._limit((v - np.mean(v)) * g)
                self.files[k] = msadpcm.encode(to_int16(y))
            return self
        peak = max(np.max(np.abs(v)) for v in self.pcm.values())
        gain = (32767 * 10 ** (peak_db / 20)) / peak if peak_db is not None and peak > 0 else 1.0
        # gain_db uit 'eq' moet hoorbaar blijven t.o.v. andere kanalen: normaliseer naar piek + gain_db
        gain *= 10 ** (min(0, getattr(self, 'eq_gain_db', 0)) / 20)
        idle_fn = getattr(self, 'idle_fn', None)
        idle_gain = getattr(self, 'idle_gain', 1.0)
        match_db = 0.0
        if idle_fn and getattr(self, 'idle_match', True) and getattr(self, 'idle_rel_db', None) is None:
            match_db = self._idle_match_db(idle_fn)
        self.log(f'  [{self.ch}] normaliseren: gain {20*np.log10(gain):+.1f} dB (zelfde voor alle bestanden), MS-ADPCM encoderen ...')
        for k, v in self.pcm.items():
            v = v - np.mean(v)  # DC-offset weg (voorkomt tikken bij overgangen)
            rel_db = getattr(self, 'idle_rel_db', None)
            if k == idle_fn and rel_db is not None:
                # Vaste verhouding: idle-RMS = gemiddelde RMS van Acc_01-03 + rel_db (bv. -9 dB zoals het origineel);
                # idle_gain is hier relatief t.o.v. de standaard (x2 = geen extra wijziging).
                rms = lambda a: float(np.sqrt(np.mean((a - np.mean(a)) ** 2)) + 1e-12)
                ref = [rms(w) for kk, w in sorted(self.pcm.items()) if re.match(r'^Acc_0[1-3]_', kk)]
                if ref:
                    want = float(np.mean(ref)) * 10 ** (rel_db / 20) * (idle_gain / IDLE_GAIN_DEFAULT)
                    tot = gain * want / rms(v)
                    y, red = limit_circular(v * tot, 32767 * 10 ** (IDLE_CEIL_DB / 20))
                    self.log(f'     idle: vaste verhouding {rel_db:+.1f} dB t.o.v. laagste Acc-loops (x{idle_gain/IDLE_GAIN_DEFAULT:g} extra), '
                             f'totaal {20*np.log10(tot/gain):+.1f} dB t.o.v. de rest; limiter max {red:.1f} dB')
                    self.files[k] = msadpcm.encode(to_int16(y))
                    continue
            if k == idle_fn and (idle_gain != 1 or match_db > 0):
                # Stationair los van de gedeelde normalisatie: eerst op niveau van de laagste Acc-loops
                # (alleen omhoog), dan x idle_gain erbovenop. Acc/Dec blijven exact gelijk.
                tot = gain * 10 ** (match_db / 20) * idle_gain
                y, red = limit_circular(v * tot, 32767 * 10 ** (IDLE_CEIL_DB / 20))
                self.log(f'     idle: niveau-aanpassing {match_db:+.1f} dB, x{idle_gain:g} ({20*np.log10(idle_gain):+.1f} dB), '
                         f'totaal {20*np.log10(tot/gain):+.1f} dB t.o.v. de rest; limiter max {red:.1f} dB, '
                         f'RMS {20*np.log10(np.sqrt(np.mean((y/32767)**2))+1e-12):.1f} dBFS')
                if red > 6:
                    self.log('     ! idle: limiter drukt >6 dB weg, geluid kan platter klinken; verlaag idle gain of neem de idle luider op')
                self.files[k] = msadpcm.encode(to_int16(y))
            else:
                self.files[k] = msadpcm.encode(to_int16(v, gain))
        return self

    def _idle_match_db(self, idle_fn):
        """dB die de idle omhoog moet om even luid (RMS) te zijn als de laagste Acc-loops. Nooit omlaag."""
        rms = lambda a: float(np.sqrt(np.mean((a - np.mean(a)) ** 2)) + 1e-12)
        ref = [rms(v) for k, v in sorted(self.pcm.items()) if re.match(r'^Acc_0[1-3]_', k)]
        if not ref:
            return 0.0
        return max(0.0, 20 * np.log10(float(np.mean(ref)) / rms(self.pcm[idle_fn])))

    def zip_bytes(self):
        return make_zip(self.files)


def make_zip(files):
    """Deflate-zip zoals de RST-mods: alfabetisch, datum 1980-01-01, MS-DOS, geen extra velden."""
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name in sorted(files):
            zi = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            zi.create_system = 0
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0x20  # archive-bit
            z.writestr(zi, files[name])
    return bio.getvalue()


# ----------------------------------------------------------------------------- xml
def engine_xml(template_text, min_rpm=None, master_volume=None):
    t = template_text
    if min_rpm is not None:
        t = re.sub(r'MinRPM="[^"]*"', f'MinRPM="{min_rpm}"', t, count=1)
    if master_volume is not None:
        t = re.sub(r'MasterVolume="[^"]*"', f'MasterVolume="{master_volume}"', t, count=1)
    return t


def patch_car_xml(text, channels, levels=('Stock', 'Street', 'Sport', 'Race'), rpm_scalar=None):
    """Laat Channel Engine/Exhaust/Intake (op gekozen niveaus) naar nieuwe motornamen wijzen.

    channels: {"Exhaust": "G_..._Exh", "Engine": "G_..._Eng", "Intake": "G_..._Int"}
    """
    for chname, eng in channels.items():
        def rep(m):
            tag = m.group(0)
            for lv in levels:
                tag = re.sub(fr'{lv}="[^"]*"', f'{lv}="{eng}"', tag)
            return tag
        text, n = re.subn(fr'<Channel Name="{chname}"[^>]*/>', rep, text)
        if n == 0:
            print(f'  ! Channel {chname} staat niet in de auto-xml: overgeslagen (zip en xml zijn wel gemaakt)')
    if rpm_scalar is not None:
        def rs(m):
            tag = m.group(0)
            for lv in levels:
                tag = re.sub(fr'{lv}="[^"]*"', f'{lv}="{rpm_scalar}"', tag)
            return tag
        text = re.sub(r'<Parameter Name="RPMScalar"[^>]*/>', rs, text)
    return text


def patch_car_levels(text, channels, car):
    """Auto-xml patchen volgens de car-config van een build: levels per kanaal (levels_by_channel, bv. een eigen
    Race-bank die blijft staan) of anders voor alle kanalen (levels), plus optioneel rpm_scalar."""
    lv_all = car.get('levels', ['Stock', 'Street', 'Sport', 'Race'])
    lbc = car.get('levels_by_channel') if isinstance(car.get('levels_by_channel'), dict) else {}
    for chname, eng in channels.items():
        text = patch_car_xml(text, {chname: eng}, lbc.get(chname, lv_all))
    if car.get('rpm_scalar') is not None:
        text = patch_car_xml(text, {}, lv_all, car.get('rpm_scalar'))
    return text


# ----------------------------------------------------------------------------- inspectie
def read_engine_zip(path):
    """Lees een EngineSynth-zip (Deflate/Deflate64/zstd; methode 22 = versleutelde game-zip -> EncryptedGameZip) -> dict met txt-regels, dat, gedecodeerde wav's."""
    z = ziputil.open_zip(path)
    res = {'files': z.namelist(), 'txt': {}, 'dat': {}, 'wav': {}}
    for n in z.namelist():
        b = z.read(n)
        if n.endswith('.txt'):
            res['txt'][n] = b.decode('latin1').replace('\r', '').strip().split('\n')
        elif n.endswith('.dat'):
            res['dat'][n] = np.array([int(v) for v in b.split()])
        elif n.endswith('.wav'):
            res['wav'][n] = b
    return res


# ----------------------------------------------------------------------------- klonen (alleen Deflate-zips)
def clone_engine(src_zip, new_engine, ch, spectacle_preset=None, peak_db=-3.0, log=print):
    """Kopieer een Deflate-motorzip onder een nieuwe naam (alle interne namen + .txt herschreven).

    Optioneel spektakel toepassen op alle wav's (decoderen -> bewerken -> opnieuw MS-ADPCM).
    new_engine = naam zonder kanaal-suffix. Geeft zip-bytes.
    """
    import spectacle
    z = ziputil.open_zip(src_zip)
    names = z.namelist()
    old_base = None
    for n in names:
        m = re.match(rf'^{ch}_(Acc|Dec)_(.+)\.txt$', n)
        if m:
            old_base = m.group(2)
    if not old_base:
        raise ValueError(f'{src_zip}: geen {ch}_Acc/Dec_*.txt gevonden')
    ren = lambda n: n.replace(old_base, new_engine)
    files, pcm = {}, {}
    for n in names:
        b = z.read(n)
        if n.endswith('.txt'):
            files[ren(n)] = b.decode('latin1').replace(old_base, new_engine).encode('latin1')
        elif n.endswith('.wav') and spectacle_preset:
            pcm[ren(n)] = msadpcm.decode(b).astype(np.float64)
        else:
            files[ren(n)] = b
    if pcm:
        for i, k in enumerate(sorted(pcm)):
            pcm[k] = spectacle.process(k, pcm[k], spectacle_preset, seed=i)
        peak = max(np.max(np.abs(v)) for v in pcm.values())
        gain = (32767 * 10 ** (peak_db / 20)) / peak
        for k, v in pcm.items():
            files[k] = msadpcm.encode(to_int16(v, gain), fast=True)
    log(f'  kloon {os.path.basename(src_zip)} -> {new_engine}_{ch}.zip ({len(files)} bestanden, spektakel={spectacle_preset})')
    return make_zip(files)


def clone_part(src_zip, new_base, spectacle_preset=None, peak_db=-3.0, log=print):
    """Eigen kopie van een bestaand motoronderdeel (Exh/Eng/Int/Trn/Tbo/DSC/CSC): geeft (code, zipnaam, zip-bytes).

    Het onderdeel wordt herkend aan de txt-prefix (channels.identify_zip); new_base = naam zonder kanaalsuffix.
    """
    import channels
    info = channels.identify_zip(src_zip)
    if not info['channel']:
        raise ValueError(f"{os.path.basename(src_zip)}: onderdeel niet herkend ({'; '.join(info['warnings'])})")
    code = info['channel']
    data = clone_engine(src_zip, new_base, code, spectacle_preset, peak_db, log)
    return code, f'{new_base}_{code}.zip', data


def retarget_car_xml(text, old_part, new_part):
    """Zet in een <AUTO>-Engine.xml alle Stock/Street/Sport/Race-verwijzingen naar old_part om naar new_part.

    old_part/new_part zijn zipnamen zonder .zip (met kanaalsuffix, bv. G_V8NM_Foo_1_Exh). Geeft (tekst, aantal).
    """
    n = 0

    def tag(m):
        nonlocal n
        t, k = m.group(0), 0
        for lv in ('Stock', 'Street', 'Sport', 'Race'):
            t, c = re.subn(fr'({lv}=")' + re.escape(old_part) + '"', fr'\g<1>{new_part}"', t)
            k += c
        n += k
        return t
    return re.sub(r'<Channel\b[^>]*/>', tag, text), n
