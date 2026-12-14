"""Ronde 9, bevinding 1.16: installeren overschreef het Race-niveau (eigen Race-motor BMW_M3_21R_Eng van de M3 '21).

    python tests/test_race_116.py

- pure functies: per kanaal beslissen of Race de nieuwe bank krijgt (eigen kopie / bank in mediapc blijft, tenzij
  uitdrukkelijk gekozen), alleen gekozen levels in de auto-xml aanpassen (BOM en regeleinden blijven)
- fh6synth: auto-xml van een build per kanaal patchen (levels_by_channel)
- app (lokale game-map): installeren past alleen de levels van de build toe op de HUIDIGE auto-xml (een oude build
  zet niets terug), de eigen Race-motor blijft staan, 'ook eigen Race-bank vervangen' vervangt hem wel; de werkbank
  bouwt op de huidige auto-xml en zet levels_by_channel in de config; herbouwen idem; de basis-export van de auto-xml
  is altijd vers (een kopie met dezelfde grootte maar andere inhoud werd vroeger hergebruikt)
"""
import json
import os
import sys
import tempfile
import time
import wave
import zipfile
import io
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "vendor" / "fh6synth"
TMP = Path(tempfile.mkdtemp(prefix="modlab_116_"))
GAME = TMP / "game"
os.environ["MODLAB_DATA"] = str(TMP / "data")
os.environ["MODLAB_GAME_REF"] = str(GAME)
os.environ["MODLAB_TOOL"] = str(TOOL)
os.environ["MODLAB_TELEMETRY_PORT"] = "0"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TOOL))

from plugins import fh6_owncopy as OC  # noqa: E402
from plugins import fh6_autoaudio as A  # noqa: E402

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FOUT ") + msg)
    if not cond:
        fails.append(msg)


def car_xml(eng, exh, intk, bf="BF_I6_EU", turbo="TBO_I6_M"):
    """Auto-xml zoals de game (BOM, CRLF). eng/exh/intk = (Stock, Street, Sport, Race)."""
    def ch(name, v):
        return f'    <Channel Name="{name}" Stock="{v[0]}" Street="{v[1]}" Sport="{v[2]}" Race="{v[3]}" />'
    return ("﻿" + "\r\n".join([
        "<?xml version='1.0' encoding='utf-8'?>", "<ModularCar>", "  <GranularEngine>",
        '    <Parameter Name="RPMScalar" Stock="1" Street="1" Sport="1" Race="1" />',
        ch("Engine", eng), ch("Exhaust", exh), ch("Intake", intk),
        f'    <Channel Name="Turbo" Profile="{turbo}" />', "  </GranularEngine>", "  <Properties>",
        f'    <Property Name="Backfire" Value="{bf}" />', '    <Property Name="Limiter" Value="Limiter_Modern" />',
        "  </Properties>", "</ModularCar>", ""])).encode("utf-8")


def plain_zip(base, ch):
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{ch}_Acc_{base}.txt", f"Loop,1000,Acc_01_Acc_1000_ADPCM.wav,4\r\n{base}\r\n")
        z.writestr("Acc_01_Acc_1000_ADPCM.wav", b"RIFF" + b"\0" * 60)
    return bio.getvalue()


def enc_zip(base):
    """Originele game-zip: lokale header met methode 22 (versleuteld)."""
    return b"PK\x03\x04" + b"\x14\x00" + b"\x00\x00" + (22).to_bytes(2, "little") + b"\0" * 40 + base.encode()


M3 = "BMW_M3_21"
OWN_E, OWN_R = f"{M3}_Eng", f"{M3}R_Eng"
ORIG_X, ORIG_XR, ORIG_I = "G_I6TT_Euro_Street_7_Exh", "G_I6TT_Euro_Race_7_Exh", "G_I6TT_Euro_Street_7_Int"
CUR = car_xml((OWN_E, OWN_E, OWN_E, OWN_R), (ORIG_X, ORIG_X, ORIG_X, ORIG_XR), (ORIG_I,) * 4)


