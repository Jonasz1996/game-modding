"""FSB5 (FMOD Sample Bank 5) lezen en schrijven, zoals het in de FH6 .assets.bank-bestanden zit.

Niet versleuteld: dit is gewoon het formaat van FMOD. Opbouw (little-endian, versie 1):

    0x00 'FSB5'  u32 versie (1)  u32 aantal samples  u32 grootte sampleheaders  u32 grootte naamtabel
         u32 grootte data  u32 codec (mode)  8 bytes nul  16 bytes hash  8 bytes extra      = 60 bytes
    per sample een u64:  bit 0 'er volgt een chunk', bits 1-4 frequentie-index, bit 5 kanalen-1,
         bits 6-33 data-offset / 16 (in de praktijk altijd een veelvoud van 32), bits 34-63 aantal frames
         gevolgd door chunks: u32 (bit 0 'nog een chunk', bits 1-24 grootte, bits 25-31 type) + data
    naamtabel (optioneel; FH6 gebruikt hem niet)
    data: per sample, elk begin op een veelvoud van 32 bytes

Codecs in FH6: 15 Vorbis (originelen), 16 FADPCM en 2 PCM16 (RevoluSound). ModLab schrijft altijd PCM16: dat kan
zonder encoder van FMOD en de game speelt het af (RST-banks met PCM16 werken in-game).
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

CODECS = {0: "none", 1: "PCM8", 2: "PCM16", 3: "PCM24", 4: "PCM32", 5: "PCMFLOAT", 6: "GCADPCM", 7: "IMAADPCM",
          8: "VAG", 9: "HEVAG", 10: "XMA", 11: "MPEG", 12: "CELT", 13: "AT9", 14: "XWMA", 15: "VORBIS",
          16: "FADPCM", 17: "OPUS"}
PCM16 = 2
VORBIS = 15
FREQ = {1: 8000, 2: 11000, 3: 11025, 4: 16000, 5: 22050, 6: 24000, 7: 32000, 8: 44100, 9: 48000}
FREQ_IDX = {v: k for k, v in FREQ.items()}
CH_CHANNELS, CH_FREQUENCY, CH_LOOP, CH_VORBIS = 1, 2, 3, 11
HEADER = struct.Struct("<4sIIIIII8s16s8s")
ALIGN = 32
MAX_SAMPLES = 4096


class FsbError(ValueError):
    pass


@dataclass
class Sample:
    frequency: int
    channels: int
    frames: int
    chunks: list = field(default_factory=list)   # [(type, bytes)]
    data: bytes = b""
    name: str | None = None

    @property
    def seconds(self):
        return self.frames / self.frequency if self.frequency else 0.0

    def chunk(self, kind):
        for t, b in self.chunks:
            if t == kind:
                return b
        return None


@dataclass
class Fsb:
    version: int
    codec: int
    samples: list
    hash: bytes = b"\0" * 16
    extra: bytes = b"\0" * 8
    zero: bytes = b"\0" * 8

    @property
    def codec_name(self):
        return CODECS.get(self.codec, f"codec {self.codec}")


def _bits(v, start, n):
    return (v >> start) & ((1 << n) - 1)


def parse(buf: bytes) -> Fsb:
    if len(buf) < HEADER.size or buf[:4] != b"FSB5":
        raise FsbError("geen FSB5-blok")
    magic, ver, n, shs, nts, ds, mode, zero, h, extra = HEADER.unpack_from(buf, 0)
    if ver != 1:
        raise FsbError(f"FSB5-versie {ver} wordt niet ondersteund (alleen 1)")
    if n > MAX_SAMPLES:
        raise FsbError(f"te veel samples ({n})")
    base = HEADER.size
    if base + shs + nts + ds > len(buf):
        raise FsbError("FSB5-blok is korter dan de header aangeeft")
    pos, end = base, base + shs
    raw = []
    for _ in range(n):
        if pos + 8 > end:
            raise FsbError("sampleheaders lopen voorbij hun grootte")
        (v,) = struct.unpack_from("<Q", buf, pos)
        pos += 8
        more = _bits(v, 0, 1)
        fi = _bits(v, 1, 4)
        ch = _bits(v, 5, 1) + 1
        off = _bits(v, 6, 28) * 16
        frames = _bits(v, 34, 30)
        chunks = []
        while more:
            (c,) = struct.unpack_from("<I", buf, pos)
            pos += 4
            more, size, kind = _bits(c, 0, 1), _bits(c, 1, 24), _bits(c, 25, 7)
            if pos + size > end:
                raise FsbError("sample-chunk loopt voorbij de sampleheaders")
            chunks.append((kind, bytes(buf[pos:pos + size])))
            pos += size
        freq = FREQ.get(fi, 0)
        for kind, b in chunks:
            if kind == CH_FREQUENCY and len(b) == 4:
                freq = struct.unpack("<I", b)[0]
            elif kind == CH_CHANNELS and len(b) == 1:
                ch = b[0]
        raw.append((off, Sample(freq, ch, frames, chunks)))
    names = [None] * n
    if nts:
        nb = base + shs
        for i in range(n):
            (o,) = struct.unpack_from("<I", buf, nb + 4 * i)
            e = buf.find(b"\0", nb + o, nb + nts)
            names[i] = bytes(buf[nb + o:e if e >= 0 else nb + nts]).decode("utf-8", "replace")
    dstart = base + shs + nts
    samples = []
    for i, (off, s) in enumerate(raw):
        stop = raw[i + 1][0] if i + 1 < n else ds
        if off > stop or stop > ds:
            raise FsbError("data-offsets kloppen niet")
        s.data = bytes(buf[dstart + off:dstart + stop])
        s.name = names[i]
        samples.append(s)
    return Fsb(ver, mode, samples, h, extra, zero)


def size_of(buf: bytes, start: int = 0) -> int:
    """Totale grootte van een FSB5-blok dat op start begint."""
    _, _, _, shs, nts, ds, *_ = HEADER.unpack_from(buf, start)
    return HEADER.size + shs + nts + ds


def _pad(n):
    return (-n) % ALIGN


def pcm16_data(sample: Sample) -> bytes:
    """Data van een PCM16-sample zonder de opvulling achteraan."""
    return sample.data[:sample.frames * sample.channels * 2]


def build(fsb: Fsb) -> bytes:
    """Schrijf een FSB5-blok. Data-blokken beginnen op een veelvoud van 32; de opvulling wordt nul."""
    heads, data = bytearray(), bytearray()
    for s in fsb.samples:
        if len(data) % ALIGN:
            data += b"\0" * _pad(len(data))
        off = len(data)
        if off // 16 >= 1 << 28:
            raise FsbError("FSB5 te groot")
        if s.frames >= 1 << 30:
            raise FsbError("sample te lang")
        chunks = list(s.chunks)
        fi = FREQ_IDX.get(s.frequency)
        chunks = [(k, b) for k, b in chunks if k not in (CH_FREQUENCY, CH_CHANNELS)]
        if fi is None:
            chunks.insert(0, (CH_FREQUENCY, struct.pack("<I", s.frequency)))
            fi = 0
        if s.channels > 2:
            chunks.insert(0, (CH_CHANNELS, bytes([s.channels])))
        ch_bit = 1 if s.channels == 2 else 0
        v = (1 if chunks else 0) | (fi << 1) | (ch_bit << 5) | ((off // 16) << 6) | (s.frames << 34)
        heads += struct.pack("<Q", v)
        for i, (kind, b) in enumerate(chunks):
            more = 1 if i + 1 < len(chunks) else 0
            heads += struct.pack("<I", more | (len(b) << 1) | (kind << 25)) + b
        data += s.data
    if len(data) % ALIGN:
        data += b"\0" * _pad(len(data))
    names = b""
    if any(s.name for s in fsb.samples):
        offs, tbl = bytearray(), bytearray()
        start = 4 * len(fsb.samples)
        for s in fsb.samples:
            offs += struct.pack("<I", start + len(tbl))
            tbl += (s.name or "").encode("utf-8") + b"\0"
        names = bytes(offs + tbl)
    # Header + sampleheaders + naamtabel samen eindigen op een veelvoud van 32 (zo schrijft FMOD het):
    # zonder naamtabel komt de opvulling achter de sampleheaders, anders achter de naamtabel.
    if names:
        names += b"\0" * _pad(HEADER.size + len(heads) + len(names))
    else:
        heads += b"\0" * _pad(HEADER.size + len(heads))
    hdr = HEADER.pack(b"FSB5", 1, len(fsb.samples), len(heads), len(names), len(data), fsb.codec,
                      fsb.zero, fsb.hash, fsb.extra)
    return hdr + bytes(heads) + names + bytes(data)


def pcm16_sample(pcm: bytes, frequency: int = 48000, channels: int = 1, loop=None) -> Sample:
    """Nieuwe PCM16-sample uit ruwe little-endian 16-bit data."""
    if len(pcm) % (2 * channels):
        raise FsbError("PCM-data heeft geen heel aantal frames")
    frames = len(pcm) // (2 * channels)
    chunks = []
    if loop:
        chunks.append((CH_LOOP, struct.pack("<II", int(loop[0]), int(loop[1]))))
    return Sample(frequency, channels, frames, chunks, bytes(pcm))
