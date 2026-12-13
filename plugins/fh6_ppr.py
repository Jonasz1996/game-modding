"""Lezen en schrijven van FH6 .ppr-bestanden (binaire parameterlijsten, bv. media/Weather/WeatherManager.ppr).

Niet versleuteld: ModLab ontsleutelt niets, dit is gewoon het formaat van de game. Uitgezocht op 13-12-2026 aan de
hand van het origineel in media/Weather (24 517 bytes, versie 3). Alles is little-endian.

    u32 versie (3)
    u32 aantal strings, daarna per string: lengte als 7-bits varint + UTF-8-bytes
    u16 root (stringnummer), u32 aantal blokken
    per blok: u16 type (string), f32 a, f32 b, u16 naam (string), u32 aantal velden
    per veld: u8 soort, u16 naam (string), u16 guid (string), waarde:
        0 bool (i32)      1 int (i32)       2 float (f32)       3 string (u16 stringnummer)
        4 vec2 (2x f32)   7 kleur (4x f32 RGBA)
        5 curve: u32 kanalen; per kanaal u8 kubisch, u32 sleutels, sleutels van 8 bytes (x, y) of
          24 bytes (x, y, in-x, in-y, uit-x, uit-y) als kubisch
        6 kleurcurve: als 5, maar lineaire sleutels van 20 bytes (x, r, g, b, a); kubisch is onbekend -> fout

Velden verwijzen naar strings via hun nummer, dus een nieuwe string komt achteraan de tabel en niets verschuift.
parse() + dump() geeft byte voor byte hetzelfde bestand terug (getest op het origineel).
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

VERSION = 3
MAX_STRINGS = 65535
SIZES = {0: 4, 1: 4, 2: 4, 3: 2, 4: 8, 7: 16}


class PprError(ValueError):
    pass


@dataclass
class Field:
    kind: int
    name: int
    guid: int
    raw: bytes


@dataclass
class Block:
    type: int
    a: float
    b: float
    name: int
    fields: list = field(default_factory=list)


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        c = n & 0x7F
        n >>= 7
        if n:
            out.append(c | 0x80)
        else:
            out.append(c)
            return bytes(out)


def _curve_len(d: bytes, i: int, color=False) -> int:
    p = i
    if p + 4 > len(d):
        raise PprError("curve loopt voorbij het einde")
    n = struct.unpack_from("<I", d, p)[0]
    p += 4
    if n > 64:
        raise PprError(f"curve met {n} kanalen (onwaarschijnlijk)")
    for _ in range(n):
        if p + 5 > len(d):
            raise PprError("curve loopt voorbij het einde")
        cubic = d[p]
        k = struct.unpack_from("<I", d, p + 1)[0]
        p += 5
        if cubic not in (0, 1) or k > 4096:
            raise PprError("onbekende curve-opbouw")
        if color and cubic:
            raise PprError("kubische kleurcurve: formaat onbekend")
        p += k * (20 if color else (24 if cubic else 8))
    if p > len(d):
        raise PprError("curve loopt voorbij het einde")
    return p - i


class Ppr:
    def __init__(self, version, strings, root, blocks):
        self.version, self.strings, self.root, self.blocks = version, strings, root, blocks

    # ------------------------------------------------------------------ lezen / schrijven
    @classmethod
    def parse(cls, b: bytes) -> "Ppr":
        try:
            return cls._parse(b)
        except (struct.error, IndexError, UnicodeDecodeError) as e:
            raise PprError(f"geen geldig .ppr-bestand ({type(e).__name__})")

    @classmethod
    def _parse(cls, b: bytes) -> "Ppr":
        if len(b) < 14:
            raise PprError("bestand te klein")
        ver, n = struct.unpack_from("<II", b, 0)
        if ver != VERSION:
            raise PprError(f"onbekende ppr-versie {ver} (verwacht {VERSION})")
        if n > MAX_STRINGS:
            raise PprError("te veel strings")
        p, strings = 8, []
        for _ in range(n):
            ln, sh = 0, 0
            while True:
                c = b[p]
                p += 1
                ln |= (c & 0x7F) << sh
                sh += 7
                if c < 0x80:
                    break
                if sh > 28:
                    raise PprError("ongeldige stringlengte")
            strings.append(b[p:p + ln].decode("utf-8"))
            p += ln
        d = b[p:]
        root, nb = struct.unpack_from("<HI", d, 0)
        i, blocks = 6, []
        for _ in range(nb):
            ty, a, bb, nm, cnt = struct.unpack_from("<HffHI", d, i)
            i += 16
            blk = Block(ty, a, bb, nm)
            for _ in range(cnt):
                kind, name, guid = d[i], d[i + 1] | d[i + 2] << 8, d[i + 3] | d[i + 4] << 8
                if kind in SIZES:
                    ln = SIZES[kind]
                elif kind in (5, 6):
                    ln = _curve_len(d, i + 5, color=kind == 6)
                else:
                    raise PprError(f"onbekende veldsoort {kind} op positie {p + i}")
                if i + 5 + ln > len(d):
                    raise PprError("veld loopt voorbij het einde")
                blk.fields.append(Field(kind, name, guid, bytes(d[i + 5:i + 5 + ln])))
                i += 5 + ln
            blocks.append(blk)
        if i != len(d):
            raise PprError(f"{len(d) - i} onverwachte bytes aan het einde")
        obj = cls(ver, strings, root, blocks)
        top = len(strings)
        for blk in blocks:
            for f in blk.fields:
                refs = [f.name, f.guid] + ([struct.unpack("<H", f.raw)[0]] if f.kind == 3 else [])
                if max(refs) >= top:
                    raise PprError("verwijzing naar een string die niet bestaat")
        return obj

    def dump(self) -> bytes:
        out = bytearray(struct.pack("<II", self.version, len(self.strings)))
        for s in self.strings:
            e = s.encode("utf-8")
            out += _varint(len(e)) + e
        out += struct.pack("<HI", self.root, len(self.blocks))
        for blk in self.blocks:
            out += struct.pack("<HffHI", blk.type, blk.a, blk.b, blk.name, len(blk.fields))
            for f in blk.fields:
                out += struct.pack("<BHH", f.kind, f.name, f.guid) + f.raw
        return bytes(out)

    # ------------------------------------------------------------------ strings
    def s(self, i: int) -> str:
        return self.strings[i]

    def string_index(self, text: str, add=True) -> int:
        try:
            return self.strings.index(text)
        except ValueError:
            if not add:
                raise PprError(f"string {text!r} staat niet in het bestand")
            if len(self.strings) >= MAX_STRINGS:
                raise PprError("stringtabel is vol")
            self.strings.append(text)
            return len(self.strings) - 1

    # ------------------------------------------------------------------ blokken en velden
    def block_names(self):
        return [(self.s(b.type), self.s(b.name)) for b in self.blocks]

    def block(self, name: str, type: str | None = None) -> Block:
        hits = [b for b in self.blocks if self.s(b.name) == name and (type is None or self.s(b.type) == type)]
        if len(hits) != 1:
            raise PprError(f"blok {name!r} {'niet gevonden' if not hits else 'komt meer dan eens voor'}")
        return hits[0]

    def blocks_of(self, type: str):
        return [b for b in self.blocks if self.s(b.type) == type]

    def field(self, blk: Block, name: str) -> Field:
        for f in blk.fields:
            if self.s(f.name) == name:
                return f
        raise PprError(f"veld {name!r} niet gevonden in blok {self.s(blk.name)!r}")

    def has(self, blk: Block, name: str) -> bool:
        return any(self.s(f.name) == name for f in blk.fields)

    def get(self, blk: Block, name: str):
        return decode_value(self, self.field(blk, name))

    def set(self, blk: Block, name: str, value):
        f = self.field(blk, name)
        f.raw = encode_value(self, f.kind, value)

    def as_dict(self):
        """Leesbare vorm (voor tests en de UI): [{type, name, a, b, fields: {naam: waarde}}]."""
        return [{"type": self.s(b.type), "name": self.s(b.name), "a": b.a, "b": b.b,
                 "fields": {self.s(f.name): decode_value(self, f) for f in b.fields}} for b in self.blocks]


# ---------------------------------------------------------------------- waarden
def decode_value(doc: Ppr, f: Field):
    k, r = f.kind, f.raw
    if k == 0:
        return bool(struct.unpack("<i", r)[0])
    if k == 1:
        return struct.unpack("<i", r)[0]
    if k == 2:
        return struct.unpack("<f", r)[0]
    if k == 3:
        return doc.s(struct.unpack("<H", r)[0])
    if k in (4, 7):
        return list(struct.unpack("<%df" % (len(r) // 4), r))
    if k in (5, 6):
        return decode_curve(r, color=k == 6)
    raise PprError(f"onbekende veldsoort {k}")


def encode_value(doc: Ppr, kind: int, v) -> bytes:
    if kind == 0:
        return struct.pack("<i", 1 if v else 0)
    if kind == 1:
        return struct.pack("<i", int(v))
    if kind == 2:
        return struct.pack("<f", float(v))
    if kind == 3:
        return struct.pack("<H", doc.string_index(str(v)))
    if kind in (4, 7):
        n = 2 if kind == 4 else 4
        if len(v) != n:
            raise PprError(f"verwacht {n} getallen")
        return struct.pack("<%df" % n, *[float(x) for x in v])
    if kind in (5, 6):
        return encode_curve(v, color=kind == 6)
    raise PprError(f"onbekende veldsoort {kind}")


def decode_curve(r: bytes, color=False):
    """[{'cubic': bool, 'keys': [[x, y, ...], ...]}, ...] per kanaal."""
    n = struct.unpack_from("<I", r, 0)[0]
    p, out = 4, []
    for _ in range(n):
        cubic = bool(r[p])
        k = struct.unpack_from("<I", r, p + 1)[0]
        p += 5
        w = 5 if color else (6 if cubic else 2)
        keys = []
        for _ in range(k):
            keys.append(list(struct.unpack_from("<%df" % w, r, p)))
            p += 4 * w
        out.append({"cubic": cubic, "keys": keys})
    return out


def encode_curve(ch, color=False) -> bytes:
    out = bytearray(struct.pack("<I", len(ch)))
    for c in ch:
        cubic = bool(c.get("cubic"))
        if color and cubic:
            raise PprError("kubische kleurcurve wordt niet ondersteund")
        w = 5 if color else (6 if cubic else 2)
        out += struct.pack("<BI", 1 if cubic else 0, len(c["keys"]))
        for k in c["keys"]:
            if len(k) != w:
                raise PprError(f"curve-sleutel moet {w} getallen hebben")
            out += struct.pack("<%df" % w, *[float(x) for x in k])
    return bytes(out)


def scale_curve(ch, factor: float, lo=None, hi=None, channels=None):
    """Vermenigvuldig de y-waarden van een (niet-kleur)curve met factor; kubische raaklijnen schalen mee
    (in-y en uit-y), zodat de vorm gelijk blijft. Optioneel begrensd op [lo, hi]."""
    for ci, c in enumerate(ch):
        if channels is not None and ci not in channels:
            continue
        for k in c["keys"]:
            y = k[1] * factor
            if lo is not None:
                y = max(lo, y)
            if hi is not None:
                y = min(hi, y)
            if c["cubic"]:
                k[3] *= factor
                k[5] *= factor
            k[1] = y
    return ch
