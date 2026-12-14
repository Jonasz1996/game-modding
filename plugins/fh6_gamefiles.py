"""Gedeelde hulpjes voor schrijven naar de game-bron (SMB of lokaal): streamend kopiëren met sha256,
mappen doorlopen, vrije ruimte en 'draait de game?'. Gebruikt door fh6_backup en fh6_sounds."""
from __future__ import annotations

import hashlib
import os
import shutil
from contextlib import contextmanager

from fastapi import HTTPException

GAME_EXE = "forzahorizon6.exe"
CHUNK = 1 << 20


def is_smb(fs):
    return hasattr(fs, "_unc")


def join(*parts):
    return "/".join(p.strip("/") for p in parts if p and p.strip("/"))


def locked(fs, rel):
    """True als een ander programma het bestand open heeft (SMB: exclusief openen lukt niet),
    False als het vrij is, None als dit niet te bepalen is (lokale bron of bestand ontbreekt)."""
    if not is_smb(fs):
        return None
    try:
        with fs._smb().open_file(fs._unc(rel), mode="rb", share_access=None, **fs._kw()):
            return False
    except Exception as e:
        low = (type(e).__name__ + str(e)).lower()
        if "sharing" in low or "c0000043" in low:
            return True
        return None


def game_running(fs):
    """True/False als dat via de bron te zien is, anders None (dan alleen een waarschuwing tonen)."""
    exe = fs.find(GAME_EXE)
    return locked(fs, exe) if exe else None


def refuse_if_running(fs):
    """Weiger (409) als de game zeker draait; geeft True/False/None terug zoals game_running."""
    run = game_running(fs)
    if run:
        raise HTTPException(409, "Forza Horizon 6 draait (forzahorizon6.exe is in gebruik). Sluit de game eerst af.")
    return run


def walk(fs, rel, depth=0):
    """Alle bestanden onder rel: [(pad, grootte)]. Ontbrekende map = lege lijst."""
    if depth > 16:
        raise HTTPException(400, f"map te diep genest: {rel}")
    out = []
    for e in fs.listdir(rel):
        r = f"{rel}/{e.name}" if rel else e.name
        if e.is_dir:
            out.extend(walk(fs, r, depth + 1))
        else:
            out.append((r, e.size))
    return out


@contextmanager
def open_write(fs, rel):
    """Schrijf-handle naar rel via een tijdelijk bestand dat pas aan het eind op zijn plaats komt."""
    if is_smb(fs):
        sm, kw = fs._smb(), fs._kw()
        parts = [p for p in rel.split("/") if p]
        parent = "\\\\" + fs.server + "\\" + "\\".join([fs.share] + fs.base + parts[:-1])
        sm.makedirs(parent, exist_ok=True, **kw)
        final = fs._unc(rel)
        tmp = final + ".modlab-part"
        ok = False
        try:
            with sm.open_file(tmp, mode="wb", **kw) as f:
                yield f
            ok = True
        finally:
            if ok:
                try:
                    sm.remove(final, **kw)
                except OSError:
                    pass
                sm.rename(tmp, final, **kw)
            else:
                try:
                    sm.remove(tmp, **kw)
                except OSError:
                    pass
    else:
        p = fs._p(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".modlab-part")
        ok = False
        try:
            with open(tmp, "wb") as f:
                yield f
            ok = True
        finally:
            if ok:
                os.replace(tmp, p)
            elif tmp.exists():
                tmp.unlink()


def copy(src_fs, src_rel, dst_fs, dst_rel, progress=None):
    """Kopieer streamend en geef (grootte, sha256) van de bron terug. Controleert de grootte na het schrijven."""
    h, n = hashlib.sha256(), 0
    with src_fs.open(src_rel) as src, open_write(dst_fs, dst_rel) as dst:
        while True:
            b = src.read(CHUNK)
            if not b:
                break
            h.update(b)
            dst.write(b)
            n += len(b)
            if progress:
                progress(len(b))
    got = dst_fs.size(dst_rel)
    if got != n:
        raise HTTPException(502, f"controle mislukt: {dst_rel} is {got} bytes na het schrijven, verwacht {n}")
    return n, h.hexdigest()


def sha256_of(fs, rel, progress=None):
    h, n = hashlib.sha256(), 0
    with fs.open(rel) as f:
        while True:
            b = f.read(CHUNK)
            if not b:
                break
            h.update(b)
            n += len(b)
            if progress:
                progress(len(b))
    return n, h.hexdigest()


def free_space(fs, rel=""):
    """Vrije bytes op de schijf van de bron, of None als dat niet op te vragen is."""
    try:
        if is_smb(fs):
            r = fs._smb().stat_volume(fs._unc(rel), **fs._kw())
            return int(r.caller_available_size)
        return shutil.disk_usage(fs._p(rel)).free
    except Exception:
        return None


# ---------------------------------------------------------------- zipmanifest.user.xml terugzetten (bug 1.15)
MANIFEST_NAME = "zipmanifest.user.xml"
_PATH_RE = __import__("re").compile(r'path="([^"]*)"')


def manifest_key(rel):
    """mediapc/Audio/EngineSynth/X.zip -> game:\\mediapc\\audio\\enginesynth\\x.zip (zoals in het manifest)."""
    return ("game:\\" + rel.replace("/", "\\")).lower()


def is_manifest(rel):
    return (rel or "").replace("\\", "/").rsplit("/", 1)[-1].lower() == MANIFEST_NAME and "/" not in rel.strip("/")


def manifest_restore_lines(cur_raw, bak_raw, relevant):
    """Zet in het HUIDIGE manifest alleen de regels terug waarvoor relevant(path) waar is, zoals ze in de back-up
    stonden (regel terug, of weg als hij er toen niet was). Alle andere regels (mods die later geïnstalleerd zijn:
    kaart, andere auto's, velgen, ...) blijven staan. Nooit het hele bestand overschrijven.
    Geeft (nieuwe bytes, [(path, 'terug'|'weg'|'bijgewerkt')])."""
    bak = {}
    for line in bak_raw.decode("utf-8-sig", "replace").replace("\r\n", "\n").split("\n"):
        m = _PATH_RE.search(line)
        if m and relevant(m.group(1).lower()):
            bak[m.group(1).lower()] = line
    bom = cur_raw.startswith(b"\xef\xbb\xbf")
    text = cur_raw.decode("utf-8-sig", "replace")
    nl = "\r\n" if "\r\n" in text else "\n"
    out, seen, changes = [], set(), []
    for line in text.replace("\r\n", "\n").split("\n"):
        m = _PATH_RE.search(line)
        k = m.group(1).lower() if m else None
        if k is not None and relevant(k):
            if k in bak and k not in seen:
                if line.strip() != bak[k].strip():
                    changes.append((k, "bijgewerkt"))
                out.append(bak[k])
                seen.add(k)
            elif k not in bak:
                changes.append((k, "weg"))
            continue
        out.append(line)
    missing = [k for k in bak if k not in seen]
    if missing:
        end = max((i for i, l in enumerate(out) if "</ZipFiles>" in l), default=len(out))
        out[end:end] = [bak[k] for k in missing]
        changes += [(k, "terug") for k in missing]
    new = nl.join(out).encode("utf-8")
    return (b"\xef\xbb\xbf" + new if bom else new), changes
