"""FH6-texturen (.swatchbin) lezen en opnieuw schrijven, ook op een hogere resolutie.

Een .swatchbin is een Grub-bundle (zie fh6_livery_format.parse_bundle) met één blob TXCB (de pixeldata, alle mips achter
elkaar) en één metadata-item TXCH (de header). De blob-versie bepaalt de header:
  versie 0 = PC-header  -> lineaire data, wordt hier gelezen en geschreven
  versie 2 = Xbox-header (Durango, getegelde data) -> alleen herkend, niet bewerkbaar

PC-header (offsets vanaf het begin van de TXCH-data, gecontroleerd op auto-texturen uit FH6):
  0x00 u32 offset parameterketen (0x38)      0x04 u32 offset mip-tabel (0x50)
  0x08 GUID (16 bytes, staat ook in de bestandsnaam)
  0x18 i32 breedte  0x1C i32 hoogte  0x20 u32 diepte  0x24 u16 slices  0x26 u8 mips  0x27 u8 bitveld
  0x28 u32 transcoding  0x2C u32 kleurprofiel 2  0x30 u32 kleurprofiel (1 = sRGB)  0x34 u32 onbekend
  0x38 parameterketen: (waarde-offset i32, volgende i32)*; param 0 = codering (index in de tabel hieronder),
       param 1 = grootte van mip 0 en wijst naar het eerste record van de mip-tabel
  0x4C mip-tabel: per mip 12 bytes (grootte u32, offset u32, volgende i32) waarbij 'volgende' het adres van het
       offset-veld van het volgende record is, of -1 bij de laatste mip. Header-lengte = 0x4C + 12 * mips.
De data staat direct achter de header (dataOffset = 0x34 + headerlengte bij één metadata-item).
Bron voor de veldnamen en de coderingstabel: Nenkai/ForzaTools (MIT), PCTextureContentHeader.cs.
"""
from __future__ import annotations

import io
import math
import struct

import numpy as np

from plugins.fh6_livery_format import BundleError, parse_bundle

# codering (param 0) -> (naam, bytes per 4x4-blok of None voor ongecomprimeerd, bytes per pixel)
ENCODINGS = {
    0: ("BC1", 8, None), 1: ("BC2", 16, None), 2: ("BC3", 16, None), 3: ("BC4", 8, None), 4: ("BC4 signed", 8, None),
    5: ("BC5", 16, None), 6: ("BC5 signed", 16, None), 7: ("BC6H", 16, None), 8: ("BC6H signed", 16, None),
    9: ("BC7", 16, None), 10: ("RGBA32F", None, 16), 11: ("RGBA16", None, 8), 12: ("RGBA16F", None, 8),
    13: ("RGBA8", None, 4), 14: ("B5G6R5", None, 2), 15: ("B5G5R5A1", None, 2), 19: ("R8", None, 1), 20: ("A8", None, 1),
}
# coderingen die we kunnen lezen (Pillow) en schrijven (etcpak of ongecomprimeerd)
PIL_BCN = {0: 1, 1: 2, 2: 3, 3: 4, 5: 5, 9: 7}
WRITABLE = {0, 2, 3, 5, 9, 13, 19}
MAX_SIDE = 4096
MIP_TABLE = 0x4C
META_START = 0x34   # 0x14 bundle-kop + 0x18 blob-record + 8 bytes metadata-item


def is_pow2(n):
    return n > 0 and (n & (n - 1)) == 0


def mip_size(enc, w, h):
    _name, bpb, bpp = ENCODINGS[enc]
    if bpb:
        return max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * bpb
    return w * h * bpp


