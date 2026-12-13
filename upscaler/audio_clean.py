"""Opnames opschonen voor FH6-motorgeluid (draait in de ModLab-AI-worker).

Twee stappen, elk aan/uit:
  * voice:   stemmen (commentaar, gepraat) eruit met Demucs (htdemucs, bronscheiding). Uitkomst = alle stems behalve
             'vocals'. Motor, uitlaat, knallen en lage brom zitten in drums/bass/other en blijven staan.
  * denoise: breedbandige ruis (wind, hiss, ruis van de camera) verminderen met spectrale gating; smalle pieken
             (de harmonischen van de motor) blijven buiten het ruisprofiel. 0 = uit, 1 = maximaal; 0.4-0.6 volstaat meestal.
Lengte, samplerate en aantal kanalen blijven gelijk, zodat knippunten en toerentalbereiken in ModLab blijven kloppen.

Bewust NIET: spraakmodellen voor ruisonderdrukking (DeepFilterNet e.d.) - die zien een motor als ruis en halen hem weg.
Muziek onder een opname kan Demucs niet betrouwbaar van een motor scheiden (beide komen in drums/bass/other).
"""
from __future__ import annotations

import math

import numpy as np

DEMUCS_SR = 44100


def _resample(x: np.ndarray, sr_from: int, sr_to: int) -> np.ndarray:
    """x: (ch, n) float32."""
    if sr_from == sr_to:
        return x
    from scipy.signal import resample_poly
    g = math.gcd(int(sr_from), int(sr_to))
    return resample_poly(x, sr_to // g, sr_from // g, axis=-1).astype(np.float32)


def _fit(x: np.ndarray, n: int) -> np.ndarray:
    if x.shape[-1] >= n:
        return x[..., :n]
    return np.pad(x, [(0, 0)] * (x.ndim - 1) + [(0, n - x.shape[-1])])


def spectral_gate(x: np.ndarray, sr: int, strength: float) -> np.ndarray:
    """Ruisonderdrukking die motortonen spaart. Een motor draait in een YouTube-opname bijna altijd, dus 'het stilste
    stuk' bevat ook de motor en een gewone ruisfilter haalt dan de motor weg. Hier: ruisvloer per frequentie =
    20e percentiel over de tijd, daarna mediaan over ~700 Hz breed. Smalle pieken (harmonischen van de motor) vallen
    zo uit het ruisprofiel; breedbandige ruis (wind, hiss) blijft erin en wordt gedempt."""
    from scipy import signal
    nfft = 2048
    hop = nfft // 4
    _, _, Z = signal.stft(x, fs=sr, nperseg=nfft, noverlap=nfft - hop)
    mag = np.abs(Z)
    floor = np.percentile(mag, 20, axis=1)
    width = max(3, int(700 / (sr / nfft)) | 1)
    noise = signal.medfilt(floor, width)[:, None]
    over = 1.0 + 1.5 * strength
    keep = 1.0 - 0.85 * strength
    gain = np.clip((mag - over * noise) / np.maximum(mag, 1e-12), keep, 1.0)
    gain = signal.medfilt2d(gain.astype(np.float64), (3, 5))
    _, y = signal.istft(Z * gain, fs=sr, nperseg=nfft, noverlap=nfft - hop)
    return _fit(y[None, :].astype(np.float32), len(x))[0]


class Demucs:
    """Laadt htdemucs pas bij de eerste aanroep; unload() maakt het VRAM weer vrij."""

    def __init__(self, device: str, name: str = "htdemucs"):
        self.device, self.name, self.model = device, name, None

    def load(self):
        if self.model is None:
            from demucs.pretrained import get_model
            m = get_model(self.name)
            m.to(self.device).eval()
            self.model = m
        return self.model

    def unload(self):
        self.model = None

    def __call__(self, stereo: np.ndarray) -> dict:
        """stereo: (2, n) float32 op 44,1 kHz -> {stem: (2, n)}."""
        import torch
        from demucs.apply import apply_model
        m = self.load()
        x = torch.from_numpy(stereo).float()
        ref = x.mean(0)
        mu, sd = ref.mean(), ref.std() + 1e-8
        with torch.inference_mode():
            out = apply_model(m, ((x - mu) / sd)[None], device=self.device, split=True, overlap=0.25, progress=False)[0]
        out = out * sd + mu
        return {name: out[i].cpu().numpy() for i, name in enumerate(m.sources)}


def clean(audio: np.ndarray, sr: int, voice: bool = True, denoise: float = 0.5, separator=None) -> tuple:
    """audio: (n,) of (n, ch) float. -> (zelfde vorm float32, stappen[list[str]])."""
    a = np.asarray(audio, dtype=np.float32)
    mono = a.ndim == 1
    x = a[None, :] if mono else a.T.copy()          # (ch, n)
    n = x.shape[1]
    steps = []
    if n < sr // 2:
        raise ValueError("opname is te kort (minder dan een halve seconde)")
    if voice:
        if separator is None:
            raise ValueError("geen bronscheiding beschikbaar")
        st = x if x.shape[0] == 2 else np.repeat(x[:1], 2, axis=0) if x.shape[0] == 1 else x[:2]
        st44 = _resample(st, sr, DEMUCS_SR)
        stems = separator(st44)
        voc = stems.get("vocals")
        rest = sum(v for k, v in stems.items() if k != "vocals")
        e_all = float(np.mean(st44 ** 2)) + 1e-12
        share = float(np.mean(voc ** 2)) / e_all if voc is not None else 0.0
        y = _fit(_resample(np.asarray(rest, dtype=np.float32), DEMUCS_SR, sr), n)
        x = y.mean(0, keepdims=True) if x.shape[0] == 1 else (y if x.shape[0] == 2 else np.repeat(y.mean(0, keepdims=True), x.shape[0], 0))
        steps.append(f"stemmen verwijderd (Demucs; {share * 100:.0f}% van de energie was stem)")
    d = float(denoise or 0)
    if d > 0:
        d = min(d, 1.0)
        x = np.stack([spectral_gate(ch, sr, d) for ch in x]).astype(np.float32)
        steps.append(f"ruis verminderd (sterkte {d:.2f}; motortonen beschermd)")
    pk = float(np.max(np.abs(x))) if x.size else 0.0
    if pk > 0.99:
        x = x * (0.99 / pk)
        steps.append("piek begrensd")
    x = _fit(x, n)
    return (x[0] if mono else x.T.copy()), steps
