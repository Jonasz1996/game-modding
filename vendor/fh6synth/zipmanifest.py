"""Beheer van zipmanifest.user.xml in de game-root.

De FH6 ZipLoader (wevtapi.dll) laadt ALLEEN zips uit mediapc die in dit bestand staan.
Per zip: path (kleine letters), priority, dirstart = offset centrale directory,
dirsize = grootte centrale directory + 22 (EOCD), direntries = aantal bestanden.
"""
import os
import re
import struct
import sys


def entry(zip_path, rel_game_path, priority=80):
    d = open(zip_path, 'rb').read()
    e = d.rfind(b'PK\x05\x06')
    if e < 0:
        raise ValueError(f'{zip_path}: geen zip')
    n, size, off = struct.unpack_from('<HII', d, e + 10)
    p = ('game:\\' + rel_game_path.replace('/', '\\')).lower()
    return p, (f'  <Zip version="1" path="{p}" priority="{priority}" dirstart="{off}" '
               f'dirsize="{size + 22}" direntries="{n}" />')


def merge(manifest_text, entries):
    """Vervang/voeg toe. entries = [(path, line)]. Behoudt CRLF."""
    lines = manifest_text.replace('\r\n', '\n').split('\n')
    paths = {p for p, _ in entries}
    keep = [l for l in lines if not any(f'path="{p}"' in l for p in paths)]
    end = max(i for i, l in enumerate(keep) if '</ZipFiles>' in l)
    new = keep[:end] + [l for _, l in entries] + keep[end:]
    return '\r\n'.join(new)


def apply_bytes(raw, entries):
    """Zelfde als merge, maar op de ruwe bytes van het bestand: behoudt een BOM. -> (nieuwe bytes, toegevoegd, bijgewerkt)."""
    bom = raw.startswith(b'\xef\xbb\xbf')
    text = raw.decode('utf-8-sig')
    old = {}
    for l in text.replace('\r\n', '\n').split('\n'):
        m = re.search(r'path="([^"]*)"', l)
        if m:
            old[m.group(1)] = l.strip()
    added = sum(1 for p, _ in entries if p not in old)
    changed = sum(1 for p, l in entries if p in old and old[p] != l.strip())
    new = merge(text, entries).encode('utf-8')
    return (b'\xef\xbb\xbf' + new if bom else new), added, changed


def remove(manifest_text, paths):
    lines = manifest_text.replace('\r\n', '\n').split('\n')
    return '\r\n'.join(l for l in lines if not any(f'path="{p}"' in l for p in paths))


if __name__ == '__main__':
    # gebruik: zipmanifest.py <manifest> <uit> add|remove <lokale_zip=mediapc/audio/enginesynth/naam.zip> ...
    man, out, mode = sys.argv[1:4]
    t = open(man, encoding='utf-8').read()
    if mode == 'add':
        ents = []
        for a in sys.argv[4:]:
            local, rel = a.rsplit('=', 1)
            ents.append(entry(local, rel))
        t = merge(t, ents)
    else:
        t = remove(t, [('game:\\' + a.replace('/', '\\')).lower() for a in sys.argv[4:]])
    open(out, 'w', encoding='utf-8', newline='').write(t)
    print(f'{mode}: {len(sys.argv) - 4} zips -> {out}')
