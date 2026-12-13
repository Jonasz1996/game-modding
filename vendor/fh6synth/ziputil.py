"""Robuuste zip-lezer voor EngineSynth-zips uit de game.

Python's zipfile kan alleen Stored (0), Deflate (8), BZip2 (12) en LZMA (14) uitpakken; voor al het andere
geeft het "That compression method is not supported". Originele game-zips kunnen Deflate64 (9) of zstd (93)
gebruiken. Deze module leest de directory met zipfile en decomprimeert zelf wat zipfile niet kan:

  * Deflate64: pakket `inflate64` als dat er is, anders een ingebouwde pure-Python decoder (trager, werkt overal)
  * zstd: `compression.zstd` (Python 3.14+) of het pakket `zstandard`
"""
import struct
import zipfile

METHOD_NAMES = {0: "Stored", 8: "Deflate", 9: "Deflate64", 12: "BZip2", 14: "LZMA", 22: "Forza-versleuteld",
                93: "Zstandard", 95: "XZ", 98: "PPMd", 99: "AES-versleuteld"}
GAME_METHOD = 22  # door de game zelf versleutelde zips; geen gewone compressie, de inhoud is versleuteld

GAME_ZIP_HELP = (
    "Dit is een originele game-zip uit 'media': Forza versleutelt die zelf (zip-methode 22, geen gewone "
    "compressie). ModLab pakt die bewust niet uit. Wat wel werkt: (1) dezelfde motor uit 'mediapc' als daar een "
    "mod-versie staat (gewone Deflate-zip), (2) een bestaande mod-zip als basis, of (3) starten vanaf alleen de "
    "XML's van de auto en eigen opnames.")


class EncryptedGameZip(NotImplementedError):
    """De zip is een originele, door de game versleutelde zip (methode 22) en wordt niet gelezen."""


NATIVE = (0, 8, 12, 14)
MAX_ENTRY = 512 * 1024 * 1024  # bescherming tegen zip-bommen


def method_name(m):
    return f"{METHOD_NAMES.get(m, 'onbekend')} (methode {m})"


# ----------------------------------------------------------------------------- inflate (Deflate / Deflate64)
_LBASE = [3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31, 35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258]
_LEXT = [0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0]
_DBASE = [1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193, 257, 385, 513, 769, 1025, 1537, 2049, 3073,
          4097, 6145, 8193, 12289, 16385, 24577, 32769, 49153]
_DEXT = [0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13, 14, 14]
_ORDER = [16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15]


class _Huff:
    __slots__ = ("count", "symbol")

    def __init__(self, lengths):
        count = [0] * 16
        for n in lengths:
            count[n] += 1
        offs = [0] * 16
        for i in range(1, 15):
            offs[i + 1] = offs[i] + count[i]
        symbol = [0] * len(lengths)
        for sym, n in enumerate(lengths):
            if n:
                symbol[offs[n]] = sym
                offs[n] += 1
        self.count, self.symbol = count, symbol


def _fixed():
    lit = _Huff([8] * 144 + [9] * 112 + [7] * 24 + [8] * 8)
    dist = _Huff([5] * 32)
    return lit, dist