# ============================================================================== pure
def pure():
    cur = {"Engine": {"Stock": OWN_E, "Street": OWN_E, "Sport": OWN_E, "Race": OWN_R},
           "Exhaust": {"Stock": ORIG_X, "Street": ORIG_X, "Sport": ORIG_X, "Race": ORIG_XR},
           "Intake": {lv: ORIG_I for lv in OC.LEVELS}}
    new = {"Exhaust": f"{M3}_Exh", "Engine": f"{M3}_Eng", "Intake": f"{M3}_Int"}
    plan, kept = OC.race_keep(M3, cur, new, list(OC.LEVELS))
    check(plan == {"Exhaust": list(OC.LEVELS), "Engine": ["Stock", "Street", "Sport"], "Intake": list(OC.LEVELS)}
          and kept == [{"channel": "Engine", "bank": OWN_R, "level": "Race"}],
          f"1.16 M3: eigen Race-motor blijft, uitlaat/inlaat (origineel gamegeluid) krijgen Race wel: {plan} {kept}")
    plan, kept = OC.race_keep(M3, cur, new, list(OC.LEVELS), explicit=True)
    check(all("Race" in v for v in plan.values()) and not kept, "1.16 uitdrukkelijk gekozen: ook de eigen Race-motor")
    plan, kept = OC.race_keep(M3, cur, new, list(OC.LEVELS), in_mediapc=lambda n: n == ORIG_XR)
    check("Race" not in plan["Exhaust"] and {k["bank"] for k in kept} == {OWN_R, ORIG_XR},
          "1.16 een racebank in mediapc (RST, andere mod) blijft ook staan")
    same = {"Engine": {"Stock": OWN_E, "Race": OWN_E}}
    check(OC.race_keep(M3, same, {"Engine": OWN_E}, ["Stock", "Race"])[0] == {"Engine": ["Stock", "Race"]},
          "1.16 Race = dezelfde bank als Stock: mee (geen eigen Race-geluid)")
    check(OC.race_keep(M3, {"Engine": {"Stock": "X", "Race": OWN_R}}, {"Engine": OWN_R}, ["Race"])[0] == {"Engine": ["Race"]},
          "1.16 Race = de naam die gebouwd wordt (bouw naar eigen Race-kopie): mee")
    check(OC.race_keep(M3, {"Engine": {"Stock": "X"}}, {"Engine": OWN_E}, list(OC.LEVELS))[0]["Engine"] == ["Stock", "Street", "Sport"],
          "1.16 kanaal zonder Race-attribuut krijgt geen Race")
    check(OC.race_keep(M3, {}, {"Engine": OWN_E}, list(OC.LEVELS))[0]["Engine"] == list(OC.LEVELS),
          "1.16 auto-xml onbekend: levels zoals gevraagd (installeren controleert opnieuw)")
    check(OC.race_keep(M3, cur, new, {"Engine": ["Stock", "Race"], "Exhaust": ["Race"]})[0]
          == {"Exhaust": ["Race"], "Engine": ["Stock"], "Intake": []}, "1.16 levels per kanaal (dict) worden gevolgd")
    check(OC.race_keep(M3, {"Engine": {"Stock": OWN_E, "Race": "G_V8_Mod_2_Eng"}}, {"Engine": OWN_E}, ["Race"])[0]["Engine"] == ["Race"],
          "1.16 andere bank (niet eigen, niet in mediapc) op Race: vervangen")

    raw = CUR
    out, changed = OC.apply_levels_bytes(raw, new, {"Exhaust": list(OC.LEVELS), "Engine": ["Stock", "Street", "Sport"]})
    txt = out.decode("utf-8-sig")
    check(out.startswith(b"\xef\xbb\xbf") and txt.count("\r\n") == raw.decode("utf-8-sig").count("\r\n"),
          "1.16 apply_levels: BOM en CRLF blijven")
    check(f'<Channel Name="Engine" Stock="{OWN_E}" Street="{OWN_E}" Sport="{OWN_E}" Race="{OWN_R}" />' in txt
          and f'<Channel Name="Exhaust" Stock="{M3}_Exh" Street="{M3}_Exh" Sport="{M3}_Exh" Race="{M3}_Exh" />' in txt
          and f'Name="Intake" Stock="{ORIG_I}"' in txt and 'Profile="TBO_I6_M"' in txt and 'Value="BF_I6_EU"' in txt,
          "1.16 apply_levels: alleen gekozen kanalen/levels, profielen en props ongemoeid")
    check(len(changed) == 4 and all(c[0] == "Exhaust" for c in changed), f"1.16 apply_levels: wijzigingen geteld ({changed})")
    t2, ch2 = OC.apply_levels('<Channel Name="Engine" Stock="A" />', {"Engine": "B"}, {"Engine": ["Stock", "Race"]})
    check(t2 == '<Channel Name="Engine" Stock="B" />' and ch2 == [("Engine", "Stock", "A", "B")],
          "1.16 apply_levels voegt geen ontbrekend level toe")
    nl, en = OC.kept_text([{"channel": "Engine", "bank": OWN_R, "level": "Race"}])
    check(nl == f"Eigen Race-bank blijft staan: Race van motor (Engine) blijft {OWN_R}." and OWN_R in en, "1.16 meldingstekst NL/EN")

    import core
    t = core.patch_car_levels(CUR.decode("utf-8-sig"), {"Engine": "NEW_Eng", "Exhaust": "NEW_Exh"},
                              {"levels": list(OC.LEVELS), "levels_by_channel": {"Engine": ["Stock", "Street", "Sport"]}})
    check(f'Sport="NEW_Eng" Race="{OWN_R}"' in t and 'Sport="NEW_Exh" Race="NEW_Exh"' in t,
          "1.16 fh6synth: build-xml per kanaal (Engine zonder Race, Exhaust alle levels)")

    # automatische audiomod: Race per kanaal (vroeger besliste alleen de uitlaat voor alle kanalen)
    banks = {f"Engine_{lv}": OWN_E for lv in ("Stock", "Street", "Sport")}
    banks.update({"Engine_Race": OWN_R, "Exhaust_Stock": ORIG_X, "Exhaust_Street": ORIG_X, "Exhaust_Sport": ORIG_X,
                  "Exhaust_Race": ORIG_XR, **{f"Intake_{lv}": ORIG_I for lv in OC.LEVELS}})
    parts = [{"name": OWN_E, "zip": {"mediapc": {}}}, {"name": OWN_R, "zip": {"mediapc": {}}},
             {"name": ORIG_X, "zip": {"media": {}}}, {"name": ORIG_XR, "zip": {"media": {}}}, {"name": ORIG_I, "zip": {"media": {}}}]
    lv, info = A.race_levels(banks, parts, "auto", M3)
    check(lv == list(OC.LEVELS) and info["by_channel"]["Engine"] == ["Stock", "Street", "Sport"]
          and "Race" in info["by_channel"]["Exhaust"] and info["race_kept"] and not info["explicit"],
          f"1.16 autoaudio M3: uitlaat krijgt Race, de eigen Race-motor blijft ({info['by_channel']})")
    check(f"Race van de motor houdt {OWN_R} (eigen Race-bank)" in info["nl"] and f"The engine keeps {OWN_R} on Race" in info["en"]
          and "alle uitlaten" in info["nl"], f"1.16 autoaudio meldt het per kanaal: {info['nl']} | {info['en']}")
    lv, info = A.race_levels(banks, parts, "yes", M3)
    check(all("Race" in v for v in info["by_channel"].values()) and not info["kept"] and info["explicit"],
          "1.16 autoaudio race 'ja': ook de eigen Race-motor (uitdrukkelijk)")
    lv, info = A.race_levels(banks, parts, "no", M3)
    check(lv == A.LEVELS and not any("Race" in v for v in info["by_channel"].values()), "1.16 autoaudio race 'nee': nergens Race")

    # bewaarde opnames: zelfde model-/tuningcontrole als bij zoeken, alleen voor YouTube
    ctx = A.car_context(["BMW"], "M3", "", "", "", 2021, 510, None)
    yt = {"kind": "youtube", "url": "https://www.youtube.com/watch?v=abcdefghijk"}
    check(A.saved_check({**yt, "title": "750HP BMW M3 G80 Competition launch"}, ctx)[0] == "weg",
          "1.16 bewaarde opname met 750 pk (fabriek 510): afgekeurd")
    check(A.saved_check({**yt, "title": "BMW M3 G80 decat exhaust sound"}, ctx)[0] == "aftermarket",
          "1.16 bewaarde opname met decat: alleen als reserve")
    check(A.saved_check({**yt, "title": "BMW M3 G80 Competition stock exhaust sound"}, ctx)[0] == "ok", "1.16 goede opname: ok")
    check(A.saved_check({"kind": "freesound", "title": "engine loop 750HP"}, ctx)[0] == "ok"
          and A.saved_check({"title": "eigen opname", "url": "u1"}, ctx)[0] == "ok",
          "1.16 eigen bestanden en Freesound: geen titelcontrole")


