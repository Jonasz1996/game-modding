"""Lezen van de FH6 livery-bibliotheek (media/Livery/*.zip): Grub-bundles (.modelbin vinyl-vormen, .swatchbin
decal-texturen). Deze bestanden zijn gewone Deflate-zips met onversleutelde bundles.

Bundle-indeling (versie 1.1, zie ook Nenkai/ForzaTools, MIT):
  header  : 'burG' (u32 0x47727562 LE), major u8, minor u8, u16 0, headerSize u32, totalSize u32, blobCount u32
  blob    : 0x18 bytes per blob: tag u32, major u8, minor u8, metaCount u16, metaOffset u32, dataOffset u32,
            dataSize u32, u32
  metadata: 8 bytes per item: tag u32, flags u16 (size = flags >> 4), relOffset u16 (vanaf het item zelf)

Een vinyl-vorm is een 2D-mesh: VerB 0 = POSITION als R16G16B16A16_SNORM, IndB = driehoekslijst (u16/u32). De
laatste 32 bytes van de Mesh-blob zijn schaal (vec4) en offset (vec4) voor de posities.
Een decal-textuur (TXCB) is BC7 (sRGB), 1 mip-level, meestal 256x256. Eigen decals schrijven we als BC3 met dezelfde
grootte (BC3 en BC7 zijn allebei 1 byte per pixel), zodat alleen de coderings-parameter in de TXCH-header verandert.
"""
from __future__ import annotations

import io
import struct

import numpy as np

MAGIC = b"burG"
DXGI_R16G16B16A16_SNORM = 13
DXGI_R16_UINT = 57
DXGI_R32_UINT = 42
# Params[0] in de TXCH-header -> formaat (index in Nenkai's encodingToDxgiFormats)
ENC_BC1, ENC_BC3, ENC_BC7, ENC_RGBA8 = 0, 2, 9, 13
ENC_NAMES = {0: "BC1", 1: "BC2", 2: "BC3", 3: "BC4", 5: "BC5", 9: "BC7", 13: "RGBA8"}
PIL_BCN = {0: 1, 1: 2, 2: 3, 3: 4, 5: 5, 9: 7}


class BundleError(ValueError):
    pass


def _tag(b):
    return b[::-1].decode("latin1")


def parse_bundle(d: bytes):
    """-> {"version": (maj, min), "blobs": [{tag, ver, data, data_off, metas: [{tag, data, off}]}]}"""
    if len(d) < 0x14 or d[:4] != MAGIC:
        raise BundleError("geen Grub-bundle")
    maj, mi = d[4], d[5]
    if mi < 1:
        raise BundleError(f"bundle-versie {maj}.{mi} wordt niet ondersteund")
    _hs, _ts, n = struct.unpack_from("<III", d, 8)
    if n > 256:
        raise BundleError("onwaarschijnlijk aantal blobs")
    blobs = []
    for i in range(n):
        o = 0x14 + i * 0x18
        if o + 0x18 > len(d):
            raise BundleError("bundle afgekapt")
        tag = _tag(d[o:o + 4])
        mc, mo, do, ds = struct.unpack_from("<HIII", d, o + 6)
        if do + ds > len(d):
            raise BundleError(f"blob {tag} valt buiten het bestand")
        metas = []
        for j in range(mc):
            m = mo + j * 8
            fl, rel = struct.unpack_from("<HH", d, m + 4)
            size = fl >> 4
            metas.append({"tag": _tag(d[m:m + 4]), "data": d[m + rel:m + rel + size], "off": m + rel})
        blobs.append({"tag": tag, "ver": (d[o + 4], d[o + 5]), "data": d[do:do + ds], "data_off": do, "metas": metas})
    return {"version": (maj, mi), "blobs": blobs}


def _blob(b, tag, idx=0):
    hits = [x for x in b["blobs"] if x["tag"] == tag]
    if len(hits) <= idx:
        raise BundleError(f"blob {tag} ontbreekt")
    return hits[idx]


def _buffer(data):
    cnt, _tot, width, _ne, _pad, fmt = struct.unpack_from("<IIHBBi", data, 0)
    raw = data[16:16 + cnt * width]
    if len(raw) < cnt * width:
        raise BundleError("buffer afgekapt")
    return cnt, width, fmt, raw


