"""Test voor plugins/fh6_mods.py (FH6 Modbeheer: gezondheidscheck + community-mods aan/uit).

    python tests/test_fh6_mods.py

Bouwt een kleine nep-gamemap (geen gamebestanden in de repo)."""
import io
import json
import os
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from plugins import fh6_mods as M  # noqa: E402

HDR = '<?xml version="1.0" encoding="utf-8"?>\r\n<ZipFiles version="1">\r\n'


def zbytes(files: dict) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for k, v in files.items():
            z.writestr(k, v)
    return b.getvalue()


def line_for(rel, data, prio=80):
    off, size, n = M.eocd_of(data[-65557:])
    return M.manifest_line(M.game_path_of(rel), off, size, n, prio)


def test_pure():
    # inspect: omhullende map, mediapc, bekende mapnaam, documenten, exe, media/
    z = zipfile.ZipFile(io.BytesIO(zbytes({
        "Coole Mod v1/mediapc/Physics/TireEffectsDefinitions.xml": "<a/>",
        "Coole Mod v1/Weather/StormEffects.xml": "<b/>",
        "Coole Mod v1/readme.txt": "Do not reupload",
        "Coole Mod v1/zipmanifest.user.xml": HDR + "</ZipFiles>",
    })))
    r = M.inspect_zip(z, {"Physics", "Weather"})
    assert not r["problems"], r["problems"]
    assert [f["target"] for f in r["files"]] == ["mediapc/Physics/TireEffectsDefinitions.xml", "mediapc/Weather/StormEffects.xml"]
    assert r["has_manifest"] and r["notes"][0]["text"] == "Do not reupload" and r["wrapper"] == "Coole Mod v1"
    bad = M.inspect_zip(zipfile.ZipFile(io.BytesIO(zbytes({"version.dll": "MZ", "media/UI/x.xml": "<a/>",
                                                           "../evil.xml": "x"}))))
    txt = " ".join(p["nl"] for p in bad["problems"])
    assert "uitvoerbaar" in txt and "media/" in txt and "ongeldig pad" in txt, txt
    ok = M.inspect_zip(zipfile.ZipFile(io.BytesIO(zbytes({"media/UI/x.xml": "<a/>"}))), media_as_mediapc=True)
    assert ok["files"][0]["target"] == "mediapc/UI/x.xml" and not ok["problems"]
    # manifest
    zd = zbytes({"a.txt": "x"})
    ln = line_for("mediapc/Audio/EngineSynth/a.zip", zd)
    raw = ("﻿" + HDR + "</ZipFiles>\r\n").encode("utf-8")
    new = M.manifest_apply(raw, {M.game_path_of("mediapc/Audio/EngineSynth/a.zip"): ln})
    assert new.startswith(b"\xef\xbb\xbf") and b"\r\n" in new and b'path="game:\\mediapc\\audio\\enginesynth\\a.zip"' in new
    ents, x = M.parse_manifest(new)
    assert x is None and list(ents) == ["game:\\mediapc\\audio\\enginesynth\\a.zip"]
    back = M.manifest_apply(new, {}, [M.game_path_of("mediapc/Audio/EngineSynth/a.zip")])
    assert M.parse_manifest(back)[0] == {}
    assert M.parse_manifest(b"<ZipFiles><Zip path='x'></ZipFiles>")[1], "kapotte xml wordt gemeld"
    assert M.manifest_apply(None, {"game:\\mediapc\\x.zip": "  <Zip path=\"game:\\mediapc\\x.zip\" />"}).count(b"<Zip ") == 1
    print("OK   inspect + zipmanifest")


