"""Test voor FH6 Crashlog zonder Docker of game: python tests/test_fh6_crashlog.py

Nep-share met een gebruikersmap (rapportmappen + minidumps), gamemap met fh6_ziploader.log/ReShade.log, en
ModLab-wijzigingen in beide back-upsoorten. Controleert: minidump-kop lezen (tijd, starttijd, foutcode, module,
mods in het proces), game-starts, koppeling crash <-> wijzigingen tussen de vorige start en deze, proefrun en echt
terugzetten (nieuwste eerst, al teruggezette overslaan), weigeren als de game draait, en kapotte dumps."""
import datetime as dt
import json
import struct
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from plugins import fh6_crashlog as CL  # noqa: E402
from plugins import fh6_gamefiles as G  # noqa: E402
from plugins.fh6_cars import LocalFS  # noqa: E402


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("ok ", msg)


def ustr(s):
    b = s.encode("utf-16-le")
    return struct.pack("<I", len(b)) + b + b"\0\0"


def minidump(stamp, start, code, addr, modules, pid=1234, params=()):
    """Kleine geldige minidump: ModuleList (4), Exception (6), SystemInfo (7), MiscInfo (15)."""
    body = bytearray()
    base = 32 + 12 * 4
    names = []
    strings = bytearray()
    # modules
    mod = bytearray(struct.pack("<I", len(modules)))
    str_off = base + 4 + 108 * len(modules)
    for (mbase, size, name) in modules:
        names.append(str_off + len(strings))
        strings += ustr(name)
    for (mbase, size, name), nrva in zip(modules, names):
        m = struct.pack("<QIIII", mbase, size, 0, 0, nrva) + b"\0" * 52 + b"\0" * 32
        mod += m
    mod += strings
    exc_rva = base + len(mod)
    exc = bytearray(struct.pack("<II", 1, 0))
    exc += struct.pack("<IIQQII", code, 0, 0, addr, len(params), 0)
    for k in range(15):
        exc += struct.pack("<Q", params[k] if k < len(params) else 0)
    exc += struct.pack("<II", 0, 0)
    sys_rva = exc_rva + len(exc)
    si = struct.pack("<HHHBBIIII", 9, 0, 0, 8, 1, 10, 0, 26200, 2) + b"\0" * 24
    misc_rva = sys_rva + len(si)
    misc = struct.pack("<IIIIII", 24, 3, pid, start, 0, 0)
    body = mod + exc + si + misc
    d = struct.pack("<4sIIIIIQ", b"MDMP", 0xA793, 4, 32, 0, stamp, 0)
    d += struct.pack("<III", 4, len(mod), base)
    d += struct.pack("<III", 6, len(exc), exc_rva)
    d += struct.pack("<III", 7, len(si), sys_rva)
    d += struct.pack("<III", 15, len(misc), misc_rva)
    return bytes(d + body)


def ts(s):
    return int(dt.datetime.fromisoformat(s).replace(tzinfo=dt.timezone.utc).timestamp())