# ---------------------------------------------------------------------------------------------- vinyl-vormen
def vinyl_mesh(d: bytes):
    """-> (punten Nx2 float32, driehoeken Mx3 int) in game-eenheden (y omhoog)."""
    b = parse_bundle(d)
    cnt, width, fmt, raw = _buffer(_blob(b, "VerB", 0)["data"])
    if fmt != DXGI_R16G16B16A16_SNORM or width < 4:
        raise BundleError(f"onbekend positieformaat {fmt}")
    pos = np.frombuffer(raw, dtype="<i2").reshape(cnt, width // 2)[:, :2].astype(np.float32) / 32767.0
    mesh = _blob(b, "Mesh")["data"]
    if len(mesh) >= 32:
        sx, sy, _, _ = struct.unpack_from("<4f", mesh, len(mesh) - 32)
        ox, oy, _, _ = struct.unpack_from("<4f", mesh, len(mesh) - 16)
        if 0 < abs(sx) < 100 and 0 < abs(sy) < 100:
            pos = pos * np.array([sx, sy], np.float32) + np.array([ox, oy], np.float32)
    icnt, iw, ifmt, iraw = _buffer(_blob(b, "IndB")["data"])
    if iw == 2:
        idx = np.frombuffer(iraw, dtype="<u2")
    elif iw == 4:
        idx = np.frombuffer(iraw, dtype="<u4")
    else:
        raise BundleError(f"onbekende indexbreedte {iw}")
    idx = idx[: len(idx) // 3 * 3].astype(np.int64).reshape(-1, 3)
    if len(idx) and idx.max() >= cnt:
        raise BundleError("index buiten de vertexbuffer")
    return pos, idx


def vinyl_svg(d: bytes, color="#e8e6ef", size=None, pad=0.04):
    pos, tri = vinyl_mesh(d)
    if not len(pos):
        raise BundleError("lege vorm")
    lo, hi = pos.min(0), pos.max(0)
    span = float(max(hi[0] - lo[0], hi[1] - lo[1], 1e-6))
    p = (pos - lo) / span
    p[:, 1] = (hi[1] - lo[1]) / span - p[:, 1]           # y omlaag voor SVG
    w, h = float((hi[0] - lo[0]) / span), float((hi[1] - lo[1]) / span)
    k = 1000.0
    parts = []
    for a, b2, c in tri:
        (x1, y1), (x2, y2), (x3, y3) = p[a] * k, p[b2] * k, p[c] * k
        parts.append(f"M{x1:.1f} {y1:.1f}L{x2:.1f} {y2:.1f}L{x3:.1f} {y3:.1f}Z")
    pd = pad * k
    vb = f"{-pd:.1f} {-pd:.1f} {w * k + 2 * pd:.1f} {h * k + 2 * pd:.1f}"
    dim = f' width="{size}" height="{size}"' if size else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{vb}"{dim}>'
            f'<path fill="{color}" stroke="{color}" stroke-width="1.2" stroke-linejoin="round" d="{"".join(parts)}"/></svg>')


# ---------------------------------------------------------------------------------------------- decal-texturen
def texture_info(d: bytes):
    """-> dict met width, height, mips, encoding, color_profile, data_off, data_size, enc_off (absolute offsets)."""
    b = parse_bundle(d)
    blob = _blob(b, "TXCB")
    meta = next((m for m in blob["metas"] if m["tag"] == "TXCH"), None)
    if not meta or len(meta["data"]) < 0x2C:
        raise BundleError("TXCH-header ontbreekt")
    m = meta["data"]
    o1, _o2 = struct.unpack_from("<II", m, 0)
    w, h, _depth, _slices, mips, _bits, trans, _cp2, cp = struct.unpack_from("<iiIHBBIII", m, 24)
    if o1 + 8 > len(m):
        raise BundleError("TXCH-parameters ontbreken")
    vo, _nx = struct.unpack_from("<ii", m, o1)
    if vo < 0 or vo + 4 > len(m):
        raise BundleError("TXCH-parameter buiten de header")
    enc = struct.unpack_from("<i", m, vo)[0]
    return {"width": w, "height": h, "mips": mips, "transcoding": trans, "encoding": enc,
            "format": ENC_NAMES.get(enc, f"#{enc}"), "srgb": bool(cp), "data_off": blob["data_off"],
            "data_size": len(blob["data"]), "enc_off": meta["off"] + vo, "data": blob["data"]}


def _blocks_size(w, h):
    return ((w + 3) // 4) * ((h + 3) // 4) * 16


def decode_texture(d: bytes):
    """-> PIL.Image RGBA van mip 0."""
    from PIL import Image
    t = texture_info(d)
    w, h = t["width"], t["height"]
    if not (0 < w <= 4096 and 0 < h <= 4096):
        raise BundleError("onwaarschijnlijke textuurgrootte")
    if t["transcoding"] > 1:
        raise BundleError("getranscodeerde textuur wordt niet ondersteund")
    enc = t["encoding"]
    if enc == ENC_RGBA8:
        return Image.frombytes("RGBA", (w, h), t["data"][: w * h * 4])
    if enc not in PIL_BCN:
        raise BundleError(f"textuurformaat {t['format']} wordt niet ondersteund")
    pw, ph = (w + 3) // 4 * 4, (h + 3) // 4 * 4
    bpb = 8 if enc in (0, 3) else 16
    need = (pw // 4) * (ph // 4) * bpb
    img = Image.frombytes("RGBA", (pw, ph), t["data"][:need], "bcn", PIL_BCN[enc])
    return img.crop((0, 0, w, h)) if (pw, ph) != (w, h) else img


def texture_png(d: bytes, bg=None):
    img = decode_texture(d)
    if bg:
        from PIL import Image
        base = Image.new("RGBA", img.size, bg)
        base.alpha_composite(img)
        img = base
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------------------------- BC3-encoder
def _to565(c):
    c = c.astype(np.int32)
    return ((c[..., 0] * 31 + 127) // 255 << 11) | ((c[..., 1] * 63 + 127) // 255 << 5) | ((c[..., 2] * 31 + 127) // 255)


def _from565(v):
    r = (v >> 11) & 31
    g = (v >> 5) & 63
    b = v & 31
    return np.stack([(r * 255 + 15) // 31, (g * 255 + 31) // 63, (b * 255 + 15) // 31], -1).astype(np.int32)


def bc3_encode(rgba: np.ndarray) -> bytes:
    """Eenvoudige BC3 (DXT5)-encoder: kleur via bounding box + dichtstbijzijnde van 4, alfa via min/max en 8 niveaus.
    rgba: HxWx4 uint8, H en W worden opgevuld tot een veelvoud van 4."""
    h, w = rgba.shape[:2]
    ph, pw = (h + 3) // 4 * 4, (w + 3) // 4 * 4
    if (ph, pw) != (h, w):
        rgba = np.pad(rgba, ((0, ph - h), (0, pw - w), (0, 0)), mode="edge")
    blk = rgba.reshape(ph // 4, 4, pw // 4, 4, 4).transpose(0, 2, 1, 3, 4).reshape(-1, 16, 4).astype(np.int32)
    n = len(blk)
    # --- alfa
    a = blk[:, :, 3]
    a0, a1 = a.max(1), a.min(1)
    w0 = np.array([7, 0, 6, 5, 4, 3, 2, 1])
    w1 = 7 - w0
    pal_a = (w0[None, :] * a0[:, None] + w1[None, :] * a1[:, None] + 3) // 7    # codes 0..7
    ai = np.abs(a[:, :, None] - pal_a[:, None, :]).argmin(2)
    ai[a0 == a1] = 0
    abits = np.zeros(n, dtype=np.uint64)
    for i in range(16):
        abits |= ai[:, i].astype(np.uint64) << np.uint64(3 * i)
    # --- kleur
    rgb = blk[:, :, :3]
    hi, lo = rgb.max(1), rgb.min(1)
    c0, c1 = _to565(hi), _to565(lo)
    swap = c0 < c1
    c0, c1 = np.where(swap, c1, c0), np.where(swap, c0, c1)
    e0, e1 = _from565(c0), _from565(c1)
    pal = np.stack([e0, e1, (2 * e0 + e1) // 3, (e0 + 2 * e1) // 3], 1)          # n x 4 x 3
    dist = ((rgb[:, :, None, :] - pal[:, None, :, :]) ** 2).sum(-1)
    ci = dist.argmin(2)
    ci[c0 == c1] = 0
    cbits = np.zeros(n, dtype=np.uint32)
    for i in range(16):
        cbits |= ci[:, i].astype(np.uint32) << np.uint32(2 * i)
    out = np.zeros((n, 16), dtype=np.uint8)
    out[:, 0] = a0
    out[:, 1] = a1
    ab = abits.view(np.uint8).reshape(n, 8)[:, :6]
    out[:, 2:8] = ab
    out[:, 8:10] = c0.astype("<u2").view(np.uint8).reshape(n, 2)
    out[:, 10:12] = c1.astype("<u2").view(np.uint8).reshape(n, 2)
    out[:, 12:16] = cbits.astype("<u4").view(np.uint8).reshape(n, 4)
    return out.tobytes()


def replace_texture(orig: bytes, rgba: np.ndarray) -> bytes:
    """Nieuwe .swatchbin: zelfde bundle, alleen de pixeldata (BC3) en de coderings-parameter (-> BC3) vervangen.
    rgba moet exact de grootte van de originele textuur hebben."""
    t = texture_info(orig)
    w, h = t["width"], t["height"]
    if rgba.shape[:2] != (h, w) or rgba.shape[2] != 4:
        raise BundleError(f"afbeelding moet {w}x{h} RGBA zijn")
    if t["mips"] != 1 or t["transcoding"] > 1:
        raise BundleError("alleen texturen met 1 mip-level zonder transcoding worden ondersteund")
    if t["encoding"] not in (ENC_BC3, ENC_BC7) or t["data_size"] != _blocks_size(w, h):
        raise BundleError(f"textuurformaat {t['format']} kan niet vervangen worden (verwacht BC7 of BC3)")
    data = bc3_encode(rgba)
    assert len(data) == t["data_size"]
    out = bytearray(orig)
    out[t["data_off"]:t["data_off"] + len(data)] = data
    struct.pack_into("<i", out, t["enc_off"], ENC_BC3)
    return bytes(out)


def zip_entry_line(zip_bytes: bytes, rel_game_path: str, priority=80):
    """Regel voor zipmanifest.user.xml (zelfde opbouw als vendor/fh6synth/zipmanifest.entry, maar vanuit bytes)."""
    e = zip_bytes.rfind(b"PK\x05\x06")
    if e < 0:
        raise BundleError("geen zip")
    n, size, off = struct.unpack_from("<HII", zip_bytes, e + 10)
    p = ("game:\\" + rel_game_path.replace("/", "\\")).lower()
    return p, (f'  <Zip version="1" path="{p}" priority="{priority}" dirstart="{off}" '
               f'dirsize="{size + 22}" direntries="{n}" />')
