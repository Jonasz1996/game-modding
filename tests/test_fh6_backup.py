"""Test voor plugins/fh6_backup.py zonder Docker of game: python tests/test_fh6_backup.py

Nep-game-map met kleine zelfgemaakte bestanden; lokale bron (MODLAB_GAME_REF), dus back-ups gaan naar
data/backups/full. Controleert plan, back-up met sha256-manifest, herstel (incl. automatische back-up vooraf,
alleen gewijzigde bestanden terug, extra bestanden weg) en de vergrendel-detectie."""
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def wait(c):
    for _ in range(400):
        s = c.get("/api/backupall/status").json()
        if s["state"] != "running":
            return s
        time.sleep(0.05)
    raise AssertionError("job blijft lopen")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="modlab_backup_"))
    game = tmp / "game"
    es = game / "mediapc" / "Audio" / "EngineSynth"
    mc = game / "mediapc" / "Audio" / "ModularCars"
    (es / "sub").mkdir(parents=True)
    mc.mkdir(parents=True)
    (game / "media" / "Audio").mkdir(parents=True)
    (game / "media" / "Cars").mkdir(parents=True)
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    files = {
        "mediapc/Audio/EngineSynth/G_V8NM_A_1_Exh.zip": os.urandom(300_000),
        "mediapc/Audio/EngineSynth/G_V8NM_A_1_Exh.xml": b"<EngineSynth/>",
        "mediapc/Audio/EngineSynth/sub/extra.dat": b"x" * 10,
        "mediapc/Audio/ModularCars/CAR_1-Engine.xml": b"\xef\xbb\xbf<ModularCar/>\r\n",
        "zipmanifest.user.xml": b"<ZipManifest/>",
        "media/Cars/CAR_1.zip": b"PK" * 1000,
    }
    for rel, data in files.items():
        (game / rel).write_bytes(data)

    os.environ["MODLAB_DATA"] = str(tmp / "data")
    os.environ["MODLAB_GAME_REF"] = str(game)
    os.environ["MODLAB_TOOL"] = str(ROOT / "vendor" / "fh6synth")
    os.environ["MODLAB_TELEMETRY_PORT"] = "0"
    from fastapi.testclient import TestClient
    import app as modlab
    from plugins import fh6_gamefiles as G
    from plugins.fh6_cars import LocalFS
    c = TestClient(modlab.app)

    # ---- plan: standaard zonder car-zips
    p = c.post("/api/backupall/plan", json={}).json()
    assert p["files"] == 5 and set(p["sections"]) == {"engsynth", "modcars", "zipmanifest"}, p
    assert p["size"] == sum(len(v) for k, v in files.items() if not k.startswith("media/")), p
    assert p["game_running"] is None and p["fits"] and "backups/full" in p["target"]
    p2 = c.post("/api/backupall/plan", json={"sections": ["cars"]}).json()
    assert p2["files"] == 1 and p2["size"] == 2000

    # ---- back-up maken
    assert c.post("/api/backupall/start", json={"label": "test"}).json()["started"]
    s = wait(c)
    assert s["state"] == "done", s
    bid = s["result"]["id"]
    assert s["result"]["files"] == 5 and s["result"]["size"] == p["size"]
    root = tmp / "data" / "backups" / "full" / bid
    man = json.loads((root / "manifest.json").read_text())
    assert man["complete"] and man["label"] == "test"
    for f in man["files"]:
        data = files[f["rel"]]
        assert f["sha256"] == hashlib.sha256(data).hexdigest() and f["size"] == len(data)
        assert (root / "files" / f["rel"]).read_bytes() == data
    lst = c.get("/api/backupall/list").json()["items"]
    assert lst[0]["id"] == bid and lst[0]["complete"] and lst[0]["files"] == 5

    # ---- game verandert: 1 bestand anders (zelfde grootte!), 1 weg, 1 extra
    (game / "mediapc/Audio/EngineSynth/G_V8NM_A_1_Exh.xml").write_bytes(b"<EngineSynthX>")   # zelfde lengte
    (game / "zipmanifest.user.xml").unlink()
    (mc / "CAR_2-Engine.xml").write_bytes(b"<nieuw/>")
    dry = c.post("/api/backupall/restore", json={"id": bid, "delete_extra": True}).json()
    assert dry["dry_run"] and dry["missing"] == 1 and dry["extra"] == 1 and dry["changed"] == 0, dry
    assert c.post("/api/backupall/restore", json={"id": "../x", "dry_run": False}).status_code == 400

    time.sleep(1.1)  # nieuw stempel voor de automatische back-up
    assert c.post("/api/backupall/restore", json={"id": bid, "dry_run": False, "delete_extra": True}).json()["started"]
    s = wait(c)
    assert s["state"] == "done", s
    r = s["result"]
    assert r["written"] == 2 and r["removed"] == 1 and r["unchanged"] == 3, r
    for rel, data in files.items():
        assert (game / rel).read_bytes() == data, rel
    assert not (mc / "CAR_2-Engine.xml").exists()
    auto = json.loads((tmp / "data/backups/full" / r["auto_backup"] / "manifest.json").read_text())
    assert auto["auto"] and auto["complete"]
    assert any(f["rel"].endswith("CAR_2-Engine.xml") for f in auto["files"]), "extra bestand zit in de auto-back-up"
    man = json.loads((root / "manifest.json").read_text())
    assert man["restores"][0]["auto_backup"] == r["auto_backup"]
    assert len(c.get("/api/backupall/list").json()["items"]) == 2

    # ---- niet-volledige back-up kan niet hersteld worden
    man["complete"] = False
    (root / "manifest.json").write_text(json.dumps(man))
    assert c.post("/api/backupall/restore", json={"id": bid}).status_code == 400

    # ---- hulpjes: lokale bron kan 'draait de game' niet zien; streamend kopiëren met sha256
    fs = LocalFS(game)
    assert G.game_running(fs) is None and G.locked(fs, "forzahorizon6.exe") is None
    n, sha = G.copy(fs, "media/Cars/CAR_1.zip", fs, "kopie/CAR_1.zip")
    assert n == 2000 and sha == hashlib.sha256(files["media/Cars/CAR_1.zip"]).hexdigest()
    assert not list((game / "kopie").glob("*.modlab-part"))
    print("OK: alle fh6_backup-tests geslaagd")


if __name__ == "__main__":
    main()
