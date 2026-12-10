"""Microsoft ADPCM (WAVE_FORMAT_ADPCM, tag 0x0002) reader/writer, mono.

Byte-compatibel met het formaat in FH6 EngineSynth-zips (blockAlign 70 -> 128 samples/blok).

Encoder en decoder verwerken alle blokken tegelijk met numpy (de blokken zijn onafhankelijk; alleen
binnen een blok is het sample-voor-sample). De uitvoer is byte-identiek aan de oorspronkelijke
pure-Python versie: zelfde afronding (half-to-even), zelfde keuze bij gelijke fout (eerste kandidaat).
"""
import struct
import numpy as np

ADAPT = [230, 230, 230, 230, 307, 409, 512, 614, 768, 614, 512, 409, 307, 230, 230, 230]
COEFS = [(256, 0), (512, -256), (0, 0), (192, 64), (240, 0), (460, -208), (392, -232)]

_ADAPT = np.array(ADAPT, dtype=np.int64)
_COEFS = np.array(COEFS, dtype=np.int64)

_ENC_CHUNK = 512  # blokken per numpy-ronde: houdt de werkarrays klein genoeg voor de CPU-cache
_DELTA_MAX = 1 << 30  # alleen beschermt de decoder tegen int64-overflow bij corrupte data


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


# ----------------------------------------------------------------------------- decoder
def _decode_block_scalar(blk, spb, coefs):
    """Eén (eventueel kort) blok sample-voor-sample; alleen gebruikt voor een onvolledig laatste blok."""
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
    return o


def _decode_blocks(blk, spb, coefs):
    """Alle volledige blokken tegelijk. blk: uint8 (nblokken, blockalign) -> int16 (nblokken * n,)."""
    nb, ba = blk.shape
    n = min(spb, 2 + (ba - 7) * 2)
    pred = blk[:, 0].astype(np.int64)
    hdr = np.ascontiguousarray(blk[:, 1:7]).view('<i2')  # (nb, 3): delta, s1, s2
    delta = hdr[:, 0].astype(np.int64)
    s1 = hdr[:, 1].astype(np.int64)
    s2 = hdr[:, 2].astype(np.int64)
    c1, c2 = coefs[pred, 0], coefs[pred, 1]
    out = np.empty((nb, n), dtype=np.int64)
    out[:, 0], out[:, 1] = s2, s1
    body = blk[:, 7:]
    for t in range(n - 2):
        byte = body[:, t >> 1].astype(np.int64)
        nib = (byte & 0xF) if (t & 1) else (byte >> 4)
        sn = np.where(nib & 8, nib - 16, nib)
        p = ((s1 * c1 + s2 * c2) >> 8) + sn * delta
        np.clip(p, -32768, 32767, out=p)
        s2, s1 = s1, p
        out[:, t + 2] = p
        delta = np.minimum(_DELTA_MAX, np.maximum(16, (_ADAPT[nib] * delta) >> 8))
    return out.reshape(-1).astype(np.int16)


def decode(data: bytes) -> np.ndarray:
    """Decodeer een MS-ADPCM mono wav naar int16 numpy-array."""
    w = parse_wav(data)
    f = w['fmt']
    assert f['tag'] == 2 and f['channels'] == 1, f
    ba, spb = f['blockalign'], f['samples_per_block']
    coefs = f['coefs']
    raw = w['data']
    nfull = len(raw) // ba
    parts = []
    if nfull:
        blk = np.frombuffer(raw, dtype=np.uint8, count=nfull * ba).reshape(nfull, ba)
        parts.append(_decode_blocks(blk, spb, np.array(coefs, dtype=np.int64)))
    tail = raw[nfull * ba:]
    if len(tail) >= 7:
        parts.append(np.array(_decode_block_scalar(tail, spb, coefs), dtype=np.int16))
    pcm = np.concatenate(parts) if parts else np.zeros(0, dtype=np.int16)
    if 'fact' in w:
        pcm = pcm[:w['fact']]
    return pcm


