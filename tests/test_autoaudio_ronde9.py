"""Tests voor ronde 9 van de automatische audiomod (core-punten), zonder Docker, game of internet:

    python tests/test_autoaudio_ronde9.py

1.1   andere uitvoering of motor in de titel (R34 GT-T/RB25 bij een GT-R, WRX bij een STI, EcoBoost bij een
      Mustang GT ...) zwaar afgestraft; AI-oordeel 'zelfde motor: nee' telt; melding als er niets beters was
1.2   aftermarket-uitlaat alleen als laatste redmiddel bij 'origineel' (ook bij de cold start), altijd gemeld in
      resultaat en samenvatting; bij 'rauw/luid' gewoon toegelaten
1.3   doel = MaxRPM van de game-bank (of de begrenzer volgens de AI als die lager ligt), 'Acc tot X van Y rpm'
1.12C hoog bereik vergelijkt de BRUIKBARE cycli (usable hi) met het doel, niet het rpm-einde van het knipsel
1.12D gas los aanvullen ('downshift' / 'lift off overrun') als Dec te weinig toerental dekt
1.5   idle eerst uit het stuk direct na de startpiek van de cold start-video; idle-toerental instelbaar
1.10  Race-uitlaat automatisch mee als die bank niet leesbaar is (alleen het originele gamegeluid) of gelijk aan Stock
1.13  modelcheck: ander model (Testarossa/488 Pista bij een F40) en getunede opnames (927 pk) nooit, ook niet bij
      cold start en aanvullen; andere generatie (GR Supra A90 bij een A80), verwant model of mogelijk getuned alleen
      als fallback, met melding in de samenvatting
Herbouwen met huidige versie: build krijgt rebuilt_from (versie onder de oorspronkelijke build)
Echte app: engine_start op een synthetische koude start, /api/cars/{code}/engine-rpm en best-idle-loop met
after_start.
1.9   lange opnames stuksgewijs: met kleine blokken bit voor bit dezelfde curve, score, praatvensters, kwaliteit en
      ingelezen audio als in één keer; de helpers zijn gelijk aan resample_poly/sosfiltfilt/uniform_filter1d
1.11  turbo-, compressor- en transmissieprofiel per auto (Geluid per auto) en een link vanuit het resultaat
1.14  ruis per toerentalbereik (alleen een ruisige bovenkant, zoals wind boven ~5000 rpm in een onboard-video) wordt
      weggeknipt en het hoge bereik aangevuld; idle-kandidaten en -loops zonder spraak eerst, anders de stilste met
      melding; gas los met te weinig cycli zoekt verder (ook 'revving'); idle-rpm op de halve schaal rechtgezet;
      al opgehaalde video's niet opnieuw downloaden. Ook op de echte app (synthetische trek met wind, idle met stem).
"""
import json
import os
import shutil
import sys
import tempfile
import time
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="modlab_r9_"))
os.environ["MODLAB_DATA"] = str(TMP / "data")
os.environ["MODLAB_TOOL"] = str(ROOT / "vendor" / "fh6synth")
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from plugins import fh6_autoaudio as A  # noqa: E402

SR = 48000
fails = []


def check(cond, msg):
    print(("OK   " if cond else "FOUT ") + msg)
    if not cond:
        fails.append(msg)


# ====================================================================== losse functies
def pure():
    T = A.trim_context
    sky = T("Nissan Skyline GTR 1999", "Nissan Skyline GT-R R34", "", "RB26DETT")
    check(sky and sky["target"][0] == "GT-R" and "RB26DETT" in sky["label"], f"1.1 Skyline GT-R herkend: {sky and sky['label']}")
    for t in ("Nissan Skyline R34 GT-T RB25 exhaust sound", "Skyline R34 GTT acceleration", "Skyline ER34 sound",
              "Skyline R34 25GT turbo"):
        p, why = A.trim_conflict(t, sky)
        check(p == 6.0 and "GT-T" in why, f"1.1 '{t}' = andere motor bij een GT-R ({p}, {why})")
    check(A.trim_conflict("Nissan Skyline GT-R R34 stock exhaust", sky) == (0.0, None)
          and A.trim_conflict("R34 sound", sky) == (0.0, None), "1.1 GT-R of niets gezegd: geen straf")
    sti = T("Subaru Impreza WRX STI 2004")
    check(A.trim_conflict("Subaru WRX 2015 exhaust", sti)[0] == 6.0
          and A.trim_conflict("Subaru WRX STI EJ257 sound", sti)[0] == 0, "1.1 WRX bij een STI afgestraft, STI niet")
    gt = T("Ford Mustang GT 2018")
    check(gt and gt["target"][0] == "GT", "1.1 Mustang GT herkend, ook met jaartal erachter")
    check(all(A.trim_conflict(t, gt)[0] == 6.0 for t in ("Ford Mustang EcoBoost exhaust", "Mustang Dark Horse sound",
                                                           "Mustang GT350 Voodoo", "Mustang GT 350 flat plane"))
          and A.trim_conflict("Mustang GT 5.0 stock exhaust", gt)[0] == 0, "1.1 EcoBoost/Dark Horse/GT350 bij een GT")
    sup = T("Toyota Supra RZHE 1998", "", "", "2JZ-GTE")
    check(A.trim_conflict("Toyota Supra 2JZ-GE NA exhaust", sup)[0] == 6.0
          and A.trim_conflict("Supra MK4 2JZ-GTE stock", sup)[0] == 0, "1.1 Supra: 2JZ-GE bij een 2JZ-GTE")
    hur = T("Lamborghini Huracan LP 6104 2014")
    check(A.trim_conflict("Huracan Performante exhaust", hur)[0] == 2.5
          and A.trim_conflict("Huracan EVO sound", hur)[0] == 0, "1.1 Huracán Performante: zelfde V10, lichte straf")
    mcl = T("McLaren 570S Coupe 2016")
    check(A.trim_conflict("McLaren 600LT exhaust", mcl)[0] == 2.5 and A.trim_conflict("McLaren 720S exhaust", mcl)[0] == 6,
          "1.1 McLaren 570S: 600LT licht (zelfde motor), 720S zwaar")
    hel = T("Dodge Challenger SRT Hellcat 2015")
    check(A.trim_conflict("Challenger Scat Pack 392 exhaust", hel)[0] == 6 and A.trim_conflict("Challenger R/T 5.7", hel)[0] == 6,
          "1.1 Hellcat: Scat Pack en R/T afgestraft")
    vet = T("Chevrolet Corvette Stingray 2020")
    check(A.trim_conflict("Corvette C8 Z06 exhaust", vet)[0] == 6, "1.1 Corvette Stingray: Z06 afgestraft")
    p9 = T("Porsche 911 GT3 2018")
    check(A.trim_conflict("Porsche 911 Turbo S exhaust", p9)[0] == 6 and A.trim_conflict("Porsche 911 Carrera S", p9)[0] == 6
          and A.trim_conflict("Porsche Carrera GT sound", p9)[0] == 0, "1.1 911 GT3: Turbo/Carrera afgestraft, Carrera GT niet")
    van = T("Aston Martin Vantage 2019")
    check(van["target"][0] == "V8" and A.trim_conflict("Aston Martin V12 Vantage S exhaust", van)[0] == 6,
          "1.1 Vantage zonder uitvoering = V8; V12 Vantage afgestraft")
    amg = T("Mercedes AMG GT 2015")
    check(amg and A.trim_conflict("AMG GT 63 S exhaust", amg)[0] == 6 and A.trim_conflict("AMG GT 2016 exhaust", amg)[0] == 0,
          "1.1 AMG GT (V8): GT 63 afgestraft, jaartal niet")
    z = T("Nissan 350Z 2003", "", "", "VQ35DE")
    check(A.trim_conflict("Nissan 370Z VQ37VHR exhaust", z)[0] == 6 and A.trim_conflict("350Z VQ35DE stock", z)[0] == 0,
          "1.1 motorcode van dezelfde reeks: VQ37 bij een VQ35")
    check(T("Volvo 240 1990") is None, "1.1 onbekende auto: geen controle")
    from plugins.fh6_cars import MAKES
    check(A.car_name("DOD_ChallengerSRTHellcat_15", MAKES)[1] == "Dodge Challenger SRT Hellcat 2015"
          and A.car_name("MER_AMGGTR_17", MAKES)[1] == "Mercedes AMG GTR 2017"
          and A.car_name("TOY_SupraRZHE_98", MAKES)[1] == "Toyota Supra RZHE 1998", "autocode: SRTHellcat/AMGGTR gesplitst, RZHE niet")
    check(A.simplify_name(A.car_name("MER_AMGGT_15", MAKES)[1]) == "Mercedes AMG GT 2015", "AMG GT blijft in de zoeknaam")

    # 1.13 modelcheck
    f40 = A.car_context(["ferrari"], "Ferrari F40 1987", year=1987)
    C_ = A.title_check
    check([ln["label"] for ln in f40["lines"]] == ["F40"], "1.13 modellijn uit de autonaam: F40")
    check(C_("Ferrari Testarossa exhaust sound acceleration", f40)[:2] == ("weg", "ander model (geen F40 in de titel)")
          and C_("Ferrari 488 Pista dyno pull", f40)[0] == "weg", "1.13 Testarossa en 488 Pista bij een F40: weg")
    check(C_("Ferrari F40 stock exhaust sound", f40)[0] == "ok" and C_("FERRARI F-40 onboard", f40)[0] == "ok",
          "1.13 F40 (ook als F-40) ok")
    check(C_("927 HP Ferrari F40 on the Autobahn", f40)[:2] == ("variant", "mogelijk getuned (927 pk in de titel)")
          and C_("Ferrari F40 478hp stock", f40)[0] == "ok", "1.13 pk zonder fabriekswaarde: mogelijk getuned (fallback)")
    f40hp = A.car_context(["ferrari"], "Ferrari F40 1987", year=1987, stock_hp=478)
    check(C_("927 HP Ferrari F40 on the Autobahn", f40hp)[:2] == ("weg", "getuned (927 pk, fabriek ~478 pk)")
          and C_("Ferrari F40 478 hp", f40hp)[0] == "ok", "1.13 pk ver boven de fabriekswaarde: getuned = weg")
    check(C_("Ferrari F40 stage 2 tuned", f40)[0] == "weg" and C_("Toyota Supra 2JZ swap", f40)[0] == "weg",
          "1.13 tuningwoorden en ander model")
    check(C_("Ferrari F40 stage 2", A.car_context(["ferrari"], "Ferrari F40 1987", wish="getuned"))[0] == "ok",
          "1.13 wens 'getuned': getunede opnames mogen")
    sup = A.car_context(["toyota"], "Toyota Supra RZHE 1998", year=1998)
    check(sup["gens"] == {"A80 (MK4)"}, f"1.13 generatie uit het bouwjaar: {sup['gens']}")
    v = C_("Toyota GR Supra exhaust sound", sup)
    check(v[0] == "variant" and v[1] == "A90 (MK5) i.p.v. A80 (MK4)" and v[3] == 6, "1.13 GR Supra (B58) bij een A80: zware variant")
    check(C_("Toyota Supra MK4 2JZ-GTE stock", sup)[0] == "ok" and C_("Toyota Supra exhaust", sup)[0] == "ok",
          "1.13 MK4 of geen generatie genoemd: ok")
    sky = A.car_context(["nissan"], "Nissan Skyline GTR 1999", "Nissan Skyline GT-R R34", "", "RB26DETT", 1999)
    check(C_("Nissan GT-R R34 V-Spec exhaust", sky)[0] == "ok" and C_("Nissan Skyline R33 GT-R stock", sky)[3] == 3
          and C_("Nissan GT-R R35 exhaust", sky)[3] == 6 and C_("Nissan 350Z exhaust", sky)[0] == "weg",
          "1.13 Skyline R34: R33 licht (RB), R35 zwaar (VR38), 350Z weg")
    hel = A.car_context(["dodge"], "Dodge Challenger SRT Hellcat 2015", year=2015)
    check(C_("Dodge Charger Hellcat exhaust", hel)[:2] == ("variant", "verwant model (Charger)")
          and C_("Dodge Hellcat Redeye cold start", hel)[0] == "ok" and C_("Dodge Viper sound", hel)[0] == "weg",
          "1.13 Challenger: Charger = verwant (fallback), Viper weg")
    fgt = A.car_context(["ford"], "Ford GT 2017", year=2017)
    check([ln["label"] for ln in fgt["lines"]] == ["Ford GT"] and C_("2017 Ford GT exhaust", fgt)[0] == "ok"
          and C_("Ford Mustang GT exhaust", fgt)[0] == "weg", "1.13 Ford GT: Mustang GT is een ander model")
    hur = A.car_context(["lamborghini"], "Lamborghini Huracan LP 6104 2014", year=2014)
    check(C_("Lamborghini Huracán LP610-4 exhaust", hur)[0] == "ok" and C_("Lamborghini Aventador", hur)[0] == "weg"
          and C_("Huracan Akrapovic", hur)[0] == "aftermarket" and C_("Huracan Akrapovic", hur, stock=False)[0] == "ok",
          "1.13 Huracán met accent, Aventador weg, aftermarket apart")
    p9 = A.car_context(["porsche"], "Porsche 911 GT3 RS 2019", year=2019)
    check(p9["gens"] == {"991", "992"} and C_("Porsche 911 GT3 RS 992", p9)[0] == "ok"
          and C_("Porsche 911 GT3 RS 997", p9)[3] == 6, "1.13 911 uit 2019: 991/992 (zelfde motor) ok, 997 zwaar")
    check(A.car_context(["nissan"], "Nissan Skyline GTR 1993", year=1993)["gens"] == {"R32", "R33"},
          "1.13 overlappende generaties met dezelfde motor: beide goed")
    check(A.classify({}, ("weg", "x", "y", 10.0)) == {"check": "weg", "penalty": 10.0, "reject": "x", "reject_en": "y"},
          "1.13 oordeel in een zoekresultaat")

    # 1.2 aftermarket
    check(A.aftermarket_hits("Huracan Akrapovic exhaust") == ["akrapovic"]
          and A.aftermarket_hits("R34 HKS straight pipe") == ["hks", "straight pipe"], "1.2 aftermarket-woorden gevonden")
    check(A.aftermarket_hits("Opel Corsa sound") == [] and A.aftermarket_hits("stock exhaust pipe sound") == []
          and A.aftermarket_hits("Mustang GT Corsa exhaust") == ["corsa exhaust"], "1.2 'corsa' en 'pipe' alleen niet")
    check(A.stock_wanted("") and A.stock_wanted("origineel") and not A.stock_wanted("rauw")
          and not A.stock_wanted("luid") and not A.stock_wanted("aftermarket graag"), "1.2 origineel = standaard")
    t = {"title": "Lamborghini Huracan Akrapovic exhaust sound acceleration", "dur": 300}
    s0 = A.title_score({**t, "title": "Lamborghini Huracan stock exhaust sound acceleration"}, ["lamborghini"])
    check(A.title_score(t, ["lamborghini"]) < 3 <= A.title_score(t, ["lamborghini"], "rauw") == s0,
          "1.2 aftermarket onder 3 bij origineel, gewoon bij rauw")

    # 1.3 / 1.12C hoog bereik
    acc = {"rpm_start": 1500, "rpm_end": 6627, "usable_info": {"lo": 1800, "hi": 5902}}
    check(A.usable_span(acc) == (1800.0, 5902.0) and A.usable_span({"rpm_start": 4215, "rpm_end": 3075}) == (3075.0, 4215.0),
          "1.12C bereik = bruikbare cycli (of de curve zonder die info)")
    check(A.fill_gain(5902, None) == A.HIGH_GAP and A.fill_gain(5902, 6200) == 150 and A.fill_gain(4000, 6500) == A.HIGH_GAP,
          "1.12C aanvulstuk: helft van wat ontbreekt (150-400 rpm)")
    dyno = {"path": "d", "start": 80.0, "end": 85.0, "rpm_start": 2600, "rpm_end": 6650, "usable": 40,
            "usable_info": {"lo": 2700, "hi": 6150}}
    shorty = dict(dyno, path="e", rpm_start=5000, usable_info={"lo": 5000, "hi": 6300})
    check(A.high_fill_pick([dyno, shorty], 5902, target=6200) == [dyno], "1.12C Hellcat 5902 van 6200: lange trek tot 6150 erbij")
    check(A.high_fill_pick([dyno], 5902) == [], "zonder doel: 400 rpm hoger nodig (oude regel)")
    check(A.high_fill_pick([dict(dyno, rpm_end=7400, usable_info={})], 5902) != [], "zonder usable-info: rpm-einde telt")

    # 1.12D gas los
    dec = {"path": "a", "start": 20.0, "end": 22.0, "rpm_start": 4215, "rpm_end": 3075, "usable": 32,
           "usable_info": {"lo": 3075, "hi": 4215}}
    check(A.dec_needs_fill([dec], 6200)
          and not A.dec_needs_fill([dict(dec, usable=70, usable_info={"lo": 2000, "hi": 5600})], 6200)
          and A.dec_needs_fill([dict(dec, usable=70, usable_info={"lo": 2000, "hi": 4800})], 6200), "1.12D te smal of te laag = aanvullen")
    down = {"path": "b", "start": 30.0, "end": 36.0, "rpm_start": 6000, "rpm_end": 2000, "usable": 40,
            "usable_info": {"lo": 2100, "hi": 5800}}
    few = dict(down, path="c", usable=3)
    same = dict(down, path="f", usable_info={"lo": 3100, "hi": 4300})
    check(A.dec_fill_pick([few, same, down], [dec]) == [down], "1.12D aanvulstuk: genoeg cycli en echt meer bereik")
    check(A.dec_cover([dec, down]) == (2100.0, 5800.0), "1.12D samen gedekt bereik")

    # 1.10 race
    parts = [{"name": "R", "zip": {"media": {}}}, {"name": "RP", "zip": {"mediapc": {}}}]
    lv, info = A.race_levels({"Exhaust_Stock": "S", "Exhaust_Race": "R"}, parts, "auto")
    check(lv == ["Stock", "Street", "Sport", "Race"] and not info["race_kept"], "1.10 racebank alleen in media: Race mee")
    lv, info = A.race_levels({"Exhaust_Stock": "S", "Exhaust_Race": "RP"}, parts, "auto")
    check(lv == ["Stock", "Street", "Sport"] and info["race_kept"] and "RST" in info["nl"], "1.10 leesbare racebank (RST) blijft")
    lv, _ = A.race_levels({"Exhaust_Stock": "S", "Exhaust_Race": "RP"}, parts, "yes")
    lv2, info2 = A.race_levels({"Exhaust_Stock": "S", "Exhaust_Race": "R"}, parts, "no")
    check("Race" in lv and "Race" not in lv2 and "geen Race-uitlaat" in info2["nl"] and "Race exhaust" in info2["en"],
          "1.10 ja/nee volgt de keuze, uitleg welke upgrade je kiest")
    lv, info = A.race_levels({"Exhaust_Stock": "S", "Exhaust_Race": "S"}, [], "auto")
    check("Race" in lv, "1.10 Race = zelfde bank als Stock: mee")
    lv, info = A.race_levels({"Exhaust_Stock": "S"}, [], "auto")
    check(lv == A.LEVELS and not info["race_kept"] and info["race"] is None, "1.10 geen Race-uitlaat: niets te melden")

    # 1.3 bereiknotitie, waarschuwingen in de samenvatting
    n = A.range_note(5860, 6500, "bank")
    check(n["short"] and n["nl"].startswith("Acc tot 5860 van ~6500 rpm (MaxRPM van de game-bank)") and "hoger afgespeeld" in n["nl"]
          and n["en"].startswith("Acc up to 5860 of ~6500 rpm"), f"1.3 'Acc tot 5860 van ~6500': {n['nl']}")
    check(not A.range_note(6400, 6500, "ai")["short"] and "begrenzer volgens de AI" in A.range_note(6400, 6500, "ai")["nl"]
          and A.range_note(None, 6500, "bank") is None and A.range_note(6000, None, None)["target"] is None,
          "1.3 dichtbij genoeg / bron AI / zonder doel")
    w = [{"nl": "aftermarket-uitlaat X", "en": "aftermarket exhaust X"}]
    s = A.with_warnings({"nl": "Klaar.", "en": "Done."}, w)
    check(s["nl"] == "Klaar. Let op: aftermarket-uitlaat X" and s["en"] == "Done. Note: aftermarket exhaust X"
          and A.with_warnings(s, w) == s, "1.2 waarschuwing in de samenvatting (één keer)")
    f = {"car": "X", "acc_title": "t", "granules": {}, "warnings": w, "range": n,
         "levels": {"nl": "Eigen geluid op alle uitlaten.", "en": "Own sound on every exhaust."},
         "dec_fill": {"added": [{}]}}
    ts = A.template_summary(f)
    check("Let op: aftermarket" in ts["nl"] and "Gas los aangevuld met 1" in ts["nl"] and "~6500" in ts["nl"]
          and "alle uitlaten" in ts["nl"] and "Lift-off filled" in ts["en"], "sjabloon: aanvulling, bereik, uitlaten, waarschuwing")


