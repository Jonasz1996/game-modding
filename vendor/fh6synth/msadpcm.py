"""Microsoft ADPCM (WAVE_FORMAT_ADPCM, tag 0x0002) reader/writer, mono.

Byte-compatibel met het formaat in FH6 EngineSynth-zips (blockAlign 70 -> 128 samples/blok).
"""
import struct
import numpy as np

ADAPT = [230, 230, 230, 230, 307, 409, 512, 614, 768, 614, 512, 409, 307, 230, 230, 230]
COEFS = [(256, 0), (512, -256), (0, 0), (192, 64), (240, 0), (460, -208), (392, -232)]


def parse_wav(data: bytes):
    """Return dict met alle chunks (rauwe bytes) + geparste fmt."""
    assert data[:4] == b'RIFF' and data[8:12] == b'WAVE', 'geen RIFF/WAVE'
    chunks = []
    p = 12
    while p + 8 <= len(data):
        cid = data[p:p + 4].decode('latin1')
        sz = struct.unpack_from('<I', data, p + 4)[0]
        chunks.append((cid, data[p + 8:p + 8 + sz]))
        p += 8 + sz + (sz & 1)
    d = {'chunks': chunks}
    for cid, b in chunks:
        if cid == 'fmt ':
            tag, ch, sr, br, ba, bits = struct.unpack_from('<HHIIHH', b, 0)
            f = dict(tag=tag, channels=ch, rate=sr, byterate=br, blockalign=ba, bits=bits)
            if len(b) > 16:
                cb, spb, nc = struct.unpack_from('<HHH', b, 16)
                f.update(cbsize=cb, samples_per_block=spb,
                         coefs=[struct.unpack_from('<hh', b, 22 + 4 * i) for i in range(nc)])
            d['fmt'] = f
        elif cid == 'fact':
            d['fact'] = struct.unpack_from('<I', b, 0)[0]
        elif cid == 'data':
            d['data'] = b
    return d


def decode(data: bytes) -> np.ndarray:
    """Decodeer een MS-ADPCM mono wav naar int16 numpy-array."""
    w = parse_wav(data)
    f = w['fmt']
    assert f['tag'] == 2 and f['channels'] == 1, f
    ba, spb = f['blockalign'], f['samples_per_block']
    coefs = f['coefs']
    raw = w['data']
    out = []
    for off in range(0, len(raw), ba):
        blk = raw[off:off + ba]
        if len(blk) < 7:
            break
        pred = blk[0]
        delta, s1, s2 = struct.unpack_from('<hhh', blk, 1)
        c1, c2 = coefs[pred]
        o = [s2, s1]
        n = min(spb, 2 + (len(blk) - 7) * 2)
        for byte in blk[7:]:
            for nib in (byte >> 4, byte & 0xF):
                if len(o) >= n:
                    break
                sn = nib - 16 if nib & 8 else nib
                p_ = (s1 * c1 + s2 * c2) // 256 + sn * delta
                p_ = max(-32768, min(32767, p_))
                s2, s1 = s1, p_
                o.append(p_)
                delta = max(16, (ADAPT[nib] * delta) // 256)
        out.extend(o)
    pcm = np.array(out, dtype=np.int16)
    if 'fact' in w:
        pcm = pcm[:w['fact']]
    return pcm


def _encode_block(x, pred, delta0):
    c1, c2 = COEFS[pred]
    s2, s1 = int(x[0]), int(x[1])
    delta = delta0
    nibs = []
    err = 0
    for v in x[2:]:
        p_ = (s1 * c1 + s2 * c2) // 256
        e = int(v) - p_
        q = int(round(e / delta)) if delta else 0
        q = max(-8, min(7, q))
        rec = max(-32768, min(32767, p_ + q * delta))
        err += (int(v) - rec) ** 2
        nib = q & 0xF
        nibs.append(nib)
        s2, s1 = s1, rec
        delta = max(16, (ADAPT[nib] * delta) // 256)
    return err, nibs


def encode(pcm: np.ndarray, rate=48000, blockalign=70, fast=False) -> bytes:
    """Encodeer int16 mono naar MS-ADPCM wav (fmt 50 bytes + fact + data), zelfde layout als FH6."""
    pcm = np.asarray(pcm, dtype=np.int16)
    spb = (blockalign - 7) * 2 + 2
    n = len(pcm)
    nblocks = (n + spb - 1) // spb
    padded = np.zeros(nblocks * spb, dtype=np.int16)
    padded[:n] = pcm
    blocks = bytearray()
    for b in range(nblocks):
        x = padded[b * spb:(b + 1) * spb].astype(np.int64)
        # startdelta schatten uit de eerste verschillen
        d0 = max(16, int(np.mean(np.abs(np.diff(x[:16])))) if len(x) > 2 else 16)
        best = None
        for pred in range(7):
            for dd in ((d0,) if fast else (d0 // 2, d0, d0 * 2)):
                dd = max(16, min(32767, dd))
                err, nibs = _encode_block(x, pred, dd)
                if best is None or err < best[0]:
                    best = (err, pred, dd, nibs)
        _, pred, dd, nibs = best
        blk = bytearray(struct.pack('<Bhhh', pred, dd, int(x[1]), int(x[0])))
        for i in range(0, len(nibs), 2):
            blk.append((nibs[i] << 4) | nibs[i + 1])
        assert len(blk) == blockalign
        blocks += blk
    byterate = rate * blockalign // spb
    fmt = struct.pack('<HHIIHH', 2, 1, rate, byterate, blockalign, 4)
    fmt += struct.pack('<HHH', 32, spb, 7) + b''.join(struct.pack('<hh', *c) for c in COEFS)
    body = b'WAVE' + b'fmt ' + struct.pack('<I', len(fmt)) + fmt
    body += b'fact' + struct.pack('<II', 4, n)
    body += b'data' + struct.pack('<I', len(blocks)) + bytes(blocks)
    if len(blocks) & 1:
        body += b'\0'
    return b'RIFF' + struct.pack('<I', len(body)) + body
