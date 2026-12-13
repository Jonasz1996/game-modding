"""Test voor V3 'Mijn eigen kopieën' (plugins/fh6_mycopies.py + soort audio in fh6_owncopy) met een nep-game-map:
python tests/test_mycopies.py

Eigen kopie per auto maken -> lijst per auto -> terug naar origineel (auto-xml wijst weer naar de banken van vóór
ModLab, kopieën blijven) -> verwijder kopie (zips/xml weg, zipmanifest-regels weg) -> oude aanroepvorm van
owncopy_register (Bouw naar eigen kopie) werkt nog."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "vendor" / "fh6synth"))
sys.path.insert(0, str(ROOT / "tests"))

from test_fh6_owncopy import car_xml, enc_zip, rst_zip  # noqa: E402


def main():
    tmp = Path(tempfile.mkdtemp(prefix="modlab_mycopies_"))
    game = tmp / "game"
    for d in ("media/Audio/ModularCars", "media/Audio/EngineSynth", "mediapc/Audio/ModularCars",
              "mediapc/Audio/EngineSynth"):
        (game / d).mkdir(parents=True)
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    me, pe = game / "media/Audio/EngineSynth", game / "mediapc/Audio/EngineSynth"
    for n in ("G_I6TM_A_1_Eng", "G_I6TM_B_1_Eng", "G_I6TM_I_1_Int"):
        (me / f"{n}.zip").write_bytes(enc_zip(n[:-4], n[-3:]))
        (me / f"{n}.xml").write_text("<EngineSynthParameters/>")
    (pe / "G_I6RST_S55_1_Exh.zip").write_bytes(rst_zip("G_I6RST_S55_1"))
    (pe / "G_I6RST_S55_1_Exh.xml").write_text("<EngineSynthParameters/>")
    raw = car_xml(("G_I6TM_A_1_Eng", "G_I6TM_A_1_Eng", "G_I6TM_B_1_Eng"), ("G_I6RST_S55_1_Exh",) * 3,
                  ("G_I6TM_I_1_Int",) * 3)
    (game / "media/Audio/ModularCars/CAR_A-Engine.xml").write_bytes(raw)
    (game / "mediapc/Audio/ModularCars/CAR_C-Engine.xml").write_bytes(raw)   # RST-auto: al in mediapc
    (game / "zipmanifest.user.xml").write_bytes(b"\xef\xbb\xbf<ZipFiles>\r\n</ZipFiles>\r\n")

    os.environ["MODLAB_DATA"] = str(tmp / "data")
    os.environ["MODLAB_GAME_REF"] = str(game)
    os.environ["MODLAB_TOOL"] = str(ROOT / "vendor" / "fh6synth")
    os.environ["MODLAB_TELEMETRY_PORT"] = "0"
    from fastapi.testclient import TestClient
    import app as modlab
    c = TestClient(modlab.app)

    assert c.get("/api/mycopies").json()["items"] == [], "nog niets"
    c.post("/api/cars/scan")
    for _ in range(100):
        if c.get("/api/cars/scan").json()["state"] != "running":
            break
        time.sleep(0.05)
    r = c.post("/api/owncopy/apply", json={"scope": "all", "include_encrypted": True, "dry_run": False}).json()
    assert r["started"], r
    for _ in range(200):
        st = c.get("/api/owncopy/status").json()
        if st["state"] != "running":
            break
        time.sleep(0.05)
    assert st["state"] == "done" and st["cars_done"] == 2, st
    time.sleep(1.1)   # volgende back-up in een andere seconde (botsing is apart getest)

    lst = c.get("/api/mycopies").json()
    assert not lst["errors"], lst["errors"]
    au = {i["id"]: i for i in lst["items"] if i["kind"] == "audio"}
    assert set(au) == {"CAR_A", "CAR_C"}, au
    a = au["CAR_A"]
    assert a["car"] == "CAR_A" and a["in_game"] and a["actions"] == ["revert", "delete"], a
    assert set(a["names"]) == {"CAR_A_Eng", "CAR_AR_Eng", "CAR_A_Exh", "CAR_A_Int"}, a["names"]
    assert a["size"] > 0 and a["when"] and a["origin"] == "eigen kopie per auto", a
    assert a["levels"] == ["Stock", "Street", "Sport", "Race"], a

    # terug naar origineel: proefrun toont de wijzigingen, schrijft niets
    dry = c.post("/api/mycopies/revert", json={"kind": "audio", "id": "CAR_A"}).json()
    assert dry["dry_run"] and dry["changes"]["Engine_Race"] == "G_I6TM_B_1_Eng", dry
    assert dry["changes"]["Exhaust_Stock"] == "G_I6RST_S55_1_Exh" and not dry["problems"], dry
    x = (game / "mediapc/Audio/ModularCars/CAR_A-Engine.xml").read_text(encoding="utf-8-sig")
    assert 'Race="CAR_AR_Eng"' in x
    rv = c.post("/api/mycopies/revert", json={"kind": "audio", "id": "CAR_A", "dry_run": False})
    assert rv.status_code == 200, rv.text
    x = (game / "mediapc/Audio/ModularCars/CAR_A-Engine.xml").read_text(encoding="utf-8-sig")
    assert 'Stock="G_I6TM_A_1_Eng" Street="G_I6TM_A_1_Eng" Sport="G_I6TM_A_1_Eng" Race="G_I6TM_B_1_Eng"' in x, x
    assert 'Race="G_I6RST_S55_1_Exh"' in x and "CAR_A" not in x.replace("CAR_A-", ""), x
    assert (pe / "CAR_A_Eng.zip").exists(), "terugzetten laat de kopie staan"
    bk = [b for b in c.get("/api/game/backups").json() if b["id"] == rv.json()["backup"]]
    assert bk and bk[0]["label"].startswith("eigen kopie terug naar origineel"), bk
    idx = json.loads((tmp / "data/cars/index.json").read_text())
    ca = next(x for x in idx["cars"] if x["code"] == "CAR_A")
    assert ca["Engine_Race"] == "G_I6TM_B_1_Eng", "autolijst bijgewerkt"
    a = next(i for i in c.get("/api/mycopies").json()["items"] if i["id"] == "CAR_A")
    assert not a["in_game"] and a["actions"] == ["delete"] and a["history"][-1]["origin"] == "teruggezet naar origineel", a
    assert a["origin"] == "eigen kopie per auto", "herkomst blijft de maker"
    # opnieuw toepassen hergebruikt de bewaarde kopie
    pv = c.post("/api/owncopy/preview", json={"scope": "codes", "codes": ["CAR_A"], "include_encrypted": True}).json()
    assert all(b["action"] == "hergebruik" for b in pv["items"][0]["banks"]), pv["items"][0]["banks"]

    # verwijder kopie (niet meer in gebruik): zips/xml en zipmanifest-regels weg
    man = (game / "zipmanifest.user.xml").read_text(encoding="utf-8-sig")
    assert "car_a_eng.zip" in man
    time.sleep(1.1)
    dl = c.post("/api/mycopies/delete", json={"kind": "audio", "id": "CAR_A", "dry_run": False})
    assert dl.status_code == 200, dl.text
    assert not list(pe.glob("CAR_A*")), list(pe.glob("CAR_A*"))
    man = (game / "zipmanifest.user.xml").read_text(encoding="utf-8-sig")
    assert "car_a_" not in man and "car_c_eng.zip" in man, man
    created = json.loads((tmp / "data/owncopy/created.json").read_text())
    assert not any(k.startswith("car_a") for k in created), created
    reg = json.loads((tmp / "data/owncopy/registry.json").read_text())
    assert not any(k.startswith("audio:car_a") for k in reg), reg

    # verwijder kopie die nog in gebruik is: eerst terug (RST-bank), dan weg
    time.sleep(1.1)
    dry = c.post("/api/mycopies/delete", json={"kind": "audio", "id": "CAR_C"}).json()
    assert dry["revert_first"] and dry["changes"]["Exhaust_Race"] == "G_I6RST_S55_1_Exh", dry
    dl = c.post("/api/mycopies/delete", json={"kind": "audio", "id": "CAR_C", "dry_run": False})
    assert dl.status_code == 200, dl.text
    x = (game / "mediapc/Audio/ModularCars/CAR_C-Engine.xml").read_bytes()
    assert x == raw, "RST-auto exact zoals vóór ModLab"
    assert not list(pe.glob("CAR_C*"))
    assert c.get("/api/mycopies").json()["items"] == []

    # oude aanroepvorm (Bouw naar eigen kopie) en nieuwe vorm
    modlab.C.owncopy_register(["CAR_X_Exh"], "job1", "CAR_X")
    created = json.loads((tmp / "data/owncopy/created.json").read_text())
    assert created["car_x_exh"]["from"] == "build job1" and created["car_x_exh"]["car"] == "CAR_X", created
    modlab.C.owncopy_register("audio", ["CAR_X_Exh"], "build job2", car="CAR_X")
    created = json.loads((tmp / "data/owncopy/created.json").read_text())
    assert created["car_x_exh"]["from"] == "build job1" and created["car_x_exh"]["build"] == "job2", "from blijft"
    reg = json.loads((tmp / "data/owncopy/registry.json").read_text())
    assert [h["origin"] for h in reg["audio:car_x_exh"]["history"]] == ["build job1", "build job2"], reg
    try:
        modlab.C.owncopy_register("onzin", ["x"], "y")
        raise AssertionError("onbekende soort hoort te falen")
    except ValueError:
        pass
    assert c.post("/api/mycopies/revert", json={"kind": "onzin", "id": "x"}).status_code == 400
    assert c.post("/api/mycopies/delete", json={"kind": "wheel", "id": "x"}).status_code == 400, "velg: alleen terugzetten"
    print("OK: mijn eigen kopieën (lijst, terug naar origineel, verwijderen, registratie)")


if __name__ == "__main__":
    main()