# ====================================================================== nep-app voor de hele taak
def car(code, exh, race=None, race_tree="media", eng=None):
    c = {"code": code, "fuel": "G", "Exhaust_Stock": exh, "Exhaust_Street": exh, "Exhaust_Sport": exh,
         "Engine_Stock": eng or exh.replace("_Exh", "_Eng"), "Intake_Stock": exh.replace("_Exh", "_Int"),
         "parts": [{"name": exh, "channels": ["Exhaust"], "levels": ["Stock", "Street", "Sport"], "zip": {"media": {}}}]}
    if race:
        c["Exhaust_Race"] = race
        if race != exh:
            c["parts"].append({"name": race, "channels": ["Exhaust"], "levels": ["Race"], "zip": {race_tree: {}}})
    return c


CARS = {c["code"]: c for c in (
    car("NIS_SkylineGTR_99", "G_I6TT_Asian_Street_3_Exh", "G_I6RST_NIS_RB26_Race_1_Exh", "mediapc"),
    car("DOD_ChallengerSRTHellcat_15", "G_V8SC_American_Street_2_Exh", "G_V8SC_DOD_Hellcat_Race_1_Exh", "media"),
    car("FOR_MustangGT_18", "G_V8NM_American_Street_4_Exh", "G_V8NM_American_Street_4_Exh"),
    car("LAM_HuracanLP6104_14", "G_V10NM_Euro_Street_1_Exh"),
    car("FER_F40_87", "G_V8TT_Euro_Street_5_Exh"),
    car("TOY_SupraRZHE_98", "G_I6TT_Asian_Street_2_Exh"),
)}
# 1.11: huidige knal-/blow-off-/compressorprofielen van de auto (zoals /api/cars/{code} ze geeft)
CARS["DOD_ChallengerSRTHellcat_15"].update(props={"Backfire": "BF_V8_US", "TurboBOV": "BOV_Generic", "GearCrack": "Manual"},
                                           profiles={"SuperDSC": "DSC_V8_Hellcat"})


def roles(acc=10.0, dec=20.0, idle=1.0, acc_alts=(), dec_alts=()):
    r = {}
    if acc is not None:
        r["Acc"] = {"score": 60, "start": acc, "end": acc + 3, "usable": {"n": 30},
                    "alts": [{"score": 40, "start": a, "end": a + 3, "usable": {"n": 20}} for a in acc_alts]}
    if dec is not None:
        r["Dec"] = {"score": 55, "start": dec, "end": dec + 2, "usable": {"n": 32},
                    "alts": [{"score": 40, "start": a, "end": a + 2, "usable": {"n": 20}} for a in dec_alts]}
    if idle is not None:
        r["Idle"] = {"score": 70, "start": idle, "end": idle + 5, "rpm": 800, "alts": []}
    return {"summary": "Acc 60 · Dec 55", "roles": r}


VIDS = {}


def vid(i, title, res=None, dur=400, regions=None, idle=None):
    i = (i + "_" * 11)[:11]
    VIDS[i] = {"meta": {"id": i, "title": title, "channel": "kanaal", "dur": dur}, "res": res or roles(),
               "regions": regions or {}, "idle": idle}
    return i


ACC_HELL = {"rpm_start": 1500, "rpm_end": 6627, "usable": {"n": 30, "lo": 1800, "hi": 5902}}
DEC_HELL = {"rpm_start": 4215, "rpm_end": 3075, "usable": {"n": 32, "lo": 3075, "hi": 4215}}
GTR = vid("gtr", "Nissan Skyline GT-R R34 stock exhaust sound acceleration onboard")
GTT = vid("gtt", "Nissan Skyline R34 GT-T RB25DET stock exhaust sound acceleration onboard")
HKS = vid("hks", "Nissan Skyline GT-R R34 HKS exhaust sound acceleration onboard")
R34 = vid("r34", "Nissan Skyline R34 exhaust sound acceleration onboard")
HCAT = vid("hcat", "Dodge Challenger SRT Hellcat stock exhaust sound acceleration",
           regions={10.0: ACC_HELL, 20.0: DEC_HELL})
HCAT_HI = vid("hcathi", "Dodge Challenger SRT Hellcat stock exhaust sound acceleration",
              regions={10.0: dict(ACC_HELL, usable={"n": 30, "lo": 1800, "hi": 6100}),
                       20.0: dict(DEC_HELL, rpm_start=5600, rpm_end=2000, usable={"n": 70, "lo": 2000, "hi": 5600})})
HDYN = vid("hdyn", "Dodge Challenger SRT Hellcat stock dyno pull", res=roles(acc=80.0, dec=None, idle=None),
           regions={80.0: {"rpm_start": 2600, "rpm_end": 6650, "usable": {"n": 40, "lo": 2700, "hi": 6150}}})
HDWN = vid("hdwn", "Dodge Challenger SRT Hellcat downshift sound", res=roles(acc=None, dec=30.0, idle=None),
           regions={30.0: {"rpm_start": 6000, "rpm_end": 2000, "usable": {"n": 40, "lo": 2100, "hi": 5800}}})