# ============================================================================== app
def write_wav(path, n=4800):
    path.parent.mkdir(parents=True, exist_ok=True)
    x = (np.sin(np.arange(n) * 0.05) * 8000).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(x.tobytes())


def app_part():
    for d in ("media/Audio/ModularCars", "media/Audio/EngineSynth", "mediapc/Audio/ModularCars", "mediapc/Audio/EngineSynth"):
        (GAME / d).mkdir(parents=True)
    (GAME / "forzahorizon6.exe").write_bytes(b"MZ")
    (GAME / "zipmanifest.user.xml").write_bytes(b"\xef\xbb\xbf<ZipFiles>\r\n</ZipFiles>\r\n")
    me, pe = GAME / "media/Audio/EngineSynth", GAME / "mediapc/Audio/EngineSynth"
    for n in (ORIG_X, ORIG_XR, ORIG_I, "G_I6TT_Euro_Street_7_Eng"):
        (me / f"{n}.zip").write_bytes(enc_zip(n))
        (me / f"{n}.xml").write_text('<EngineSynthParameters MinRPM="900" MaxRPM="7200" />')
    for n in (OWN_E, OWN_R):
        (pe / f"{n}.zip").write_bytes(plain_zip(n[:-4], "Eng"))
        (pe / f"{n}.xml").write_text('<EngineSynthParameters MinRPM="900" MaxRPM="7200" />')
    orig = car_xml(("G_I6TT_Euro_Street_7_Eng",) * 4, (ORIG_X, ORIG_X, ORIG_X, ORIG_XR), (ORIG_I,) * 4)
    (GAME / f"media/Audio/ModularCars/{M3}-Engine.xml").write_bytes(orig)
    (GAME / f"mediapc/Audio/ModularCars/{M3}-Engine.xml").write_bytes(CUR)   # met de eigen Race-motor

    from fastapi.testclient import TestClient
    import app as modlab
    c = TestClient(modlab.app)
    C = modlab.C
    assert c.post("/api/cars/scan").status_code == 200
    for _ in range(200):
        s = c.get("/api/cars/scan").json()
        if s["state"] != "running":
            break
        time.sleep(0.05)
    check(s["state"] == "done", f"autolijst gescand ({s})")

    C.owncopy_register_build([OWN_E, OWN_R, f"{M3}_Exh", f"{M3}_Int"], "eerder", M3)   # door ModLab gemaakt

    # --- hook voor de werkbank: plan op de huidige auto-xml
    new = {"Exhaust": f"{M3}_Exh", "Engine": f"{M3}_Eng", "Intake": f"{M3}_Int"}
    got = C.cars_level_plan(M3, f"{M3}-Engine.xml", new, list(OC.LEVELS), False)
    check(got and got["tree"] == "mediapc" and got["kept"] == [{"channel": "Engine", "bank": OWN_R, "level": "Race"}]
          and got["raw"] == CUR, f"1.16 cars_level_plan leest de huidige auto-xml (mediapc): {got and got['kept']}")

    # --- basis-export: de auto-xml is altijd vers (vroeger: kopie met dezelfde grootte hergebruikt)
    cache = TMP / "data" / "cars" / M3 / "orig" / f"{M3}-Engine.xml"
    cache.parent.mkdir(parents=True, exist_ok=True)
    stale = CUR.replace(OWN_R.encode(), (M3 + "S_Eng").encode())   # zelfde lengte, andere inhoud
    assert len(stale) == len(CUR) and stale != CUR
    cache.write_bytes(stale)
    exp = C.cars_export_for_base(M3, ORIG_X, None)
    check(Path(exp["car_xml"]).read_bytes() == CUR, "1.16 basis-export: auto-xml vers, niet de oude kopie met dezelfde grootte")

    # --- werkbank-build (CLI niet gestart): plan per kanaal in de config, auto-xml van nu in de build
    orig_run_cli = C.run_cli

    async def no_run(*a, **k):
        return None
    C.run_cli = no_run
    try:
        stale_asset = car_xml((OWN_E,) * 4, (ORIG_X,) * 4, (ORIG_I,) * 4)   # import van vóór de eigen Race-motor
        for role, name, data in (("car_xml", f"{M3}-Engine.xml", stale_asset),
                                 ("engine_xml", f"{ORIG_X}.xml", b'<EngineSynthParameters MinRPM="900" MaxRPM="7200" />')):
            r = c.post("/api/workbench/assets", data={"role": role, "vehicle": M3}, files={"file": (name, data, "text/xml")})
            assert r.status_code == 200, r.text
        rbid = "116116116116"
        banks = TMP / "data" / "audio-workbench" / "banks"
        rows = []
        for grp in ("Acc", "Dec"):
            for i, rpm in enumerate((1500, 3000, 4500, 6000), 1):
                nm = f"{grp}_{i:02d}_{grp}_{rpm}_ADPCM.wav"
                write_wav(banks / rbid / "audio" / nm)
                rows.append({"name": nm, "group": grp.lower(), "rpm": rpm, "kind": "loop"})
        (banks / rbid / "meta.json").write_text(json.dumps({"id": rbid, "name": f"{ORIG_X}", "cyl": 6, "vehicle": M3,
                                                            "rows": rows, "created": time.time()}))
        up = TMP / "data" / "uploads"
        write_wav(up / "a116.wav")
        write_wav(up / "d116.wav")
        src = {"Acc": {"path": str(up / "a116.wav"), "rpm_start": 1500, "rpm_end": 6000, "num_loops": 4},
               "Dec": {"path": str(up / "d116.wav"), "rpm_start": 6000, "rpm_end": 1500, "num_loops": 4}}
        body = {"name": M3, "own_copy": True, "reference_id": rbid, "vehicle": M3, "part": "Exh", "sources": src,
                "parts": [{"part": "Eng", "sources": src}, {"part": "Int", "sources": src}],
                "levels": list(OC.LEVELS)}
        r = c.post("/api/workbench/build", json=body)
        jid = r.json().get("id") if r.status_code == 200 else None
        cfg = json.loads((C.JOBS / jid / "cfg" / "config.json").read_text()) if jid else {}
        car = cfg.get("car") or {}
        check(r.status_code == 200 and car.get("levels_by_channel") == {"Exhaust": list(OC.LEVELS), "Engine": ["Stock", "Street", "Sport"],
                                                                        "Intake": list(OC.LEVELS)}
              and car.get("race_kept") == [{"channel": "Engine", "bank": OWN_R, "level": "Race"}] and not car.get("replace_own_race"),
              f"1.16 werkbank: Race per kanaal, eigen Race-motor blijft ({r.text[:200]} {car})")
        check(any("Eigen Race-bank blijft staan" in n for n in r.json().get("notes", [])), "1.16 werkbank: melding in de buildnotities")
        check((C.JOBS / jid / "cfg" / f"{M3}-Engine.xml").read_bytes() == CUR,
              "1.16 werkbank: de build gebruikt de auto-xml van nu, niet de oude import")
        r = c.post("/api/workbench/build", json={**body, "replace_own_race": True})
        car2 = json.loads((C.JOBS / r.json()["id"] / "cfg" / "config.json").read_text())["car"]
        check(all("Race" in v for v in car2["levels_by_channel"].values()) and car2["replace_own_race"] and not car2["race_kept"],
              "1.16 werkbank: 'ook eigen Race-bank vervangen' = Race overal")
        r = c.post("/api/workbench/build", json={**body, "name": "G_I6TT_ModLab116_Race_1", "own_copy": False, "levels": ["Race"]})
        car3 = json.loads((C.JOBS / r.json()["id"] / "cfg" / "config.json").read_text())["car"] if r.status_code == 200 else {}
        check(car3.get("levels_by_channel", {}).get("Engine") == ["Race"] and car3.get("replace_own_race"),
              f"1.16 werkbank: alleen Race aangevinkt = uitdrukkelijk gekozen ({r.text[:160]})")
        # herbouwen: zelfde keuze, opnieuw op de auto-xml van nu (de oude build-xml had nog geen eigen Race-motor)
        (C.JOBS / jid / "cfg" / f"{M3}-Engine.xml").write_bytes(stale_asset)
        cj = json.loads((C.JOBS / jid / "cfg" / "config.json").read_text())
        cj["car"].pop("levels_by_channel")
        cj["car"].pop("race_kept")
        (C.JOBS / jid / "cfg" / "config.json").write_text(json.dumps(cj))
        r = c.post("/api/workbench/rebuild", json={"job_id": jid, "peak_db": -2})
        nj = r.json().get("id") if r.status_code == 200 else None
        rc = json.loads((C.JOBS / nj / "cfg" / "config.json").read_text())["car"] if nj else {}
        check(rc.get("levels_by_channel", {}).get("Engine") == ["Stock", "Street", "Sport"]
              and (C.JOBS / nj / "cfg" / f"{M3}-Engine.xml").read_bytes() == CUR
              and "Eigen Race-bank blijft staan" in (C.JOBS / nj / "log.txt").read_text(),
              f"1.16 herbouwen: plan en auto-xml opnieuw van nu ({r.text[:160]})")
    finally:
        C.run_cli = orig_run_cli

    # --- installeren: een (oude) build met alle 4 levels; de build-xml is van vóór de eigen Race-motor
    def fake_job(jid, name, parts, car):
        jc = C.JOBS / jid / "cfg"
        es = jc / "out" / "mediapc" / "Audio" / "EngineSynth"
        es.mkdir(parents=True)
        for p_ in parts:
            (es / f"{name}_{p_}.zip").write_bytes(plain_zip(name, p_))
            (es / f"{name}_{p_}.xml").write_text("<EngineSynthParameters/>")
        mc = jc / "out" / "mediapc" / "Audio" / "ModularCars"
        mc.mkdir(parents=True)
        (mc / f"{M3}-Engine.xml").write_bytes(car_xml((f"{name}_Eng",) * 4, (f"{name}_Exh",) * 4, (f"{name}_Int",) * 4,
                                                      bf="BF_OUD", turbo="TBO_OUD"))
        (jc / "config.json").write_text(json.dumps({"name": name, "channels": {p_: {} for p_ in parts}, "vehicle": M3,
                                                    "own_copy": True, "car": car}))
    fake_job("aaaa11161116", M3, ["Exh", "Eng", "Int"], {"engine_xml": f"{M3}-Engine.xml", "levels": list(OC.LEVELS)})
    d = c.post("/api/game/install", json={"job_id": "aaaa11161116", "dry_run": True, "manifest": False}).json()
    eff = d["effect"]
    check(eff["race_kept"] == [{"channel": "Engine", "bank": OWN_R, "level": "Race"}] and eff["merged"]
          and eff["levels_by_channel"]["Engine"] == ["Stock", "Street", "Sport"] and eff["levels"] == list(OC.LEVELS),
          f"1.16 proefrun: eigen Race-motor blijft ({eff.get('race_kept')})")
    check("motor (Engine) -> BMW_M3_21_Eng op levels Stock, Street, Sport" in eff["text"]
          and "uitlaat (Exhaust) -> BMW_M3_21_Exh op alle 4 levels" in eff["text"]
          and f"Race van motor (Engine) blijft {OWN_R}" in eff["text"] and "huidige auto-xml van de game (mediapc)" in eff["text"]
          and "engine -> BMW_M3_21_Eng on levels Stock, Street, Sport" in eff["text_en"],
          f"1.16 proefrun: uitleg per kanaal NL/EN: {eff['text']}")
    row = next(f for f in d["files"] if f["rel"].endswith(f"{M3}-Engine.xml"))
    check("alleen de levels van deze build" in row["note"] and "only this build's levels" in row["note_en"]
          and "data" not in row and "local" not in row, f"1.16 proefrun: bestandsregel van de auto-xml ({row})")
    r = c.post("/api/game/install", json={"job_id": "aaaa11161116", "dry_run": False, "manifest": False})
    check(r.status_code == 200, f"installeren ({r.text[:200]})")
    gx = (GAME / f"mediapc/Audio/ModularCars/{M3}-Engine.xml").read_bytes()
    t = gx.decode("utf-8-sig")
    check(f'<Channel Name="Engine" Stock="{OWN_E}" Street="{OWN_E}" Sport="{OWN_E}" Race="{OWN_R}" />' in t,
          "1.16 na installeren: de eigen Race-motor BMW_M3_21R_Eng staat er nog")
    check(f'Name="Exhaust" Stock="{M3}_Exh" Street="{M3}_Exh" Sport="{M3}_Exh" Race="{M3}_Exh"' in t
          and f'Name="Intake" Stock="{M3}_Int"' in t and f'Race="{M3}_Int"' in t,
          "1.16 na installeren: uitlaat en inlaat (origineel gamegeluid) wel op alle levels")
    check(b"BF_OUD" not in gx and b"TBO_OUD" not in gx and b"BF_I6_EU" in gx and gx.startswith(b"\xef\xbb\xbf")
          and b"\r\n" in gx, "1.16 de oude build-xml zette niets terug (props, profielen, BOM, CRLF van nu)")
    idx = json.loads((TMP / "data" / "cars" / "index.json").read_text())
    m3 = next(x for x in idx["cars"] if x["code"] == M3)
    check(m3["Engine_Race"] == OWN_R and m3["Exhaust_Race"] == f"{M3}_Exh", "1.16 autolijst bijgewerkt")
    check(c.post("/api/game/restore", json={"id": r.json()["backup"]}).status_code == 200
          and (GAME / f"mediapc/Audio/ModularCars/{M3}-Engine.xml").read_bytes() == CUR, "terugzetten: auto-xml weer zoals ervoor")

    # uitdrukkelijk bij installeren
    r = c.post("/api/game/install", json={"job_id": "aaaa11161116", "dry_run": False, "manifest": False,
                                          "replace_own_race": True})
    t = (GAME / f"mediapc/Audio/ModularCars/{M3}-Engine.xml").read_bytes().decode("utf-8-sig")
    check(r.status_code == 200 and f'Sport="{OWN_E}" Race="{OWN_E}"' in t and r.json()["effect"]["replace_own_race"],
          "1.16 'ook eigen Race-bank vervangen' bij installeren: Race krijgt de nieuwe motor")
    c.post("/api/game/restore", json={"id": r.json()["backup"]})
    # de build koos het zelf (race 'ja' of het vinkje bij bouwen)
    fake_job("aaaa11162222", M3, ["Eng"], {"engine_xml": f"{M3}-Engine.xml", "levels": list(OC.LEVELS),
                                          "replace_own_race": True})
    eff = c.post("/api/game/install", json={"job_id": "aaaa11162222", "dry_run": True, "manifest": False}).json()["effect"]
    check(not eff["race_kept"] and eff["levels"] == list(OC.LEVELS), "1.16 build met replace_own_race: Race wel vervangen")
    # alleen Race en die blijft: duidelijke uitleg, niets aan de auto-xml
    fake_job("aaaa11163333", "G_I6TT_ModLab116_Race_1", ["Eng"], {"engine_xml": f"{M3}-Engine.xml", "levels": ["Race"],
                                                                  "levels_by_channel": {"Engine": ["Race"]}})
    d = c.post("/api/game/install", json={"job_id": "aaaa11163333", "dry_run": True, "manifest": False}).json()
    check(d["effect"] and "geen enkel level krijgt deze build" in d["effect"]["text"] and OWN_R in d["effect"]["text"],
          f"1.16 build die alleen een eigen Race-bank zou vervangen: uitleg ({d['effect'] and d['effect']['text'][:120]})")

    html = (ROOT / "ui" / "fh6-audio.html").read_text()
    check(all(k in html for k in ('id="replaceOwnRace"', "replace_own_race:$('replaceOwnRace').checked", 'id="instRace"',
                                  "replace_own_race:rr", "tl(eff.text,eff.text_en)", "tl(f.note,f.note_en)",
                                  'data-sv="research:', "research:act==='research'", "research:'automatische audiomod (opnieuw gezocht)'")),
          "pagina FH6 Audio: vinkjes, EN-uitleg, knop 'Opnieuw zoeken + herbouwen'")
    check("replaceOwnRace" not in html.split("SESS_FIELDS=")[1].split("]")[0], "vinkje 'eigen Race-bank vervangen' wordt niet onthouden")
    en = (ROOT / "ui" / "i18n-en.js").read_text()
    check(all(k in en for k in ('"ook eigen Race-bank vervangen"', '"Opnieuw zoeken + herbouwen"', '"Herbouwen met huidige versie"')),
          "vertalingen van de nieuwe teksten")
    aa = (ROOT / "ui" / "fh6-autoaudio.html").read_text()
    check(all(k in aa for k in ("fromR:", "resB:", "svRej:", "j.saved_rejected", "research:true", "eigen Race-bank")),
          "pagina automatische audiomod: opnieuw zoeken, afgekeurde bewaarde opnames, Race-uitleg")


def main():
    pure()
    app_part()
    print()
    if fails:
        print(f"FOUT: {len(fails)} controle(s) mislukt")
        for f in fails:
            print("  -", f)
        sys.exit(1)
    print("ALLES OK")


if __name__ == "__main__":
    main()
