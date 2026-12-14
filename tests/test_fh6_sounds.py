"""Test voor plugins/fh6_sounds.py zonder Docker of game: python tests/test_fh6_sounds.py

Deel 1 test de pure functies (toewijzing en xml herschrijven). Deel 2 start de hele app met een nep-game-map
(MODLAB_GAME_REF, zelfgemaakte mini-xml's, geen game-data) en doorloopt scan -> uniek toewijzen -> preview ->
toepassen -> terugzetten -> csv export/import."""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from plugins import fh6_sounds as S  # noqa: E402

PROV = "<!-- RST-FH6-PROVENANCE | Original Audio Code by Revolusound Team | FileID=abc -->"


def car_xml(eng, exh, intk, bf="RST_BF_X", bov="RST_BOV_Generic_Psht", gc="Manual", lim="Limiter_Modern",
            nl="\r\n", bom=True, backfire=True, turbo="RST_TBO_I6V6"):
    def ch(name, v):
        return f'    <Channel Name="{name}" Stock="{v[0]}" Street="{v[0]}" Sport="{v[1]}" Race="{v[1]}" />'
    lines = ["<?xml version='1.0' encoding='utf-8'?>", "<ModularCar>", "  " + PROV, "  <GranularEngine>",
             '    <Parameter Name="RPMScalar" Stock="0.9" Street="0.9" Sport="0.9" Race="0.9" />',
             ch("Engine", eng), ch("Exhaust", exh), ch("Intake", intk),
             '    <Channel Name="InternalL" />'] + ([f'    <Channel Name="Turbo" Profile="{turbo}" />'] if turbo else []) + [
             "  </GranularEngine>", "  <Properties>",
             '    <Property Name="EngineBank" Value="GS_ModularCar" />']
    if backfire:
        lines.append(f'    <Property Name="Backfire" Value="{bf}" />')
    lines += [f'    <Property Name="TurboBOV" Value="{bov}" />', f'    <Property Name="GearCrack" Value="{gc}" />',
              f'    <Property Name="Limiter" Value="{lim}" />', "  </Properties>", "</ModularCar>", ""]
    txt = nl.join(lines)
    return (b"\xef\xbb\xbf" if bom else b"") + txt.encode("utf-8")


def names(layout, n, ch):
    return [f"G_{layout}NM_European_Sport_{i}_{ch}" for i in range(1, n + 1)]