MUS = vid("mus", "Ford Mustang GT stock exhaust sound acceleration")
MCSP = vid("mcsp", "Ford Mustang GT cold start straight pipe", dur=90)
MCST = vid("mcst", "Ford Mustang GT stock cold start", dur=90, idle={"after": {"start": 6.3, "end": 12.3, "rpm_median": 1250},
                                                                       "normal": {"start": 60.0, "end": 66.0, "rpm_median": 800}})
HUR_AK = vid("hurak", "Lamborghini Huracan Akrapovic exhaust sound acceleration")
HUR_PERF = vid("hurperf", "Lamborghini Huracan Performante stock exhaust sound acceleration")
HUR = vid("hur", "Lamborghini Huracan stock exhaust sound acceleration")
TROS = vid("tros", "Ferrari Testarossa stock exhaust sound acceleration onboard")
F40 = vid("f40", "Ferrari F40 exhaust sound acceleration")
F40T = vid("f40tuned", "927 HP Ferrari F40 on the Autobahn", res=roles(acc=80.0, dec=None, idle=None),
           regions={80.0: {"rpm_start": 2500, "rpm_end": 7800, "usable": {"n": 50, "lo": 2600, "hi": 7700}}})
PISTA = vid("pista", "Ferrari 488 Pista dyno pull", res=roles(acc=80.0, dec=None, idle=None),
            regions={80.0: {"rpm_start": 2500, "rpm_end": 8000, "usable": {"n": 50, "lo": 2600, "hi": 7900}}})
F40D = vid("f40dyno", "Ferrari F40 stock dyno pull", res=roles(acc=80.0, dec=None, idle=None),
           regions={80.0: {"rpm_start": 2500, "rpm_end": 7600, "usable": {"n": 40, "lo": 2600, "hi": 7500}}})
F40C = vid("f40cold", "Ferrari F40 cold start", dur=90)
F40LM = vid("f40lm", "Ferrari F40 LM exhaust sound acceleration")
TROSC = vid("troscold", "Ferrari Testarossa cold start", dur=90)
GRSUP = vid("grsupra", "Toyota GR Supra stock exhaust sound acceleration onboard")
MK4 = vid("mk4", "Toyota Supra MK4 exhaust sound acceleration")
# 1.14: Hellcat-onboard, boven ~4900 rpm ruisig (wind); bij korter knippen reikt de trek tot 4900 rpm
GUIDE_UP = {"t": [k * 0.25 for k in range(13)], "r": [round(1500 + (6627 - 1500) * k / 12) for k in range(13)]}
NOISE_TOP = {"bands": [{"lo": 1500, "hi": 4900, "n": 50, "snr_db": 14.0, "noisy": False},
                       {"lo": 4900, "hi": 6627, "n": 20, "snr_db": 0.9, "noisy": True}],
             "clean": [1500, 4900], "cut": [[4900, 6627]], "ref_db": 14.0}
DEC_OK = dict(DEC_HELL, rpm_start=5600, rpm_end=2000, usable={"n": 70, "lo": 2000, "hi": 5600})
HNOISY = vid("hnoisy", "Dodge Challenger SRT Hellcat stock exhaust sound acceleration onboard",
             regions={10.0: dict(ACC_HELL, usable={"n": 60, "lo": 1600, "hi": 6500}, guide=GUIDE_UP, noise=NOISE_TOP,
                                 trimmed={"rpm_start": 1500, "rpm_end": 4900, "usable": {"n": 45, "lo": 1600, "hi": 4850}}),
                      20.0: DEC_OK})
HOCT = vid("hoct", "Dodge Challenger SRT Hellcat stock exhaust sound acceleration",
           regions={10.0: dict(ACC_HELL, usable={"n": 30, "lo": 1800, "hi": 6100}), 20.0: DEC_OK},
           idle={"normal": {"start": 3.0, "end": 9.0, "rpm_median": 400}})
HTHIN = vid("hthin", "Dodge Challenger SRT Hellcat stock exhaust sound acceleration",
            regions={10.0: dict(ACC_HELL, usable={"n": 30, "lo": 1800, "hi": 6100}),
                     20.0: dict(DEC_OK, usable={"n": 30, "lo": 2000, "hi": 5600})})
HREV = vid("hrev", "Dodge Challenger SRT Hellcat stock revving", res=roles(acc=None, dec=30.0, idle=None),
           regions={30.0: {"rpm_start": 6000, "rpm_end": 2000, "usable": {"n": 40, "lo": 2100, "hi": 5800}}})
_QUIET = roles()
_QUIET["roles"]["Idle"]["score"] = 30
_TALKS = roles()
_TALKS["roles"]["Idle"]["talk"] = 0.7
MUS_TALK = vid("mustalk", "Ford Mustang GT stock exhaust sound idle and acceleration",
               idle={"normal": {"start": 2.0, "end": 8.0, "rpm_median": 800, "talk": 0.6}})
MUS_TALKS = vid("mustalks", "Ford Mustang GT stock exhaust sound idle and acceleration", res=_TALKS,
                idle={"normal": {"start": 2.0, "end": 8.0, "rpm_median": 800, "talk": 0.6}})
MUS_QUIET = vid("musquiet", "Ford Mustang GT stock exhaust sound acceleration and idle", res=_QUIET,
                idle={"normal": {"start": 40.0, "end": 46.0, "rpm_median": 790, "talk": 0.05}})
MUS_TALK2 = vid("mustalk2", "Ford Mustang GT stock exhaust sound acceleration and idle", res=_QUIET,
                idle={"normal": {"start": 30.0, "end": 36.0, "rpm_median": 790, "talk": 0.4}})

W = {}


def world(**kw):
    W.clear()
    W.update({"search": [], "main": [], "rpm": {}, "log_hi": 6100, "ai": None})
    W.update(kw)
    calls.clear()
    calls.update({"queries": [], "fetch": [], "build": [], "idle": [], "split": [], "region": []})


calls = {}


def make_app(tmp):
    app = FastAPI()

    @app.get("/api/cars/{code}")
    def get_car(code: str):
        if code not in CARS:
            raise HTTPException(404, "auto niet gevonden")
        return CARS[code]

    @app.get("/api/cars/{code}/engine-rpm")
    def engine_rpm(code: str, engine: str = ""):
        r = W["rpm"].get(code)
        if not r:
            raise HTTPException(404, "EngineSynth-xml ontbreekt")
        return {"engine": CARS[code]["Exhaust_Stock"], "tree": "media", "min": r[0], "max": r[1]}

    @app.get("/api/youtube/search")
    def yt(q: str, n: int = 10):
        calls["queries"].append(q)
        ids = next((ids for key, ids in W["search"] if key in q), None)
        if ids is None:   # aanvullen en cold start: niets tenzij de test iets opgeeft
            ids = [] if any(k in q for k in ("dyno pull", "autobahn", "downshift", "lift off", "revving", "cold start")) \
                else W["main"]
        return {"results": [dict(VIDS[i]["meta"]) for i in ids]}

    @app.post("/api/youtube/fetch")
    def fetch(body: dict):
        calls["fetch"].append(body["id"])
        return {"path": f"/data/uploads/yt{body['id']}.wav", "title": VIDS[body["id"]]["meta"]["title"],
                "url": "https://youtu.be/" + body["id"], "channel": "kanaal"}

    def vid_of(path):
        return VIDS[path.rsplit("/yt", 1)[1][:11]] if "/yt" in path else None

    @app.post("/api/recsearch/score")
    def score(body: dict):
        v = vid_of(body["path"])
        return v["res"] if v else roles()

    @app.get("/api/recsearch/recommended")
    def recommended(vehicle: str = ""):
        return {"vehicle": vehicle, "model": None, "hp": W.get("hp", {}).get(vehicle)}

    @app.post("/api/audio/analyze-region")
    def region(body: dict):
        v = vid_of(body["path"])
        r = (v or {}).get("regions", {}).get(body["start"])
        if r:
            calls["region"].append(body)
            if r.get("trimmed") and float(body["end"]) < float(body["start"]) + 2.95:   # 1.14: korter geknipt
                r = r["trimmed"]
            return {"guide": {"t": [0, 1], "r": [r["rpm_start"], r["rpm_end"]]},
                    **{k: v_ for k, v_ in r.items() if k != "trimmed"}}
        return {"rpm_start": 1500, "rpm_end": 6500, "usable": {"n": 70, "lo": 1700, "hi": 6400},
                "guide": {"t": [0, 1], "r": [1500, 6500]}}

    @app.post("/api/audio/best-idle-loop")
    def idle(body: dict):
        calls["idle"].append(body)
        v = vid_of(body["path"]) or {}
        ii = v.get("idle")
        if body.get("after_start"):
            if not ii:
                raise HTTPException(400, "geen motorstart gevonden in deze opname (koude start)")
            return {**ii["after"], "after_start": {"onset": 2.0, "peak": 3.1, "settle": 6.0, "peak_rpm": 1900, "rpm_after": 1250}}
        return dict(ii["normal"]) if ii else {"start": 2.0, "end": 6.5, "rpm_median": 820}

    @app.post("/api/audio/split")
    def split(body: dict):
        calls["split"].append(body)
        return {s["name"]: {"path": f"{body['source']}#{s['name']}"} for s in body["segments"]}

    @app.post("/api/workbench/import-car")
    async def imp(body: dict):
        return {"bank": {"id": "ref1"}, "xml_only": body.get("tree") != "mediapc"}

    @app.post("/api/workbench/build")
    async def build(body: dict):
        calls["build"].append(body)
        return {"id": "b0b0b0b0b0b0"}

    @app.get("/api/jobs/{jid}")
    def job(jid: str):
        return {"status": "done", "log": f"  [Exh Acc] 94/273 granules bruikbaar, bereik 1717-{W['log_hi']} rpm -> sweep\n"
                                         "  [Exh Dec] 111/188 granules bruikbaar, bereik 2100-5161 rpm\n"}

    @app.post("/api/game/install")
    def install(body: dict):
        assert body.get("dry_run") is True
        return {"dry_run": True, "files": [{"rel": "a"}], "effect": "x"}

    class Hook:
        @staticmethod
        def ask(plugin, system, user, wait_s=None):
            if not W["ai"]:
                raise HTTPException(503, "AI niet bereikbaar")
            return W["ai"](system, user)

    class C:
        DATA = tmp
        JOBS = tmp / "jobs"
        ai = Hook()

    A.register(app, C)
    return app, C


