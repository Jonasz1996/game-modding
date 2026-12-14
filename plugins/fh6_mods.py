"""Plugin: FH6 Modbeheer (mod-gezondheidscheck + community-mods beheren).

1. Gezondheidscheck (alleen lezen, op de achtergrond, licht en na elkaar zodat de game-pc niet vastloopt):
   doorloopt mediapc/ en zipmanifest.user.xml en meldt
     - zipmanifest.user.xml zelf kapot (dan laadt de ZipLoader niets of crasht hij);
     - regels in zipmanifest die niet kloppen met de zip (dirstart/dirsize/direntries): de ZipLoader leest dan op de
       verkeerde plek, een bekende oorzaak van crashes bij het laden;
     - regels naar zips die niet (meer) bestaan;
     - zips in mediapc die niet in zipmanifest staan (de game laadt ze niet: bv. stil motorgeluid);
     - XML/XAML die geen geldige XML is (bv. een dubbel attribuut), .ppr die niet te lezen is;
     - lege bestanden, halve schrijfacties (.modlab-part), restanten (.bak, .old, 'kopie', '(1)');
     - mappen in mediapc die in media/ niet bestaan (de game negeert ze);
     - bestanden die door meer dan één mod gezet worden (wie wint: de laatst geïnstalleerde).
   Herstellen kan alleen voor zipmanifest (regel toevoegen, bijwerken, weghalen), met vooraf een voorbeeld en een
   back-up van zipmanifest.user.xml. Andere bestanden worden niet aangeraakt.

2. Modbeheer: een gedownloade community-mod (zip) ONGEWIJZIGD in mediapc zetten, met back-up van wat er stond,
   aan/uit en verwijderen. ModLab past de inhoud van de mod niet aan (ook niet waar de maker dat verbiedt); nieuwe
   zips uit de mod krijgen wel een regel in zipmanifest.user.xml (berekend uit de zip zelf, zoals de andere plugins).
   Nooit in media/ (origineel) en nooit uitvoerbare bestanden (.exe, .dll, .asi, scripts).
   Twee mods met hetzelfde bestand: installeren vraagt bevestiging ('laatste wint'); uitzetten van een mod die
   overschreven is, geeft de back-up door aan de mod die nu wint, zodat later alles netjes terug kan.

Opslag: de mod-zips en het register op de server (data/mods/), de back-ups van de game-bestanden op de game-pc in
ModLab-backups/modbeheer/<mod-id>/ (lokale bron: data/backups/modbeheer/). Alles weigert als de game draait.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import struct
import threading
import time
import uuid
import xml.etree.ElementTree as ET
import zipfile

from fastapi import File, HTTPException, UploadFile

from plugins import fh6_gamefiles as G

ID = "fh6_mods"
NAME = "FH6 Modbeheer"
OPS = []

MANIFEST = "zipmanifest.user.xml"
# webcheck 2: kapotte bestanden waarvoor een andere pagina "herstel uit media" aanbiedt (de gebruiker kiest zelf)
REPAIR_PAGES = {
    "mediapc/physics/natalsurfacetypes.xml": ("/fh6-handling.html?tab=surf", "Handling → Ondergrond",
                                              "Handling → Surfaces"),
}
BACKUP_DIR = "ModLab-backups"
SUBDIR = "modbeheer"
MOD_ID_RE = re.compile(r"[0-9a-f]{10}")
TOKEN_RE = re.compile(r"[0-9a-f]{16}")
STAMP_RE = re.compile(r"\d{8}_\d{6}(_\d+)?")
MAX_ZIP = 2 * 1024 ** 3
MAX_FILES = 5000
XML_MAX = 3_000_000
PPR_MAX = 8_000_000
EXEC_EXT = (".exe", ".dll", ".asi", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".msi", ".scr", ".com", ".sys", ".reg",
            ".lnk", ".jar", ".sh", ".py")
DOC_EXT = (".txt", ".md", ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".url", ".html", ".htm", ".nfo", ".rtf",
           ".docx")
# mappen die in FH6 onder media/ staan (gebruikt als de game-bron niet bereikbaar is bij 'Bekijken')
KNOWN_TOP = {"audio", "cars", "ui", "weather", "timeofday", "sky", "physics", "rendering", "lensflare", "water",
             "tracks", "livery", "stateflow", "gametunablesettings", "popcornfx", "particles", "textures",
             "localization", "wheeltunablesettingspc", "worlds", "videos", "fonts", "shaders", "scenes"}
LEFTOVER_RE = re.compile(r"(\.(bak|old|orig|tmp|backup)$|~$| - (kopie|copy)(\.|$)| \(\d+\)\.[^.]+$)", re.I)
ZIP_LINE_RE = re.compile(r"<Zip\b[^>]*>", re.I)
ATTR_RE = re.compile(r'(\w+)="([^"]*)"')
SEV_ORDER = {"error": 0, "warn": 1, "info": 2}


def sha(b: bytes | None):
    return hashlib.sha256(b).hexdigest() if b is not None else None


def err(code, nl, en, **extra):
    return HTTPException(code, {"nl": nl, "en": en, **extra})


# ---------------------------------------------------------------------------------------------------- zipmanifest
def game_path_of(rel):
    return ("game:\\" + rel.replace("/", "\\")).lower()


def rel_of_game_path(p):
    p = p.strip()
    if p.lower().startswith("game:\\"):
        p = p[6:]
    return p.replace("\\", "/")


def parse_manifest(raw: bytes):
    """-> (entries {path: {attrs, line}}, xml_error of None). Leest regel voor regel (zoals de ZipLoader-tools)."""
    text = raw.decode("utf-8-sig", errors="replace")
    xml_error = None
    try:
        root = ET.fromstring(text.encode("utf-8"))
        if root.tag != "ZipFiles":
            xml_error = f"hoofdelement is <{root.tag}>, verwacht <ZipFiles>"
    except ET.ParseError as e:
        xml_error = str(e)
    entries = {}
    for m in ZIP_LINE_RE.finditer(text):
        attrs = dict(ATTR_RE.findall(m.group(0)))
        p = attrs.get("path", "").lower()
        if p:
            entries[p] = {"attrs": attrs, "line": m.group(0)}
    return entries, xml_error


def manifest_line(path, off, size, n, priority=80):
    return (f'  <Zip version="1" path="{path}" priority="{priority}" dirstart="{off}" '
            f'dirsize="{size + 22}" direntries="{n}" />')


def eocd_of(tail: bytes):
    """(dirstart, dirsize zonder EOCD, entries) uit het einde van een zip, of None."""
    e = tail.rfind(b"PK\x05\x06")
    if e < 0 or e + 22 > len(tail):
        return None
    n, size, off = struct.unpack_from("<HII", tail, e + 10)
    return off, size, n


def manifest_apply(raw: bytes | None, add: dict, remove=()):
    """add = {path: regel} (vervangt een bestaande regel met hetzelfde pad), remove = paden. Behoudt BOM en CRLF."""
    if raw is None:
        raw = b'<?xml version="1.0" encoding="utf-8"?>\r\n<ZipFiles version="1">\r\n</ZipFiles>\r\n'
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.replace("\r\n", "\n").split("\n")
    drop = {p.lower() for p in list(add) + list(remove)}

    def path_of(line):
        m = re.search(r'path="([^"]*)"', line)
        return m.group(1).lower() if m and "<Zip" in line else None

    keep = [l for l in lines if path_of(l) not in drop]
    ends = [i for i, l in enumerate(keep) if "</ZipFiles>" in l]
    if not ends:
        raise err(400, "zipmanifest.user.xml heeft geen </ZipFiles>: herstel het bestand eerst met de hand of uit een "
                  "back-up", "zipmanifest.user.xml has no </ZipFiles>: fix the file by hand or from a backup first")
    end = ends[-1]
    new = keep[:end] + [add[p] for p in add] + keep[end:]
    out = nl.join(new).encode("utf-8")
    return b"\xef\xbb\xbf" + out if bom else out


# ---------------------------------------------------------------------------------------------------- mod-zips
def _clean_parts(name):
    parts = [x for x in name.replace("\\", "/").split("/") if x not in ("", ".")]
    if not parts or ".." in parts or name.startswith("/") or ":" in parts[0]:
        return None
    return parts


def inspect_zip(z: zipfile.ZipFile, media_top: set | None = None, media_as_mediapc=False):
    """Bepaal waar elk bestand van een community-mod in de game komt. Past niets aan.

    -> {files: [{target, member, size}], skipped, problems, notes, total, has_manifest}"""
    top = {t.lower() for t in (media_top or set())} | KNOWN_TOP
    infos = [i for i in z.infolist() if not i.filename.endswith("/")]
    files, skipped, problems, notes = [], [], [], []
    has_manifest = False
    if len(infos) > MAX_FILES:
        problems.append({"nl": f"te veel bestanden ({len(infos)})", "en": f"too many files ({len(infos)})"})
    # één gemeenschappelijke omhullende map (bv. 'MijnMod v1.2/...') weghalen
    parts_all = [_clean_parts(i.filename) for i in infos]
    wrap = None
    firsts = {p[0] for p in parts_all if p and len(p) > 1}
    if len(firsts) == 1 and all(p and len(p) > 1 for p in parts_all if p and not p[-1].lower().endswith(DOC_EXT)):
        cand = next(iter(firsts))
        if cand.lower() not in ("mediapc", "media") and cand.lower() not in top:
            wrap = cand
    seen = {}
    total = 0
    for i, parts in zip(infos, parts_all):
        name = i.filename
        if parts is None:
            problems.append({"nl": f"ongeldig pad: {name}", "en": f"invalid path: {name}"})
            continue
        low = parts[-1].lower()
        if low.endswith(EXEC_EXT):
            problems.append({"nl": f"uitvoerbaar bestand geweigerd: {name}", "en": f"executable file refused: {name}"})
            continue
        if i.flag_bits & 0x1:
            problems.append({"nl": f"versleuteld (wachtwoord) in de zip: {name}", "en": f"encrypted (password) in the zip: {name}"})
            continue
        if i.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
            problems.append({"nl": f"onbekende compressie: {name}", "en": f"unknown compression: {name}"})
            continue
        p = parts[1:] if wrap and parts[0] == wrap else parts
        lp = [x.lower() for x in p]
        if lp and lp[-1] == MANIFEST:
            has_manifest = True
            skipped.append(name)
            continue
        target = None
        if "mediapc" in lp:
            k = lp.index("mediapc")
            rest = p[k + 1:]
            if rest:
                target = "mediapc/" + "/".join(rest)
        elif "media" in lp:
            k = lp.index("media")
            rest = p[k + 1:]
            if media_as_mediapc and rest:
                target = "mediapc/" + "/".join(rest)
            else:
                problems.append({"nl": f"wil in media/ (het origineel): {name}. ModLab schrijft nooit in media/; zet "
                                       "'media/ als mediapc/ behandelen' aan als de maker dat goedvindt",
                                 "en": f"wants to go into media/ (the original): {name}. ModLab never writes to media/; "
                                       "turn on 'treat media/ as mediapc/' if the author allows that"})
                continue
        elif len(p) > 1 and lp[0] in top:
            target = "mediapc/" + "/".join(p)
        elif low.endswith(DOC_EXT):
            skipped.append(name)
            if low.endswith((".txt", ".md", ".nfo")) and i.file_size < 30000:
                notes.append({"name": name, "text": z.read(i).decode("utf-8", "replace")[:4000]})
            continue
        if not target:
            problems.append({"nl": f"onbekend waar dit hoort: {name}", "en": f"unknown where this belongs: {name}"})
            continue
        key = target.lower()
        if key in seen:
            problems.append({"nl": f"staat dubbel in de zip: {target}", "en": f"appears twice in the zip: {target}"})
            continue
        seen[key] = True
        files.append({"target": target, "member": name, "size": i.file_size})
        total += i.file_size
    if not files and not problems:
        problems.append({"nl": "geen bestanden voor de game gevonden", "en": "no game files found"})
    return {"files": files, "skipped": skipped, "problems": problems, "notes": notes, "total": total,
            "has_manifest": has_manifest, "wrapper": wrap}


# ---------------------------------------------------------------------------------------------------- plugin
def register(app, C):
    D = C.DATA / "mods"
    INCOMING = D / "_incoming"
    INCOMING.mkdir(parents=True, exist_ok=True)
    REG = D / "registry.json"
    lock = threading.RLock()
    JOB = {"state": "idle", "done": 0, "total": 0, "phase": "", "result": None, "error": None, "started": None}
    jlock = threading.Lock()

    # ------------------------------------------------------------ bron
    def game():
        if not getattr(C, "game_fs", None):
            raise err(503, "game-bron niet beschikbaar (FH6 Audio-plugin niet geladen)",
                      "game source not available (FH6 Audio plugin not loaded)")
        return C.game_fs()

    def refuse_if_running(g):
        if G.game_running(g):
            raise err(409, "Forza Horizon 6 draait (forzahorizon6.exe is in gebruik). Sluit de game eerst af.",
                      "Forza Horizon 6 is running (forzahorizon6.exe is in use). Close the game first.")

    def target():
        g = game()
        if G.is_smb(g):
            gp = C.game_path() if getattr(C, "game_path", None) else ""
            parent = gp.rsplit("/", 1)[0] if "/" in gp else ""
            return C.share_fs(), G.join(parent, BACKUP_DIR, SUBDIR)
        from plugins.fh6_cars import LocalFS
        d = C.DATA / "backups" / "modbeheer"
        d.mkdir(parents=True, exist_ok=True)
        return LocalFS(d), ""

    def write(fs, rel, data: bytes):
        with G.open_write(fs, rel) as fh:
            fh.write(data)

    def read_opt(fs, rel):
        real = fs.find(rel)
        return (real, fs.read_bytes(real)) if real else (None, None)

    def media_top(g):
        try:
            m = g.find("media")
            return {e.name[:-4] if e.name.lower().endswith(".zip") else e.name for e in g.listdir(m)} if m else set()
        except Exception:
            return set()

    # ------------------------------------------------------------ register
    def load():
        try:
            r = json.loads(REG.read_text())
            r.setdefault("mods", {})
            r.setdefault("seq", 0)
            return r
        except (OSError, ValueError):
            return {"mods": {}, "seq": 0}

    def save(r):
        tmp = REG.with_suffix(".tmp")
        tmp.write_text(json.dumps(r, indent=1, ensure_ascii=False))
        os.replace(tmp, REG)

    def get_mod(reg, mid):
        if not MOD_ID_RE.fullmatch(mid or ""):
            raise err(400, "ongeldig mod-id", "invalid mod id")
        m = reg["mods"].get(mid)
        if not m:
            raise err(404, "mod niet gevonden", "mod not found")
        return m

    def owners(reg, only_enabled=True):
        """{doelpad (kleine letters): [mod-id, ...] in installatievolgorde}"""
        out = {}
        mods = sorted(reg["mods"].values(), key=lambda m: m.get("seq") or 0)
        for m in mods:
            if only_enabled and not m.get("enabled"):
                continue
            for f in m.get("files", []):
                out.setdefault(f["target"].lower(), []).append(m["id"])
        return out

    def mod_zip(mid):
        return D / mid / "mod.zip"

    def open_zip(mid):
        try:
            return zipfile.ZipFile(mod_zip(mid))
        except (OSError, zipfile.BadZipFile):
            raise err(404, "de mod-zip op de server ontbreekt of is kapot", "the mod zip on the server is missing or broken")

    # ------------------------------------------------------------ back-ups van zipmanifest
    def backup_manifest(g, label):
        tfs, root = target()
        real, raw = read_opt(g, MANIFEST)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        bid, n = stamp, 1
        while tfs.find(G.join(root, "_manifest", bid + ".json")):
            n += 1
            bid = f"{stamp}_{n}"
        if raw is not None:
            write(tfs, G.join(root, "_manifest", bid + ".xml"), raw)
        write(tfs, G.join(root, "_manifest", bid + ".json"), json.dumps(
            {"id": bid, "label": label, "created": time.time(), "absent": raw is None, "sha256": sha(raw)}).encode())
        return bid

    # ------------------------------------------------------------ gezondheidscheck
    def set_job(**kw):
        with jlock:
            JOB.update(kw)

    def scan(g):
        issues = []

        def add(sev, code, path, nl, en, fix=None, **extra):
            issues.append({"sev": sev, "code": code, "path": path, "nl": nl, "en": en, "fix": fix, **extra})

        set_job(phase="mediapc", done=0, total=0)
        pc = g.find("mediapc")
        files = G.walk(g, pc) if pc else []
        files = [(r, s) for r, s in files]
        set_job(total=len(files) + 1)
        reg = load()
        own = owners(reg)
        names = {m["id"]: m["name"] for m in reg["mods"].values()}

        # zipmanifest
        mreal, mraw = read_opt(g, MANIFEST)
        entries, mx = ({}, None) if mraw is None else parse_manifest(mraw)
        if mraw is None:
            add("warn", "manifest_missing", MANIFEST, "zipmanifest.user.xml ontbreekt: zips in mediapc worden niet geladen",
                "zipmanifest.user.xml is missing: zips in mediapc are not loaded")
        elif mx:
            add("error", "manifest_xml", MANIFEST, f"zipmanifest.user.xml is geen geldige XML ({mx})",
                f"zipmanifest.user.xml is not valid XML ({mx})")
        tops = media_top(g)
        tops_low = {t.lower() for t in tops}
        zips_seen = set()
        done = 0
        for rel, size in files:
            done += 1
            if done % 25 == 0:
                set_job(done=done, phase=rel)
            low = rel.lower()
            name = rel.rsplit("/", 1)[-1]
            parts = rel.split("/")
            if len(parts) > 2 and tops_low and parts[1].lower() not in tops_low:
                pass  # per map één melding (hieronder)
            if low.endswith(".modlab-part"):
                add("error", "partial_write", rel, "halve schrijfactie van ModLab (onderbroken): dit bestand is onvolledig",
                    "half-finished ModLab write (interrupted): this file is incomplete")
                continue
            if LEFTOVER_RE.search(name):
                add("info", "leftover", rel, "restant (back-up/kopie) in mediapc: de game gebruikt het niet, maar het "
                    "maakt de map onoverzichtelijk", "leftover (backup/copy) in mediapc: the game does not use it, but it "
                    "clutters the folder")
                continue
            if size == 0:
                add("warn", "empty", rel, "leeg bestand (0 bytes): kan de game laten vastlopen bij het laden",
                    "empty file (0 bytes): can make the game hang or crash while loading")
                continue
            if low.endswith(".zip"):
                gp = game_path_of(rel)
                zips_seen.add(gp)
                ent = entries.get(gp)
                try:
                    with g.open(rel) as fh:
                        fh.seek(max(0, size - 65557))
                        tail = fh.read()
                    eo = eocd_of(tail)
                except Exception as e:
                    eo = None
                    add("warn", "zip_unreadable", rel, f"zip niet te lezen ({type(e).__name__})", f"zip not readable ({type(e).__name__})")
                    continue
                if eo is None:
                    add("error", "zip_broken", rel, "geen geldige zip (einde van de inhoudsopgave ontbreekt)",
                        "not a valid zip (end of central directory missing)")
                    continue
                off, dsz, n = eo
                want = {"dirstart": str(off), "dirsize": str(dsz + 22), "direntries": str(n)}
                if mraw is not None and not ent:
                    add("warn", "zip_not_in_manifest", rel, "zip staat niet in zipmanifest.user.xml: de game laadt hem niet "
                        "(bv. stil motorgeluid)", "zip is not in zipmanifest.user.xml: the game does not load it "
                        "(e.g. silent engine sound)", fix="manifest_add")
                elif ent:
                    a = ent["attrs"]
                    bad = [k for k in want if a.get(k) != want[k]]
                    if bad:
                        add("error", "manifest_mismatch", rel, "regel in zipmanifest klopt niet met de zip (" + ", ".join(
                            f"{k} {a.get(k)} ≠ {want[k]}" for k in bad) + "): de game leest op de verkeerde plek",
                            "line in zipmanifest does not match the zip (" + ", ".join(
                            f"{k} {a.get(k)} ≠ {want[k]}" for k in bad) + "): the game reads at the wrong place",
                            fix="manifest_update")
                continue
            if low.endswith((".xml", ".xaml")) and size <= XML_MAX:
                try:
                    raw = g.read_bytes(rel)
                    ET.fromstring(raw[3:] if raw.startswith(b"\xef\xbb\xbf") else raw)
                except ET.ParseError as e:
                    # webcheck 2: zeg of het origineel nog in media/ staat en waar herstellen kan (niet zelf doen)
                    orig = "media/" + rel.split("/", 1)[1] if "/" in rel else None
                    has_orig = bool(orig and g.find(orig))
                    act = REPAIR_PAGES.get(low)
                    nl = f"geen geldige XML ({e}): de game kan dit bestand weigeren of crashen"
                    en = f"not valid XML ({e}): the game may reject this file or crash"
                    if has_orig:
                        nl += ". Het origineel staat nog in " + orig
                        en += ". The original is still in " + orig
                    if act:
                        nl += ". Herstellen uit media kan op de pagina " + act[1]
                        en += ". You can restore it from media on the page " + act[2]
                    add("error", "xml", rel, nl, en, original=orig if has_orig else None,
                        repair={"href": act[0], "nl": act[1], "en": act[2]} if act else None)
                except Exception as e:
                    add("warn", "unreadable", rel, f"niet te lezen ({type(e).__name__})", f"not readable ({type(e).__name__})")
                continue
            if low.endswith(".ppr") and size <= PPR_MAX:
                from plugins.fh6_ppr import Ppr, PprError
                try:
                    Ppr.parse(g.read_bytes(rel))
                except PprError as e:
                    add("error", "ppr", rel, f".ppr niet te lezen ({e})", f".ppr not readable ({e})")
                except Exception as e:
                    add("warn", "unreadable", rel, f"niet te lezen ({type(e).__name__})", f"not readable ({type(e).__name__})")
        # mappen die in media/ niet bestaan
        if tops_low and pc:
            try:
                for e in g.listdir(pc):
                    base = e.name[:-4] if (not e.is_dir and e.name.lower().endswith(".zip")) else e.name
                    if e.is_dir and base.lower() not in tops_low:
                        add("warn", "unknown_dir", f"{pc}/{e.name}", "deze map bestaat niet in media/: de game gebruikt hem "
                            "waarschijnlijk niet (verkeerd uitgepakte mod?)", "this folder does not exist in media/: the "
                            "game probably does not use it (mod unpacked in the wrong place?)")
            except Exception:
                pass
        # regels naar zips die er niet zijn
        for gp, ent in entries.items():
            rel = rel_of_game_path(gp)
            if not rel.lower().startswith("mediapc/"):
                continue
            if gp not in zips_seen and not g.find(rel):
                add("error", "manifest_orphan", rel, "zipmanifest verwijst naar een zip die niet bestaat",
                    "zipmanifest points to a zip that does not exist", fix="manifest_remove")
        # conflicten tussen beheerde mods
        for t, ids in own.items():
            if len(ids) > 1:
                add("info", "conflict", t, "door meer dan één mod gezet; de laatst geïnstalleerde wint: "
                    + " → ".join(names.get(i, i) for i in ids), "set by more than one mod; the last installed wins: "
                    + " → ".join(names.get(i, i) for i in ids), mods=ids)
        # beheerde bestanden die intussen door iets anders veranderd zijn (alleen grootte: licht)
        sizes = {r.lower(): s for r, s in files}
        for m in reg["mods"].values():
            if not m.get("enabled"):
                continue
            for f in m.get("files", []):
                s = sizes.get(f["target"].lower())
                if s is None:
                    add("warn", "mod_file_missing", f["target"], f"hoort bij mod '{m['name']}' maar ontbreekt",
                        f"belongs to mod '{m['name']}' but is missing", mods=[m["id"]])
                elif own.get(f["target"].lower(), [None])[-1] == m["id"] and s != f["size"]:
                    add("info", "mod_file_changed", f["target"], f"hoort bij mod '{m['name']}' maar is intussen veranderd "
                        "(door iets anders)", f"belongs to mod '{m['name']}' but has changed since (by something else)",
                        mods=[m["id"]])
        issues.sort(key=lambda x: (SEV_ORDER[x["sev"]], x["code"], x["path"].lower()))
        owner_of = {t: [names.get(i, i) for i in ids] for t, ids in own.items()}
        for x in issues:
            o = owner_of.get(x["path"].lower())
            if o:
                x["owner"] = o[-1]
        counts = {s: sum(1 for x in issues if x["sev"] == s) for s in SEV_ORDER}
        return {"at": time.time(), "source": g.desc, "files": len(files), "zips": len(zips_seen),
                "manifest_entries": len(entries), "issues": issues, "counts": counts}

    def run_scan():
        try:
            g = game()
            res = scan(g)
            (D / "health.json").write_text(json.dumps(res, ensure_ascii=False))
            set_job(state="done", result=res, done=JOB["total"], phase="")
        except HTTPException as e:
            set_job(state="failed", error=e.detail)
        except Exception as e:
            set_job(state="failed", error={"nl": f"{type(e).__name__}: {e}", "en": f"{type(e).__name__}: {e}"})

    @app.post("/api/mods/health/start")
    def health_start():
        with jlock:
            if JOB["state"] == "running":
                return dict(JOB)
            JOB.update(state="running", done=0, total=0, phase="", result=None, error=None, started=time.time())
        threading.Thread(target=run_scan, name="fh6-mods-health", daemon=True).start()
        return dict(JOB)

    @app.get("/api/mods/health")
    def health_status():
        with jlock:
            out = dict(JOB)
        if out["result"] is None and out["state"] != "running":
            try:
                out["result"] = json.loads((D / "health.json").read_text())
                out["state"] = out["state"] if out["state"] != "idle" else "done"
            except (OSError, ValueError):
                pass
        return out

    @app.post("/api/mods/health/fix")
    def health_fix(body: dict):
        """Herstel zipmanifest: items = [{fix: manifest_add|manifest_update|manifest_remove, path: mediapc/...}]."""
        items = (body or {}).get("items") or []
        dry = bool((body or {}).get("dry_run", True))
        if not isinstance(items, list) or not items or len(items) > 2000:
            raise err(400, "niets gekozen", "nothing chosen")
        g = game()
        mreal, mraw = read_opt(g, MANIFEST)
        entries = parse_manifest(mraw)[0] if mraw is not None else {}
        add, remove, log = {}, [], []
        for it in items:
            fix, rel = str(it.get("fix") or ""), str(it.get("path") or "")
            parts = _clean_parts(rel)
            if not parts or parts[0].lower() != "mediapc" or not rel.lower().endswith(".zip"):
                raise err(400, f"ongeldig pad: {rel}", f"invalid path: {rel}")
            gp = game_path_of(rel)
            if fix in ("manifest_add", "manifest_update"):
                real = g.find(rel)
                if not real:
                    raise err(404, f"zip bestaat niet: {rel}", f"zip does not exist: {rel}")
                size = g.size(real) or 0
                with g.open(real) as fh:
                    fh.seek(max(0, size - 65557))
                    eo = eocd_of(fh.read())
                if not eo:
                    raise err(400, f"geen geldige zip: {rel}", f"not a valid zip: {rel}")
                prio = (entries.get(gp) or {}).get("attrs", {}).get("priority", "80")
                prio = prio if prio.isdigit() else "80"
                add[gp] = manifest_line(gp, eo[0], eo[1], eo[2], prio)
                log.append(("bijgewerkt: " if gp in entries else "toegevoegd: ") + rel)
            elif fix == "manifest_remove":
                if gp in entries:
                    if g.find(rel):
                        raise err(409, f"de zip bestaat wel: {rel}", f"the zip does exist: {rel}")
                    remove.append(gp)
                    log.append("regel weg: " + rel)
            else:
                raise err(400, f"onbekende herstelactie: {fix}", f"unknown fix: {fix}")
        if dry:
            return {"dry_run": True, "log": log}
        refuse_if_running(g)
        new = manifest_apply(mraw, add, remove)
        if parse_manifest(new)[1]:
            raise err(500, "het nieuwe zipmanifest zou geen geldige XML zijn; niets geschreven",
                      "the new zipmanifest would not be valid XML; nothing written")
        bid = backup_manifest(g, "modbeheer: vóór herstel zipmanifest")
        write(g, mreal or MANIFEST, new)
        if g.read_bytes(mreal or MANIFEST) != new:
            raise err(502, f"controle mislukt na schrijven (back-up {bid})", f"verification failed after writing (backup {bid})")
        return {"dry_run": False, "log": log, "backup": bid}

    @app.get("/api/mods/manifest-backups")
    def manifest_backups():
        tfs, root = target()
        real = tfs.find(G.join(root, "_manifest"))
        out = []
        if not real:
            return out
        for e in tfs.listdir(real):
            if e.name.endswith(".json") and STAMP_RE.fullmatch(e.name[:-5]):
                try:
                    out.append(json.loads(tfs.read_bytes(G.join(real, e.name))))
                except Exception:
                    continue
        return sorted(out, key=lambda x: x["id"], reverse=True)

    @app.post("/api/mods/manifest-backups/restore")
    def manifest_restore(body: dict):
        bid = str((body or {}).get("id") or "")
        if not STAMP_RE.fullmatch(bid):
            raise err(400, "ongeldig back-up-id", "invalid backup id")
        tfs, root = target()
        try:
            meta = json.loads(tfs.read_bytes(G.join(root, "_manifest", bid + ".json")))
        except Exception:
            raise err(404, "back-up niet gevonden", "backup not found")
        g = game()
        refuse_if_running(g)
        pre = backup_manifest(g, f"automatisch vóór herstel van {bid}")
        real = g.find(MANIFEST)
        if meta.get("absent"):
            if real:
                g.remove(real)
        else:
            raw = tfs.read_bytes(G.join(root, "_manifest", bid + ".xml"))
            if sha(raw) != meta.get("sha256"):
                raise err(502, "back-up beschadigd (sha256)", "backup damaged (sha256)")
            write(g, real or MANIFEST, raw)
        return {"restored": bid, "auto_backup": pre}

    # ------------------------------------------------------------ mods: bekijken en toevoegen
    def view_inspect(info, g=None, reg=None, skip_id=None):
        own = owners(reg or load())
        names = {m["id"]: m["name"] for m in (reg or load())["mods"].values()}
        files = []
        for f in info["files"]:
            exists = None
            if g is not None:
                try:
                    exists = bool(g.find(f["target"]))
                except Exception:
                    exists = None
            other = [names.get(i, i) for i in own.get(f["target"].lower(), []) if i != skip_id]
            files.append({**f, "exists": exists, "conflict": other})
        return {"files": files, "skipped": info["skipped"], "problems": info["problems"], "notes": info["notes"],
                "total": info["total"], "has_manifest": info["has_manifest"], "wrapper": info["wrapper"],
                "zips": sum(1 for f in info["files"] if f["target"].lower().endswith(".zip"))}

    @app.post("/api/mods/inspect")
    async def inspect(file: UploadFile = File(...), media_as_mediapc: bool = False):
        token = uuid.uuid4().hex[:16]
        dst = INCOMING / f"{token}.zip"
        n = 0
        h = hashlib.sha256()
        with dst.open("wb") as f:
            while chunk := await file.read(1 << 20):
                n += len(chunk)
                if n > MAX_ZIP:
                    f.close()
                    dst.unlink(missing_ok=True)
                    raise err(413, "zip te groot (max 2 GB)", "zip too large (max 2 GB)")
                h.update(chunk)
                f.write(chunk)
        try:
            z = zipfile.ZipFile(dst)
        except zipfile.BadZipFile:
            dst.unlink(missing_ok=True)
            raise err(400, "geen geldige zip (7z/rar eerst uitpakken en opnieuw zippen)",
                      "not a valid zip (unpack 7z/rar first and zip again)")
        try:
            g = game()
            tops = media_top(g)
        except HTTPException:
            g, tops = None, set()
        info = inspect_zip(z, tops, media_as_mediapc)
        name = re.sub(r"\.zip$", "", re.sub(r"[^\w .()\-+]", "_", file.filename or "mod"), flags=re.I)[:100]
        (INCOMING / f"{token}.json").write_text(json.dumps({"name": name, "sha256": h.hexdigest(), "size": n,
                                                            "media_as_mediapc": media_as_mediapc}))
        for old in INCOMING.glob("*.zip"):   # oude, niet geïnstalleerde uploads opruimen (na een dag)
            if time.time() - old.stat().st_mtime > 86400:
                old.unlink(missing_ok=True)
                old.with_suffix(".json").unlink(missing_ok=True)
        dup = [m["name"] for m in load()["mods"].values() if m.get("sha256") == h.hexdigest()]
        return {"token": token, "name": name, "size": n, "duplicate_of": dup, **view_inspect(info, g)}

    @app.post("/api/mods/add")
    def add_mod(body: dict):
        """Upload (token) bewaren als beheerde mod en meteen installeren (install=false: alleen bewaren)."""
        token = str((body or {}).get("token") or "")
        if not TOKEN_RE.fullmatch(token):
            raise err(400, "ongeldige upload", "invalid upload")
        src = INCOMING / f"{token}.zip"
        try:
            meta = json.loads((INCOMING / f"{token}.json").read_text())
        except (OSError, ValueError):
            raise err(404, "upload niet (meer) gevonden: kies de zip opnieuw", "upload not found (any more): choose the zip again")
        mid = uuid.uuid4().hex[:10]
        (D / mid).mkdir(parents=True)
        shutil.move(str(src), mod_zip(mid))
        (INCOMING / f"{token}.json").unlink(missing_ok=True)
        name = re.sub(r"[^\w .()\-+]", "_", str(body.get("name") or meta["name"]))[:100] or meta["name"]
        with lock:
            reg = load()
            reg["mods"][mid] = {"id": mid, "name": name, "sha256": meta["sha256"], "size": meta["size"],
                                "added": time.time(), "enabled": False, "seq": None, "files": [],
                                "media_as_mediapc": bool(meta.get("media_as_mediapc")), "note": str(body.get("note") or "")[:500]}
            save(reg)
        if body.get("install", True):
            try:
                return enable(mid, {"force": bool(body.get("force"))})
            except HTTPException as e:
                raise HTTPException(e.status_code, {**(e.detail if isinstance(e.detail, dict) else {"nl": str(e.detail), "en": str(e.detail)}), "id": mid})
        return {"id": mid, "installed": False}

    # ------------------------------------------------------------ aan / uit
    def stream_member(z, member, g, real):
        """Schrijf een zip-lid streamend naar de game; -> (grootte, sha256, laatste 64 KB)."""
        h, n, tail = hashlib.sha256(), 0, b""
        with z.open(member) as src, G.open_write(g, real) as dst:
            while True:
                b = src.read(G.CHUNK)
                if not b:
                    break
                h.update(b)
                dst.write(b)
                n += len(b)
                tail = (tail + b)[-65557:]
        got = g.size(real)
        if got != n:
            raise err(502, f"controle mislukt: {real} is {got} bytes, verwacht {n}", f"verification failed: {real} is {got} bytes, expected {n}")
        return n, h.hexdigest(), tail

    @app.post("/api/mods/{mid}/enable")
    def enable(mid: str, body: dict = None):
        body = body or {}
        g = game()
        with lock:
            reg = load()
            m = get_mod(reg, mid)
            if m.get("enabled"):
                return {"id": mid, "enabled": True, "written": [], "note": "al aan"}
            z = open_zip(mid)
            info = inspect_zip(z, media_top(g), m.get("media_as_mediapc"))
            if info["problems"]:
                raise err(400, "mod geweigerd: " + "; ".join(p["nl"] for p in info["problems"][:8]),
                          "mod refused: " + "; ".join(p["en"] for p in info["problems"][:8]))
            own = owners(reg)
            names = {x["id"]: x["name"] for x in reg["mods"].values()}
            conflicts = sorted({names[i] for f in info["files"] for i in own.get(f["target"].lower(), [])})
            if conflicts and not body.get("force"):
                raise err(409, "deze mod zet bestanden die ook bij een andere mod horen (" + ", ".join(conflicts)
                          + "). Bevestig om toch te installeren: deze mod wint dan.",
                          "this mod sets files that also belong to another mod (" + ", ".join(conflicts)
                          + "). Confirm to install anyway: this mod then wins.", conflicts=conflicts)
            refuse_if_running(g)
            tfs, root = target()
            mroot = G.join(root, mid)
            # 1. back-up van wat er nu staat
            backup = {}
            for f in info["files"]:
                real = g.find(f["target"])
                f["real"] = real or f["target"]
                if real:
                    n, h = G.copy(g, real, tfs, G.join(mroot, "files", real))
                    backup[real] = {"sha256": h, "size": n}
                else:
                    backup[f["real"]] = None
            # 2. zipmanifest vooraf bewaren
            mreal, mraw = read_opt(g, MANIFEST)
            entries = parse_manifest(mraw)[0] if mraw is not None else {}
            # 3. schrijven
            written, man_add = [], {}
            try:
                for f in info["files"]:
                    real = f["real"]
                    n, h, tail = stream_member(z, f["member"], g, real)
                    written.append({"target": real, "size": n, "sha256": h})
                    if real.lower().endswith(".zip"):
                        eo = eocd_of(tail)
                        if eo:
                            gp = game_path_of(real)
                            man_add[gp] = manifest_line(gp, *eo)
            except HTTPException:
                raise
            except Exception as e:
                raise err(502, f"schrijven mislukt: {type(e).__name__}: {e}. Zet de mod uit om terug te gaan.",
                          f"writing failed: {type(e).__name__}: {e}. Disable the mod to go back.")
            man_before = {}
            if man_add:
                bid = backup_manifest(g, f"modbeheer: vóór installeren van {m['name']}")
                man_before = {p: (entries.get(p) or {}).get("line") for p in man_add}
                new = manifest_apply(mraw, man_add)
                write(g, mreal or MANIFEST, new)
                m["manifest_backup"] = bid
            # bij een eerdere installatie (aan/uit) kan de back-up-map nog oude bestanden hebben: die blijven
            # ongebruikt staan; backup.json is leidend
            write(tfs, G.join(mroot, "backup.json"), json.dumps(backup, indent=1).encode())
            reg["seq"] += 1
            m.update(enabled=True, seq=reg["seq"], installed_at=time.time(), files=written, backup=backup,
                     manifest_added=man_before, skipped=info["skipped"])
            save(reg)
        if getattr(C, "owncopy_register", None):
            try:
                C.owncopy_register("mod", [mid], f"modbeheer: {m['name']}")
            except Exception:
                pass
        return {"id": mid, "enabled": True, "written": [w["target"] for w in written],
                "manifest": sorted(rel_of_game_path(p) for p in man_add), "conflicts": conflicts}

    def disable_plan(reg, m, g):
        """Wat uitzetten doet, per bestand: restore | delete | handover (naar mod X) | skip (door iets anders veranderd)."""
        tfs, root = target()
        bk = m.get("backup") or {}
        later = sorted((x for x in reg["mods"].values() if x.get("enabled") and x["id"] != m["id"]),
                       key=lambda x: x.get("seq") or 0)
        steps = []
        for f in m.get("files", []):
            rel = f["target"]
            real = g.find(rel)
            cur = G.sha256_of(g, real)[1] if real else None
            b = bk.get(rel) if rel in bk else next((v for k, v in bk.items() if k.lower() == rel.lower()), None)
            if cur == f["sha256"]:
                steps.append({"target": rel, "action": "restore" if b else "delete", "backup": b})
                continue
            heir = next((x for x in later if any(y["target"].lower() == rel.lower() and y["sha256"] == cur
                                                  for y in x.get("files", []))), None)
            if heir:
                steps.append({"target": rel, "action": "handover", "to": heir["id"], "to_name": heir["name"], "backup": b})
            else:
                steps.append({"target": rel, "action": "skip", "backup": b})
        return steps

    @app.post("/api/mods/{mid}/disable")
    def disable(mid: str, body: dict = None):
        body = body or {}
        dry = bool(body.get("dry_run", False))
        g = game()
        with lock:
            reg = load()
            m = get_mod(reg, mid)
            if not m.get("enabled"):
                return {"id": mid, "enabled": False, "steps": [], "note": "al uit"}
            steps = disable_plan(reg, m, g)
            if dry:
                return {"id": mid, "dry_run": True, "steps": steps}
            refuse_if_running(g)
            tfs, root = target()
            mroot = G.join(root, mid)
            log = []
            for s in steps:
                rel, b = s["target"], s["backup"]
                real = g.find(rel) or rel
                if s["action"] == "restore":
                    n, h = G.copy(tfs, G.join(mroot, "files", rel), g, real)
                    if h != b["sha256"]:
                        raise err(502, f"back-up van {rel} klopt niet (sha256); gestopt", f"backup of {rel} does not match (sha256); stopped")
                    log.append("teruggezet: " + rel)
                elif s["action"] == "delete":
                    g.remove(real)
                    log.append("verwijderd: " + rel)
                elif s["action"] == "handover":
                    heir = reg["mods"][s["to"]]
                    hb = heir.setdefault("backup", {})
                    if b:
                        G.copy(tfs, G.join(mroot, "files", rel), tfs, G.join(root, heir["id"], "files", rel))
                    hb[rel] = b
                    write(tfs, G.join(root, heir["id"], "backup.json"), json.dumps(hb, indent=1).encode())
                    log.append(f"overschreven door {heir['name']}: back-up doorgegeven ({rel})")
                else:
                    log.append("niet aangeraakt (intussen door iets anders veranderd): " + rel)
            # zipmanifest: eigen regels terug zoals ze waren, tenzij een andere mod dezelfde zip nu bezit
            added = m.get("manifest_added") or {}
            if added:
                handed = {s["target"].lower() for s in steps if s["action"] in ("handover", "skip")}
                mreal, mraw = read_opt(g, MANIFEST)
                put, rm = {}, []
                for gp, old in added.items():
                    if rel_of_game_path(gp).lower() in handed:
                        continue
                    if old:
                        put[gp] = old if old.startswith("  ") else "  " + old.strip()
                    else:
                        rm.append(gp)
                if (put or rm) and mraw is not None:
                    backup_manifest(g, f"modbeheer: vóór uitzetten van {m['name']}")
                    write(g, mreal, manifest_apply(mraw, put, rm))
                    log.append(f"zipmanifest: {len(put)} regel(s) terug, {len(rm)} weg")
            m.update(enabled=False, seq=None, disabled_at=time.time())
            save(reg)
        return {"id": mid, "enabled": False, "log": log, "steps": steps}

    @app.post("/api/mods/{mid}/delete")
    def delete(mid: str, body: dict = None):
        body = body or {}
        with lock:
            reg = load()
            m = get_mod(reg, mid)
        res = {}
        if m.get("enabled"):
            if body.get("dry_run"):
                return disable(mid, {"dry_run": True})
            res = disable(mid, {})
        elif body.get("dry_run"):
            return {"id": mid, "dry_run": True, "steps": []}
        with lock:
            reg = load()
            reg["mods"].pop(mid, None)
            save(reg)
        shutil.rmtree(D / mid, ignore_errors=True)
        try:
            tfs, root = target()
            for rel in list((m.get("backup") or {}).keys()):
                p = tfs.find(G.join(root, mid, "files", rel))
                if p:
                    tfs.remove(p)
        except Exception:
            pass
        return {"id": mid, "deleted": True, **{k: v for k, v in res.items() if k == "log"}}

    @app.post("/api/mods/{mid}/rename")
    def rename(mid: str, body: dict):
        with lock:
            reg = load()
            m = get_mod(reg, mid)
            name = re.sub(r"[^\w .()\-+]", "_", str((body or {}).get("name") or ""))[:100]
            if not name:
                raise err(400, "naam ontbreekt", "name missing")
            m["name"] = name
            if "note" in (body or {}):
                m["note"] = str(body["note"] or "")[:500]
            save(reg)
        return {"id": mid, "name": name}

    @app.get("/api/mods")
    def listing():
        reg = load()
        own = owners(reg)
        names = {m["id"]: m["name"] for m in reg["mods"].values()}
        out = []
        for m in sorted(reg["mods"].values(), key=lambda x: (not x.get("enabled"), -(x.get("seq") or 0), x["name"].lower())):
            files = m.get("files") or []
            lost = [f["target"] for f in files if own.get(f["target"].lower(), [m["id"]])[-1] != m["id"]]
            shared = sorted({names[i] for f in files for i in own.get(f["target"].lower(), []) if i != m["id"]})
            out.append({k: m.get(k) for k in ("id", "name", "size", "added", "enabled", "installed_at", "note")}
                       | {"files": [f["target"] for f in files], "n_files": len(files),
                          "manifest": sorted(rel_of_game_path(p) for p in (m.get("manifest_added") or {})),
                          "overridden": lost, "shares_with": shared})
        try:
            g = game()
            src, running = g.desc, G.game_running(g)
        except HTTPException as e:
            src, running = None, None
        return {"mods": out, "source": src, "game_running": running}

    # ------------------------------------------------------------ Mijn eigen kopieën
    def oc_list():
        reg = load()
        return [{"id": m["id"], "name": m["name"], "names": [m["id"]], "files": [f["target"] for f in m.get("files", [])],
                 "size": sum(f["size"] for f in m.get("files", [])), "when": m.get("installed_at") or m.get("added"),
                 "in_game": bool(m.get("enabled")), "origin": "modbeheer",
                 "actions": ["revert", "delete"] if m.get("enabled") else ["delete"],
                 "note": "community-mod (ongewijzigd)"} for m in reg["mods"].values()]

    def oc_revert(cid, dry_run, **_):
        r = disable(cid, {"dry_run": dry_run})
        return {"log": r.get("log") or [f"{s['action']}: {s['target']}" for s in r.get("steps", [])]}

    def oc_delete(cid, dry_run, **_):
        r = delete(cid, {"dry_run": dry_run})
        return {"log": r.get("log") or [f"{s['action']}: {s['target']}" for s in r.get("steps", [])]}

    if getattr(C, "owncopy_handler", None):
        try:
            C.owncopy_handler("mod", list=oc_list, revert=oc_revert, delete=oc_delete)
        except ValueError:
            pass