def parse(d: bytes) -> dict:
    """-> info-dict. Gooit BundleError als het geen texture is. 'editable' zegt of we hem kunnen herschrijven."""
    b = parse_bundle(d)
    blobs = [x for x in b["blobs"] if x["tag"] == "TXCB"]
    if not blobs:
        raise BundleError("geen texture (TXCB ontbreekt)")
    blob = blobs[0]
    meta = next((m for m in blob["metas"] if m["tag"] == "TXCH"), None)
    if not meta:
        raise BundleError("TXCH-header ontbreekt")
    ver = blob["ver"][0]
    out = {"version": ver, "platform": "pc" if ver == 0 else "xbox", "data_off": blob["data_off"],
           "data_size": len(blob["data"]), "editable": False, "reason": ""}
    m = meta["data"]
    if ver != 0:
        if len(m) >= 0x1C:
            w, h = struct.unpack_from("<HH", m, 0x18)
            out.update(width=w, height=h)
        out.update(format="Xbox", mips=0, reason="xbox")
        return out
    if len(m) < MIP_TABLE + 12:
        raise BundleError("TXCH-header te kort")
    o1, o2 = struct.unpack_from("<II", m, 0)
    w, h, depth, slices, mips, bits, trans, cp2, cp = struct.unpack_from("<iiIHBBIII", m, 0x18)
    vo = struct.unpack_from("<i", m, o1)[0] if 0 <= o1 < len(m) - 4 else -1
    enc = struct.unpack_from("<i", m, vo)[0] if 0 <= vo < len(m) - 4 else -1
    out.update(width=w, height=h, depth=depth, slices=slices, mips=mips, transcoding=trans, encoding=enc,
               format=ENCODINGS.get(enc, (f"#{enc}",))[0], srgb=bool(cp), guid=m[8:24].hex())
    # mip-tabel
    table = []
    if o1 == 0x38 and o2 == 0x50 and len(m) == MIP_TABLE + 12 * mips:
        for i in range(mips):
            size, off, nxt = struct.unpack_from("<IIi", m, MIP_TABLE + 12 * i)
            table.append((size, off))
            want = -1 if i == mips - 1 else MIP_TABLE + 12 * (i + 1) + 4
            if nxt != want:
                table = []
                break
    out["mip_table"] = table
    why = ""
    if not table:
        why = "header"
    elif trans > 1:
        why = "transcoding"
    elif depth != 1 or slices != 1:
        why = "volume"
    elif enc not in WRITABLE:
        why = "format"
    elif blob["data_off"] != META_START + len(m) or len(b["blobs"]) != 1 or len(blob["metas"]) != 1:
        why = "layout"
    else:
        pos, mw, mh = 0, w, h
        for size, off in table:
            if off != pos or size != mip_size(enc, mw, mh):
                why = "mips"
                break
            pos += size
            mw, mh = max(1, mw // 2), max(1, mh // 2)
        if not why and pos != len(blob["data"]):
            why = "mips"
    out["reason"] = why
    out["editable"] = not why
    out["readable"] = (enc in PIL_BCN or enc in (13, 19, 20)) and bool(table) and trans <= 1
    return out


REASONS = {
    "xbox": ("Xbox-formaat (getegeld): niet te bewerken", "Xbox format (tiled): cannot be edited"),
    "header": ("onbekende header-indeling", "unknown header layout"),
    "transcoding": ("getranscodeerde texture", "transcoded texture"),
    "volume": ("volume- of array-texture", "volume or array texture"),
    "format": ("dit formaat kan ModLab niet schrijven", "ModLab cannot write this format"),
    "layout": ("onverwachte bundle-indeling", "unexpected bundle layout"),
    "mips": ("mip-tabel klopt niet", "mip table does not match"),
}


def decode(d: bytes, info: dict | None = None, mip: int = 0):
    """-> PIL.Image RGBA van één mip-level."""
    from PIL import Image
    t = info or parse(d)
    if not t.get("readable"):
        raise BundleError(REASONS.get(t.get("reason") or "format", ("formaat niet leesbaar",))[0])
    size, off = t["mip_table"][mip]
    w, h = max(1, t["width"] >> mip), max(1, t["height"] >> mip)
    raw = d[t["data_off"] + off:t["data_off"] + off + size]
    enc = t["encoding"]
    if enc == 13:
        return Image.frombytes("RGBA", (w, h), raw[:w * h * 4])
    if enc in (19, 20):
        g = Image.frombytes("L", (w, h), raw[:w * h])
        if enc == 20:
            img = Image.new("RGBA", (w, h), (255, 255, 255, 0))
            img.putalpha(g)
            return img
        return g.convert("RGBA")
    pw, ph = max(4, (w + 3) // 4 * 4), max(4, (h + 3) // 4 * 4)
    n = PIL_BCN[enc]
    mode = {4: "L", 5: "RGB"}.get(n, "RGBA")
    img = Image.frombytes(mode, (pw, ph), raw, "bcn", n).convert("RGBA")
    if enc == 5:   # normal map: blauw reconstrueren voor een leesbaar voorbeeld
        a = np.array(img).astype(np.float32)
        x, y = a[..., 0] / 127.5 - 1, a[..., 1] / 127.5 - 1
        a[..., 2] = np.sqrt(np.clip(1 - x * x - y * y, 0, 1)) * 127.5 + 127.5
        img = Image.fromarray(a.clip(0, 255).astype(np.uint8), "RGBA")
    return img.crop((0, 0, w, h)) if (pw, ph) != (w, h) else img


def png(img, max_side=None) -> bytes:
    from PIL import Image
    if max_side and max(img.size) > max_side:
        s = max_side / max(img.size)
        img = img.resize((max(1, round(img.width * s)), max(1, round(img.height * s))), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------------------------- schrijven
def _encode_level(img, enc) -> bytes:
    """Eén mip-level coderen in hetzelfde formaat als het origineel."""
    w, h = img.size
    a = np.array(img.convert("RGBA"), dtype=np.uint8)
    if enc == 13:
        return a.tobytes()
    if enc == 19:
        return a[..., 0].tobytes()
    import etcpak
    pw, ph = max(4, (w + 3) // 4 * 4), max(4, (h + 3) // 4 * 4)
    if (pw, ph) != (w, h):
        a = np.pad(a, ((0, ph - h), (0, pw - w), (0, 0)), mode="edge")
    raw = np.ascontiguousarray(a).tobytes()
    if enc == 0:
        return etcpak.compress_bc1(raw, pw, ph)
    if enc == 2:
        return etcpak.compress_bc3(raw, pw, ph)
    if enc == 3:
        return etcpak.compress_bc4(raw, pw, ph)
    if enc == 5:
        return etcpak.compress_bc5(raw, pw, ph)
    if enc == 9:
        return etcpak.compress_bc7(raw, pw, ph, None)
    raise BundleError(f"formaat {ENCODINGS.get(enc, ('?',))[0]} kan niet geschreven worden")


def mip_chain(img, mips):
    """Mip 0 = img, elke volgende de helft (minstens 1x1), met Lanczos verkleind."""
    from PIL import Image
    out = [img]
    w, h = img.size
    for _ in range(1, mips):
        w, h = max(1, w // 2), max(1, h // 2)
        out.append(img.resize((w, h), Image.LANCZOS))
    return out


def rebuild(orig: bytes, img, info: dict | None = None) -> bytes:
    """Nieuwe .swatchbin uit img (PIL-afbeelding), zelfde formaat, GUID en vlaggen als het origineel.
    img mag dezelfde grootte hebben of 2/4/8 keer groter zijn (zelfde verhouding); het aantal mips groeit mee."""
    t = info or parse(orig)
    if not t["editable"]:
        raise BundleError(REASONS.get(t["reason"], (t["reason"],))[0])
    w0, h0 = t["width"], t["height"]
    w, h = img.size
    f = w / w0
    if h / h0 != f or f < 1 or not is_pow2(int(f)) or int(f) != f:
        raise BundleError(f"afbeelding moet {w0}x{h0} zijn of 2, 4 of 8 keer zo groot")
    if max(w, h) > MAX_SIDE:
        raise BundleError(f"maximaal {MAX_SIDE} pixels per zijde")
    extra = int(math.log2(f))
    mips = t["mips"] + extra
    enc = t["encoding"]
    levels = [_encode_level(m, enc) for m in mip_chain(img.convert("RGBA"), mips)]
    for i, lv in enumerate(levels):
        need = mip_size(enc, max(1, w >> i), max(1, h >> i))
        if len(lv) != need:
            raise BundleError(f"mip {i}: {len(lv)} bytes, verwacht {need}")
    b = parse_bundle(orig)
    meta = b["blobs"][0]["metas"][0]
    m = bytearray(meta["data"][:MIP_TABLE])
    struct.pack_into("<ii", m, 0x18, w, h)
    m[0x26] = mips
    table = bytearray()
    pos = 0
    for i, lv in enumerate(levels):
        nxt = -1 if i == mips - 1 else MIP_TABLE + 12 * (i + 1) + 4
        table += struct.pack("<IIi", len(lv), pos, nxt)
        pos += len(lv)
    m += table
    if len(m) >= 1 << 12:
        raise BundleError("header te groot")
    data = b"".join(levels)
    head = bytearray(orig[:META_START])
    data_off = META_START + len(m)
    total = data_off + len(data)
    struct.pack_into("<II", head, 8, data_off, total)                 # headerSize, totalSize
    struct.pack_into("<II", head, 0x14 + 0x0C, data_off, len(data))   # blob: dataOffset, dataSize
    struct.pack_into("<I", head, 0x14 + 0x14, len(data))              # blob: tweede grootte (zelfde waarde)
    fl = struct.unpack_from("<H", head, 0x2C + 4)[0]
    struct.pack_into("<H", head, 0x2C + 4, (len(m) << 4) | (fl & 0xF))
    return bytes(head) + bytes(m) + data


def vram_bytes(info: dict, factor: int = 1) -> int:
    """Geschatte grootte in het videogeheugen bij een factor 1/2/4 (mips meegerekend)."""
    if not info.get("editable") and info.get("data_size"):
        return info["data_size"] * factor * factor
    return int(info["data_size"] * factor * factor)