def full(cl, C):
    def run(body, expect="done"):
        r = cl.post("/api/autoaudio/start", json={"use_ai": False, "ai_clean": False, "cold_start": False, **body})
        assert r.status_code == 200, r.text
        for _ in range(400):
            j = cl.get(f"/api/autoaudio/jobs/{r.json()['id']}").json()
            if j["state"] != "running":
                if expect and j["state"] != expect:
                    print("    log:", "\n         ".join(x["nl"] for x in j["log"][-8:]))
                return j
            time.sleep(0.03)
        raise AssertionError("taak blijft lopen")

    sky = "NIS_SkylineGTR_99"
    # --- 1.1: GT-T met RB25 niet gekozen, ook al staat hij bovenaan
    world(main=[GTT, HKS, GTR])
    j = run({"code": sky, "max_videos": 3})
    v = {x["id"]: x for x in j["videos"]}
    check(j["state"] == "done" and calls["fetch"] == [GTR], f"1.1 alleen de GT-R-video opgehaald: {calls['fetch']}")
    check(v[GTT]["version"] == "GT-T/GTS i.p.v. GT-R" and v[GTT]["total"] < 3 and v[HKS]["aftermarket"] == ["hks"]
          and v[HKS]["total"] < 3, f"1.1/1.2 uitvoering en aftermarket per video bewaard: {v[GTT]['version']} {v[HKS]['aftermarket']}")
    check(j["car"]["version"] == "GT-R" and j["car"]["stock"] is True and j["warnings"] == [],
          "1.1 uitvoering in de taak, geen waarschuwingen als alles klopt")
    check(cl.get("/api/autoaudio/jobs").json()[0]["warn"] == 0, "lijst: aantal waarschuwingen")

    # --- 1.2: alleen aftermarket en een andere uitvoering: aftermarket als laatste redmiddel, gemeld
    world(main=[GTT, HKS])
    j = run({"code": sky, "max_videos": 3})
    check(j["state"] == "done" and calls["fetch"] == [HKS], f"1.2 laatste redmiddel = aftermarket, niet de GT-T: {calls['fetch']}")
    aw = [w for w in j["warnings"] if "aftermarket-uitlaat (hks)" in w["nl"]]
    check(aw and "Acc/Dec" in aw[0]["nl"] and "luider en ruwer dan origineel" in aw[0]["nl"]
          and "louder and rougher than stock" in aw[0]["en"], f"1.2 waarschuwing NL/EN: {j['warnings']}")
    check("Let op: aftermarket-uitlaat (hks)" in j["summary"]["nl"] and "Note: aftermarket exhaust (hks)" in j["summary"]["en"],
          "1.2 altijd in de samenvatting")
    check(cl.get("/api/autoaudio/jobs").json()[0]["warn"] >= 1, "lijst: waarschuwing geteld")

    # --- 1.2: bij 'rauw' telt aftermarket gewoon mee
    world(main=[HKS, GTT])
    j = run({"code": sky, "max_videos": 3, "wish": "rauw"})
    aw = [w for w in j["warnings"] if "aftermarket" in w["nl"]]
    check(j["state"] == "done" and calls["fetch"] == [HKS] and aw and "zoals gevraagd" in aw[0]["nl"]
          and j["car"]["stock"] is False, f"1.2 rauw: aftermarket gekozen en zo gemeld ({calls['fetch']})")

    # --- 1.1: niets beters dan een andere uitvoering -> toch, met melding
    world(main=[GTT])
    j = run({"code": sky, "max_videos": 3})
    check(j["state"] == "done" and calls["fetch"] == [GTT]
          and any("is een variant: GT-T/GTS i.p.v. GT-R; er was niets beters" in w["nl"] for w in j["warnings"])
          and any("is a variant: GT-T/GTS instead of GT-R; nothing better" in w["en"] for w in j["warnings"]),
          f"1.1 alleen een GT-T: gebruikt met melding {[w['nl'][:60] for w in j['warnings']]}")

    # --- 1.1: AI zegt 'andere motor' voor een titel zonder uitvoering
    def ai(system, user):
        if "identify real cars" in system:
            return ('{"model": "Nissan Skyline GT-R R34", "engine": "RB26DETT", "cylinders": 6, "redline_rpm": 8000,'
                    '"queries": ["Nissan Skyline GT-R R34 exhaust"]}')
        if "judge YouTube" in system:
            return json.dumps({"ranked": [{"id": R34, "score": 9, "same_engine": False, "why": "GT-T"},
                                          {"id": GTR, "score": 8, "same_engine": True}]})
        if "summary" in system:
            return '{"nl": "Samenvatting.", "en": "Summary."}'
        return "{}"
    world(main=[R34, GTR], ai=ai)
    j = run({"code": sky, "max_videos": 3, "use_ai": True})
    v = {x["id"]: x for x in j["videos"]}
    check(j["state"] == "done" and calls["fetch"] == [GTR] and v[R34]["total"] < 3 and v[R34]["check"] == "variant"
          and v[R34]["version"] == "andere motor of uitvoering volgens de AI"
          and v[R34]["version_en"] == "another engine or version according to the AI", f"1.1 AI: zelfde motor nee telt ({calls['fetch']})")
    check(j["car"]["redline_ai"] == 8000 and j["car"]["target_rpm"] == 8000 and j["car"]["target_src"] == "ai",
          "1.3 begrenzer van de AI als de game-bank onbekend is")
    check(j["summary"]["nl"] == "Samenvatting." and "titels" in j["ai_used"], "AI-samenvatting zonder waarschuwingen ongewijzigd")
    check(any(x["race"] for x in [j["levels"]]) and j["levels"]["race_kept"] and "Race" not in calls["build"][-1]["levels"],
          "1.10 leesbare racebank (mediapc) blijft staan bij 'auto'")

    # --- 1.3 / 1.12C / 1.12D: Hellcat (MaxRPM 6200, bruikbaar tot 5902, Dec 4215->3075)
    hc = "DOD_ChallengerSRTHellcat_15"
    world(main=[HCAT], rpm={hc: (800, 6200)}, search=[("dyno pull", [HDYN]), ("downshift", [HDWN])])
    j = run({"code": hc, "max_videos": 1})
    b = calls["build"][-1]
    check(j["state"] == "done" and j["car"]["target_rpm"] == 6200 and j["car"]["target_src"] == "bank"
          and j["car"]["bank_rpm"] == [800, 6200] and j["car"]["version"] == "Hellcat", f"1.3 doel uit de game-bank ({j.get('error')})")
    hf = j["high_fill"]
    check(hf["top_before"] == 5902 and hf["target"] == 6200 and len(hf["added"]) == 1 and hf["added"][0]["usable_hi"] == 6150,
          f"1.12C bruikbaar tot 5902 van 6200: dyno-trek tot 6150 erbij {hf}")
    check(any(e["path"].startswith(f"/data/uploads/yt{HDYN}") for e in b["sources"]["Acc"]["extra"]), "1.12C trek in de build")
    df = j["dec_fill"]
    check(df["range_before"] == [3075, 4215] and df["range_after"] == [2100, 5800] and len(df["added"]) == 1,
          f"1.12D gas los 4215->3075 aangevuld tot 5800->2100: {df}")
    check(any(q.endswith("downshift") for q in calls["queries"])
          and any(e["path"].startswith(f"/data/uploads/yt{HDWN}") for e in b["sources"]["Dec"]["extra"]), "1.12D downshift-stuk in de build")
    raws = {r["query"] for r in b["raw"]}
    check({"hoog bereik", "gas los aanvullen"} <= raws, f"aanvulvideo's bewaard bij de ruwe opnames: {raws}")
    check(j["range"]["nl"] == "Acc tot 6100 van ~6200 rpm (MaxRPM van de game-bank)." and not j["range"]["short"],
          f"1.3 'Acc tot X van Y rpm': {j['range']['nl']}")
    check(b["levels"] == ["Stock", "Street", "Sport", "Race"] and not j["levels"]["race_kept"],
          "1.10 racebank alleen in media (versleuteld): Race krijgt het eigen geluid")
    check("Gas los aangevuld" in j["summary"]["nl"] and "~6200" in j["summary"]["nl"], "sjabloon noemt aanvulling en bereik")

    world(main=[HCAT], rpm={hc: (800, 6200)}, log_hi=5902, search=[("dyno pull", [HDYN]), ("downshift", [HDWN])])
    j = run({"code": hc, "max_videos": 1, "high_fill": False, "dec_fill": False})
    check(j["state"] == "done" and not any("downshift" in q or "dyno" in q for q in calls["queries"])
          and "dec_fill" not in j and "high_fill" not in j, "1.12D uit: niets aangevuld")
    check(j["range"]["short"] and "daarboven maakt de build de loops uit het hoogste stuk" in j["range"]["nl"],
          f"1.3 te kort: uitleg wat de build erboven doet ({j['range']['nl']})")

    world(main=[HCAT_HI], rpm={hc: (800, 6200)}, search=[("dyno pull", [HDYN]), ("downshift", [HDWN])])
    j = run({"code": hc, "max_videos": 1})
    check(j["state"] == "done" and j["high_fill"].get("not_needed") and j["dec_fill"].get("not_needed")
          and not any("dyno" in q or "downshift" in q for q in calls["queries"]),
          "1.3/1.12D Acc tot 6100 van 6200 en Dec 5600->2000: niet aanvullen, niet zoeken")

    world(main=[HCAT], search=[("dyno pull", [HDYN]), ("downshift", [HDWN])])
    j = run({"code": hc, "max_videos": 1, "race": "no"})
    check(j["state"] == "done" and j["car"]["target_rpm"] is None and j["high_fill"]["added"] == []
          and j["range"]["target"] is None, "zonder doel: oude regel (400 rpm hoger), trek tot 6150 niet genoeg")
    check("Race" not in calls["build"][-1]["levels"] and "Kies in de game geen Race-uitlaat" in j["levels"]["nl"],
          "1.10 Race uit: uitleg welke upgrade")

    def ai2(system, user):
        if "identify real cars" in system:
            return '{"model": "Dodge Challenger SRT Hellcat", "engine": "6.2 supercharged HEMI V8", "redline_rpm": 6200}'
        return '{"nl": "Samenvatting.", "en": "Summary."}'
    world(main=[HCAT_HI], rpm={hc: (800, 8000)}, ai=ai2)
    j = run({"code": hc, "max_videos": 1, "use_ai": True})
    check(j["car"]["target_rpm"] == 6200 and j["car"]["target_src"] == "ai" and j["car"]["bank_rpm"] == [800, 8000],
          "1.3 generieke bank tot 8000, begrenzer 6200 volgens de AI: AI telt")

    # --- 1.5 + 1.2: cold start (aftermarket valt af), idle uit het stuk na de startpiek
    mus = "FOR_MustangGT_18"
    world(main=[MUS], search=[("cold start", [MCSP, MCST])])
    j = run({"code": mus, "max_videos": 1, "cold_start": True})
    idle = j["cuts"]["Idle"]
    check(j["state"] == "done" and MCSP not in calls["fetch"] and MCST in calls["fetch"],
          f"1.2 cold start met straight pipe niet opgehaald bij 'origineel': {calls['fetch']}")
    check(idle["after_start"] and idle["start"] == 6.3 and idle["measured_rpm"] == 1250 and idle["rpm"] == A.COLD_IDLE_RPM
          and j["choices"]["Idle"].startswith("stuk direct na de startpiek"), f"1.5 idle na de startpiek: {idle}")
    check(calls["idle"][0].get("after_start") is True and calls["idle"][0]["path"].endswith(f"yt{MCST}.wav"),
          "1.5 eerst de hele cold start-video met after_start")
    check(calls["build"][-1]["levels"] == ["Stock", "Street", "Sport", "Race"], "1.10 Race = zelfde bank als Stock: mee")
    world(main=[MUS], search=[("cold start", [MCSP, MCST])])
    j = run({"code": mus, "max_videos": 1, "cold_start": True, "idle_rpm": 1000})
    check(j["cuts"]["Idle"]["rpm"] == 1000 and calls["build"][-1]["sources"]["Idle"]["rpm"] == 1000 and j["opts"]["idle_rpm"] == 1000,
          "1.5 idle-toerental zelf ingesteld")
    world(main=[MUS], search=[("cold start", [MCSP])])
    j = run({"code": mus, "max_videos": 1, "cold_start": True, "wish": "rauw"})
    check(j["state"] == "done" and MCSP in calls["fetch"], "1.2 rauw: cold start met straight pipe mag")
    world(main=[MUS], search=[("cold start", [])])
    j = run({"code": mus, "max_videos": 1, "cold_start": True})
    check(j["state"] == "done" and not j["cuts"]["Idle"]["after_start"] and not any(c.get("after_start") for c in calls["idle"]),
          "1.5 geen cold start-video: gewone idle-keuze")

    # --- 1.2: Huracán, origineel: Performante (zelfde V10) wint van Akrapovic, gewone Huracán wint van beide
    hu = "LAM_HuracanLP6104_14"
    world(main=[HUR_AK, HUR_PERF, HUR])
    j = run({"code": hu, "max_videos": 1})
    check(calls["fetch"] == [HUR], f"1.2 stock Huracán gekozen: {calls['fetch']}")
    world(main=[HUR_AK, HUR_PERF])
    j = run({"code": hu, "max_videos": 1})
    check(calls["fetch"] == [HUR_PERF] and "race" in j["levels"] and j["levels"]["race"] is None,
          f"1.1/1.2 Performante (lichte straf) boven Akrapovic: {calls['fetch']}")

    # --- invoer controleren
    for bad, why in (({"idle_rpm": 3000}, "idle-toerental"), ({"idle_rpm": "abc"}, "idle-toerental"),
                     ({"race": "misschien"}, "race moet")):
        r = cl.post("/api/autoaudio/start", json={"code": sky, **bad})
        check(r.status_code == 400 and why in r.json()["detail"], f"ongeldige invoer {bad}: 400")
    world(main=[GTR])
    j = run({"code": sky, "max_videos": 1, "race": True, "idle_rpm": 0})
    check(j["opts"]["race"] == "yes" and j["opts"]["idle_rpm"] is None and "Race" in calls["build"][-1]["levels"],
          "race true = ja, idle-toerental 0 = automatisch")

    # --- herbouwen: build krijgt rebuilt_from (versie onder de oorspronkelijke build)
    bd = C.JOBS / "abcabcabcabc"
    (bd / "cfg").mkdir(parents=True)
    (bd / "raw").mkdir()
    (bd / "cfg" / "config.json").write_text(json.dumps({"vehicle": sky, "channels": {}}))
    (bd / "raw" / f"1_yt{GTR}.wav").write_bytes(b"x")
    (bd / "raw" / "index.json").write_text(json.dumps([{"file": f"1_yt{GTR}.wav", "title": "Skyline", "url": "u1"}]))
    world(main=[GTR])
    j = run({"from_build": "abcabcabcabc"})
    check(j["state"] == "done" and calls["build"][-1].get("rebuilt_from") == {"job": "abcabcabcabc", "how": "autoaudio",
                                                                             "autoaudio": j["id"]},
          f"herbouwen: build verwijst naar de oorspronkelijke ({calls['build'][-1].get('rebuilt_from') if calls['build'] else None})")

    # --- 1.13: F40 kreeg een Testarossa, een getunede F40 (927 pk) en een 488 Pista
    f40 = "FER_F40_87"
    world(main=[TROS, F40])
    j = run({"code": f40, "max_videos": 3})
    v = {x["id"]: x for x in j["videos"]}
    check(j["state"] == "done" and calls["fetch"] == [F40] and v[TROS]["check"] == "weg"
          and v[TROS]["reject"] == "ander model (geen F40 in de titel)" and v[TROS]["reject_en"].startswith("another model"),
          f"1.13 Testarossa nooit gekozen voor een F40 ({calls['fetch']})")
    check(j["car"]["lines"] == ["F40"] and j["warnings"] == [], "1.13 modellijn in de taak, geen waarschuwing")
    world(main=[F40], rpm={f40: (900, 7700)}, search=[("dyno pull", [F40T, PISTA, F40D]), ("cold start", [TROSC, F40C])])
    j = run({"code": f40, "max_videos": 1, "cold_start": True, "dec_fill": False})
    added = [a["title"] for a in j["high_fill"]["added"]]
    check(j["state"] == "done" and added == ["Ferrari F40 stock dyno pull"] and F40T not in calls["fetch"]
          and PISTA not in calls["fetch"], f"1.13 aanvullen: getunede F40 en 488 Pista overgeslagen, stock F40 wel ({added})")
    check(any("overgeslagen (ander model, getuned of variant)" in x["nl"] for x in j["log"]), "1.13 log zegt wat overgeslagen is")
    check(TROSC not in calls["fetch"] and F40C in calls["fetch"], "1.13 cold start: Testarossa overgeslagen, F40 wel")
    world(main=[F40T, F40], hp={f40: 478})
    j = run({"code": f40, "max_videos": 3})
    v = {x["id"]: x for x in j["videos"]}
    check(calls["fetch"] == [F40] and v[F40T]["reject"] == "getuned (927 pk, fabriek ~478 pk)" and j["car"]["stock_hp"] == 478,
          f"1.13 fabrieksvermogen uit Opname zoeken: 927 pk = getuned ({v[F40T].get('reject')})")
    world(main=[F40T])
    j = run({"code": f40, "max_videos": 3}, expect="error")
    check(j["state"] == "error" and not calls["fetch"] and "1 variant(en), aftermarket of mogelijk getuned" in j["error"]
          and "possibly tuned" in (j.get("error_en") or ""), f"1.13 alleen '927 HP F40' zonder fabriekswaarde: niet gebruikt ({j.get('error')})")
    world(main=[TROS, PISTA])
    j = run({"code": f40, "max_videos": 3}, expect="error")
    check(j["state"] == "error" and "2 van een ander model" in j["error"] and "2 of another model" in (j.get("error_en") or ""),
          f"1.13 alleen andere modellen: duidelijke fout ({j.get('error')})")

    sup = "TOY_SupraRZHE_98"
    world(main=[GRSUP, MK4])
    j = run({"code": sup, "max_videos": 3})
    v = {x["id"]: x for x in j["videos"]}
    check(calls["fetch"] == [MK4] and v[GRSUP]["version"] == "A90 (MK5) i.p.v. A80 (MK4)" and j["car"]["gen"] == ["A80 (MK4)"],
          f"1.13 Supra 1998: GR Supra (A90) niet gekozen ({calls['fetch']})")
    world(main=[GRSUP])
    j = run({"code": sup, "max_videos": 3})
    check(j["state"] == "done" and calls["fetch"] == [GRSUP]
          and any("is een variant: A90 (MK5) i.p.v. A80 (MK4)" in w["nl"] for w in j["warnings"])
          and any("is a variant: A90 (MK5) instead of A80 (MK4)" in w["en"] for w in j["warnings"])
          and "Let op:" in j["summary"]["nl"], "1.13 alleen een A90: als fallback, met melding in de samenvatting")

    def ai3(system, user):
        if "judge YouTube" in system:
            return json.dumps({"ranked": [{"id": F40, "score": 9, "tuned": True}, {"id": F40LM, "score": 7, "same_model": False}]})
        return '{"nl": "Samenvatting.", "en": "Summary."}'
    world(main=[F40, F40LM], ai=ai3)
    j = run({"code": f40, "max_videos": 3, "use_ai": True})
    v = {x["id"]: x for x in j["videos"]}
    check(j["state"] == "done" and v[F40]["reject"] == "getuned volgens de AI" and v[F40LM]["version"] == "ander model volgens de AI"
          and calls["fetch"] == [F40LM] and "Let op:" in j["summary"]["nl"],
          f"1.13 AI: getuned = weg, ander model = alleen fallback ({calls['fetch']})")

    full14(run)
    full16(run, C)

    html = (ROOT / "ui/fh6-autoaudio.html").read_text()
    check(all(k in html for k in ("id=\"dfill\"", "id=\"irpm\"", "id=\"race\"", "j.warnings", "j.range", "j.levels",
                                  "dec_fill:", "idle_rpm:", "race:", "v.reject", "j.car.lines", "j.car.gen",
                                  "v.version_en", "id=\"ncut\"", "noise_cut:", "j.noise_cut", "octS", "talkS", "dcyc",
                                  "/fh6-sounds.html?car=", "j.car.fx")),
          "pagina: nieuwe opties en meldingen (ook afgewezen video's, model, generatie, ruis, spraak, octaaf)")
    audio = (ROOT / "ui/fh6-audio.html").read_text()
    check("d.noise.warning" in audio, "FH6 Audio stap 03: ruismelding bij 'analyseer stuk'")