# ============================================================================== deel 1: pure functies
def test_pure():
    assert S.motor_type("G_V8TTM_European_Sport_9_Exh") == "V8"
    assert S.motor_type("G_V10NM_European_Race_1_Eng") == "V10"
    assert S.motor_type("G_I6RST_BMW_S55_Race_1_Exh") == "I6"
    assert S.motor_type("E_E0NM_American_Electric_4_Eng") == "elektrisch"
    assert S.motor_type("D_I4NC_European_Truck_1_Exh") == "I4"
    assert S.motor_type("None") is None and S.motor_type("") is None

    # ---- xml herschrijven: roundtrip en alleen de gevraagde attributen
    raw = car_xml(("G_I6NM_A_1_Eng", "G_I6NM_A_2_Eng"), ("G_I6NM_A_1_Exh", "G_I6NM_A_2_Exh"),
                  ("G_I6NM_A_1_Int", "G_I6NM_A_2_Int"))
    assert S.rewrite_bytes(raw, {}) == raw
    same = S.parse_xml(raw.decode("utf-8-sig"))
    assert S.rewrite_bytes(raw, {k: same[k] for k in same}) == raw, "zelfde waarden moeten bytes gelijk laten"
    ch = {"Exhaust_Stock": "G_I6NM_B_7_Exh", "Engine_Race": "G_I6NM_B_8_Eng", "Backfire": "RST_BF_Y",
          "Limiter": "Limiter_Classic"}
    new = S.rewrite_bytes(raw, ch)
    assert new.startswith(b"\xef\xbb\xbf") and b"\r\n" in new and b"\n" not in new.replace(b"\r\n", b"")
    assert PROV.encode() in new
    p = S.parse_xml(new.decode("utf-8-sig"))
    for k, v in ch.items():
        assert p[k] == v, (k, p[k])
    assert p["Exhaust_Street"] == "G_I6NM_A_1_Exh" and p["Engine_Stock"] == "G_I6NM_A_1_Eng"
    back = S.rewrite_bytes(new, {k: same[k] for k in ch})
    assert back == raw, "terugzetten moet exact het origineel geven"
    # precies 4 regels anders: Engine-kanaal, Exhaust-kanaal, Backfire en Limiter
    changed = sum(1 for x, y in zip(raw.decode().splitlines(), new.decode().splitlines()) if x != y)
    assert changed == 4, changed
    # ontbrekende Property wordt netjes toegevoegd, zonder BOM/LF-bestand te veranderen
    raw2 = car_xml(("G_V8NM_A_1_Eng",) * 2, ("G_V8NM_A_1_Exh",) * 2, ("G_V8NM_A_1_Int",) * 2,
                   nl="\n", bom=False, backfire=False)
    new2 = S.rewrite_bytes(raw2, {"Backfire": "RST_BF_Z"})
    assert not new2.startswith(b"\xef\xbb\xbf") and b"\r" not in new2
    assert b'    <Property Name="Backfire" Value="RST_BF_Z" />\n  </Properties>' in new2, new2.decode()
    try:
        S.rewrite_bytes(raw, {"Backfire": 'x" onload="y'})
        raise AssertionError("ongeldige waarde had geweigerd moeten worden")
    except ValueError:
        pass
    # ronde 9 (1.11): turboprofiel (<Channel Name="Turbo" Profile=".."/>) lezen en alleen die waarde vervangen
    assert same["Turbo"] == "RST_TBO_I6V6" and "SuperCSC" not in same
    t2 = S.rewrite_bytes(raw, {"Turbo": "RST_TBO_Big_SportMax"})
    assert S.parse_xml(t2.decode("utf-8-sig"))["Turbo"] == "RST_TBO_Big_SportMax"
    assert sum(1 for x, y in zip(raw.decode().splitlines(), t2.decode().splitlines()) if x != y) == 1
    assert S.rewrite_bytes(t2, {"Turbo": "RST_TBO_I6V6"}) == raw
    try:
        S.rewrite_bytes(car_xml(("G_V8NM_A_1_Eng",) * 2, ("G_V8NM_A_1_Exh",) * 2, ("G_V8NM_A_1_Int",) * 2, turbo=None),
                        {"Turbo": "RST_TBO_I6V6"})
        raise AssertionError("een auto zonder Turbo-kanaal krijgt er geen bij")
    except ValueError as e:
        assert "geen Turbo-profiel" in str(e)
    pp = S.build_pools([{"Exhaust_Stock": "G_V8NM_A_1_Exh", "Turbo": "TBO_V8", "SuperDSC": "DSC_V8"},
                        {"Exhaust_Stock": "G_I4NM_A_1_Exh", "Turbo": "TBO_I4"}])
    assert pp["V8"]["Turbo"] == ["TBO_V8"] and pp["V8"]["SuperDSC"] == ["DSC_V8"] and pp["I4"]["Turbo"] == ["TBO_I4"], pp
    assert "Turbo" in S.CSV_COLS and "Transmission" in S.ALL_SLOTS

    # ---- toewijzen
    pools = {"V8": {"Engine": names("V8", 6, "Eng"), "Exhaust": names("V8", 6, "Exh"), "Intake": names("V8", 4, "Int")},
             "I4": {"Engine": names("I4", 2, "Eng"), "Exhaust": names("I4", 2, "Exh"), "Intake": names("I4", 1, "Int")}}
    cars = []
    for i in range(12):
        lay = "V8" if i < 9 else "I4"
        cars.append({"code": f"CAR_{i:02d}", "values": {
            f"{c}_{lv}": f"G_{lay}NM_European_Sport_1_{S.SUFFIX[c][1:]}" for c in S.CHANNELS for lv in S.LEVELS}})
    cars.append({"code": "CAR_XX", "values": {"Exhaust_Stock": "onbekend"}})
    cars[0]["locked"] = True
    r1, st1 = S.assign_unique(cars, pools, ("Stock", "Race"), seed=7)
    r2, st2 = S.assign_unique(list(reversed(cars)), pools, ("Stock", "Race"), seed=7)
    assert r1 == r2 and st1 == st2, "zelfde invoer + seed moet hetzelfde resultaat geven (ook in andere volgorde)"
    r3, _ = S.assign_unique(cars, pools, ("Stock", "Race"), seed=8)
    assert r3 != r1, "andere seed hoort een andere verdeling te geven"
    assert st1["skipped"] == ["CAR_XX"] and st1["types"] == {"I4": 3, "V8": 9}
    slots = [f"{c}_{lv}" for lv in ("Stock", "Race") for c in S.CHANNELS]
    combos = [tuple(v[s] for s in slots) for v in r1.values()]
    assert len(combos) == len(set(combos)), "elke auto moet een eigen combinatie hebben"
    assert st1["not_unique"] == []
    for code, vals in r1.items():
        want = "V8" if int(code[4:]) < 9 else "I4"
        for s, v in vals.items():
            assert S.motor_type(v) == want, (code, s, v)
            assert v.endswith(S.SUFFIX[s.split("_")[0]])
    assert r1["CAR_00"] == {s: cars[0]["values"][s] for s in slots}, "vaste auto mag niet veranderen"
    # Stock en Race verschillen waar de pool het toelaat; uitlaat zo gespreid mogelijk
    v8 = [v for c, v in r1.items() if int(c[4:]) < 9]      # incl. de vaste auto (telt mee in het gebruik)
    assert all(v["Exhaust_Stock"] != v["Exhaust_Race"] for v in v8[1:])
    use = __import__("collections").Counter(v[s] for v in v8 for s in ("Exhaust_Stock", "Exhaust_Race"))
    assert max(use.values()) - min(use.values()) <= 1, use
    # te kleine pool: niet alles kan uniek, dat wordt gemeld in plaats van stil te dubbelen
    tiny = {"I4": {"Engine": ["G_I4NM_A_1_Eng"], "Exhaust": ["G_I4NM_A_1_Exh"], "Intake": ["G_I4NM_A_1_Int"]}}
    _, st = S.assign_unique([{"code": f"T{i}", "values": {"Exhaust_Stock": "G_I4NM_A_1_Exh"}} for i in range(3)],
                            tiny, ("Stock",), 1)
    assert st["not_unique"] == ["T1", "T2"], st

    # ---- pools: alleen namen die in de game bestaan, per motortype
    src = [{"Exhaust_Stock": "G_V8NM_A_1_Exh", "Engine_Stock": "G_V8NM_A_1_Eng", "Backfire": "BF_V8"},
           {"Exhaust_Stock": "G_V8NM_Mod_99_Exh", "Exhaust_Race": "G_I4NM_A_1_Exh"}]
    pl = S.build_pools(src, valid_names={"g_v8nm_a_1_exh", "g_v8nm_a_1_eng", "g_i4nm_a_1_exh"}, prop_sources=src[:1])
    assert pl == {"V8": {"Exhaust": ["G_V8NM_A_1_Exh"], "Engine": ["G_V8NM_A_1_Eng"], "Backfire": ["BF_V8"]},
                  "I4": {"Exhaust": ["G_I4NM_A_1_Exh"]}}, pl

    # ---- csv
    rows = [{"code": "A", "motortype": "V8", "Exhaust_Stock": "G_V8NM_A_1_Exh", "vast": "ja"}]
    back = S.from_csv(S.to_csv(rows))
    assert back[0]["code"] == "A" and back[0]["Exhaust_Stock"] == "G_V8NM_A_1_Exh" and back[0]["vast"] == "ja"
    print("OK   pure functies (toewijzing, xml, pools, csv)")