# ----------------------------------------------------------------------------- encoder
def _encode_blocks(X, blockalign, fast):
    """X: int64 (nb, spb) -> uint8 (nb, blockalign).

    Per blok worden 7 voorspellers x (1 of 3) startdeltas geprobeerd; de kandidaat met de kleinste
    kwadratische fout wint (bij gelijkspel de eerste in volgorde pred, delta). Alle kandidaten van
    alle blokken lopen parallel door dezelfde 126 samplestappen.
    """
    nb, spb = X.shape
    # startdelta schatten uit de eerste verschillen (zoals voorheen: int() van het gemiddelde)
    d0 = np.maximum(16, np.abs(np.diff(X[:, :16], axis=1)).mean(axis=1).astype(np.int64))
    dds = d0[:, None] if fast else np.stack([d0 // 2, d0, d0 * 2], axis=1)
    dds = np.clip(dds, 16, 32767)
    nd = dds.shape[1]
    ncand = 7 * nd
    pred_idx = np.repeat(np.arange(7), nd)          # kandidaat-volgorde: pred-major, delta-minor
    c1 = _COEFS[pred_idx, 0][None, :]
    c2 = _COEFS[pred_idx, 1][None, :]
    delta0 = np.tile(dds, (1, 7))                   # (nb, ncand)
    delta = delta0.copy()
    s2 = np.repeat(X[:, 0:1], ncand, axis=1)
    s1 = np.repeat(X[:, 1:2], ncand, axis=1)
    err = np.zeros((nb, ncand), dtype=np.int64)
    nibs = np.empty((spb - 2, nb, ncand), dtype=np.uint8)
    for t in range(spb - 2):
        v = X[:, t + 2:t + 3]
        p = (s1 * c1 + s2 * c2) >> 8                # == // 256 (vloerdeling)
        q = np.rint((v - p) / delta)                # half-to-even, zoals round()
        np.clip(q, -8, 7, out=q)
        q = q.astype(np.int64)
        rec = np.clip(p + q * delta, -32768, 32767)
        d = v - rec
        err += d * d
        nib = q & 15
        nibs[t] = nib
        s2, s1 = s1, rec
        delta = np.maximum(16, (_ADAPT[nib] * delta) >> 8)
    rows = np.arange(nb)
    best = np.argmin(err, axis=1)                   # eerste minimum == strikte '<' in de oude lus
    bn = nibs[:, rows, best].T                      # (nb, spb-2)
    blk = np.empty((nb, blockalign), dtype=np.uint8)
    blk[:, 0] = pred_idx[best]
    hdr = np.stack([delta0[rows, best], X[:, 1], X[:, 0]], axis=1).astype('<i2')
    blk[:, 1:7] = hdr.view(np.uint8).reshape(nb, 6)
    blk[:, 7:] = (bn[:, 0::2] << 4) | bn[:, 1::2]
    return blk


def encode(pcm: np.ndarray, rate=48000, blockalign=70, fast=False) -> bytes:
    """Encodeer int16 mono naar MS-ADPCM wav (fmt 50 bytes + fact + data), zelfde layout als FH6."""
    pcm = np.asarray(pcm, dtype=np.int16)
    spb = (blockalign - 7) * 2 + 2
    n = len(pcm)
    nblocks = (n + spb - 1) // spb
    padded = np.zeros(nblocks * spb, dtype=np.int16)
    padded[:n] = pcm
    X = padded.reshape(nblocks, spb).astype(np.int64)
    out = np.empty((nblocks, blockalign), dtype=np.uint8)
    for a in range(0, nblocks, _ENC_CHUNK):
        out[a:a + _ENC_CHUNK] = _encode_blocks(X[a:a + _ENC_CHUNK], blockalign, fast)
    blocks = out.tobytes()
    byterate = rate * blockalign // spb
    fmt = struct.pack('<HHIIHH', 2, 1, rate, byterate, blockalign, 4)
    fmt += struct.pack('<HHH', 32, spb, 7) + b''.join(struct.pack('<hh', *c) for c in COEFS)
    body = b'WAVE' + b'fmt ' + struct.pack('<I', len(fmt)) + fmt
    body += b'fact' + struct.pack('<II', 4, n)
    body += b'data' + struct.pack('<I', len(blocks)) + bytes(blocks)
    if len(blocks) & 1:
        body += b'\0'
    return b'RIFF' + struct.pack('<I', len(body)) + body