TUN16 = vid("tuned16", "Nissan Skyline GT-R R34 stage 2 tuned exhaust sound acceleration")


def full16(run, C):
    """1.16: herbouwen met huidige versie keurt bewaarde opnames af (model/tuning), opnieuw zoeken + herbouwen, Race per
    kanaal naar de build."""
    sky, fb = "NIS_SkylineGTR_99", "116116116aaa"
    bd = C.JOBS / fb
    (bd / "cfg").mkdir(parents=True, exist_ok=True)
    (bd / "raw").mkdir(exist_ok=True)
    (bd / "cfg" / "config.json").write_text(json.dumps({"vehicle": sky, "channels": {}}))

    def saved(*ids):
        ents = []
        for k, i in enumerate(ids):
            f = f"{k}_saved_{i}.wav"
            (bd / "raw" / f).write_bytes(b"x")
            ents.append({"file": f, "title": VIDS[i]["meta"]["title"], "url": "https://youtu.be/" + i, "kind": "youtube",
                         "query": "nissan skyline gt-r r34 exhaust"})
        (bd / "raw" / "index.json").write_text(json.dumps(ents))

    saved(GTR, TUN16, GTT)
    world(main=[GTR])
    j = run({"from_build": fb})
    rej = j.get("saved_rejected") or []
    check(j["state"] == "done" and [x["check"] for x in rej] == ["weg", "variant"] and len(j["scores"]) == 1
          and j["scores"][0]["title"] == VIDS[GTR]["meta"]["title"] and not calls["fetch"],
          f"1.16 herbouwen: getunede opname afgekeurd, GT-T alleen reserve, alleen de GT-R gebruikt ({rej} {j.get('error')})")
    check(rej and rej[0]["reason"] == "getuned (stage 2)" and rej[0]["reason_en"] == "tuned (stage 2)",
          f"1.16 reden per afgekeurde opname NL/EN: {rej[:1]}")
    check(any("afgekeurd door de model-/tuningcontrole" in w["nl"] and "Opnieuw zoeken + herbouwen" in w["nl"] for w in j["warnings"])
          and any("Search again + rebuild" in w["en"] for w in j["warnings"]), "1.16 waarschuwing wijst naar opnieuw zoeken")
    saved(TUN16, GTT)
    j = run({"from_build": fb})
    check(j["state"] == "done" and len(j["scores"]) == 1 and "GT-T" in j["scores"][0]["title"]
          and any(x.get("used") for x in j["saved_rejected"]) and any("is een variant" in w["nl"] for w in j["warnings"]),
          f"1.16 alleen een variant over: als laatste redmiddel, met melding ({j.get('error')})")
    saved(TUN16)
    j = run({"from_build": fb}, expect="error")
    check(j["state"] == "error" and "alle afgekeurd" in j["error"] and "Opnieuw zoeken + herbouwen" in j["error"]
          and "Search again + rebuild" in (j.get("error_en") or ""),
          f"1.16 alles afgekeurd: duidelijke fout ({j.get('error')})")

    # opnieuw zoeken + herbouwen: nieuwe zoekopdracht, versie 'research', wens van de oorspronkelijke audiomod
    (C.DATA / "autoaudio" / "0116aaaaaaaa.json").write_text(json.dumps(
        {"id": "0116aaaaaaaa", "code": sky, "build_job": fb, "wish": "origineel", "state": "done", "created": 1}))
    world(main=[GTR])
    j = run({"from_build": fb, "research": True})
    check(j["state"] == "done" and j["research"] and calls["fetch"] == [GTR] and calls["queries"]
          and calls["build"][-1].get("rebuilt_from") == {"job": fb, "how": "research", "autoaudio": j["id"]}
          and j["wish"] == "origineel" and not j.get("saved_rejected"),
          f"1.16 opnieuw zoeken + herbouwen: nieuwe video's, nieuwe versie onder de build ({j.get('error')} {calls['fetch']})")
    shutil.rmtree(bd / "raw")
    j = run({"from_build": fb, "research": True})
    check(j["state"] == "done", "1.16 opnieuw zoeken kan ook zonder bewaarde opnames")
    try:
        run({"from_build": fb})
        no_raw = False
    except AssertionError as e:   # start geeft 404
        no_raw = "geen bewaarde ruwe opnames" in str(e)
    check(no_raw, "zonder ruwe opnames kan 'herbouwen met huidige versie' niet (404), opnieuw zoeken wel")

    # Race per kanaal naar de build: de uitlaat beslist niet meer voor motor en inlaat
    world(main=[GTR])
    j = run({"code": sky, "max_videos": 1, "race": "yes"})
    b = calls["build"][-1]
    check(b.get("replace_own_race") is True and "Race" in b["levels_by_channel"]["Exhaust"]
          and b["levels_by_channel"]["Engine"] == ["Stock", "Street", "Sport"],
          f"1.16 build krijgt levels per kanaal en 'uitdrukkelijk' bij race ja: {b.get('levels_by_channel')}")
    j = run({"code": sky, "max_videos": 1})
    b = calls["build"][-1]
    check(b.get("replace_own_race") is False and "Race" not in b["levels_by_channel"]["Exhaust"], "1.16 race auto: niet uitdrukkelijk")


