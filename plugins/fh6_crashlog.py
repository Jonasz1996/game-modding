"""FH6 Crashlog: crashes van Forza Horizon 6 op de game-pc tonen en koppelen aan wat ModLab vlak ervoor veranderde.

Wat er op de game-pc staat (gecontroleerd op FH6 build 440853, 13-12-2026), alles via dezelfde SMB-bron als FH6 Audio:
  Users/<naam>/AppData/Local/ForzaHorizon6/report_JJJJ_MM_DD_UU_MM_SS/PreCrashReport.xml
      De game maakt dit bij elke start (dus ook zonder crash): gebruikt als lijst van game-starts. Bevat build, GPU,
      driver en geheugen. Tijd in de mapnaam is UTC (klopt met de starttijd in de minidumps).
  Users/<naam>/AppData/Local/CrashDumps/forzahorizon6.exe.<pid>.dmp
      Windows-minidump (WER LocalDumps). ModLab leest alleen de kop: crashtijd, startijd van het proces,
      exceptiecode, adres en in welke module (dll/exe) het misging. De dump zelf blijft op de game-pc.
  ProgramData/Microsoft/Windows/WER/ReportArchive|ReportQueue/AppCrash_forzahorizon6*/Report.wer
      Windows-foutrapport (als het er is).
  <game>/fh6_ziploader.log en <game>/ReShade.log
      De mod-lader (wevtapi.dll) en ReShade (dxgi.dll): laatste start, aantal geladen mods, fout-/waarschuwingsregels.

Koppeling: ModLab-wijzigingen = installaties met back-up (data/backups, FH6 Audio / Eigen kopie) en gerichte
back-ups op de game-pc (Back-up alles: Kaart, Textures, Handling, Branding, Weergod ...). Per crash: wat er sinds
de vorige crash veranderde. 'Terugzetten vanaf tijdstip X' zet die wijzigingen van nieuw naar oud terug (eerst een
proefrun; geweigerd als de game draait; elke stap maakt zelf weer een back-up).

Niets in de savegames, niets ontsleutelen, alleen lezen behalve bij 'terugzetten'.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import struct
import threading
import time

from fastapi import HTTPException

from plugins import fh6_gamefiles as G

ID = "fh6_crashlog"
NAME = "FH6 Crashlog"
OPS = []

EXE = "forzahorizon6.exe"
REPORT_RE = re.compile(r"report_(\d{4})_(\d\d)_(\d\d)_(\d\d)_(\d\d)_(\d\d)$")
DUMP_RE = re.compile(r"forzahorizon6\.exe\.(\d+)\.dmp$", re.I)
SKIP_USERS = {"public", "default", "default user", "all users"}

EXC = {
    0xC0000005: ("toegangsfout (geheugen lezen/schrijven op een ongeldig adres)",
                 "access violation (read/write on an invalid address)"),
    0xC0000409: ("stack buffer overrun / fail-fast (de game stopte zichzelf na een fout)",
                 "stack buffer overrun / fail-fast (the game stopped itself after an error)"),
    0xC00000FD: ("stack overflow", "stack overflow"),
    0xC0000374: ("heap-corruptie (geheugenbeheer beschadigd)", "heap corruption"),
    0xC000001D: ("ongeldige instructie", "illegal instruction"),
    0xC0000094: ("deling door nul", "integer divide by zero"),
    0xE06D7363: ("C++-exceptie die niet werd opgevangen", "unhandled C++ exception"),
    0x80000003: ("breakpoint / assert", "breakpoint / assert"),
    0xC0000602: ("fail-fast", "fail-fast"),
    0x887A0006: ("GPU hangt (DXGI device hung)", "GPU hung (DXGI device hung)"),
    0x887A0005: ("GPU verwijderd/teruggezet (DXGI device removed, vaak driver of overklok)",
                 "GPU removed/reset (DXGI device removed, often driver or overclock)"),
}

# Wat een module meestal betekent (lowercase basename -> (nl, en)).
MODULE_HINTS = {
    EXE: ("de game zelf; bij mods vaak een bestand dat de game niet verwacht (laatst geïnstalleerde mod eerst terugzetten)",
          "the game itself; with mods often a file the game does not expect (revert the latest mod first)"),
    "wevtapi.dll": ("FH6 ZipLoader (de mod-lader in de gamemap)", "FH6 ZipLoader (the mod loader in the game folder)"),
    "dxgi.dll": ("ReShade (in de gamemap); probeer zonder ReShade of met een eenvoudigere preset",
                 "ReShade (in the game folder); try without ReShade or with a simpler preset"),
    "nvwgf2umx.dll": ("NVIDIA-driver (DirectX 12)", "NVIDIA driver (DirectX 12)"),
    "nvlddmkm.sys": ("NVIDIA-driver", "NVIDIA driver"),
    "amdxc64.dll": ("AMD-driver", "AMD driver"),
    "d3d12core.dll": ("DirectX 12 (Windows)", "DirectX 12 (Windows)"),
    "d3d12.dll": ("DirectX 12 (Windows)", "DirectX 12 (Windows)"),
    "fmod.dll": ("FMOD (geluid): kijk naar de laatst geïnstalleerde audiomod", "FMOD (audio): check the latest audio mod"),
    "fmodstudio.dll": ("FMOD (geluid): kijk naar de laatst geïnstalleerde audiomod", "FMOD (audio): check the latest audio mod"),
    "ntdll.dll": ("Windows (ntdll): meestal een gevolg van een fout elders (heap, mod, driver)",
                  "Windows (ntdll): usually a consequence of an error elsewhere (heap, mod, driver)"),
    "kernelbase.dll": ("Windows (KernelBase): de game gooide een fout op; vaak een C++-exceptie",
                       "Windows (KernelBase): the game raised an error; often a C++ exception"),
    "ucrtbase.dll": ("Windows C-runtime: meestal een abort() van de game", "Windows C runtime: usually an abort() by the game"),
    "nvngx_dlss.dll": ("NVIDIA DLSS", "NVIDIA DLSS"), "nvngx_dlssg.dll": ("NVIDIA frame generation", "NVIDIA frame generation"),
    "libxess.dll": ("Intel XeSS", "Intel XeSS"), "amd_fidelityfx_upscaler_dx12.dll": ("AMD FSR", "AMD FSR"),
}
MODS_IN_PROCESS = {"wevtapi.dll": "FH6 ZipLoader", "dxgi.dll": "ReShade"}


# ------------------------------------------------------------------ minidump
def _u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def _u64(b, o):
    return struct.unpack_from("<Q", b, o)[0]


def parse_minidump(f):
    """Leest de kop van een Windows-minidump uit een seekbaar bestand. Geeft dict of gooit ValueError."""
    def at(off, n):
        f.seek(off)
        b = f.read(n)
        if len(b) != n:
            raise ValueError("dump afgekapt")
        return b

    h = at(0, 32)
    if h[:4] != b"MDMP":
        raise ValueError("geen minidump")
    nstreams, dir_rva, stamp = _u32(h, 8), _u32(h, 12), _u32(h, 20)
    if nstreams > 512:
        raise ValueError("ongeldige minidump")
    d = at(dir_rva, 12 * nstreams)
    streams = {}
    for i in range(nstreams):
        typ, size, rva = struct.unpack_from("<III", d, 12 * i)
        streams.setdefault(typ, (size, rva))
    out = {"time": stamp or None, "process_start": None, "pid": None, "code": None, "address": None,
           "access": None, "target": None, "module": None, "offset": None, "modules_of_interest": [], "os": None}

    def read_str(rva):
        n = _u32(at(rva, 4), 0)
        return at(rva + 4, min(n, 1024)).decode("utf-16-le", "replace")

    mods = []
    if 4 in streams:                              # ModuleListStream
        size, rva = streams[4]
        n = _u32(at(rva, 4), 0)
        if n < 4096:
            raw = at(rva + 4, 108 * n)
            for i in range(n):
                base, sz = _u64(raw, 108 * i), _u32(raw, 108 * i + 8)
                name = read_str(_u32(raw, 108 * i + 20))
                mods.append((base, sz, name))
    if 6 in streams:                              # ExceptionStream
        size, rva = streams[6]
        e = at(rva, 8 + 152)
        code, addr, nparams = _u32(e, 8), _u64(e, 24), _u32(e, 32)
        params = [_u64(e, 40 + 8 * k) for k in range(min(nparams, 15))]
        out["code"], out["address"] = code, addr
        if code == 0xC0000005 and len(params) >= 2:
            out["access"] = {0: "read", 1: "write", 8: "execute"}.get(params[0], str(params[0]))
            out["target"] = params[1]
        for base, sz, name in mods:
            if base <= addr < base + sz:
                out["module"], out["offset"] = name, addr - base
                break
    if 15 in streams:                             # MiscInfoStream
        size, rva = streams[15]
        m = at(rva, min(size, 24))
        if len(m) >= 16 and _u32(m, 4) & 1:
            out["pid"] = _u32(m, 8)
        if len(m) >= 16 and _u32(m, 4) & 2:
            out["process_start"] = _u32(m, 12) or None
    if 7 in streams:                              # SystemInfoStream
        size, rva = streams[7]
        s = at(rva, 24)
        out["os"] = f"{_u32(s, 8)}.{_u32(s, 12)}.{_u32(s, 16)}"
    for base, sz, name in mods:
        low = name.replace("\\", "/").rsplit("/", 1)[-1].lower()
        if low in MODS_IN_PROCESS and "/windows/" not in name.replace("\\", "/").lower():
            out["modules_of_interest"].append({"name": MODS_IN_PROCESS[low], "path": name})
    out["module_count"] = len(mods)
    return out


def exc_text(code):
    if code is None:
        return None
    nl, en = EXC.get(code, ("onbekende exceptie", "unknown exception"))
    return {"code": f"0x{code:08X}", "nl": nl, "en": en}


def module_hint(path):
    if not path:
        return None
    low = path.replace("\\", "/").rsplit("/", 1)[-1].lower()
    h = MODULE_HINTS.get(low)
    if h:
        return {"nl": h[0], "en": h[1]}
    if low.startswith("nv"):
        return {"nl": "NVIDIA-onderdeel (driver/DLSS)", "en": "NVIDIA component (driver/DLSS)"}
    return None


# ------------------------------------------------------------------ logs
def parse_report_xml(text):
    vals = dict(re.findall(r'<(\w+) Value="([^"]*)"\s*/>', text))
    keep = ("BUILD", "PLATFORM", "THP_GPU0Description", "THP_GPU0Driver", "THP_THPBucket", "THP_WinVer",
            "UI_SCENE", "UPTIME", "TOTAL_UPTIME", "MEM_AVAILABLE", "SESSION_ID")
    return {k: vals[k] for k in keep if k in vals}


def report_time(name):
    m = REPORT_RE.search(name)
    if not m:
        return None
    return dt.datetime(*map(int, m.groups()), tzinfo=dt.timezone.utc).timestamp()


ZL_START = re.compile(r"LOADER START .*?UTC=(\S+)")
ZL_BAD = re.compile(r"\b(ERROR|FAIL\w*|WARN\w*|MISSING|SKIP\w*|REJECT\w*|CRASH\w*|EXCEPTION)\b", re.I)


def parse_ziploader(text):
    lines = text.splitlines()
    starts = [(i, m.group(1)) for i, l in enumerate(lines) for m in [ZL_START.search(l)] if m]
    last = starts[-1][0] if starts else 0
    sess = lines[last:]
    end = next((l for l in sess if l.startswith("END ")), None)
    m = re.search(r"total=(\d+)", end or "")
    bad = [l[:300] for l in sess if ZL_BAD.search(l) and not re.search(r"\bskipped=0\b|missing=0\b", l)]
    started = None
    if starts:
        try:
            started = dt.datetime.fromisoformat(starts[-1][1].replace("Z", "+00:00")).timestamp()
        except ValueError:
            pass
    all_starts = []
    for _, u in starts:
        try:
            all_starts.append(dt.datetime.fromisoformat(u.replace("Z", "+00:00")).timestamp())
        except ValueError:
            pass
    return {"sessions_in_log": len(starts), "starts": all_starts, "last_start": started, "overlays": int(m.group(1)) if m else None,
            "lines": len(sess), "problems": bad[:40], "problem_count": len(bad),
            "first_line": (sess[0][:300] if sess else None)}


RS_BAD = re.compile(r"\|\s*(ERROR|WARN)\s*\|")


def parse_reshade(text):
    lines = text.splitlines()
    bad = [l.strip()[:300] for l in lines if RS_BAD.search(l)]
    return {"lines": len(lines), "problems": bad[-40:], "problem_count": len(bad)}


def parse_wer(text):
    vals = dict(l.split("=", 1) for l in text.splitlines() if "=" in l)
    sig = {vals.get(f"Sig[{i}].Name", ""): vals.get(f"Sig[{i}].Value", "") for i in range(12)}
    t = vals.get("EventTime")
    when = None
    if t and t.isdigit():
        when = int(t) / 1e7 - 11644473600          # FILETIME -> unix
    return {"event": vals.get("EventType"), "time": when, "app": vals.get("AppName"),
            "module": sig.get("Fault Module Name") or sig.get("Foutmodulenaam"),
            "code": sig.get("Exception Code") or sig.get("Uitzonderingscode"),
            "offset": sig.get("Exception Offset") or sig.get("Uitzonderingsoffset"),
            "sig": {k: v for k, v in sig.items() if k}}


def iso(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).isoformat().replace("+00:00", "Z") if ts else None


# ------------------------------------------------------------------ plugin
def register(app, C):
    cache = {}
    job = {"state": "idle"}
    lock = threading.Lock()

    def share():
        if not getattr(C, "share_fs", None):
            raise HTTPException(503, "game-bron niet beschikbaar (FH6 Audio-plugin niet geladen)")
        return C.share_fs()

    def game():
        return C.game_fs()

    def ls(fs, rel):
        try:
            return fs.listdir(rel)
        except Exception:
            return []

    def read_text(fs, rel, limit=2_000_000):
        try:
            with fs.open(rel) as f:
                b = f.read(limit)
        except Exception:
            return None
        if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
            return b.decode("utf-16", "replace")
        return b.decode("utf-8", "replace")

    def collect():
        fs = share()
        users = [e.name for e in ls(fs, "Users") if e.is_dir and e.name.lower() not in SKIP_USERS]
        reports, dumps, wers, errors = [], [], [], []
        for u in users:
            base = f"Users/{u}/AppData/Local"
            for e in ls(fs, f"{base}/ForzaHorizon6"):
                if e.is_dir and REPORT_RE.search(e.name):
                    rel = f"{base}/ForzaHorizon6/{e.name}"
                    key = ("r", rel)
                    if key not in cache:
                        txt = read_text(fs, rel + "/PreCrashReport.xml", 200_000)
                        cache[key] = parse_report_xml(txt) if txt else {}
                    reports.append({"user": u, "folder": e.name, "path": rel, "time": report_time(e.name),
                                    "info": cache[key]})
            for e in ls(fs, f"{base}/CrashDumps"):
                if e.is_dir or not DUMP_RE.search(e.name):
                    continue
                rel = f"{base}/CrashDumps/{e.name}"
                key = ("d", rel, e.size)
                if key not in cache:
                    try:
                        with fs.open(rel) as f:
                            cache[key] = parse_minidump(f)
                    except Exception as ex:
                        cache[key] = {"error": f"{type(ex).__name__}: {str(ex)[:150]}"}
                dumps.append({"user": u, "file": e.name, "path": rel, "size": e.size, **cache[key]})
        for q in ("ReportArchive", "ReportQueue"):
            root = f"ProgramData/Microsoft/Windows/WER/{q}"
            for e in ls(fs, root):
                if e.is_dir and EXE.split(".")[0] in e.name.lower():
                    rel = f"{root}/{e.name}/Report.wer"
                    key = ("w", rel)
                    if key not in cache:
                        txt = read_text(fs, rel, 500_000)
                        cache[key] = parse_wer(txt) if txt else {}
                    wers.append({"folder": e.name, "queue": q, **cache[key]})
        gp = C.game_path() if getattr(C, "game_path", None) else ""
        zl = read_text(fs, f"{gp}/fh6_ziploader.log") if gp else None
        rs = read_text(fs, f"{gp}/ReShade.log") if gp else None
        return {"users": users, "reports": reports, "dumps": dumps, "wer": wers,
                "ziploader": parse_ziploader(zl) if zl else None, "reshade": parse_reshade(rs) if rs else None,
                "errors": errors}

    # ---------------------------------------------------------- ModLab-wijzigingen
    def changes():
        out = []
        for m in sorted((C.DATA / "backups").glob("*/manifest.json")):
            try:
                j = json.loads(m.read_text())
            except (OSError, ValueError):
                continue
            files = list(dict.fromkeys(j.get("backed_up", []) + j.get("added", [])))
            out.append({"store": "audio", "id": j.get("id") or m.parent.name, "created": j.get("created"),
                        "label": j.get("label") or (f"FH6 Audio-build {j['job']}" if j.get("job") else "installatie"),
                        "files": [f for f in files if not f.lower().endswith(".bak")][:40], "file_count": len(files),
                        "restored": bool(j.get("restored"))})
        lister = getattr(C, "list_game_backups", None)
        if lister:
            try:
                items = lister().get("items", [])
            except Exception:
                items = []
            for it in items:
                if it.get("kind") != "partial" or it.get("auto") or it.get("broken"):
                    continue
                out.append({"store": "game", "id": it["id"], "created": it.get("created"),
                            "label": it.get("label") or "gerichte back-up", "files": it.get("paths", [])[:40],
                            "file_count": max(it.get("files", 0), len(it.get("paths", []))),
                            "restored": bool(it.get("restores"))})
        out = [c for c in out if c.get("created")]
        out.sort(key=lambda c: c["created"])
        return out

    def sessions_of(data):
        """Game-starts: rapportmappen (de game maakt er bij elke start één) en de starts in fh6_ziploader.log."""
        starts = [r["time"] for r in data["reports"] if r["time"]]
        starts += [d["process_start"] for d in data["dumps"] if d.get("process_start")]
        starts += (data.get("ziploader") or {}).get("starts", [])
        out = []
        for t in sorted(starts):
            if not out or t - out[-1] > 90:
                out.append(t)
        return out

    def crashes(data, chg, starts):
        """Crashes = minidumps en Windows-foutrapporten. Per crash: wat ModLab veranderde tussen de vorige
        game-start en deze start (ModLab schrijft alleen als de game dicht is)."""
        items = []
        for d in data["dumps"]:
            t = d.get("time")
            start = d.get("process_start")
            rep = next((r for r in data["reports"] if r["time"] and start and abs(r["time"] - start) < 120), None)
            items.append({"time": t, "started": start, "dump": d, "report": rep})
        for w in data["wer"]:
            if any(i["time"] and w.get("time") and abs(i["time"] - w["time"]) < 120 for i in items):
                continue
            items.append({"time": w.get("time"), "started": None, "dump": None, "report": None, "wer": w})
        items.sort(key=lambda c: c["time"] or 0, reverse=True)
        for c in items:
            hi = c["started"] or c["time"]
            prev = max((s for s in starts if hi and s < hi - 90), default=None)
            c["window"] = {"from": prev, "to": hi}
            c["changes_before"] = ([x for x in chg if hi and (prev is None or x["created"] > prev) and x["created"] <= hi]
                                   [::-1][:30])
            d = c.get("dump") or {}
            c["exception"] = exc_text(d.get("code"))
            c["module_hint"] = module_hint(d.get("module"))
            c["uptime"] = (c["time"] - c["started"]) if c["time"] and c["started"] else None
            for k in ("address", "offset", "target"):
                if d.get(k) is not None:
                    d[k + "_hex"] = f"0x{d[k]:X}"
        return items

    @app.get("/api/crashlog/status")
    def status():
        data = collect()
        chg = changes()
        try:
            running = G.game_running(game())
        except Exception:
            running = None
        starts = sessions_of(data)
        items = crashes(data, chg, starts)
        crashed = [c["started"] for c in items if c["started"]]
        sess = [{"start": t, "crashed": any(abs(t - x) < 120 for x in crashed)} for t in starts][::-1][:40]
        last = items[0] if items else None
        return {"crashes": items, "count": len(items), "game_running": running, "sessions": sess,
                "ziploader": data["ziploader"], "reshade": data["reshade"], "users": data["users"],
                "changes": chg[::-1][:80], "last_crash": last["time"] if last else None,
                "now": time.time(), "job": dict(job)}

    def plan(since, until=None):
        return [c for c in changes()[::-1]
                if c["created"] >= since and (until is None or c["created"] <= until) and not c["restored"]]

    def route_fn(path):
        for r in app.routes:
            if getattr(r, "path", None) == path and "POST" in getattr(r, "methods", ()):
                return r.endpoint
        return None

    def run_rollback(items):
        audio_restore = route_fn("/api/game/restore")
        restore_game = getattr(C, "restore_game_backup", None)
        try:
            for i, c in enumerate(items):
                with lock:
                    job.update(current=c["id"], done=i)
                if c["store"] == "audio":
                    if not audio_restore:
                        raise HTTPException(503, "FH6 Audio-herstel niet beschikbaar")
                    r = audio_restore({"id": c["id"]})
                    msg = r.get("summary") if isinstance(r, dict) else ""
                else:
                    if not restore_game:
                        raise HTTPException(503, "Back-up alles niet beschikbaar")
                    r = restore_game(c["id"])
                    msg = f"{r.get('written', 0)} teruggezet, {r.get('removed', 0)} verwijderd (eerst back-up {r.get('auto_backup')})"
                with lock:
                    job["log"].append(f"{c['id']} · {c['label']}: {msg}")
            with lock:
                job.update(state="done", done=len(items), current=None, finished=time.time())
        except HTTPException as e:
            with lock:
                job.update(state="error", error=str(e.detail), finished=time.time())
        except Exception as e:
            with lock:
                job.update(state="error", error=f"{type(e).__name__}: {str(e)[:300]}", finished=time.time())

    @app.post("/api/crashlog/rollback")
    def rollback(body: dict):
        """Zet alle (nog niet teruggezette) ModLab-wijzigingen vanaf 'since' (unix-tijd) terug, nieuwste eerst.
        dry_run (standaard true) toont alleen de lijst."""
        try:
            since = float(body.get("since"))
        except (TypeError, ValueError):
            raise HTTPException(400, "since (tijdstip) ontbreekt")
        until = body.get("until")
        until = float(until) if until not in (None, "") else None
        items = plan(since, until)
        if body.get("dry_run", True):
            try:
                running = G.game_running(game())
            except Exception:
                running = None
            return {"dry_run": True, "items": items, "count": len(items), "game_running": running}
        if not items:
            raise HTTPException(400, "niets terug te zetten vanaf dit tijdstip")
        G.refuse_if_running(game())
        with lock:
            if job.get("state") == "running":
                raise HTTPException(409, "er loopt al een terugzetting")
            job.clear()
            job.update(state="running", total=len(items), done=0, log=[], started=time.time(), since=since,
                       current=None, error=None)
        threading.Thread(target=run_rollback, args=(items,), daemon=True).start()
        return {"dry_run": False, "started": True, "count": len(items)}

    @app.get("/api/crashlog/job")
    def job_status():
        with lock:
            return dict(job)
