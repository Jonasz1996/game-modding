"""Test voor de FH6 Onderdelen & tuning-plugin zonder Docker of game: python tests/test_fh6_parts.py

Nep-game-map met twee velg-zips, een car-zip met Manifest.xml en zipmanifest.user.xml. Controleert: velg omwisselen
(plan, installeren met back-up en manifest-regel, downloadpakket, terugzetten), onderdelen per auto en de
tune-calculator (alle doelen en aandrijvingen, bereiken, foutmeldingen)."""
import io
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from plugins import fh6_parts as P  # noqa: E402
from plugins.fh6_cars import LocalFS  # noqa: E402

FAILS = []


def check(ok, msg):
    print(("OK   " if ok else "FOUT ") + msg)
    if not ok:
        FAILS.append(msg)


def wheel_zip(name, payload):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"Textures/AO/{name}_wheelLF_AO.swatchbin", b"burG" + payload * 10)
        z.writestr(f"{name}_wheelLF.modelbin", b"burG\x01\x01\x00\x00" + payload * 50)
    return b.getvalue()


MANIFEST_XML = """\r\n<Manifest>\r\n
  <NonUpgradeablePart PartEnum="CarBody"><Model path="game:\\media\\cars\\tst\\scene\\body_a.modelbin" LODs="15"/></NonUpgradeablePart>
  <UpgradeablePart PartEnum="RearWing" PartId="1000"><Model path="game:\\media\\cars\\tst\\scene\\exterior\\trunk\\wing_a.modelbin" LODs="3"/></UpgradeablePart>
  <UpgradeablePart PartEnum="RearWing" PartId="1001"><Model path="game:\\media\\cars\\tst\\scene\\exterior\\trunk\\wing_race.modelbin" LODs="3"/>
    <Model path="game:\\media\\cars\\tst\\scene\\exterior\\trunk\\wing_race__SLOD.modelbin" LODs="1"/></UpgradeablePart>
  <UpgradeablePart PartEnum="FrontBumper" PartId="1000"><Model path="game:\\media\\cars\\tst\\scene\\exterior\\bumperf\\bumperF_a.modelbin" LODs="3"/></UpgradeablePart>
</Manifest>"""