def full14(run):
    """1.14 in de pijplijn (nep-app): ruisige bovenkant weg, spraak in de idle, gas los met te weinig cycli, octaaf."""
    hc, mus = "DOD_ChallengerSRTHellcat_15", "FOR_MustangGT_18"
    world(main=[HNOISY], rpm={hc: (800, 6200)}, search=[("dyno pull", [HDYN])])
    j = run({"code": hc, "max_videos": 1})
    check(j["car"]["fx"] == {"Backfire": "BF_V8_US", "TurboBOV": "BOV_Generic", "SuperDSC": "DSC_V8_Hellcat"},
          f"1.11 huidige knal-, blow-off- en compressorprofielen in het resultaat ({j['car'].get('fx')})")
    nc = j.get("noise_cut") or []
    check(j["state"] == "done" and len(nc) == 1 and nc[0]["role"] == "Acc" and nc[0]["kept"] == [1500, 4900]
          and nc[0]["was"] == [1500, 6627] and nc[0]["worst_db"] == 0.9 and nc[0]["cut"] == [[4900, 6627]],
          f"1.14 ruisige bovenkant van de onboard-trek weggelaten: {nc}")
    check(j["cuts"]["Acc"]["start"] == 10.0 and j["cuts"]["Acc"]["end"] == 12.0 and j["cuts"]["Acc"]["rpm"] == [1500, 4900]
          and calls["build"][-1]["sources"]["Acc"]["rpm_end"] == 4900, f"1.14 Acc-knipsel korter: {j['cuts']['Acc']}")
    hf = j["high_fill"]
    check(hf["top_before"] == 4850 and [a["title"] for a in hf["added"]] == [VIDS[HDYN]["meta"]["title"]],
          f"1.14 daarboven aangevuld met een schone trek: {hf}")
    check("Ruisige stukken weggelaten: Acc" in j["summary"]["nl"] and "alleen 1500-4900 rpm" in j["summary"]["nl"]
          and "Noisy parts left out: Acc" in j["summary"]["en"] and any(x["nl"].startswith("ruis: Acc") for x in j["log"]),
          "1.14 samenvatting en log noemen het weggelaten stuk")
    world(main=[HNOISY], rpm={hc: (800, 6200)}, search=[("dyno pull", [HDYN])])
    j = run({"code": hc, "max_videos": 1, "noise_cut": False})
    check(j["noise_cut"] == [] and j["opts"]["noise_cut"] is False and j["cuts"]["Acc"]["end"] == 13.0
          and j["high_fill"].get("not_needed")
          and any("is ruisig bij 4900-6627 rpm (niet weggelaten)" in w["nl"] for w in j["warnings"])
          and any("is noisy at 4900-6627 rpm (not left out)" in w["en"] for w in j["warnings"]),
          "1.14 vinkje uit: niets weggelaten, wel gemeld")

    # idle: loop met spraak overslaan, de stilste als er overal gepraat wordt, de opnamescore telt al mee
    world(main=[MUS_TALK, MUS_QUIET])
    j = run({"code": mus, "max_videos": 2})
    idle = j["cuts"]["Idle"]
    tried = [c["path"].rsplit("/yt", 1)[1][:11] for c in calls["idle"]]
    check(j["state"] == "done" and idle["start"] == 40.0 and idle["talk"] == 0.05 and tried == [MUS_TALK, MUS_QUIET]
          and "spraak" in j["choices"]["Idle"] and not any("spraak" in w["nl"] for w in j["warnings"]),
          f"1.14 idle-loop met spraak (60 %) overgeslagen: {idle} {tried}")
    world(main=[MUS_TALK, MUS_TALK2])
    j = run({"code": mus, "max_videos": 2})
    idle = j["cuts"]["Idle"]
    check(idle["start"] == 30.0 and idle["talk"] == 0.4
          and any("ook de stilste loop heeft spraak (40 %" in w["nl"] for w in j["warnings"])
          and any("even the quietest loop has speech (40 %" in w["en"] for w in j["warnings"]),
          f"1.14 overal spraak: de stilste loop, met melding ({idle})")
    world(main=[MUS_TALKS, MUS_QUIET])
    j = run({"code": mus, "max_videos": 2})
    check(len(calls["idle"]) == 1 and calls["idle"][0]["path"].endswith(f"yt{MUS_QUIET}.wav") and j["cuts"]["Idle"]["start"] == 40.0
          and j["choices"]["Idle"] == "beste stationair (regels)", "1.14 opnamescore zegt al 'praten': stille idle-kandidaat eerst")

    # idle op de halve schaal (488 Pista: 488 gemeten, echt 976): met MinRPM van de game-bank rechtgezet
    world(main=[HOCT], rpm={hc: (800, 6200)})
    j = run({"code": hc, "max_videos": 1})
    idle = j["cuts"]["Idle"]
    check(idle["measured_rpm"] == 400 and idle["rpm"] == 800
          and idle["octave_fix"] == {"measured": 400, "rpm": 800, "factor": 2, "bank_min": 800}
          and calls["build"][-1]["sources"]["Idle"]["rpm"] == 800, f"1.14 idle op de halve schaal rechtgezet: {idle}")
    check(any("idle-toerental gemeten 400 rpm: halve schaal (octaaffout), gecorrigeerd naar 800 rpm (game-bank: 800)" in w["nl"]
              for w in j["warnings"]) and any("(octave error), corrected to 800 RPM (game bank: 800)" in w["en"] for w in j["warnings"]),
          "1.14 octaaffout gemeld (NL/EN)")

    # gas los: breed genoeg maar te weinig cycli -> extra stuk; na downshift/lift off ook 'revving'; anders melden
    world(main=[HTHIN], rpm={hc: (800, 6200)}, search=[("downshift", [HDWN])])
    j = run({"code": hc, "max_videos": 1})
    df = j["dec_fill"]
    check(not df.get("not_needed") and len(df["added"]) == 1 and df["cycles"] == [30, 70] and df["range_after"] == [2000, 5800],
          f"1.14 gas los 2000-5600 rpm maar 30 cycli: extra stuk erbij ({df})")
    world(main=[HCAT], rpm={hc: (800, 6200)}, search=[("dyno pull", [HDYN]), ("revving", [HREV])])
    j = run({"code": hc, "max_videos": 1})
    df = j["dec_fill"]
    qs = calls["queries"][next((i for i, q in enumerate(calls["queries"]) if q.endswith("downshift")), 0):]
    check(len(qs) == 3 and qs[-1].endswith("revving") and [a["title"] for a in df["added"]] == [VIDS[HREV]["meta"]["title"]]
          and df["cycles"] == [32, 72], f"1.14 gas los: na downshift en lift off ook 'revving' ({df.get('cycles')}, {qs})")
    world(main=[HTHIN], rpm={hc: (800, 6200)})
    j = run({"code": hc, "max_videos": 1})
    check(j["dec_fill"]["cycles"] == [30, 30] and any("gas los heeft maar 30 bruikbare cycli" in w["nl"] for w in j["warnings"])
          and any("lift-off only has 30 usable cycles" in w["en"] for w in j["warnings"]), "1.14 nog te weinig cycli: gemeld")
    world(main=[HCAT], rpm={hc: (800, 6200)}, search=[("dyno pull", [HDYN]), ("downshift", [HCAT, HDWN])])
    j = run({"code": hc, "max_videos": 1})
    check(j["state"] == "done" and calls["fetch"].count(HCAT) == 1 and HDWN in calls["fetch"],
          f"al opgehaalde video niet opnieuw downloaden bij het aanvullen ({calls['fetch']})")


# ====================================================================== 1.14 losse functies
def ronde14_pure():
    from plugins import fh6_audio as FA
    rpm = np.geomspace(1500, 6600, 200)
    nz = FA.noise_bands(rpm, np.where(rpm < 4900, 0.95, 0.55))
    check(nz and len(nz["cut"]) == 1 and 4500 <= nz["cut"][0][0] <= 5100 and nz["cut"][0][1] == 6600
          and nz["clean"] == [1500, nz["cut"][0][0]] and all(b["noisy"] == (b["lo"] >= nz["cut"][0][0]) for b in nz["bands"]),
          f"1.14 ruisige bovenkant (boven ~4900 rpm) gevonden: {nz and (nz['clean'], nz['cut'], nz['ref_db'])}")
    nl, en = FA.noise_warning(nz)
    check(nl.startswith(f"ruisig bij {nz['cut'][0][0]}-6600 rpm") and f"alleen voor 1500-{nz['clean'][1]} rpm" in nl
          and en.startswith(f"noisy at {nz['cut'][0][0]}-6600 rpm"), f"1.14 melding NL/EN: {nl}")
    clean = FA.noise_bands(rpm, np.full(len(rpm), 0.95))
    check(clean["cut"] == [] and clean["clean"] == [1500, 6600] and FA.noise_warning(clean) == (None, None),
          "1.14 schone trek: niets ruisig")
    low = FA.noise_bands(rpm, np.where(rpm < 3000, 0.6, 0.97))
    check(low["cut"] == [] and low["clean"] == [1500, 6600] and not any(b["noisy"] for b in low["bands"]),
          "1.14 lagere gelijkenis onderaan (snelle trek, curve minder precies) telt niet als ruis")
    top_lo = clean["bands"][-1]["lo"]
    one = FA.noise_bands(rpm, np.where(rpm >= top_lo, 0.5, 0.95))
    check(one["cut"] == [] and not any(b["noisy"] for b in one["bands"]), "1.14 één ruisige band bovenaan is nog geen rand")
    check(FA.noise_bands(rpm, np.full(len(rpm), 0.55))["cut"] == [] and FA.noise_bands([3000, 3100], [0.9, 0.9]) is None,
          "1.14 overal even ruisig (geen rand) of te weinig cycli: niets weglaten")

    keep = A.noise_trim_plan({"noise": nz})
    check(keep == [1500, nz["clean"][1]], f"1.14 knipplan: alleen het schone deel ({keep})")
    small = {"bands": [{"lo": 1500, "hi": 6000, "n": 60, "snr_db": 14, "noisy": False},
                       {"lo": 6000, "hi": 6200, "n": 6, "snr_db": 1, "noisy": True}],
             "clean": [1500, 6000], "cut": [[6000, 6200]], "ref_db": 14}
    check(A.noise_trim_plan({"noise": small}) is None and A.noise_trim_plan({}) is None
          and A.noise_trim_plan({"noise": clean}) is None, "1.14 kleine ruisige rand (< 300 rpm), geen meting of schoon: niet knippen")
    up = {"t": [k * 0.25 for k in range(13)], "r": [1500 + 425 * k for k in range(13)]}
    down = {"t": up["t"], "r": up["r"][::-1]}
    check(A.clean_window(up, [1500, 4900]) == (0.0, 2.0) and A.clean_window(down, [1500, 4900]) == (1.0, 3.0)
          and A.clean_window({"t": [0, 1], "r": [7000, 7100]}, [1500, 4900]) is None and A.clean_window(None, [1, 2]) is None,
          "1.14 tijdvenster binnen het schone bereik (optrekken en gas los)")

    c1, c2, c3, c4 = {"id": 1, "talk": 0.5}, {"id": 2, "talk": 0.0}, {"id": 3, "talk": 0.3}, {"id": 4}
    check([c["id"] for c in A.quiet_first([c1, c2, c3, c4])] == [2, 4, 3, 1], "1.14 idle-kandidaten zonder spraak eerst")
    cold_talk, calm = {"cold": True, "score": 50, "talk": 0.3}, {"score": 40, "talk": 0.1}
    check(A.rule_pick_idle([cold_talk, calm])[0] is calm and A.rule_pick_idle([dict(cold_talk, talk=0.1), calm])[0]["cold"],
          "1.14 cold start met 30 % spraak niet meer als idle (was tot 60 %), zonder spraak wel")
    n1, n2 = {"score": 60, "talk": 0.6}, {"score": 40, "talk": 0.4}
    pick, why = A.rule_pick_idle([n1, n2])
    check(pick is n2 and why.startswith("stilste stationair"), "1.14 overal spraak: het stilste stationair")

    F = A.idle_octave_fix
    check(F(488, 1000) == (976, 2) and F(488) == (976, 2) and F(600, 600) == (600, 1) and F(1600, 900) == (1600, 1)
          and F(450, 450) == (450, 1) and F(400, None, "diesel") == (800, 2) and F(None) == (None, 1) and F(820, 800) == (820, 1),
          "1.14 octaaffout idle: 488 -> 976 (488 Pista), echte lage of hoge stationairs blijven")

    dec = {"path": "a", "start": 20.0, "end": 22.0, "rpm_start": 5600, "rpm_end": 2000, "usable": 32,
           "usable_info": {"lo": 2000, "hi": 5600}}
    same_rng = {"path": "g", "start": 30.0, "end": 36.0, "rpm_start": 6000, "rpm_end": 2000, "usable": 40,
                "usable_info": {"lo": 2100, "hi": 5500}}
    check(A.dec_needs_fill([dec], 6200) and not A.dec_needs_fill([dict(dec, usable=70)], 6200)
          and A.dec_fill_pick([same_rng], [dec]) == [same_rng] and A.dec_fill_pick([same_rng], [dict(dec, usable=70)]) == []
          and A.dec_cycles([dec, same_rng]) == 72, "1.14 gas los breed genoeg maar te weinig cycli: een stuk met alleen extra cycli telt")
    ts = A.template_summary({"car": "X", "acc_title": "t", "granules": {},
                             "noise_cut": [{"role": "Acc", "title": "Hellcat onboard", "kept": [1500, 4900]}]})
    check("Ruisige stukken weggelaten: Acc 'Hellcat onboard' alleen 1500-4900 rpm." in ts["nl"]
          and "Noisy parts left out: Acc 'Hellcat onboard' only 1500-4900 rpm." in ts["en"], "1.14 sjabloon noemt de weggelaten ruis")
    check(A.yt_id("https://youtu.be/fb1wzYpkduI") == "fb1wzYpkduI" and A.yt_id(None) is None
          and A.yt_id("https://www.youtube.com/watch?v=fb1wzYpkduI&t=3") == "fb1wzYpkduI", "youtube-id uit de url")


