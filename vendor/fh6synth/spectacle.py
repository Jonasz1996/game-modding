"""Spektakel-laag voor fh6synth: realistische basis, maar luider en agressiever.

- saturatie (zachte tanh-overdrive) voor 'rasp'
- low-shelf boost (meer laag/body op de uitlaat)
- synthetische overrun-pops en crackles in de Dec-loops/Dec-sweep (gas los), circulair zodat loops naadloos blijven
- licht in idle (af en toe een plof), niets in Acc (behalve saturatie/laag)

Presets: 'mild' (Stock/Street/Sport) en 'race' (Race-niveau, harder en meer knallen).
"""
import numpy as np
from scipy.signal import butter, sosfilt

SR = 48000

PRESETS = {
    'mild': {'drive': 1.6, 'low_shelf_db': 3.0, 'pop_density': 2.5, 'pop_level_db': -4.0, 'crackle': 0.35, 'idle_pops': 0.15},
    'race': {'drive': 2.4, 'low_shelf_db': 4.5, 'pop_density': 7.0, 'pop_level_db': 0.0, 'crackle': 0.7, 'idle_pops': 0.5},
}


def _low_shelf(x, db, f0=140.0):
    if not db:
        return x
    sos = butter(2, f0, btype='low', fs=SR, output='sos')
    n = min(len(x), SR // 2)
    low = sosfilt(sos, np.concatenate([x[-n:], x]))[n:]  # circulair (loops blijven naadloos)
    return x + low * (10 ** (db / 20) - 1)


def _saturate(x, drive):
    if not drive or drive <= 1.0:
        return x
    peak = np.max(np.abs(x)) + 1e-9
    y = np.tanh(drive * x / peak) / np.tanh(drive)
    return y * peak


def _pop(rng, kind='pop'):
    """Eén overrun-plof: lage dreun + gefilterde ruisstoot. Lengte 20-60 ms."""
    n = int(SR * rng.uniform(0.02, 0.06))
    t = np.arange(n) / SR
    tau = rng.uniform(0.004, 0.014)
    env = np.exp(-t / tau)
    env[:int(SR * 0.0008)] *= np.linspace(0, 1, int(SR * 0.0008))  # zeer korte attack
    thump = np.sin(2 * np.pi * rng.uniform(55, 130) * t) * np.exp(-t / (tau * 2.2))
    noise = rng.standard_normal(n)
    lo, hi = sorted(rng.uniform(150, 3500, 2))
    hi = max(hi, lo * 1.8)
    sos = butter(2, [lo, min(hi, 15000)], btype='band', fs=SR, output='sos')
    burst = sosfilt(sos, noise) * env
    burst /= np.max(np.abs(burst)) + 1e-9
    if kind == 'crackle':
        # cluster van 2-5 korte tikken
        out = np.zeros(n)
        for _ in range(rng.integers(2, 6)):
            k = rng.integers(0, max(1, n - 200))
            m = int(SR * rng.uniform(0.0015, 0.004))
            seg = rng.standard_normal(m) * np.exp(-np.arange(m) / (m / 4))
            out[k:k + m] += seg[:len(out[k:k + m])]
        sosh = butter(2, 1500, btype='high', fs=SR, output='sos')
        out = sosfilt(sosh, out)
        return out / (np.max(np.abs(out)) + 1e-9)
    return 0.55 * burst + 0.45 * thump / (np.max(np.abs(thump)) + 1e-9)


def add_pops(x, density, level_db, crackle, seed=0, circular=True):
    """Meng pops/crackles in x. density = gemiddeld aantal per seconde. level t.o.v. RMS*4 (≈ piekniveau)."""
    if density <= 0 or len(x) < 1000:
        return x
    rng = np.random.default_rng(seed)
    dur = len(x) / SR
    n_ev = rng.poisson(density * dur)
    ref = np.sqrt(np.mean(x ** 2)) * 4 + 1e-9
    y = x.copy()
    for _ in range(n_ev):
        kind = 'crackle' if rng.random() < crackle else 'pop'
        p = _pop(rng, kind) * ref * 10 ** ((level_db + rng.uniform(-4, 2)) / 20)
        pos = rng.integers(0, len(x))
        idx = pos + np.arange(len(p))
        if circular:
            np.add.at(y, idx % len(x), p)
        else:
            idx = idx[idx < len(x)]
            y[idx] += p[:len(idx)]
    return y


def process(name, x, preset, seed=0):
    """Pas spektakel toe op één bestand. name bepaalt de rol (Acc/Dec/Idle/sweep)."""
    p = PRESETS[preset] if isinstance(preset, str) else preset
    y = _low_shelf(x, p.get('low_shelf_db', 0))
    is_sweep = 'Sweep' in name
    if name.startswith('Dec') or ('_Dec_' in name and is_sweep):
        y = add_pops(y, p['pop_density'], p['pop_level_db'], p['crackle'], seed=seed, circular=not is_sweep)
    elif name.startswith('Idle'):
        y = add_pops(y, p.get('idle_pops', 0), p['pop_level_db'] - 6, p['crackle'], seed=seed, circular=True)
    y = _saturate(y, p.get('drive', 1.0))
    return y