def main():
    tmp = Path(tempfile.mkdtemp())
    game = tmp / "game"
    wd = game / "media/Cars/_library/scene/wheels"
    wd.mkdir(parents=True)
    (game / "mediapc").mkdir()
    (wd / "AAA_One.zip").write_bytes(wheel_zip("AAA_One", b"one"))
    (wd / "BBB_Two.zip").write_bytes(wheel_zip("BBB_Two", b"two"))
    (wd / "readme.txt").write_text("x")
    cb = io.BytesIO()
    with zipfile.ZipFile(cb, "w") as z:
        z.writestr("Manifest.xml", MANIFEST_XML)
        z.writestr("TST_Car_01.carbin", b"\x07\x00")
    (game / "media/Cars/TST_Car_01.zip").write_bytes(cb.getvalue())
    man0 = ('<?xml version="1.0" encoding="utf-8"?>\r\n<ZipFiles version="1">\r\n'
            '  <Zip version="1" path="game:\\mediapc\\audio\\enginesynth\\x.zip" priority="80" dirstart="1" dirsize="2" direntries="3" />\r\n'
            '</ZipFiles>')
    (game / "zipmanifest.user.xml").write_bytes(b"\xef\xbb\xbf" + man0.encode())
    backups = []

    # ---- pure functies
    out = P.build_wheel_swap(wheel_zip("AAA_One", b"one"), "AAA_One", "BBB_Two")
    names = sorted(zipfile.ZipFile(io.BytesIO(out)).namelist())
    check(names == ["BBB_Two_wheelLF.modelbin", "Textures/AO/BBB_Two_wheelLF_AO.swatchbin"], "bestanden hernoemd naar doel")
    check(zipfile.ZipFile(io.BytesIO(out)).read("BBB_Two_wheelLF.modelbin").endswith(b"one"), "inhoud is die van de bron")
    for bad in (("AAA_One", "AAA_One"), ("../x", "BBB_Two")):
        try:
            P.build_wheel_swap(out, *bad)
            check(False, f"geweigerd: {bad}")
        except ValueError:
            check(True, f"geweigerd: {bad}")

    m = P.parse_car_manifest(MANIFEST_XML)
    g = {x["enum"]: x for x in m["groups"]}
    check(m["fixed"] == 1 and m["parts"] == 3, "manifest: 1 vast, 3 varianten")
    check(len(g["RearWing"]["variants"]) == 2 and g["RearWing"]["variants"][1]["models"] == ["wing_race.modelbin"],
          "manifest: spoiler-varianten zonder SLOD")
    check(g["FrontBumper"]["label_en"] == "Front bumper", "manifest: labels NL/EN")

    # ---- calculator
    for dt in ("FWD", "RWD", "AWD"):
        for pur in P.PURPOSES:
            r = P.calc_tune({"weight_kg": 1400, "front_pct": 54, "drivetrain": dt, "purpose": pur, "power_kw": 300})
            v = r["values"]
            ok = all(P.FIELD[k][4] <= x <= P.FIELD[k][5] for k, x in v.items() if k in P.FIELD
                     and not k.startswith(("spring", "ride", "aero")))
            ok = ok and ("center" in v) == (dt == "AWD") and ("diff_acc_f" in v) == (dt != "RWD") and ("diff_acc_r" in v) == (dt != "FWD")
            ok = ok and v["rebound_f"] >= v["bump_f"] and "spring_f" not in v and r["pct"]["spring_f"] >= 0
            if not ok:
                check(False, f"calculator {dt}/{pur}: {v}")
    check(True, "calculator: alle doelen x aandrijvingen binnen de grenzen")
    r = P.calc_tune({"weight_kg": "1300", "front_pct": "60", "drivetrain": "rwd", "purpose": "race",
                     "spring_f_min": "50", "spring_f_max": "250", "spring_r_min": 40, "spring_r_max": 200,
                     "ride_f_min": 10, "ride_f_max": 20, "aero_f_min": 50, "aero_f_max": 150})
    v = r["values"]
    check(v["spring_f"] == 170.0 and v["spring_r"] == 104.0, f"veren uit bereik: {v['spring_f']}/{v['spring_r']}")
    check(v["ride_f"] == 11.0 and v["aero_f"] == 110.0, f"rijhoogte/aero uit bereik: {v['ride_f']}/{v['aero_f']}")
    check(v["arb_f"] > v["arb_r"] and v["tire_f"] > v["tire_r"], "60% voor: voorkant stijver en hogere druk")
    check(v["brake_bal"] == 55, "remverdeling volgt de gewichtsverdeling")
    d = P.calc_tune({"weight_kg": 1300, "front_pct": 50, "drivetrain": "RWD", "purpose": "drift"})["values"]
    check(d["diff_acc_r"] == 100 and d["camber_f"] == -4.0 and d["tire_r"] > d["tire_f"], "drift-waarden")
    hp = P.calc_tune({"weight_kg": 1000, "front_pct": 45, "drivetrain": "RWD", "purpose": "road", "power_kw": 500})["values"]
    check(hp["diff_acc_r"] == 35, "veel vermogen: diff lager")
    for bad in ({"weight_kg": 10, "front_pct": 50, "drivetrain": "RWD", "purpose": "race"},
                {"weight_kg": 1000, "front_pct": 95, "drivetrain": "RWD", "purpose": "race"},
                {"weight_kg": 1000, "front_pct": 50, "drivetrain": "4WD", "purpose": "race"},
                {"weight_kg": 1000, "front_pct": 50, "drivetrain": "RWD", "purpose": "x"}):
        try:
            P.calc_tune(bad)
            check(False, f"foute invoer geweigerd: {bad}")
        except ValueError:
            pass
    check(True, "foute invoer geweigerd")

    # ---- endpoints
    class C:
        DATA = tmp / "data"
        TOOL = ROOT / "vendor" / "fh6synth"
        game_fs = staticmethod(lambda: LocalFS(game))

        @staticmethod
        def backup_to_game(rels, label):
            gf = LocalFS(game)
            backups.append({"label": label, "files": {r: gf.read_bytes(gf.find(r)) for r in rels if gf.find(r)}})
            return {"id": f"b{len(backups)}"}

    app = FastAPI()
    from plugins import fh6_mycopies
    fh6_mycopies.register(app, C)   # V3: Mijn eigen kopieën
    P.register(app, C)
    c = TestClient(app)

    w = c.get("/api/parts/wheels").json()
    check([x["name"] for x in w["wheels"]] == ["AAA_One", "BBB_Two"] and dict(w["brands"]) == {"AAA": 1, "BBB": 1},
          "velgenlijst met merken")
    pl = c.post("/api/parts/wheels/swap", json={"target": "BBB_Two", "source": "AAA_One"}).json()
    check(pl["dry_run"] and not (game / "mediapc/Cars").exists() and "bbb_two.zip" in pl["manifest_line"], "plan schrijft niets")
    check(c.post("/api/parts/wheels/swap", json={"target": "BBB_Two", "source": "ZZZ"}).status_code == 404, "onbekende bron: 404")
    check(c.post("/api/parts/wheels/swap", json={"target": "..\\x", "source": "AAA_One"}).status_code == 400, "padnaam geweigerd")
    r = c.post("/api/parts/wheels/swap", json={"target": "BBB_Two", "source": "AAA_One", "dry_run": False})
    check(r.status_code == 200, f"installeren: {r.text[:200]}")
    dest = game / "mediapc/Cars/_library/scene/wheels/BBB_Two.zip"
    check(dest.is_file() and zipfile.ZipFile(dest).read("BBB_Two_wheelLF.modelbin").endswith(b"one"), "velg in mediapc")
    man = (game / "zipmanifest.user.xml").read_bytes()
    check(man.startswith(b"\xef\xbb\xbf") and b"bbb_two.zip" in man and b"enginesynth\\x.zip" in man, "manifest-regel erbij, rest behouden")
    check(len(backups) == 1 and backups[0]["files"] == {}, "back-up gemaakt (doel bestond nog niet)")
    check(c.get("/api/parts/wheels").json()["swaps"]["BBB_Two"]["source"] == "AAA_One", "omwisseling onthouden")
    pk = c.get("/api/parts/wheels/package?target=AAA_One&source=BBB_Two")
    zn = zipfile.ZipFile(io.BytesIO(pk.content)).namelist()
    check(pk.status_code == 200 and "mediapc/Cars/_library/scene/wheels/AAA_One.zip" in zn and "LEESMIJ.txt" in zn, "downloadpakket")
    mc = [i for i in c.get("/api/mycopies").json()["items"] if i["kind"] == "wheel"]
    check(len(mc) == 1 and mc[0]["id"] == "BBB_Two" and mc[0]["actions"] == ["revert"]
          and mc[0]["origin"] == "velgen-wisselaar: ziet eruit als AAA_One", f"Mijn eigen kopieën: velg {mc}")
    u = c.post("/api/mycopies/revert", json={"kind": "wheel", "id": "BBB_Two", "dry_run": False}).json()
    man = (game / "zipmanifest.user.xml").read_bytes()
    check(not dest.exists() and b"bbb_two" not in man and b"enginesynth" in man and man.startswith(b"\xef\xbb\xbf"),
          "terugzetten: zip en regel weg")
    check(len(backups) == 2 and "BBB_Two_wheelLF.modelbin" in str(list(backups[1]["files"])) or len(backups) == 2 and u["log"], "back-up voor verwijderen")
    check(c.get("/api/parts/wheels").json()["swaps"] == {}, "staat leeg na terugzetten")
    check(not c.get("/api/mycopies").json()["items"], "Mijn eigen kopieën: velg weg na terugzetten")
    (game / "forzahorizon6.exe").write_bytes(b"MZ")

    cars = c.get("/api/parts/cars").json()["cars"]
    check(cars == ["TST_Car_01"], "autolijst (zonder _library)")
    cp = c.get("/api/parts/car/TST_Car_01").json()
    check(cp["parts"] == 3 and cp["fixed"] == 1, "onderdelen per auto via endpoint")
    check(c.get("/api/parts/car/NOPE").status_code == 404, "onbekende auto: 404")

    calc = c.post("/api/parts/tune/calc", json={"weight_kg": 1500, "front_pct": 52, "drivetrain": "AWD", "purpose": "rally"}).json()
    check(len(calc["rows"]) >= 20 and calc["values"]["center"] == 60, "calculator via endpoint")
    check(c.post("/api/parts/tune/calc", json={}).status_code == 400, "calculator zonder invoer: 400")
    meta = c.get("/api/parts/tune/meta").json()
    check(len(meta["purposes"]) == 7 and {f["key"] for f in meta["fields"]} <= set(P.FIELD), "meta")

    # veldnamen gelijk aan het tuning-blad
    from plugins import fh6_tuning as T
    check(set(P.FIELD) <= set(T.FIELD), "zelfde veldnamen als het tuning-blad")

    print("\n" + ("ALLES OK" if not FAILS else f"{len(FAILS)} FOUT(EN)"))
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