# ============================================================================== deel 2: via de app
def test_app():
    tmp = Path(tempfile.mkdtemp(prefix="modlab_sounds_"))
    game = tmp / "game"
    for d in ("media/Audio/ModularCars", "media/Audio/EngineSynth", "mediapc/Audio/ModularCars",
              "mediapc/Audio/EngineSynth"):
        (game / d).mkdir(parents=True)
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    es = game / "media" / "Audio" / "EngineSynth"
    for lay, n in (("V8", 6), ("I4", 4)):
        for c in ("Eng", "Exh", "Int"):
            for nm in names(lay, n, c):
                (es / f"{nm}.xml").write_text("<x/>")
                (es / f"{nm}.zip").write_bytes(b"PK")
    orig = {}
    for i in range(6):
        lay = "V8" if i < 4 else "I4"
        v = lambda c, k: f"G_{lay}NM_European_Sport_{k}_{c}"  # noqa: E731
        raw = car_xml((v("Eng", 1), v("Eng", 2)), (v("Exh", 1), v("Exh", 2)), (v("Int", 1), v("Int", 2)),
                      bf=f"BF_{lay}_{i % 2}", turbo=f"TBO_V8_{i % 2}" if lay == "V8" else None)
        tree = "mediapc" if i % 2 else "media"     # helft alleen in media: wordt dan nieuw in mediapc
        f = game / tree / "Audio" / "ModularCars" / f"CAR_{i}-Engine.xml"
        f.write_bytes(raw)
        orig[f"CAR_{i}"] = (tree, raw)
    os.environ["MODLAB_DATA"] = str(tmp / "data")
    os.environ["MODLAB_GAME_REF"] = str(game)
    os.environ["MODLAB_TOOL"] = str(ROOT / "vendor" / "fh6synth")
    os.environ["MODLAB_TELEMETRY_PORT"] = "0"
    from fastapi.testclient import TestClient
    import app as modlab
    c = TestClient(modlab.app)

    assert c.get("/api/sounds/state").status_code == 404, "zonder autolijst: nette 404"
    assert c.post("/api/cars/scan").status_code == 200
    for _ in range(100):
        s = c.get("/api/cars/scan").json()
        if s["state"] != "running":
            break
        time.sleep(0.05)
    assert s["state"] == "done" and s["cars"] == 6, s

    st = c.get("/api/sounds/state").json()
    assert st["types"] == {"I4": 2, "V8": 4} and st["changed_cars"] == 0
    # pool = namen die in de auto-xml's voorkomen (2 per kanaal hier); props per motortype
    assert len(st["pools"]["V8"]["Exhaust"]) == 2 and st["pools"]["V8"]["Backfire"] == ["BF_V8_0", "BF_V8_1"], st["pools"]
    # 1.11: turboprofielen per motortype; de I4's hebben geen Turbo-kanaal
    cur = {x["code"]: x for x in st["cars"]}
    assert st["pools"]["V8"]["Turbo"] == ["TBO_V8_0", "TBO_V8_1"] and "Turbo" not in st["pools"]["I4"], st["pools"]
    assert cur["CAR_0"]["current"]["Turbo"] == "TBO_V8_0" and cur["CAR_4"]["current"]["Turbo"] == ""
    assert all(x["profiles_known"] for x in st["cars"])
    # met 'alle EngineSynth-namen' komen ook ongebruikte motoren uit de game erbij
    c.post("/api/sounds/settings", json={"all_synth": True})
    st = c.get("/api/sounds/state").json()
    assert len(st["pools"]["V8"]["Exhaust"]) == 6 and len(st["pools"]["I4"]["Intake"]) == 4 and st["all_synth"]

    a = c.post("/api/sounds/assign", json={"seed": 3}).json()
    assert a["assigned"] == 6 and a["not_unique"] == [], a
    a2 = c.post("/api/sounds/assign", json={"seed": 3}).json()
    st = c.get("/api/sounds/state").json()
    assert a == a2
    tg = {r["code"]: r["target"] for r in st["cars"]}
    combos = {tuple(t[f"{ch}_{lv}"] for ch in S.CHANNELS for lv in ("Stock", "Race")) for t in tg.values()}
    assert len(combos) == 6

    # handmatig: geldige waarde ok + vast, onbekende geweigerd
    r = c.post("/api/sounds/set", json={"code": "CAR_0", "slot": "Backfire", "value": "BF_V8_1"})
    assert r.status_code == 200 and r.json()["locked"]
    r = c.post("/api/sounds/set", json={"code": "CAR_0", "slot": "Turbo", "value": "TBO_V8_1"})
    assert r.status_code == 200 and r.json()["target"]["Turbo"] == "TBO_V8_1" and "Turbo" in r.json()["changed"], r.text
    r = c.post("/api/sounds/set", json={"code": "CAR_4", "slot": "Turbo", "value": "TBO_V8_1"})
    assert r.status_code == 400 and "geen Turbo-profiel" in r.json()["detail"], r.text
    assert c.post("/api/sounds/set", json={"code": "CAR_0", "slot": "Turbo", "value": "TBO_Bestaatniet"}).status_code == 400
    assert c.post("/api/sounds/set", json={"code": "CAR_0", "slot": "Exhaust_Stock",
                                            "value": "G_V8NM_Bestaatniet_1_Exh"}).status_code == 400
    assert c.post("/api/sounds/set", json={"code": "CAR_0", "slot": "Exhaust_Stock",
                                            "value": "G_V8NM_European_Sport_6_Exh"}).status_code == 200
    # opnieuw toewijzen laat de vaste auto met rust
    c.post("/api/sounds/assign", json={"seed": 9})
    st = c.get("/api/sounds/state").json()
    car0 = next(x for x in st["cars"] if x["code"] == "CAR_0")
    assert car0["target"]["Exhaust_Stock"] == "G_V8NM_European_Sport_6_Exh" and car0["target"]["Backfire"] == "BF_V8_1"
    assert car0["target"]["Turbo"] == "TBO_V8_1"

    pv = c.post("/api/sounds/preview", json={"codes": ["CAR_0"]}).json()
    assert pv["total"] == 1 and "+    <Property Name=\"Backfire\" Value=\"BF_V8_1\" />" in pv["items"][0]["diff"]
    assert '+    <Channel Name="Turbo" Profile="TBO_V8_1" />' in pv["items"][0]["diff"], pv["items"][0]["diff"]
    assert PROV not in pv["items"][0]["diff"]
    dry = c.post("/api/sounds/apply", json={}).json()
    assert dry["dry_run"] and dry["cars"] == 6 and dry["game_running"] is None

    res = c.post("/api/sounds/apply", json={"dry_run": False}).json()
    assert res["written"] == 6, res
    mc = game / "mediapc" / "Audio" / "ModularCars"
    for code, (tree, raw) in orig.items():
        new = (mc / f"{code}-Engine.xml").read_bytes()
        assert new != raw and PROV.encode() in new and new.startswith(b"\xef\xbb\xbf")
        want = next(x for x in st["cars"] if x["code"] == code)["target"]
        got = S.parse_xml(new.decode("utf-8-sig"))
        assert all(got[k] == want[k] for k in S.ALL_SLOTS if want.get(k)), code
        assert (mc / f"{code}-Engine.xml.bak").read_bytes() == raw, ".bak moet het origineel zijn"
        if tree == "media":
            assert (game / "media" / "Audio" / "ModularCars" / f"{code}-Engine.xml").read_bytes() == raw, \
                "media mag nooit gewijzigd worden"
    st = c.get("/api/sounds/state").json()
    assert st["changed_cars"] == 0, "na toepassen komt 'nu' overeen met de toewijzing"
    assert c.post("/api/sounds/apply", json={"dry_run": False}).status_code == 400

    # zichtbaar in de bestaande back-uplijst en terug te zetten met /api/game/restore
    bl = c.get("/api/sounds/backups").json()
    assert bl and bl[0]["id"] == res["backup"]
    assert any(b["id"] == res["backup"] and b["label"].startswith("geluid") for b in c.get("/api/game/backups").json())
    rr = c.post("/api/game/restore", json={"id": res["backup"]})
    assert rr.status_code == 200, rr.text
    # telling per bestand (niet per actie): .bak-kopieen apart, de melding noemt geen 'acties'
    rj = rr.json()
    n_back = sum(1 for t, _ in orig.values() if t == "mediapc")
    assert rj["files_restored"] == n_back and rj["bak_removed"] == len(orig), rj
    assert rj["files_removed"] == len(orig) - n_back, rj
    assert "teruggezet" in rj["summary"] and "acties" not in rj["summary"], rj["summary"]
    for code, (tree, raw) in orig.items():
        f = mc / f"{code}-Engine.xml"
        if tree == "mediapc":
            assert f.read_bytes() == raw
        else:
            assert not f.exists(), "nieuw toegevoegde xml moet weer weg zijn"
        assert not (mc / f"{code}-Engine.xml.bak").exists()

    # installeren (alleen controleren): de melding zegt welke levels de nieuwe motor krijgen
    jid = "abcdef012345"
    jcfg = tmp / "data" / "jobs" / jid / "cfg"
    (jcfg / "out" / "mediapc" / "Audio" / "EngineSynth").mkdir(parents=True)
    (jcfg / "out" / "mediapc" / "Audio" / "EngineSynth" / "G_V8NM_Test_Mod_1_Exh.zip").write_bytes(b"PK\x05\x06" + b"\0" * 18)
    (jcfg / "config.json").write_text('{"name": "G_V8NM_Test_Mod_1", "channels": {"Exh": {}}, "vehicle": "CAR_1", '
                                      '"car": {"engine_xml": "CAR_1-Engine.xml", "levels": ["Stock", "Street", "Sport", "Race"]}}')
    ri = c.post("/api/game/install", json={"job_id": jid, "dry_run": True, "manifest": False})
    assert ri.status_code == 200, ri.text
    eff = ri.json()["effect"]
    assert eff["levels"] == ["Stock", "Street", "Sport", "Race"] and "alle 4 levels" in eff["text"] \
        and "Sport- en Race" in eff["text"] and "G_V8NM_Test_Mod_1_Exh" in eff["text"], eff
    (jcfg / "config.json").write_text('{"name": "G_V8NM_Test_Mod_1", "channels": {"Exh": {}}, '
                                      '"car": {"engine_xml": "CAR_1-Engine.xml", "levels": ["Stock"]}}')
    eff = c.post("/api/game/install", json={"job_id": jid, "dry_run": True, "manifest": False}).json()["effect"]
    assert eff["levels"] == ["Stock"] and "Sport" not in eff["text"], eff
    assert not (game / "mediapc" / "Audio" / "EngineSynth" / "G_V8NM_Test_Mod_1_Exh.zip").exists(), "dry run schrijft niets"

    # csv export -> reset -> import geeft dezelfde toewijzing terug
    csv_text = c.get("/api/sounds/export").text
    assert csv_text.startswith("﻿code;motortype;") and ";Turbo;SuperCSC;SuperDSC;Transmission;vast" in csv_text.splitlines()[0]
    before = {x["code"]: x["target"] for x in c.get("/api/sounds/state").json()["cars"]}
    assert c.post("/api/sounds/reset", json={"all": True}).json()["reset"] >= 6
    imp = c.post("/api/sounds/import", json={"csv": csv_text.replace("CAR_5;", "GEEN_AUTO;", 1)}).json()
    assert imp["unknown_cars"] == ["GEEN_AUTO"] and imp["rejected_total"] == 0, imp
    after = {x["code"]: x["target"] for x in c.get("/api/sounds/state").json()["cars"]}
    assert all(after[k] == before[k] for k in before if k != "CAR_5")
    bad = csv_text.replace("G_V8NM_European_Sport_6_Exh", "G_V8NM_Niet_1_Exh")
    assert c.post("/api/sounds/import", json={"csv": bad}).json()["rejected_total"] >= 1
    print("OK   app: scan, toewijzen, preview, toepassen, terugzetten, csv, turboprofielen (1.11)")


if __name__ == "__main__":
    test_pure()
    test_app()
    print("OK: alle fh6_sounds-tests geslaagd")