# ====================================================================== echte app: engine_start, engine-rpm, after_start
def write_wav(path, x):
    y = np.clip(x, -1, 1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((y * 32767).astype("<i2").tobytes())


def engine_like(rpm_curve, cyl, seed=1, var=0.05):
    """Zelfde testmotor als in smoke_test: ontsteking per cilinder met een vaste klankkleur."""
    rng = np.random.default_rng(seed)
    phase = np.cumsum(np.asarray(rpm_curve) / 60.0 / SR) * 360.0
    ev = np.floor(phase / (720.0 / cyl))
    idx = np.nonzero(np.diff(ev) > 0)[0] + 1
    amps = 1 + var * rng.standard_normal(cyl)
    t = np.arange(int(0.04 * SR)) / SR
    base = sum(a * np.sin(2 * np.pi * f * t) * np.exp(-d * t) for f, d, a in
               ((110, 30, 1.0), (240, 60, 0.6), (520, 120, 0.35), (1300, 300, 0.2), (2600, 600, 0.1)))
    out = np.zeros(len(rpm_curve) + len(t))
    for i in idx:
        out[i:i + len(t)] += amps[int(ev[i]) % cyl] * base
    return out[:len(rpm_curve)] + 0.01 * rng.standard_normal(len(rpm_curve))


def cold_rpm(t, on):
    """Koude start: aanslaan op 'on', opflakkering tot 1900 rpm, na ~3 s rond 1250 (koud stationair), na 30 s 800."""
    r = np.zeros_like(t)
    a = t - on
    r[(a >= 0) & (a < 0.6)] = 300 + a[(a >= 0) & (a < 0.6)] / 0.6 * 1600
    m = (a >= 0.6) & (a < 30)
    r[m] = 1250 + 650 * np.exp(-(a[m] - 0.6) / 0.8)
    m = a >= 30
    r[m] = 800 + 450 * np.exp(-(a[m] - 30) / 1.5)
    return r


def real_app():
    from plugins.fh6_audio import engine_start

    # engine_start op een synthetisch signaal met bekende curve
    on = 2.5
    t = np.arange(int(45 * SR)) / SR
    rpm = cold_rpm(t, on)
    x = 0.002 * np.random.default_rng(3).standard_normal(len(t))
    x[t >= on] += 0.3 * engine_like(np.maximum(rpm[t >= on], 300), 8)[: int((t >= on).sum())]
    ct = np.arange(0, 45, 0.05)
    cr = cold_rpm(ct, on)
    conf = np.where(ct >= on, 0.8, 0.05)
    es = engine_start(x, ct, cr, conf)
    check(es and abs(es["onset"] - on) <= 0.3 and 1800 <= es["peak_rpm"] <= 1910 and abs(es["rpm_after"] - 1250) <= 30
          and on + 0.6 < es["settle"] < on + 4, f"1.5 engine_start: start, piek en koud stationair gevonden {es}")
    warm = 0.3 * engine_like(np.full(len(t), 800.0), 8)
    check(engine_start(warm, ct, np.full(len(ct), 800.0)) is None, "1.5 motor draait al vanaf het begin: geen start")

    import app as modlab
    client = TestClient(modlab.app)
    DATA = modlab.C.DATA
    up = DATA / "uploads"
    up.mkdir(parents=True, exist_ok=True)
    # best-idle-loop met after_start op een echte (synthetische) opname
    t = np.arange(int(60 * SR)) / SR
    rpm = cold_rpm(t, on)
    x = 0.002 * np.random.default_rng(4).standard_normal(len(t))
    x[t >= on] += 0.3 * engine_like(np.maximum(rpm[t >= on], 300), 8, seed=5)[: int((t >= on).sum())]
    write_wav(up / "cold.wav", x)
    write_wav(up / "warm.wav", 0.3 * engine_like(np.full(int(30 * SR), 800.0), 8, seed=6))
    t0 = time.time()
    r = client.post("/api/audio/best-idle-loop", json={"path": str(up / "cold.wav"), "start": 0, "end": None, "cyl": 8,
                                                        "after_start": True})
    b = r.json()
    a = b.get("after_start") or {}
    check(r.status_code == 200 and a and abs(a["onset"] - on) <= 0.5 and b["start"] >= a["settle"] + 0.25
          and b["end"] <= a["onset"] + 20.5, f"1.5 best-idle-loop na de startpiek ({time.time() - t0:.0f} s): {b}")
    check(abs(b["rpm_median"] - a["rpm_after"]) <= 0.1 * a["rpm_after"], "1.5 loop op het koude stationair")
    r = client.post("/api/audio/best-idle-loop", json={"path": str(up / "warm.wav"), "start": 0, "cyl": 8, "after_start": True})
    check(r.status_code == 400 and "geen motorstart" in r.json()["detail"], "1.5 geen start in de opname: duidelijke 400")
    r = client.post("/api/audio/best-idle-loop", json={"path": str(up / "warm.wav"), "start": 0, "cyl": 8})
    check(r.status_code == 200 and r.json().get("after_start") is None, "zonder after_start: zoals vroeger")

    # /api/cars/{code}/engine-rpm met een nep-gamemap (mediapc wint van media)
    ref = DATA / "ref"   # lokale bron moet onder de datamap liggen
    mc, es_ = ref / "media" / "Audio" / "ModularCars", ref / "media" / "Audio" / "EngineSynth"
    pes = ref / "mediapc" / "Audio" / "EngineSynth"
    for d in (mc, es_, pes):
        d.mkdir(parents=True)
    (mc / "AAA_Car_20-Engine.xml").write_text(
        '<ModularCar><GranularEngine><Channel Name="Exhaust" Stock="G_V8NM_Aaa_Stock_1_Exh" Street="G_V8NM_Aaa_Stock_1_Exh" '
        'Sport="G_V8NM_Aaa_Stock_1_Exh" Race="G_V8NM_Aaa_Stock_1_Exh" /><Channel Name="Engine" Stock="G_V8NM_Aaa_Stock_1_Eng" />'
        '</GranularEngine></ModularCar>')
    for n_, mx in (("G_V8NM_Aaa_Stock_1_Exh", 6200), ("G_V8NM_Aaa_Stock_1_Eng", 6100)):
        (es_ / f"{n_}.zip").write_bytes(b"PK")
        (es_ / f"{n_}.xml").write_text(f'<EngineSynthParameters><Channel Name="x" MinRPM="800" MaxRPM="{mx}" />'
                                       '</EngineSynthParameters>')
    (pes / "G_V8NM_Aaa_Stock_1_Exh.xml").write_text('<EngineSynthParameters><Channel MinRPM="850.0" MaxRPM = "7000.0"/>'
                                                    '</EngineSynthParameters>')
    r = client.post("/api/source", json={"mode": "local", "local_path": str(ref)})
    check(r.status_code == 200, f"nep-gamemap als bron ({r.text[:150]})")
    client.post("/api/cars/scan")
    for _ in range(100):
        s = client.get("/api/cars/scan").json()
        if s.get("state") != "running":
            break
        time.sleep(0.1)
    check(s.get("state") == "done", f"autolijst gescand ({s})")
    r = client.get("/api/cars/AAA_Car_20/engine-rpm")
    check(r.status_code == 200 and r.json() == {"engine": "G_V8NM_Aaa_Stock_1_Exh", "tree": "mediapc", "min": 850, "max": 7000},
          f"1.3 engine-rpm: MinRPM/MaxRPM uit de EngineSynth-xml, mediapc wint {r.text[:200]}")
    r = client.get("/api/cars/AAA_Car_20/engine-rpm?engine=G_V8NM_Aaa_Stock_1_Eng")
    check(r.status_code == 200 and r.json()["max"] == 6100 and r.json()["tree"] == "media", "1.3 engine-rpm voor een ander onderdeel")
    check(client.get("/api/cars/ZZZ_Nope_20/engine-rpm").status_code == 404, "1.3 onbekende auto: 404")

    # Bewaarde mods: een herbouw is een nieuwe versie van de oorspronkelijke build (ook een herbouw van een herbouw)
    async def no_run(*a, **k):   # de build zelf hoeft hier niet te draaien
        return None
    modlab.C.run_cli = no_run
    JOBS = modlab.C.JOBS
    orig = "a1a1a1a1a1a1"
    od = JOBS / orig / "cfg"
    od.mkdir(parents=True)
    for f_ in ("exh_acc.wav", "exh_dec.wav"):
        write_wav(od / f_, 0.1 * engine_like(np.full(SR, 3000.0), 8))
    base_cfg = {"name": "G_V8NM_Aaa_Mod_1", "vehicle": "AAA_Car_20", "cylinders": 8, "peak_db": -3, "main_part": "Exh",
                "channels": {"Exh": {"Acc": {"sweep": "exh_acc.wav", "rpm_start": 1500, "rpm_end": 6500},
                                     "Dec": {"sweep": "exh_dec.wav", "rpm_start": 6500, "rpm_end": 1500}}}}
    (od / "config.json").write_text(json.dumps(base_cfg))
    modlab.C.newjob(orig, "audio_workbench", "workbench-build", ["G_V8NM_Aaa_Mod_1"])
    r = client.post("/api/workbench/rebuild", json={"job_id": orig, "peak_db": -2, "dec_db": 3})
    v2 = r.json().get("id")
    c2 = json.loads((JOBS / v2 / "cfg" / "config.json").read_text()) if v2 else {}
    check(r.status_code == 200 and c2.get("rebuilt_from") == {"job": orig, "root": orig, "how": "rebuild",
                                                                "changes": ["peak_db", "dec_db"]},
          f"herbouw: versie van de oorspronkelijke build, met wat er aangepast is ({c2.get('rebuilt_from')})")
    r = client.post("/api/workbench/rebuild", json={"job_id": v2, "ingame_opts": {"Exh": {"slope_extra": 0.5}},
                                                     "how": "simulator"})
    v3 = r.json().get("id")
    c3 = json.loads((JOBS / v3 / "cfg" / "config.json").read_text()) if v3 else {}
    check(c3.get("rebuilt_from") == {"job": v2, "root": orig, "how": "simulator", "changes": ["ingame_opts"]},
          f"herbouw van een herbouw (simulator): zelfde oorsprong ({c3.get('rebuilt_from')})")
    old = "b2b2b2b2b2b2"   # herbouw van voor ronde 9: alleen de eerste logregel
    (JOBS / old / "cfg").mkdir(parents=True)
    (JOBS / old / "cfg" / "config.json").write_text(json.dumps(base_cfg))
    (JOBS / old / "log.txt").write_text(f"Herbouw van job {orig}: G_V8NM_Aaa_Mod_1\n...")
    modlab.C.newjob(old, "audio_workbench", "workbench-build", ["G_V8NM_Aaa_Mod_1"])
    for x_ in (orig, v2, v3, old):
        modlab.C.setstatus(x_, "done")
    bl = {b["id"]: b for b in client.get("/api/workbench/builds").json()}
    check(set(bl) >= {orig, v2, v3, old} and bl[orig].get("rebuilt_from") is None
          and bl[v2]["rebuilt_from"]["root"] == orig and bl[v3]["rebuilt_from"]["how"] == "simulator"
          and bl[old]["rebuilt_from"] == {"job": orig, "root": orig, "how": "rebuild", "changes": []},
          "Bewaarde mods: elke build zegt van welke build hij een versie is (ook oude herbouw via het log)")
    sim = (ROOT / "plugins" / "fh6_audiosim.py").read_text()
    check('"how": "simulator"' in sim, "simulator markeert zijn herbouw")


# ====================================================================== 1.14 op de echte app
def speech_like(sec, seed=0):
    """Spraakachtig testsignaal zoals in test_fh6_recsearch: stemhebbende lettergrepen in groepjes met pauzes."""
    from scipy.signal import lfilter
    rng = np.random.default_rng(seed)
    n = int(sec * SR)
    out = np.zeros(n)
    i = 0

    def reson(x, f, bw):
        r = np.exp(-np.pi * bw / SR)
        return lfilter([1 - r], [1, -2 * r * np.cos(2 * np.pi * f / SR), r * r], x)
    while i < n:
        for _ in range(int(rng.integers(2, 5))):
            L = int(rng.uniform(0.12, 0.3) * SR)
            if i + L >= n:
                break
            ph = np.cumsum(np.full(L, rng.uniform(105, 145))) / SR
            exc = (np.diff(np.floor(ph), prepend=0) > 0).astype(float)
            seg = sum(reson(exc, rng.uniform(lo, hi), bw) for lo, hi, bw in ((300, 800, 80), (900, 2200, 120), (2400, 3000, 180)))
            out[i:i + L] += seg * np.sin(np.pi * np.arange(L) / L) ** 0.7
            i += L + int(rng.uniform(0.03, 0.08) * SR)
        i += int(rng.uniform(0.2, 0.5) * SR)
    out /= np.max(np.abs(out))
    return out + 0.01 * rng.standard_normal(n)


def real14():
    import app as modlab
    client = TestClient(modlab.app)
    up = modlab.C.DATA / "uploads"
    up.mkdir(parents=True, exist_ok=True)

    def pull(name, segs, noisy_above=None, seed=7):
        rpm = np.concatenate([np.linspace(a, b, int(d * SR)) for a, b, d in segs])
        x = 0.3 * engine_like(rpm, 8, seed=seed)
        if noisy_above:   # wind/rijgeluid boven een toerental (onboard: hoge snelheid)
            x = x + 0.3 * (rpm > noisy_above) * np.random.default_rng(seed + 100).standard_normal(len(x)) * np.std(x)
        write_wav(up / f"{name}.wav", x)

    def noise(name, s, e):
        r = client.post("/api/audio/analyze-region", json={"path": str(up / f"{name}.wav"), "start": s, "end": e, "cyl": 8})
        return r.json().get("noise") if r.status_code == 200 else {"error": r.text[:200]}
    acc = [(1500, 1500, 2), (1500, 6500, 7), (6500, 6500, 2)]
    pull("r14_acc", acc)
    pull("r14_accnoise", acc, noisy_above=5000)
    pull("r14_fast", [(1500, 1500, 2), (1500, 6500, 3.5), (6500, 6500, 2)])
    pull("r14_dec", [(6000, 6000, 2), (6000, 2000, 6), (2000, 2000, 2)], noisy_above=4800)
    a0, a1 = noise("r14_acc", 2.0, 9.0), noise("r14_accnoise", 2.0, 9.0)
    f0, d1 = noise("r14_fast", 2.0, 5.5), noise("r14_dec", 2.0, 8.0)
    check(a0 and a0.get("cut") == [] and f0 and f0.get("cut") == [] and a0.get("warning") is None,
          f"1.14 echte analyse: schone trekken (ook een snelle) zonder ruis, ook onderaan ({a0}, {f0 and f0.get('cut')})")
    check(a1 and len(a1.get("cut") or []) == 1 and 4700 <= a1["cut"][0][0] <= 5600 and a1["warning"].startswith("ruisig bij")
          and a1["warning_en"].startswith("noisy at"), f"1.14 echte analyse: wind boven 5000 rpm gevonden ({a1 and a1.get('cut')})")
    check(d1 and len(d1.get("cut") or []) == 1 and 4700 <= d1["cut"][0][0] <= 5600,
          f"1.14 echte analyse: ook bij gas los ({d1 and d1.get('cut')})")

    idle = engine_like(np.full(SR * 20, 800.0), 8, seed=9, var=0.15)
    idle = 0.5 * idle / np.max(np.abs(idle))
    y = idle.copy()
    y[8 * SR:] += 0.5 * speech_like(12, seed=4)
    write_wav(up / "r14_idle.wav", y)
    write_wav(up / "r14_idle_all.wav", idle + 0.5 * speech_like(20, seed=5))
    write_wav(up / "r14_idle_clean.wav", idle)
    b0 = client.post("/api/audio/best-idle-loop", json={"path": str(up / "r14_idle_clean.wav"), "start": 0, "end": 20,
                                                         "cyl": 8}).json()
    b = client.post("/api/audio/best-idle-loop", json={"path": str(up / "r14_idle.wav"), "start": 0, "end": 20, "cyl": 8}).json()
    check(b0.get("start", 0) >= 8 and b.get("end", 99) <= 8.3 and b.get("talk") == 0.0 and not b.get("warnings"),
          f"1.14 idle-loop vóór het praten gekozen (zonder stem: {b0.get('start')}-{b0.get('end')} s, met stem vanaf 8 s: "
          f"{b.get('start')}-{b.get('end')} s, spraak {b.get('talk')})")
    b = client.post("/api/audio/best-idle-loop", json={"path": str(up / "r14_idle_all.wav"), "start": 0, "end": 20,
                                                        "cyl": 8}).json()
    check(b.get("talk", 0) >= 0.2 and any("er wordt gepraat in deze loop" in w for w in b.get("warnings", []))
          and any("there is talking in this loop" in w for w in b.get("warnings_en", [])),
          f"1.14 overal praten: melding NL/EN (spraak {b.get('talk')})")


# ====================================================================== 1.9 stuksgewijs rekenen
def deep_same(a, b, path=""):
    """Exact gelijk (arrays: zelfde vorm, type en waarden, NaN op dezelfde plaats); geeft de eerste afwijking."""
    if isinstance(a, np.ndarray) or isinstance(b, np.ndarray):
        a_, b_ = np.asarray(a), np.asarray(b)
        ok = a_.shape == b_.shape and a_.dtype == b_.dtype and np.array_equal(a_, b_, equal_nan=a_.dtype.kind == "f")
        return None if ok else path or "array"
    if isinstance(a, dict) and isinstance(b, dict):
        if list(a) != list(b):
            return f"{path} sleutels"
        for k in a:
            d = deep_same(a[k], b[k], f"{path}.{k}")
            if d:
                return d
        return None
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        if len(a) != len(b) or type(a) is not type(b):
            return f"{path} lengte"
        for i, (u, v) in enumerate(zip(a, b)):
            d = deep_same(u, v, f"{path}[{i}]")
            if d:
                return d
        return None
    if isinstance(a, float) and isinstance(b, float) and a != a and b != b:
        return None
    return None if (a == b and type(a) is type(b)) else f"{path}: {a!r} != {b!r}"


def stukken():
    """1.9: lange opnames stuksgewijs (herbemonsteren, filters, niveau, krukhoek, Viterbi, kwaliteitscontrole,
    inlezen). Met kleine blokken moet alles bit voor bit gelijk zijn aan in één keer, en in één keer gelijk aan de
    scipy/numpy-functies van vroeger."""
    sys.path.insert(0, str(ROOT / "vendor" / "fh6synth"))
    import rpmtrack as rt
    import core
    import ingame
    import refcompare as rc
    from scipy.ndimage import uniform_filter1d
    from scipy.signal import butter, resample_poly, sosfiltfilt
    from plugins import fh6_audio as FA
    from plugins import fh6_recsearch as RS
    rng = np.random.default_rng(19)
    x32 = (rng.standard_normal(50001) * 3000).astype(np.float32)
    x64 = x32.astype(np.float64) * 1.01
    ok = True
    for up, down in ((1, 3), (1, 6), (2, 5), (3, 64), (1, 60), (7, 9)):
        a = rt._resample_blocks(x32, up, down, dtype=float, block=4096)
        b = rt._resample_blocks(x32, up, down, block=4096)
        buf = np.zeros(len(a) + 10)
        rt._resample_blocks(x64, up, down, out=buf[5:5 + len(a)], block=4096)
        ok &= deep_same(a, resample_poly(x32.astype(float), up, down)) is None
        ok &= deep_same(b, resample_poly(x32, up, down)) is None
        ok &= deep_same(buf[5:5 + len(a)], resample_poly(x64, up, down)) is None and not buf[:5].any() and not buf[-5:].any()
    check(ok, "1.9 herbemonsteren in stukken = resample_poly over het hele signaal (ook float32 en in een buffer)")
    ok = True
    for sos in (butter(2, 18.0, btype="high", fs=16000, output="sos"), butter(4, 4000.0, btype="low", fs=16000, output="sos"),
                butter(4, [300, 3400], "band", fs=8000, output="sos"), butter(4, 12, "low", fs=8000, output="sos")):
        for x_ in (x32, x64):
            ok &= deep_same(rt._sosfiltfilt_blocks(sos, x_, block=3000), sosfiltfilt(sos, x_)) is None
        xc = x64.copy()
        got = rt._sosfiltfilt_blocks(sos, xc, inplace=True, block=3000)
        ok &= got is xc and deep_same(got, sosfiltfilt(sos, x64)) is None
    check(ok, "1.9 heen-en-terugfilter in stukken = sosfiltfilt (ook in place)")
    y = rng.standard_normal(40000)
    idx = np.minimum((np.arange(0, 2.5, 0.02) * 16000).astype(int), len(y) - 1)
    check(deep_same(rt._sq_mean_at(y, 640, idx, block=3000), uniform_filter1d(y * y, 640, mode="nearest")[idx]) is None
          and deep_same(rt._sq_mean_at(y, 640, idx), uniform_filter1d(y * y, 640, mode="nearest")[idx]) is None,
          "1.9 lopend niveau in stukken = uniform_filter1d(y * y) op de meetpunten")
    xc = (rng.standard_normal(10000) * 1000).astype(np.float32)
    for st, ln in ((995, 3), (1998, 4), (2996, 9), (3999, 1), (4000, 4), (5996, 2004), (9996, 4)):
        xc[st:st + ln] = 32000.0 * (1 if st % 2 else -1)
    near = (xc >= 31360.0) | (xc <= -31360.0)
    d = np.diff(np.concatenate([[0], near.astype(np.int8), [0]]))
    runs = np.nonzero(d == -1)[0] - np.nonzero(d == 1)[0]
    old = int(runs[runs >= 4].sum())
    check(all(rt._clip_run_samples(xc, 31360.0, block=b_) == old for b_ in (1000, 999, 4000, 1 << 20)) and old == 4 + 9 + 5 + 2004 + 4,  # 3999 + 4000-4003 = één run van 5
          f"1.9 clipping-runs in stukken (ook over de grens van een stuk) = np.diff over alles ({old})")
    conf = np.clip(rng.random(500), 0, 1)
    q1 = rt.audio_quality(xc, conf)
    check(deep_same(rt.audio_quality_conf(rt.audio_quality(xc), conf), q1) is None and q1.get("clip_pct", 0) > 0
          and "clear_pct" in q1 and rt.audio_quality_conf({"warnings": []}, conf) == {"warnings": []},
          "1.9 kwaliteitscontrole eerst zonder zekerheid, clear_pct later aangevuld = in één keer")
    # inlezen in stukken (mono en stereo)
    w1, w2 = TMP / "r19_mono.wav", TMP / "r19_stereo.wav"
    write_wav(w1, 0.5 * np.sin(np.arange(30001) / 7.0))
    st2 = (np.stack([0.4 * np.sin(np.arange(20001) / 5.0), 0.3 * np.cos(np.arange(20001) / 3.0)], axis=1) * 32767).astype("<i2")
    with wave.open(str(w2), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(st2.tobytes())
    ok = True
    for wp, ch in ((w1, 1), (w2, 2)):
        with wave.open(str(wp), "rb") as w:
            raw = w.readframes(w.getnframes())
        ref = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        if ch > 1:
            ref = ref.reshape(-1, ch).mean(axis=1)
        for b_ in (1000, 4097, 1 << 20):
            got, sr = FA.read_pcm16(wp, block=b_)
            ok &= sr == SR and deep_same(got, ref) is None
    check(ok, "1.9 WAV inlezen in stukken = in één keer (mono en stereo)")
    # curve, score en praatvensters: kleine blokken = alles in één keer; met y16 = met x
    rpm = np.concatenate([np.full(4 * SR, 850.0), np.geomspace(1000, 6500, 7 * SR), np.geomspace(6500, 1200, 6 * SR),
                          np.full(5 * SR, 800.0)])
    xe = engine_like(rpm, 8, seed=19, var=0.08)
    xe = xe + 0.02 * rng.standard_normal(len(xe)) * (1 + np.sin(2 * np.pi * 5 * np.arange(len(xe)) / SR))
    xe32 = (np.clip(0.6 * xe / np.max(np.abs(xe)), -1, 1) * 32767).astype(np.int16).astype(np.float32)
    keep = (rt.BLOCK, rt.BLOCK_ROWS)

    def run_all():
        c = rt.curve2(xe32, 8, "petrol")
        cq = rt.curve2(xe32 / 32768.0, 8, "petrol", hop_s=0.08, refine=0, max_rate=3.5)
        cb = rt.curve2(xe32, 8, "petrol", dechirp=2, refine=0, B=4.0, idle_hint=850, rpm_max=7000)
        c["regions"] = rt.detect_regions2(c["times"], c["rpms"], c["conf"], c.get("level_db"), "petrol")
        sc = RS.score_recording(xe32 / 32768.0, c, 8, "petrol", 0, rt, ingame, rc)
        tw = RS.talk_windows(xe32 / 32768.0, c["times"], c["rpms"])
        return {"c": c, "cq": cq, "cb": cb, "score": sc, "talk": tw, "q": rt.audio_quality(xe32, c["conf"])}
    try:
        rt.BLOCK, rt.BLOCK_ROWS = 1 << 40, 1 << 40
        whole = run_all()
        rt.BLOCK, rt.BLOCK_ROWS = 4096, 64
        small = run_all()
    finally:
        rt.BLOCK, rt.BLOCK_ROWS = keep
    diff = deep_same(small, whole)
    check(diff is None and whole["score"]["roles"]["Acc"]["score"] > 0,
          f"1.9 curve (gewoon, snel, blip), score, praatvensters en kwaliteit: in kleine stukken = in één keer ({diff})")
    c_x = rt.curve2(xe32, 8, "petrol")
    y16 = rt._prep16_norm(rt._prep16_raw(xe32))
    check(deep_same(rt.curve2(None, 8, "petrol", y16=y16), c_x) is None and deep_same(rt._prep16(xe32), rt._prep16(xe32.copy())) is None,
          "1.9 curve met het vooraf gemaakte 16 kHz-signaal (audio al losgelaten) = curve met de audio")
    # fh6_audio: nieuw pad (audio los vóór de rondes) = vroeger (audio vasthouden, kwaliteit na de curve)
    wav = TMP / "r19_engine.wav"
    write_wav(wav, xe32 / 32768.0)
    key = FA.curve_key(str(wav), 8, "petrol", 0, "auto", "new", 0)
    FA._CURVES.pop(key, None)
    new = FA._compute_curve_now(core, rt, wav, key, 8, "petrol", 0, "auto", "new", 0)
    xa = FA.load_curve_audio(core, wav)
    oldc = FA.curve_new(rt, xa, 8, "petrol", 0, "auto", "new", 0)
    oldc["method"], oldc["dur"] = "new", round(len(xa) / SR, 3)
    oldc["quality"] = rt.audio_quality(xa, oldc.get("conf"))
    check(deep_same(new, oldc) is None and FA._CURVES.get(key) is new,
          f"1.9 curve via de server (audio los vóór de rondes) = vroeger ({deep_same(new, oldc)})")
    check(FA.analysis_mb(str(wav)) < 120 and FA.analysis_mb(str(wav), quick=True) < FA.analysis_mb(str(wav)),
          "1.9 geheugenschatting van de analyse volgt de nieuwe pieken (~0,45 MB per seconde)")


def main():
    pure()
    ronde14_pure()
    tmp = Path(tempfile.mkdtemp(prefix="modlab_r9fake_"))
    app, C = make_app(tmp)
    with TestClient(app) as cl:
        full(cl, C)
    real_app()
    real14()
    stukken()
    print()
    if fails:
        print(f"FOUT: {len(fails)} controle(s) mislukt")
        for f in fails:
            print("  -", f)
        sys.exit(1)
    print("ALLES OK")


if __name__ == "__main__":
    main()