def test_app():
    tmp = Path(tempfile.mkdtemp(prefix="modlab_mods_"))
    game = tmp / "game"
    for d in ("media/Audio", "media/Physics", "media/Weather", "media/UI", "mediapc/Audio/EngineSynth",
              "mediapc/Physics", "mediapc/Rommel"):
        (game / d).mkdir(parents=True)
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    good = zbytes({"x.wav": b"RIFF" * 10})
    stale = zbytes({"y.wav": b"RIFF" * 20, "z.wav": b"1"})
    lost = zbytes({"q.wav": b"RIFF"})
    (game / "mediapc/Audio/EngineSynth/good.zip").write_bytes(good)
    (game / "mediapc/Audio/EngineSynth/stale.zip").write_bytes(stale)
    (game / "mediapc/Audio/EngineSynth/lost.zip").write_bytes(lost)
    man = (HDR + line_for("mediapc/Audio/EngineSynth/good.zip", good) + "\r\n"
           + M.manifest_line(M.game_path_of("mediapc/Audio/EngineSynth/stale.zip"), 1, 2, 3) + "\r\n"
           + M.manifest_line(M.game_path_of("mediapc/Audio/EngineSynth/gone.zip"), 1, 2, 3) + "\r\n</ZipFiles>\r\n")
    (game / "zipmanifest.user.xml").write_bytes(man.encode("utf-8"))
    (game / "mediapc/Physics/NatalSurfaceTypes.xml").write_text('<a b="1" b="2"/>')
    (game / "media/Physics/NatalSurfaceTypes.xml").write_text("<SurfaceTypes/>")
    (game / "mediapc/Physics/BreakEffects.xml").write_text("<ok/>")
    (game / "mediapc/Physics/BreakEffects.xml.bak").write_text("<ok/>")
    (game / "mediapc/Physics/leeg.xml").write_bytes(b"")
    os.environ.update(MODLAB_DATA=str(tmp / "data"), MODLAB_GAME_REF=str(game), MODLAB_TELEMETRY_PORT="0",
                      MODLAB_TOOL=str(ROOT / "vendor" / "fh6synth"))
    from fastapi.testclient import TestClient
    import app as modlab
    c = TestClient(modlab.app)

    # ---- gezondheidscheck
    assert c.post("/api/mods/health/start").status_code == 200
    for _ in range(100):
        h = c.get("/api/mods/health").json()
        if h["state"] != "running":
            break
        time.sleep(0.05)
    assert h["state"] == "done", h
    codes = {(i["code"], i["path"]) for i in h["result"]["issues"]}
    E = "mediapc/Audio/EngineSynth/"
    for want in [("manifest_mismatch", E + "stale.zip"), ("zip_not_in_manifest", E + "lost.zip"),
                 ("manifest_orphan", (E + "gone.zip").lower()), ("xml", "mediapc/Physics/NatalSurfaceTypes.xml"),
                 ("leftover", "mediapc/Physics/BreakEffects.xml.bak"), ("empty", "mediapc/Physics/leeg.xml"),
                 ("unknown_dir", "mediapc/Rommel")]:
        assert want in codes, (want, codes)
    assert not any(p == E + "good.zip" for _, p in codes), "goede zip geeft geen melding"
    assert h["result"]["issues"][0]["sev"] == "error"
    # webcheck 2: kapotte ondergrond-XML wijst naar het origineel en naar herstel op de Handling-pagina
    nat = next(i for i in h["result"]["issues"] if i["code"] == "xml" and i["path"].endswith("NatalSurfaceTypes.xml"))
    assert nat["original"] == "media/Physics/NatalSurfaceTypes.xml", nat
    assert nat["repair"]["href"] == "/fh6-handling.html?tab=surf" and "Handling" in nat["en"], nat
    assert not nat.get("fix"), "ModLab herstelt dit niet zelf vanuit de gezondheidscheck"
    print("OK   webcheck 2: kapotte NatalSurfaceTypes.xml -> herstel aangeboden")

    # ---- herstel zipmanifest (eerst voorbeeld)
    items = [{"fix": i["fix"], "path": i["path"]} for i in h["result"]["issues"] if i.get("fix")]
    assert len(items) == 3
    pv = c.post("/api/mods/health/fix", json={"items": items}).json()
    assert pv["dry_run"] and len(pv["log"]) == 3 and (game / "zipmanifest.user.xml").read_bytes() == man.encode()
    r = c.post("/api/mods/health/fix", json={"items": items, "dry_run": False})
    assert r.status_code == 200, r.text
    ents, x = M.parse_manifest((game / "zipmanifest.user.xml").read_bytes())
    assert x is None and set(ents) == {M.game_path_of(E + n) for n in ("good.zip", "stale.zip", "lost.zip")}
    assert ents[M.game_path_of(E + "stale.zip")]["line"].strip() == line_for(E + "stale.zip", stale).strip()
    mb = c.get("/api/mods/manifest-backups").json()
    assert len(mb) == 1
    assert c.post("/api/mods/manifest-backups/restore", json={"id": mb[0]["id"]}).status_code == 200
    assert (game / "zipmanifest.user.xml").read_bytes() == man.encode()
    c.post("/api/mods/health/fix", json={"items": items, "dry_run": False})
    man2 = (game / "zipmanifest.user.xml").read_bytes()

    # ---- mod A: overschrijft BreakEffects + nieuwe zip
    inner = zbytes({"wheel.modelbin": b"\0" * 100})
    za = zbytes({"Mod A/mediapc/Physics/BreakEffects.xml": "<modA/>", "Mod A/mediapc/Cars/_library/a.zip": inner,
                 "Mod A/readme.txt": "Author: X. Do not modify."})
    r = c.post("/api/mods/inspect", files={"file": ("Mod A.zip", za)})
    assert r.status_code == 200, r.text
    ia = r.json()
    assert not ia["problems"] and ia["zips"] == 1 and ia["notes"]
    assert {f["target"]: f["exists"] for f in ia["files"]} == {"mediapc/Physics/BreakEffects.xml": True,
                                                               "mediapc/Cars/_library/a.zip": False}
    r = c.post("/api/mods/add", json={"token": ia["token"]})
    assert r.status_code == 200, r.text
    a = r.json()["id"]
    assert (game / "mediapc/Physics/BreakEffects.xml").read_text() == "<modA/>"
    assert (game / "mediapc/Cars/_library/a.zip").read_bytes() == inner
    ents = M.parse_manifest((game / "zipmanifest.user.xml").read_bytes())[0]
    assert ents[M.game_path_of("mediapc/Cars/_library/a.zip")]["line"].strip() == line_for("mediapc/Cars/_library/a.zip", inner).strip()

    # ---- mod B: zelfde BreakEffects -> conflict, pas na bevestiging
    zb = zbytes({"mediapc/Physics/BreakEffects.xml": "<modB/>"})
    ib = c.post("/api/mods/inspect", files={"file": ("ModB.zip", zb)}).json()
    assert ib["files"][0]["conflict"] == ["Mod A"]
    r = c.post("/api/mods/add", json={"token": ib["token"]})
    assert r.status_code == 409 and r.json()["detail"]["conflicts"] == ["Mod A"], r.text
    b = r.json()["detail"]["id"]
    r = c.post(f"/api/mods/{b}/enable", json={"force": True})
    assert r.status_code == 200, r.text
    assert (game / "mediapc/Physics/BreakEffects.xml").read_text() == "<modB/>"
    lst = {m["name"]: m for m in c.get("/api/mods").json()["mods"]}
    assert lst["Mod A"]["overridden"] == ["mediapc/Physics/BreakEffects.xml"] and lst["ModB"]["shares_with"] == ["Mod A"]

    # ---- A uit terwijl B wint: back-up gaat naar B, a.zip weg, manifest-regel weg
    pv = c.post(f"/api/mods/{a}/disable", json={"dry_run": True}).json()
    acts = {s["target"]: s["action"] for s in pv["steps"]}
    assert acts == {"mediapc/Physics/BreakEffects.xml": "handover", "mediapc/Cars/_library/a.zip": "delete"}, acts
    r = c.post(f"/api/mods/{a}/disable", json={})
    assert r.status_code == 200, r.text
    assert (game / "mediapc/Physics/BreakEffects.xml").read_text() == "<modB/>"
    assert not (game / "mediapc/Cars/_library/a.zip").exists()
    assert (game / "zipmanifest.user.xml").read_bytes() == man2, "manifest weer zoals vóór mod A"
    # B uit: het originele bestand (van vóór A) komt terug
    r = c.post(f"/api/mods/{b}/disable", json={})
    assert r.status_code == 200, r.text
    assert (game / "mediapc/Physics/BreakEffects.xml").read_text() == "<ok/>"
    # A weer aan (vanaf de bewaarde zip), dan verwijderen
    assert c.post(f"/api/mods/{a}/enable", json={}).status_code == 200
    assert (game / "mediapc/Physics/BreakEffects.xml").read_text() == "<modA/>"
    # Mijn eigen kopieën kent de mod
    mc = c.get("/api/mycopies").json()
    assert any(i["kind"] == "mod" and i["id"] == a and i["in_game"] for i in mc["items"]), mc
    r = c.post("/api/mycopies/delete", json={"kind": "mod", "id": a, "dry_run": False})
    assert r.status_code == 200, r.text
    assert (game / "mediapc/Physics/BreakEffects.xml").read_text() == "<ok/>"
    assert (game / "zipmanifest.user.xml").read_bytes() == man2
    assert [m["name"] for m in c.get("/api/mods").json()["mods"]] == ["ModB"]

    # ---- weigeren: exe in de zip, game draait niet te zien op lokale bron
    ib = c.post("/api/mods/inspect", files={"file": ("bad.zip", zbytes({"mediapc/x.dll": "MZ"}))}).json()
    assert ib["problems"]
    assert c.post("/api/mods/inspect", files={"file": ("nozip.zip", b"no zip")}).status_code == 400
    print("OK   app: gezondheidscheck, zipmanifest herstellen, mods aan/uit, conflicten, eigen kopieën")


if __name__ == "__main__":
    test_pure()
    test_app()
    print("alle Modbeheer-tests geslaagd")
