"""Test voor plugins/fh6_radio.py (Universal Radio installeren via de game-bron).

    python tests/test_fh6_radio.py

Gebruikt een lokale nep-gamemap (MODLAB_GAME_REF) en het meegeleverde pakket in vendor/universal-radio."""
import io
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi import HTTPException  # noqa: E402

from plugins import fh6_radio as R  # noqa: E402

BUNDLED = ROOT / "vendor" / "universal-radio" / "fh6-universal-radio-1.1.10.zip"


def mkzip(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, d in entries.items():
            z.writestr(n, d)
    return buf.getvalue()


def err(fn, *a):
    try:
        fn(*a)
    except HTTPException as e:
        return e.detail
    raise AssertionError("verwachtte een fout")


def test_package():
    pkg = R.read_package(BUNDLED.read_bytes())
    assert "version.dll" in pkg["files"] and "fh6-radio/config.toml" in pkg["files"]
    assert "README.txt" not in pkg["files"] and all(k == "version.dll" or k.startswith("fh6-radio/") for k in pkg["files"])
    # met bovenmap
    p = R.read_package(mkzip({"FH6 UR/version.dll": b"MZ", "FH6 UR/fh6-radio/a.txt": b"x", "FH6 UR/README.txt": b"r"}))
    assert set(p["files"]) == {"version.dll", "fh6-radio/a.txt"}
    assert "version.dll" in err(R.read_package, mkzip({"fh6-radio/a.txt": b"x"}))
    assert "fh6-radio" in err(R.read_package, mkzip({"version.dll": b"MZ"}))
    assert "ongeldig pad" in err(R.read_package, mkzip({"version.dll": b"MZ", "../evil.dll": b"x", "fh6-radio/a": b""}))
    assert "geen geldige zip" in err(R.read_package, b"nope")
    assert R.version_of("FH6_Universal_Radio_215_1.1.10_2026-07-01T14-33Z.zip") == "1.1.10"
    print("OK   pakket lezen en controleren")


def test_app():
    tmp = Path(tempfile.mkdtemp(prefix="modlab_radio_"))
    game = tmp / "game"
    for d in ("media/Audio", "mediapc"):
        (game / d).mkdir(parents=True)
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    (game / "wevtapi.dll").write_bytes(b"ziploader")
    os.environ.update(MODLAB_DATA=str(tmp / "data"), MODLAB_GAME_REF=str(game), MODLAB_TELEMETRY_PORT="0",
                      MODLAB_TOOL=str(ROOT / "vendor" / "fh6synth"))
    from fastapi.testclient import TestClient
    import app as modlab
    c = TestClient(modlab.app)

    st = c.get("/api/radio/status").json()
    assert st["error"] is None and st["game"]["dll"] == "absent" and st["packages"][0]["version"] == "1.1.10", st
    assert st["packages"][0]["bundled"]

    plan = c.post("/api/radio/install", json={}).json()
    assert plan["dry_run"] and plan["files"][0]["rel"] == "version.dll" and not (game / "version.dll").exists()
    n = len(plan["files"])

    r = c.post("/api/radio/install", json={"dry_run": False})
    assert r.status_code == 200, r.text
    ref = zipfile.ZipFile(BUNDLED)
    assert (game / "version.dll").read_bytes() == ref.read("version.dll")
    assert (game / "fh6-radio/ui/index.html").is_file() and not (game / "README.txt").exists()
    assert (game / "wevtapi.dll").read_bytes() == b"ziploader"
    st = c.get("/api/radio/status").json()
    assert st["game"]["dll"] == "modlab" and st["game"]["installed"]["version"] == "1.1.10"
    assert len(st["game"]["installed"]["files"]) == n
    bid = r.json()["backup"]
    man = json.loads((tmp / "data/backups/full" / bid / "manifest.json").read_text())
    assert "version.dll" in man["absent"] and man["kind"] == "partial", man

    # gebruiker past config aan en de mod haalt zelf yt-dlp op -> opnieuw installeren laat config staan
    (game / "fh6-radio/config.toml").write_text("mijn instellingen")
    (game / "fh6-radio/bin").mkdir()
    (game / "fh6-radio/bin/yt-dlp.exe").write_bytes(b"y" * 10)
    plan = c.post("/api/radio/install", json={}).json()
    assert plan["skipped"] == ["fh6-radio/config.toml"] and plan["update"]
    assert c.post("/api/radio/install", json={"dry_run": False}).status_code == 200
    assert (game / "fh6-radio/config.toml").read_text() == "mijn instellingen"

    # verwijderen zonder purge: config en bin blijven
    un = c.post("/api/radio/uninstall", json={}).json()
    assert un["dry_run"] and "version.dll" in un["remove"] and "fh6-radio/config.toml" not in un["remove"]
    r = c.post("/api/radio/uninstall", json={"dry_run": False})
    assert r.status_code == 200, r.text
    assert not (game / "version.dll").exists() and not (game / "fh6-radio/ui").exists()
    assert (game / "fh6-radio/config.toml").is_file() and (game / "fh6-radio/bin/yt-dlp.exe").is_file()
    assert (game / "forzahorizon6.exe").is_file() and (game / "wevtapi.dll").is_file()
    assert c.get("/api/radio/status").json()["game"]["dll"] == "absent"

    # opnieuw installeren, dan alles opruimen
    assert c.post("/api/radio/install", json={"dry_run": False}).status_code == 200
    un = c.post("/api/radio/uninstall", json={"purge": True}).json()
    assert "fh6-radio/bin/yt-dlp.exe" in un["not_backed_up"] and "fh6-radio/config.toml" in un["remove"]
    assert c.post("/api/radio/uninstall", json={"dry_run": False, "purge": True}).status_code == 200
    assert not (game / "fh6-radio").exists() and not (game / "version.dll").exists()

    # vreemde version.dll: weigeren tenzij replace_foreign, en verwijderen laat hem staan
    (game / "version.dll").write_bytes(b"andere mod")
    assert c.get("/api/radio/status").json()["game"]["dll"] == "foreign"
    r = c.post("/api/radio/install", json={"dry_run": False})
    assert r.status_code == 409 and "andere mod" in r.json()["detail"]
    assert c.post("/api/radio/uninstall", json={}).json()["remove"] == []
    r = c.post("/api/radio/install", json={"dry_run": False, "replace_foreign": True})
    assert r.status_code == 200, r.text
    man = json.loads((tmp / "data/backups/full" / r.json()["backup"] / "manifest.json").read_text())
    assert any(f["rel"] == "version.dll" for f in man["files"]), "oude dll zit in de back-up"
    # back-up terugzetten brengt de andere mod terug
    modlab.C.restore_game_backup(r.json()["backup"])
    assert (game / "version.dll").read_bytes() == b"andere mod", (game / "version.dll").read_bytes()[:20]
    left = [p for p in (game / "fh6-radio").rglob("*") if p.is_file()]
    assert not left, left[:5]

    # upload van een nieuwere versie wordt de standaard; ongeldige upload geweigerd
    newer = mkzip({"version.dll": b"MZnew", "fh6-radio/config.toml": b"c", "fh6-radio/ui/index.html": b"<p>"})
    r = c.post("/api/radio/upload", files={"file": ("FH6_Universal_Radio_215_1.2.0_x.zip", newer, "application/zip")})
    assert r.status_code == 200 and r.json()["version"] == "1.2.0", r.text
    assert c.get("/api/radio/status").json()["packages"][0]["version"] == "1.2.0"
    r = c.post("/api/radio/upload", files={"file": ("x.zip", b"nope", "application/zip")})
    assert r.status_code == 400
    assert c.post("/api/radio/package/delete", json={"name": "../x.zip"}).status_code == 404
    assert c.post("/api/radio/package/delete", json={"name": "fh6-universal-radio-1.2.0.zip"}).status_code == 200

    # gerichte back-up blijft beperkt tot mediapc en de Universal Radio-paden
    try:
        modlab.C.backup_to_game(["forzahorizon6.exe"], "x")
        raise AssertionError("exe mag niet")
    except HTTPException as e:
        assert e.status_code == 400
    assert c.get("/fh6-radio.html").status_code == 200
    print("OK   app: status, installeren, bijwerken, verwijderen, vreemde dll, upload, back-up")


if __name__ == "__main__":
    test_package()
    test_app()
    print("alles OK")
