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
    for n in ("G_I6TM_A_1_Eng", "G_I6TM_B_1_Eng", "G_I6TM_I_1_Int", "G_I6TM_E_1_Exh"):
        (me / f"{n}.zip").write_bytes(enc_zip(n[:-4], n[-3:]))
        (me / f"{n}.xml").write_text("<EngineSynthParameters/>")
    (pe / "G_I6RST_S55_1_Exh.zip").write_bytes(rst_zip("G_I6RST_S55_1"))
    (pe / "G_I6RST_S55_1_Exh.xml").write_text("<EngineSynthParameters/>")
    raw = car_xml(("G_I6TM_A_1_Eng", "G_I6TM_A_1_Eng", "G_I6TM_B_1_Eng"), ("G_I6RST_S55_1_Exh",) * 3,
                  ("G_I6TM_I_1_Int",) * 3)
    (game / "media/Audio/ModularCars/CAR_A-Engine.xml").write_bytes(raw)
    (game / "mediapc/Audio/ModularCars/CAR_C-Engine.xml").write_bytes(raw)   # RST-auto: al in mediapc
    # R7-2: CAR_D heeft in media/ een andere uitlaat dan in mediapc/ (Race = RST-mod, zoals de C63)
    raw_d_media = car_xml(("G_I6TM_A_1_Eng", "G_I6TM_A_1_Eng", "G_I6TM_B_1_Eng"), ("G_I6TM_E_1_Exh",) * 3,
                          ("G_I6TM_I_1_Int",) * 3)
    raw_d_pc = car_xml(("G_I6TM_A_1_Eng", "G_I6TM_A_1_Eng", "G_I6TM_B_1_Eng"),
                       ("G_I6TM_E_1_Exh", "G_I6TM_E_1_Exh", "G_I6RST_S55_1_Exh"), ("G_I6TM_I_1_Int",) * 3)
    (game / "media/Audio/ModularCars/CAR_D-Engine.xml").write_bytes(raw_d_media)
    (game / "mediapc/Audio/ModularCars/CAR_D-Engine.xml").write_bytes(raw_d_pc)
    # AI-ronde 2 punt 4: proefkopie van vóór de lijst (zoals BMW_M3_21R_Eng), alleen in mediapc
    (pe / "CAR_ER_Eng.zip").write_bytes(rst_zip("CAR_ER", "Eng"))
    (pe / "CAR_ER_Eng.xml").write_text("<EngineSynthParameters/>")
    (game / "mediapc/Audio/ModularCars/CAR_E-Engine.xml").write_bytes(
        car_xml(("G_I6TM_A_1_Eng", "G_I6TM_A_1_Eng", "CAR_ER_Eng"), ("G_I6RST_S55_1_Exh",) * 3, ("G_I6TM_I_1_Int",) * 3))
    (game / "zipmanifest.user.xml").write_bytes(b"\xef\xbb\xbf<ZipFiles>\r\n</ZipFiles>\r\n")

    os.environ["MODLAB_DATA"] = str(tmp / "data")
    os.environ["MODLAB_GAME_REF"] = str(game)
    os.environ["MODLAB_TOOL"] = str(ROOT / "vendor" / "fh6synth")
    os.environ["MODLAB_TELEMETRY_PORT"] = "0"
    from fastapi.testclient import TestClient
    import app as modlab
    c = TestClient(modlab.app)

    assert c.get("/api/mycopies").json()["items"] == [], "nog niets"
    pl = c.get("/api/plugins")   # webronde 3 punt 4: was 500 door audio_workbench zonder OPS
    assert pl.status_code == 200 and any(p["ID"] == "audio_workbench" and p["OPS"] == [] for p in pl.json()), pl.text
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
    assert st["state"] == "done" and st["cars_done"] == 4, st
    time.sleep(1.1)   # volgende back-up in een andere seconde (botsing is apart getest)

    lst = c.get("/api/mycopies").json()
    assert not lst["errors"], lst["errors"]
    au = {i["id"]: i for i in lst["items"] if i["kind"] == "audio"}
    assert set(au) == {"CAR_A", "CAR_C", "CAR_D", "CAR_E"}, au
    pe_ = {p["name"]: p for p in au["CAR_E"]["parts"]}
    assert pe_["CAR_ER_Eng"]["origin"] == "gevonden in mediapc (van vóór de lijst)" and pe_["CAR_ER_Eng"]["levels"] == ["Race"], pe_
    dry = c.post("/api/mycopies/revert", json={"kind": "audio", "id": "CAR_E", "names": ["CAR_ER_Eng"]}).json()
    assert dry["problems"] == ["Engine_Race: originele bank onbekend"], "geen bron en geen media/: niet terug te zetten"
    assert c.post("/api/mycopies/delete", json={"kind": "audio", "id": "CAR_E", "names": ["CAR_ER_Eng"],
                                                "dry_run": False}).status_code == 409, "in gebruik zonder origineel: weigeren"
    assert (pe / "CAR_ER_Eng.zip").exists()
    a = au["CAR_A"]
    # bron van elke kopie = media-origineel: alleen 'terug naar media' en verwijderen
    assert a["car"] == "CAR_A" and a["in_game"] and a["actions"] == ["revert_media", "delete"], a
    assert au["CAR_C"]["actions"] == ["revert", "delete"] and not au["CAR_C"]["media_found"], "geen media/: alleen bron"
    # R7-1: herkomst per kopie uit created.json
    pa = {p["name"]: p for p in a["parts"]}
    assert pa["CAR_A_Exh"]["origin"] == "eigen kopie per auto (kloon van G_I6RST_S55_1_Exh)", pa["CAR_A_Exh"]
    assert pa["CAR_AR_Eng"]["levels"] == ["Race"] and pa["CAR_AR_Eng"]["source"] == "G_I6TM_B_1_Eng"
    assert set(a["names"]) == {"CAR_A_Eng", "CAR_AR_Eng", "CAR_A_Exh", "CAR_A_Int"}, a["names"]
    assert a["size"] > 0 and a["when"] and a["origin"].startswith("eigen kopie per auto ("), a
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
    assert a["origin"].startswith("eigen kopie per auto ("), "herkomst blijft de maker"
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

    # ---- R7-2/R7-3: per kopie terugzetten, bron van de kopie vs media-origineel
    d = next(i for i in c.get("/api/mycopies").json()["items"] if i["id"] == "CAR_D")
    pd = {p["name"]: p for p in d["parts"]}
    assert pd["CAR_DR_Exh"]["source"] == "G_I6RST_S55_1_Exh" and pd["CAR_DR_Exh"]["media"] == {"Exhaust_Race": "G_I6TM_E_1_Exh"}
    assert pd["CAR_DR_Exh"]["actions"] == ["revert", "revert_media", "delete"], pd["CAR_DR_Exh"]
    assert pd["CAR_D_Exh"]["actions"] == ["revert_media", "delete"], "bron = media: één knop"
    assert d["actions"] == ["revert", "revert_media", "delete"] and d["differs_from_media"]
    sl = {x["slot"]: x for x in d["slots"]}
    assert sl["Exhaust_Race"] == {"slot": "Exhaust_Race", "current": "CAR_DR_Exh", "media": "G_I6TM_E_1_Exh",
                                  "own": True, "source": "G_I6RST_S55_1_Exh", "built": False}, sl["Exhaust_Race"]
    time.sleep(1.1)
    one = c.post("/api/mycopies/revert", json={"kind": "audio", "id": "CAR_D", "names": ["CAR_DR_Exh"], "to": "source",
                                               "dry_run": False}).json()
    assert one["changes"] == {"Exhaust_Race": "G_I6RST_S55_1_Exh"} and one["rows"][0]["kind"] == "bron", one
    xd = (game / "mediapc/Audio/ModularCars/CAR_D-Engine.xml").read_text(encoding="utf-8-sig")
    assert 'Race="G_I6RST_S55_1_Exh"' in xd and 'Stock="CAR_D_Exh"' in xd and 'Race="CAR_DR_Eng"' in xd, xd
    reg = json.loads((tmp / "data/owncopy/registry.json").read_text())
    assert reg["audio:car_dr_exh"]["history"][-1]["origin"] == "teruggezet naar origineel"
    assert reg["audio:car_d_exh"]["history"][-1]["origin"] != "teruggezet naar origineel", "alleen die ene kopie"
    # helemaal terug naar media/: ook Exhaust_Race (geen eigen kopie meer, RST-mod) gaat naar het game-origineel
    dry = c.post("/api/mycopies/revert", json={"kind": "audio", "id": "CAR_D", "to": "media"}).json()
    assert dry["changes"]["Exhaust_Race"] == "G_I6TM_E_1_Exh" and dry["changes"]["Engine_Race"] == "G_I6TM_B_1_Eng", dry
    time.sleep(1.1)
    assert c.post("/api/mycopies/revert", json={"kind": "audio", "id": "CAR_D", "to": "media", "dry_run": False}).status_code == 200
    assert (game / "mediapc/Audio/ModularCars/CAR_D-Engine.xml").read_bytes() == raw_d_media, "exact het media-origineel"
    d = next(i for i in c.get("/api/mycopies").json()["items"] if i["id"] == "CAR_D")
    assert not d["differs_from_media"] and d["actions"] == ["delete"], d
    # één kopie verwijderen laat de andere staan
    time.sleep(1.1)
    assert c.post("/api/mycopies/delete", json={"kind": "audio", "id": "CAR_D", "names": ["CAR_DR_Exh"],
                                                "dry_run": False}).status_code == 200
    assert not (pe / "CAR_DR_Exh.zip").exists() and (pe / "CAR_D_Exh.zip").exists()
    assert c.post("/api/mycopies/revert", json={"kind": "audio", "id": "CAR_D", "to": "x"}).status_code == 400
    time.sleep(1.1)
    assert c.post("/api/mycopies/delete", json={"kind": "audio", "id": "CAR_D", "dry_run": False}).status_code == 200
    assert [i["id"] for i in c.get("/api/mycopies").json()["items"]] == ["CAR_E"]
    # R7-5: meldingen van de laag in het Engels
    r = c.post("/api/mycopies/delete", json={"kind": "decal", "id": "Decals", "lang": "en"})
    assert r.status_code == 400 and r.json()["detail"].startswith("this is not possible"), r.text
    r = c.post("/api/mycopies/delete", json={"kind": "decal", "id": "Decals"}, headers={"Accept-Language": "en-GB,en"})
    assert r.json()["detail"].startswith("this is not possible"), r.text
    r = c.post("/api/mycopies/delete", json={"kind": "decal", "id": "Decals"})
    assert r.json()["detail"].startswith("dit kan niet"), r.text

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