def main():
    tmp = Path(tempfile.mkdtemp())
    share = tmp / "share"
    data = tmp / "data"
    loc = share / "Users/admin/AppData/Local"
    (loc / "ForzaHorizon6").mkdir(parents=True)
    (loc / "CrashDumps").mkdir(parents=True)
    (share / "Users/Public").mkdir(parents=True)
    game = share / "Games/Forza Horizon 6"
    (game / "media").mkdir(parents=True)
    (game / "mediapc").mkdir(parents=True)
    (game / "forzahorizon6.exe").write_bytes(b"MZ")

    # drie game-starts (UTC), twee crashes
    s1, s2, s3 = ts("2026-12-13T10:00:00"), ts("2026-12-13T12:00:00"), ts("2026-12-13T14:00:00")
    for s in (s1, s2, s3):
        name = "report_" + dt.datetime.fromtimestamp(s + 8, dt.timezone.utc).strftime("%Y_%m_%d_%H_%M_%S")
        (loc / "ForzaHorizon6" / name).mkdir()
        (loc / "ForzaHorizon6" / name / "PreCrashReport.xml").write_text(
            '<PreCrashReport>\n<BUILD Value="440853"/>\n<THP_GPU0Description Value="NVIDIA GeForce RTX 3080 Ti"/>\n'
            '<THP_GPU0Driver Value="32.0.16.2101"/>\n<UI_SCENE Value="Splash"/>\n</PreCrashReport>')
    mods = [(0x140000000, 0x10000000, r"C:\Games\Forza Horizon 6\forzahorizon6.exe"),
            (0x7FF800000000, 0x400000, r"C:\Windows\System32\KERNELBASE.dll"),
            (0x7FF900000000, 0x600000, r"C:\Games\Forza Horizon 6\dxgi.dll"),
            (0x7FFA00000000, 0x100000, r"C:\Games\Forza Horizon 6\wevtapi.dll"),
            (0x7FFB00000000, 0x100000, r"C:\Windows\System32\dxgi.dll")]
    (loc / "CrashDumps/forzahorizon6.exe.111.dmp").write_bytes(
        minidump(s2 + 600, s2, 0xE06D7363, 0x7FF800000000 + 0xC66CA, mods, pid=111))
    (loc / "CrashDumps/forzahorizon6.exe.222.dmp").write_bytes(
        minidump(s3 + 30, s3, 0xC0000005, 0x140000000 + 0x5354F7C, mods[:2], pid=222, params=(0, 0x10)))
    (loc / "CrashDumps/forzahorizon6.exe.333.dmp").write_bytes(b"MDMP kapot")
    (loc / "CrashDumps/other.exe.1.dmp").write_bytes(b"x")
    (game / "fh6_ziploader.log").write_text(
        f"LOADER START version=2.1.0 file=wevtapi.dll UTC={dt.datetime.fromtimestamp(s1, dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')} missing=0\n"
        "BEGIN entries=2\nEND overlays_before_stock=0 after_stock=2 total=2\n"
        f"LOADER START version=2.1.0 file=wevtapi.dll UTC={dt.datetime.fromtimestamp(s3, dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')} missing=0\n"
        "BEGIN entries=3\nFAILED to open game:\\media\\x.zip\nEND overlays_before_stock=0 after_stock=3 total=3\n")
    (game / "ReShade.log").write_text("11:00:00:000 [ 1] | INFO  | ok\n11:00:01:000 [ 1] | ERROR | Failed to compile x.fx\n")

    # ModLab-wijzigingen: audio (data/backups) en gericht (Back-up alles)
    def audio_bak(bid, created, files, restored=False):
        d = data / "backups" / bid
        d.mkdir(parents=True)
        m = {"id": bid, "job": "job" + bid[-2:], "created": created, "backed_up": files, "added": [files[0] + ".bak"]}
        if restored:
            m["restored"] = created + 1
        (d / "manifest.json").write_text(json.dumps(m))
    audio_bak("20261213_103000", s1 + 1800, ["mediapc/Audio/ModularCars/A-Engine.xml"])          # tussen s1 en s2
    audio_bak("20261213_110000", s1 + 3600, ["mediapc/Audio/ModularCars/B-Engine.xml"], True)    # al teruggezet
    audio_bak("20261213_130000", s2 + 3600, ["mediapc/Audio/ModularCars/C-Engine.xml"])          # tussen s2 en s3
    game_baks = [{"id": "20261213_133000", "kind": "partial", "label": "kaart", "created": s2 + 5400,
                  "paths": ["mediapc/UI/x.swatchbin"], "files": 0, "restores": []},
                 {"id": "20261213_133100", "kind": "partial", "label": "automatisch vóór herstel", "auto": True,
                  "created": s2 + 5460, "paths": [], "files": 0},
                 {"id": "20261213_090000", "kind": "full", "label": "alles", "created": s1 - 3600, "paths": []}]
    calls = []

    class C:
        DATA = data
    C.share_fs = lambda: LocalFS(share)
    C.game_fs = lambda: LocalFS(game)
    C.game_path = lambda: "Games/Forza Horizon 6"
    C.list_game_backups = lambda: {"items": game_baks}

    def restore_game(bid):
        calls.append(("game", bid))
        return {"written": 1, "removed": 0, "auto_backup": "auto1"}
    C.restore_game_backup = restore_game

    app = FastAPI()

    @app.post("/api/game/restore")
    def fake_restore(body: dict):
        calls.append(("audio", body["id"]))
        return {"restored": True, "summary": "1 bestand teruggezet"}

    CL.register(app, C)
    cl = TestClient(app)

    # --- parser los
    with open(loc / "CrashDumps/forzahorizon6.exe.111.dmp", "rb") as f:
        d = CL.parse_minidump(f)
    check(d["time"] == s2 + 600 and d["process_start"] == s2 and d["pid"] == 111, "minidump: tijd, start, pid")
    check(d["code"] == 0xE06D7363 and d["module"].endswith("KERNELBASE.dll") and d["offset"] == 0xC66CA,
          "minidump: foutcode en module+offset")
    check(sorted(m["name"] for m in d["modules_of_interest"]) == ["FH6 ZipLoader", "ReShade"],
          "minidump: ReShade/ZipLoader uit de gamemap herkend, dxgi.dll uit System32 niet")
    check(d["os"] == "10.0.26200", "minidump: Windows-versie")
    with open(loc / "CrashDumps/forzahorizon6.exe.222.dmp", "rb") as f:
        d2 = CL.parse_minidump(f)
    check(d2["access"] == "read" and d2["target"] == 0x10 and d2["module"].endswith("forzahorizon6.exe"),
          "minidump: toegangsfout lezen op 0x10 in de game zelf")
    try:
        import io
        CL.parse_minidump(io.BytesIO(b"nope" * 10))
        check(False, "geen minidump geweigerd")
    except ValueError:
        check(True, "geen minidump geweigerd")
    check(CL.exc_text(0xE06D7363)["code"] == "0xE06D7363" and "C++" in CL.exc_text(0xE06D7363)["nl"], "foutcode-uitleg")
    check("ReShade" in CL.module_hint(r"C:\Games\Forza Horizon 6\dxgi.dll")["nl"], "module-hint ReShade")
    w = CL.parse_wer("EventType=APPCRASH\nEventTime=134100000000000000\nAppName=forzahorizon6.exe\n"
                     "Sig[3].Name=Fault Module Name\nSig[3].Value=dxgi.dll\nSig[6].Name=Exception Code\nSig[6].Value=c0000005\n")
    check(w["module"] == "dxgi.dll" and w["code"] == "c0000005" and w["time"] > 1.7e9, "Report.wer lezen")

    # --- status
    r = cl.get("/api/crashlog/status")
    check(r.status_code == 200, "status 200")
    j = r.json()
    check(j["count"] == 3, f"3 crashes (2 dumps + 1 kapotte dump): {j['count']}")
    c0 = j["crashes"][0]
    check(c0["time"] == s3 + 30 and c0["exception"]["code"] == "0xC0000005", "nieuwste crash eerst")
    check(c0["window"]["from"] == s2 and c0["window"]["to"] == s3, "venster = vorige game-start -> deze start")
    ids0 = [x["id"] for x in c0["changes_before"]]
    check(ids0 == ["20261213_133000", "20261213_130000"], f"wijzigingen vóór crash 2 (nieuwste eerst, zonder auto/full): {ids0}")
    c1 = j["crashes"][1]
    check(c1["report"] and c1["report"]["info"]["BUILD"] == "440853", "crash gekoppeld aan rapportmap (build)")
    ids1 = [x["id"] for x in c1["changes_before"]]
    check(ids1 == ["20261213_110000", "20261213_103000"], f"wijzigingen vóór crash 1: {ids1}")
    check(any(x["restored"] for x in c1["changes_before"]), "al teruggezette wijziging gemarkeerd")
    check(c1["uptime"] == 600, "speeltijd 10 min")
    check(any("error" in (c.get("dump") or {}) for c in j["crashes"]), "kapotte dump: foutmelding i.p.v. crash van de pagina")
    check(len(j["sessions"]) == 3 and sum(s["crashed"] for s in j["sessions"]) == 2, "3 game-starts, 2 met crash")
    check(j["ziploader"]["overlays"] == 3 and j["ziploader"]["problem_count"] == 1 and j["ziploader"]["sessions_in_log"] == 2,
          "ziploader: laatste sessie, 3 overlays, 1 probleemregel")
    check(j["reshade"]["problem_count"] == 1, "ReShade: 1 foutregel")
    check(not any("other.exe" in (c.get("dump") or {}).get("path", "") for c in j["crashes"]), "dumps van andere programma's genegeerd")

    # --- terugzetten
    r = cl.post("/api/crashlog/rollback", json={"since": s1})
    check(r.status_code == 200 and r.json()["dry_run"], "proefrun is standaard")
    ids = [x["id"] for x in r.json()["items"]]
    check(ids == ["20261213_133000", "20261213_130000", "20261213_103000"], f"proefrun: nieuwste eerst, zonder teruggezette: {ids}")
    check(not calls, "proefrun schrijft niets")
    r = cl.post("/api/crashlog/rollback", json={"since": s2, "until": s3})
    check([x["id"] for x in r.json()["items"]] == ["20261213_133000", "20261213_130000"], "venster met until")
    check(cl.post("/api/crashlog/rollback", json={}).status_code == 400, "zonder tijdstip: 400")
    check(cl.post("/api/crashlog/rollback", json={"since": s3 + 9999, "dry_run": False}).status_code == 400,
          "niets terug te zetten: 400")
    real = G.game_running
    G.refuse_if_running.__globals__["game_running"] = lambda fs: True
    try:
        r = cl.post("/api/crashlog/rollback", json={"since": s1, "dry_run": False})
        check(r.status_code == 409 and not calls, "geweigerd als de game draait")
    finally:
        G.refuse_if_running.__globals__["game_running"] = real
    r = cl.post("/api/crashlog/rollback", json={"since": s1, "dry_run": False})
    check(r.status_code == 200 and r.json()["count"] == 3, "terugzetten gestart")
    for _ in range(100):
        jj = cl.get("/api/crashlog/job").json()
        if jj["state"] != "running":
            break
        time.sleep(0.05)
    check(jj["state"] == "done" and jj["done"] == 3, f"job klaar: {jj}")
    check(calls == [("game", "20261213_133000"), ("audio", "20261213_130000"), ("audio", "20261213_103000")],
          f"volgorde en juiste herstelroute: {calls}")
    check(len(jj["log"]) == 3, "verslag per stap")
    html = (ROOT / "ui/fh6-crashlog.html").read_text()
    check("/api/crashlog/rollback" in html and "I18N.add" in html and "dry_run:true" in html, "pagina gebruikt proefrun en NL/EN")
    check("fh6-crashlog.html" in (ROOT / "ui/fh6.html").read_text(), "kaart op de FH6-pagina")
    print("ALLES OK")


if __name__ == "__main__":
    main()
