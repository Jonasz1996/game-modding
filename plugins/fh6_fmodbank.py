"""FMOD Studio-banks van FH6 (.assets.bank) lezen en het geluid erin vervangen.

Niet versleuteld (bankversie 0x92). Opbouw van een .assets.bank, uitgezocht op 13-12-2026 aan de hand van
Backfire_V8, BOV_SportsCar_Small en Horn_Standard_ModernEuropeanSaloon uit media/ en de RevoluSound-versies in
mediapc/:

    RIFF 'FEV '
      FMT  (8 bytes: 0x92, 0x92)
      LIST 'PROJ'  (BNKI met de GUID, lege LIST's, SNDH, STDT, STBL, HASH, DEL, MUTE, REFI, PLAT)
        SNDH 12 bytes: u32 (3), u32 absolute offset van het FSB5-blok, u32 grootte van het FSB5-blok
      SND  opvulling tot een veelvoud van 32, daarna het FSB5-blok

De bijbehorende X.bank (506 bytes) heeft een lege SNDH en blijft altijd ongewijzigd. RevoluSound vervangt alleen
de .assets.bank met hetzelfde aantal geluiden; ModLab doet hetzelfde: nieuwe FSB5 in SND, SNDH en RIFF-grootte
bijwerken, de rest (BNKI-GUID, STBL, HASH) byte voor byte laten staan.

Afspelen: Vorbis-geluiden worden met de meegeleverde python-fsb5 (MIT, vendor/python_fsb5) terug in een Ogg-bestand
gezet; PCM16 wordt een WAV. FADPCM (alleen in RST-banks) kan ModLab niet afspelen of omzetten.
"""
from __future__ import annotations

import io
import struct
import subprocess
import sys
import wave
from dataclasses import dataclass
from pathlib import Path

from plugins import fh6_fsb5 as F

VENDOR = Path(__file__).resolve().parent.parent / "vendor" / "python_fsb5"
RATE = 48000
MAX_BANK = 64 * 1024 * 1024
MAX_SECONDS = 30.0


class BankError(ValueError):
    pass


@dataclass
class Bank:
    raw: bytes
    snd_pos: int      # offset van de SND-chunkheader
    fsb_pos: int      # absolute offset van het FSB5-blok
    fsb_size: int
    sndh_pos: int     # offset van de SNDH-data (12 bytes)
    fsb: F.Fsb

    @property
    def guid(self):
        i = self.raw.find(b"BNKI")
        return self.raw[i + 8:i + 24].hex() if i >= 0 else None


def _chunks(buf, pos, end):
    while pos + 8 <= end:
        cid = buf[pos:pos + 4]
        (size,) = struct.unpack_from("<I", buf, pos + 4)
        if pos + 8 + size > end:
            raise BankError(f"chunk {cid!r} loopt voorbij het einde")
        yield cid, pos, size
        pos += 8 + size + (size & 1)   # RIFF: oneven chunks krijgen een opvulbyte


def parse(raw: bytes) -> Bank:
    if len(raw) > MAX_BANK:
        raise BankError("bank is te groot")
    if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"FEV ":
        raise BankError("geen FMOD-bank (RIFF/FEV)")
    (riff,) = struct.unpack_from("<I", raw, 4)
    if riff + 8 != len(raw):
        raise BankError("RIFF-grootte klopt niet met de bestandsgrootte")
    sndh = snd = None
    for cid, pos, size in _chunks(raw, 12, len(raw)):
        if cid == b"LIST" and raw[pos + 8:pos + 12] == b"PROJ":
            for c2, p2, s2 in _chunks(raw, pos + 12, pos + 8 + size):
                if c2 == b"SNDH":
                    sndh = (p2, s2)
        elif cid == b"SND ":
            snd = (pos, size)
    if not snd:
        raise BankError("bank bevat geen geluid (geen SND-chunk): dit is waarschijnlijk de metadata-.bank, "
                        "gebruik de .assets.bank")
    if not sndh or sndh[1] != 12:
        raise BankError("SNDH-chunk ontbreekt of heeft een onbekende vorm")
    sp = sndh[0] + 8
    _, off, size = struct.unpack_from("<III", raw, sp)
    if raw[off:off + 4] != b"FSB5" or off + size > len(raw) or off < snd[0] + 8:
        raise BankError("SNDH wijst niet naar een FSB5-blok")
    try:
        fsb = F.parse(raw[off:off + size])
    except F.FsbError as e:
        raise BankError(str(e))
    return Bank(raw, snd[0], off, size, sp, fsb)


def replace_fsb(bank: Bank, fsb_bytes: bytes) -> bytes:
    """Nieuwe .assets.bank: zelfde bytes tot en met de SND-opvulling, nieuw FSB5-blok, sizes bijgewerkt."""
    if bank.fsb_pos + bank.fsb_size != len(bank.raw):
        raise BankError("er staat nog iets achter het FSB5-blok; deze bank kan ModLab niet veilig herschrijven")
    head = bytearray(bank.raw[:bank.fsb_pos])
    struct.pack_into("<I", head, bank.sndh_pos + 8, len(fsb_bytes))
    struct.pack_into("<I", head, bank.snd_pos + 4, bank.fsb_pos - bank.snd_pos - 8 + len(fsb_bytes))
    out = head + fsb_bytes
    struct.pack_into("<I", out, 4, len(out) - 8)
    return bytes(out)