def inflate(data, deflate64=False, expected=None):
    """Raw deflate-stroom (zoals in een zip) -> bytes. deflate64=True voor methode 9."""
    pos = 0
    bitbuf = 0
    bitcnt = 0
    out = bytearray()
    n = len(data)
    fixed = None

    def bits(need):
        nonlocal pos, bitbuf, bitcnt
        while bitcnt < need:
            if pos >= n:
                raise ValueError("onverwacht einde van de gecomprimeerde data")
            bitbuf |= data[pos] << bitcnt
            pos += 1
            bitcnt += 8
        v = bitbuf & ((1 << need) - 1)
        bitbuf >>= need
        bitcnt -= need
        return v

    def decode(h):
        nonlocal pos, bitbuf, bitcnt
        code = first = index = 0
        count, symbol = h.count, h.symbol
        for ln in range(1, 16):
            if bitcnt == 0:
                if pos >= n:
                    raise ValueError("onverwacht einde van de gecomprimeerde data")
                bitbuf = data[pos]
                pos += 1
                bitcnt = 8
            code |= bitbuf & 1
            bitbuf >>= 1
            bitcnt -= 1
            c = count[ln]
            if code - c < first:
                return symbol[index + (code - first)]
            index += c
            first += c
            first <<= 1
            code <<= 1
        raise ValueError("ongeldige Huffman-code")

    nlen = 32 if deflate64 else 30
    while True:
        last = bits(1)
        typ = bits(2)
        if typ == 0:
            bitbuf = 0
            bitcnt = 0
            if pos + 4 > n:
                raise ValueError("afgekapt stored-blok")
            ln, nln = struct.unpack_from("<HH", data, pos)
            pos += 4
            if ln != (~nln & 0xFFFF):
                raise ValueError("stored-blok: lengte komt niet overeen")
            out += data[pos:pos + ln]
            pos += ln
        elif typ in (1, 2):
            if typ == 1:
                if fixed is None:
                    fixed = _fixed()
                lit, dist = fixed
            else:
                nl, nd, nc = bits(5) + 257, bits(5) + 1, bits(4) + 4
                cl = [0] * 19
                for i in range(nc):
                    cl[_ORDER[i]] = bits(3)
                clh = _Huff(cl)
                lengths = []
                while len(lengths) < nl + nd:
                    sym = decode(clh)
                    if sym < 16:
                        lengths.append(sym)
                    else:
                        if sym == 16:
                            if not lengths:
                                raise ValueError("ongeldige lengte-herhaling")
                            prev, rep = lengths[-1], 3 + bits(2)
                        elif sym == 17:
                            prev, rep = 0, 3 + bits(3)
                        else:
                            prev, rep = 0, 11 + bits(7)
                        lengths.extend([prev] * rep)
                lit, dist = _Huff(lengths[:nl]), _Huff(lengths[nl:nl + nd])
            while True:
                sym = decode(lit)
                if sym < 256:
                    out.append(sym)
                elif sym == 256:
                    break
                else:
                    sym -= 257
                    if sym >= 29:
                        raise ValueError("ongeldig lengte-symbool")
                    if deflate64 and sym == 28:
                        length = 3 + bits(16)
                    else:
                        length = _LBASE[sym] + bits(_LEXT[sym])
                    ds = decode(dist)
                    if ds >= nlen:
                        raise ValueError("ongeldig afstand-symbool")
                    d = _DBASE[ds] + bits(_DEXT[ds])
                    if d > len(out):
                        raise ValueError("afstand reikt voor het begin van de data")
                    start = len(out) - d
                    if d >= length:
                        out += out[start:start + length]
                    else:
                        for i in range(length):
                            out.append(out[start + i])
        else:
            raise ValueError("ongeldig deflate-bloktype")
        if last:
            break
    if expected is not None and len(out) != expected:
        raise ValueError(f"uitgepakte grootte {len(out)} wijkt af van verwacht {expected}")
    return bytes(out)


def _deflate64(raw, size):
    try:
        import inflate64  # optioneel, snel
        return inflate64.Inflater().inflate(raw)
    except ImportError:
        pass
    return inflate(raw, deflate64=True, expected=size)


def _zstd(raw, size):
    try:
        from compression import zstd  # Python 3.14+
        return zstd.decompress(raw)
    except ImportError:
        pass
    try:
        import zstandard
    except ImportError:
        raise NotImplementedError("zip gebruikt Zstandard-compressie; installeer het pakket 'zstandard' "
                                  "(pip install zstandard) of gebruik Python 3.14+")
    return zstandard.ZstdDecompressor().decompress(raw, max_output_size=max(size, 1))


# ----------------------------------------------------------------------------- lezer
class Zip:
    """Compatibel met het deel van zipfile.ZipFile dat wij gebruiken: namelist(), infolist(), read()."""

    def __init__(self, path):
        self._z = zipfile.ZipFile(path)

    def namelist(self):
        return self._z.namelist()

    def infolist(self):
        return self._z.infolist()

    def methods(self):
        return sorted({i.compress_type for i in self._z.infolist()})

    def close(self):
        self._z.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def read(self, name):
        info = name if isinstance(name, zipfile.ZipInfo) else self._z.getinfo(name)
        if info.file_size > MAX_ENTRY:
            raise ValueError(f"{info.filename}: uitgepakt {info.file_size} bytes, te groot voor een motor-zip")
        if info.compress_type in NATIVE:
            return self._z.read(info)
        if info.compress_type == GAME_METHOD:
            raise EncryptedGameZip(GAME_ZIP_HELP)
        if info.flag_bits & 0x1:
            raise NotImplementedError(f"{info.filename}: versleutelde zip-bestanden worden niet ondersteund")
        fp = self._z.fp
        fp.seek(info.header_offset)
        hdr = fp.read(30)
        if len(hdr) < 30 or hdr[:4] != b"PK\x03\x04":
            raise ValueError(f"{info.filename}: ongeldige lokale zip-header")
        nlen, elen = struct.unpack_from("<HH", hdr, 26)
        fp.seek(info.header_offset + 30 + nlen + elen)
        raw = fp.read(info.compress_size)
        if info.compress_type == 9:
            out = _deflate64(raw, info.file_size)
        elif info.compress_type == 93:
            out = _zstd(raw, info.file_size)
        else:
            raise NotImplementedError(f"{info.filename}: compressiemethode {method_name(info.compress_type)} "
                                      f"wordt niet ondersteund")
        if len(out) != info.file_size:
            raise ValueError(f"{info.filename}: uitgepakte grootte klopt niet ({len(out)} i.p.v. {info.file_size})")
        return out


def open_zip(path):
    return Zip(path)


def is_game_encrypted(path):
    """True als (een deel van) de zip methode 22 gebruikt, zonder iets uit te pakken."""
    try:
        with zipfile.ZipFile(path) as z:
            return any(i.compress_type == GAME_METHOD for i in z.infolist())
    except (zipfile.BadZipFile, OSError):
        return False
