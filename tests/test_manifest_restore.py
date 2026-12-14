"""Bug 1.15: terugzetten van één installatie/back-up mag nooit het hele zipmanifest.user.xml van toen terugzetten.
Later geïnstalleerde mods (kaart, andere auto's) moeten blijven staan. python tests/test_manifest_restore.py

1. /api/game/install + /api/game/restore (FH6 Audio stap 06 'terugzetten', ook Eigen kopie per auto)
2. gerichte back-up (C.backup_to_game) + /api/backupall/restore (kaart-zip, textures-zip, ...)
3. pure functie manifest_restore_lines"""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "vendor" / "fh6synth"), str(ROOT / "tests")]

from plugins import fh6_gamefiles as G  # noqa: E402
from test_fh6_owncopy import car_xml, rst_zip  # noqa: E402

BOM = b"\xef\xbb\xbf"


def lines(p):
    return [l.strip() for l in p.read_text(encoding="utf-8-sig").splitlines() if "<Zip " in l]


def test_pure():
    cur = BOM + b'<ZipFiles>\r\n  <Zip path="game:\\mediapc\\a.zip" x="2" />\r\n  <Zip path="game:\\mediapc\\map.zip" />\r\n</ZipFiles>\r\n'
    bak = b'<ZipFiles>\r\n  <Zip path="game:\\mediapc\\a.zip" x="1" />\r\n  <Zip path="game:\\mediapc\\old.zip" />\r\n</ZipFiles>\r\n'
    keys = {G.manifest_key(r) for r in ("mediapc/a.zip", "mediapc/old.zip", "mediapc/R8.zip")}
    new, ch = G.manifest_restore_lines(cur, bak, lambda k: k in keys)
    t = new.decode("utf-8-sig")
    assert new.startswith(BOM) and "\r\n" in t and 'map.zip' in t and 'x="1"' in t and 'old.zip' in t, t
    assert t.index("old.zip") < t.index("</ZipFiles>")
    assert sorted(c for _, c in ch) == ["bijgewerkt", "terug"], ch
    same, ch = G.manifest_restore_lines(cur, bak, lambda k: False)
    assert same == cur and not ch, "niets relevant: bestand ongewijzigd"
    assert G.is_manifest("zipmanifest.user.xml") and not G.is_manifest("mediapc/x/zipmanifest.user.xml")
    print("OK   pure functie")


def test_app():
    tmp = Path(tempfile.mkdtemp(prefix="modlab_mf_"))
    game = tmp / "game"
    for d in ("media/Audio/ModularCars", "mediapc/Audio/ModularCars", "mediapc/Audio/EngineSynth", "media/Audio/EngineSynth"):
        (game / d).mkdir(parents=True)
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    mf = game / "zipmanifest.user.xml"
    rst = '  <Zip version="1" path="game:\\mediapc\\audio\\enginesynth\\g_rst_exh.zip" priority="80" dirstart="1" dirsize="2" direntries="3" />'
    mf.write_bytes(BOM + ("<ZipFiles>\r\n" + rst + "\r\n</ZipFiles>\r\n").encode())
    os.environ.update(MODLAB_DATA=str(tmp / "data"), MODLAB_GAME_REF=str(game), MODLAB_TOOL=str(ROOT / "vendor" / "fh6synth"),
                      MODLAB_TELEMETRY_PORT="0")
    from fastapi.testclient import TestClient
    import app as modlab
    c = TestClient(modlab.app)

    # ---- 1. installatie van 'R8' (zip + auto-xml) en later een kaart + Ferrari
    out = tmp / "data" / "jobs" / "aaaaaaaaaaa1" / "cfg" / "out" / "mediapc" / "Audio"
    (out / "EngineSynth").mkdir(parents=True)
    (out / "ModularCars").mkdir(parents=True)
    (out / "EngineSynth" / "AUD_R8_Exh.zip").write_bytes(rst_zip("AUD_R8"))
    (out / "ModularCars" / "AUD_R8-Engine.xml").write_bytes(car_xml(("E",) * 3, ("AUD_R8_Exh",) * 3, ("I",) * 3))
    r = c.post("/api/game/install", json={"job_id": "aaaaaaaaaaa1", "dry_run": False})
    assert r.status_code == 200, r.text
    bid = r.json()["backup"]
    assert any("aud_r8_exh.zip" in l for l in lines(mf))
    later = ['  <Zip version="1" path="game:\\mediapc\\map\\summer.zip" priority="80" dirstart="1" dirsize="2" direntries="3" />',
             '  <Zip version="1" path="game:\\mediapc\\audio\\enginesynth\\fer_458_exh.zip" priority="80" dirstart="1" dirsize="2" direntries="3" />']
    t = mf.read_text(encoding="utf-8-sig").replace("</ZipFiles>", "\r\n".join(later) + "\r\n</ZipFiles>")
    mf.write_bytes(BOM + t.encode())
    r = c.post("/api/game/restore", json={"id": bid})
    assert r.status_code == 200, r.text
    ls = lines(mf)
    assert not any("aud_r8" in l for l in ls), "regel van R8 weg"
    assert any("summer.zip" in l for l in ls) and any("fer_458" in l for l in ls), f"latere mods blijven: {ls}"
    assert any("g_rst_exh" in l for l in ls) and mf.read_bytes().startswith(BOM)
    assert not (game / "mediapc/Audio/EngineSynth/AUD_R8_Exh.zip").exists()
    print("OK   game/install + game/restore: alleen de R8-regel weg, kaart en Ferrari blijven")

    # ---- 2. gerichte back-up (zoals 'kaart-zip verwijderd'): zip + manifest, daarna nieuwe mods
    zrel = "mediapc/Map/winter.zip"
    (game / "mediapc/Map").mkdir(parents=True)
    (game / zrel).write_bytes(rst_zip("W"))
    wline = '  <Zip version="1" path="game:\\mediapc\\map\\winter.zip" priority="80" dirstart="9" dirsize="9" direntries="9" />'
    t = mf.read_text(encoding="utf-8-sig").replace("</ZipFiles>", wline + "\r\n</ZipFiles>")
    mf.write_bytes(BOM + t.encode())
    man = modlab.C.backup_to_game([zrel, "zipmanifest.user.xml"], "test: kaart-zip verwijderd")
    (game / zrel).unlink()
    t = mf.read_text(encoding="utf-8-sig").replace(wline + "\r\n", "")
    t = t.replace("</ZipFiles>", '  <Zip version="1" path="game:\\mediapc\\cars\\mcl_765.zip" priority="80" dirstart="1" dirsize="2" direntries="3" />\r\n</ZipFiles>')
    mf.write_bytes(BOM + t.encode())
    time.sleep(1.1)
    r = c.post("/api/backupall/restore", json={"id": man["id"], "dry_run": False})
    assert r.status_code == 200, r.text
    for _ in range(200):
        s = c.get("/api/backupall/status").json()
        if s["state"] != "running":
            break
        time.sleep(0.05)
    assert s["state"] == "done", s
    ls = lines(mf)
    assert any("winter.zip" in l and 'dirstart="9"' in l for l in ls), f"regel van de kaart terug: {ls}"
    assert any("mcl_765" in l for l in ls) and any("summer.zip" in l for l in ls) and any("fer_458" in l for l in ls), \
        f"latere mods blijven: {ls}"
    assert (game / zrel).exists() and s["result"].get("manifest"), s["result"]
    print("OK   gerichte back-up + backupall/restore: alleen de kaartregel terug, McLaren blijft")


if __name__ == "__main__":
    test_pure()
    test_app()
    print("alles OK")