def summary(bank: Bank):
    return {"codec": bank.fsb.codec_name, "count": len(bank.fsb.samples), "guid": bank.guid,
            "size": len(bank.raw),
            "samples": [{"i": i, "seconds": round(s.seconds, 3), "rate": s.frequency, "channels": s.channels,
                         "name": s.name} for i, s in enumerate(bank.fsb.samples)]}


# ------------------------------------------------------------------------------------------------ audio
def _fsb5lib():
    if str(VENDOR) not in sys.path:
        sys.path.insert(0, str(VENDOR))
    import fsb5  # noqa: E402
    return fsb5


def sample_audio(bank: Bank, i: int):
    """(bytes, mime) om af te spelen: Ogg voor Vorbis, WAV voor PCM16."""
    if not 0 <= i < len(bank.fsb.samples):
        raise BankError("geen geluid met dat nummer")
    s = bank.fsb.samples[i]
    if bank.fsb.codec == F.PCM16:
        return wav_bytes(F.pcm16_data(s), s.frequency, s.channels), "audio/wav"
    if bank.fsb.codec == F.VORBIS:
        lib = _fsb5lib()
        try:
            x = lib.load(bank.raw[bank.fsb_pos:bank.fsb_pos + bank.fsb_size])
            return x.rebuild_sample(x.samples[i]), "audio/ogg"
        except Exception as e:
            raise BankError(f"Vorbis terugzetten mislukt: {type(e).__name__}: {e}")
    raise BankError(f"afspelen van {bank.fsb.codec_name} wordt niet ondersteund")


def ffmpeg_pcm(data: bytes, rate=RATE, channels=1, max_seconds=MAX_SECONDS, timeout=60) -> bytes:
    """Willekeurig audiobestand -> ruwe s16le-PCM (mono, 48 kHz)."""
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-i", "pipe:0", "-t", str(max_seconds), "-f", "s16le",
           "-acodec", "pcm_s16le", "-ac", str(channels), "-ar", str(rate), "pipe:1"]
    try:
        r = subprocess.run(cmd, input=data, capture_output=True, timeout=timeout)
    except FileNotFoundError:
        raise BankError("ffmpeg ontbreekt")
    except subprocess.TimeoutExpired:
        raise BankError("omzetten duurde te lang")
    if r.returncode != 0 or not r.stdout:
        raise BankError("audio kon niet gelezen worden: " + r.stderr.decode("utf-8", "replace")[-300:].strip())
    return r.stdout[:len(r.stdout) - len(r.stdout) % (2 * channels)]


def sample_pcm(bank: Bank, i: int) -> bytes:
    """Geluid i als mono 48 kHz PCM16, ingekort tot het aantal frames uit de header."""
    s = bank.fsb.samples[i]
    if bank.fsb.codec == F.PCM16 and s.frequency == RATE and s.channels == 1:
        return F.pcm16_data(s)
    audio, _ = sample_audio(bank, i)
    pcm = ffmpeg_pcm(audio)
    want = int(round(s.frames * RATE / s.frequency)) if s.frequency else len(pcm) // 2
    return pcm[:want * 2]


def wav_bytes(pcm: bytes, rate=RATE, channels=1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def shape(pcm: bytes, gain_db=0.0, start=0.0, length=None, fade_ms=5.0, normalize=False) -> bytes:
    """Bewerk mono PCM16: inkorten (start/lengte in s), versterken, korte fade in/uit tegen klikken."""
    import numpy as np
    a = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
    s0 = max(0, int(round(float(start or 0) * RATE)))
    a = a[s0:]
    if length:
        a = a[:max(1, int(round(float(length) * RATE)))]
    if normalize and a.size:
        peak = float(np.max(np.abs(a))) or 1.0
        a *= 0.97 * 32767 / peak
    if gain_db:
        a *= 10 ** (float(gain_db) / 20)
    n = min(a.size // 2, int(RATE * float(fade_ms or 0) / 1000))
    if n > 0:
        ramp = np.linspace(0, 1, n, dtype=np.float32)
        a[:n] *= ramp
        a[-n:] *= ramp[::-1]
    return np.clip(a, -32768, 32767).astype("<i2").tobytes()


def build_pcm16(bank: Bank, pcms: list) -> bytes:
    """Nieuwe .assets.bank met precies evenveel geluiden als het origineel, allemaal PCM16 mono 48 kHz."""
    if len(pcms) != len(bank.fsb.samples):
        raise BankError(f"de bank heeft {len(bank.fsb.samples)} geluiden, er zijn er {len(pcms)} opgegeven")
    samples = []
    for i, pcm in enumerate(pcms):
        if not pcm:
            raise BankError(f"geluid {i + 1} is leeg")
        samples.append(F.pcm16_sample(pcm, RATE, 1))
    fsb = F.Fsb(1, F.PCM16, samples, bank.fsb.hash, bank.fsb.extra, b"\0" * 8)
    return replace_fsb(bank, F.build(fsb))
