"""Test voor de automatische audiomod zonder Docker, game of internet: python tests/test_fh6_autoaudio.py

Alle bestaande endpoints (auto, YouTube, score, analyse, knippen, import, build, jobs, installatie) zijn nep.
Controleert: regels zonder AI, AI-hulp (auto, titels, uitleg) en terugval als AI faalt, titelregels (getuned/game
weg), keuze van Acc/Dec (te weinig bruikbare cycli -> volgend alternatief), extra stukken zonder overlap, de
build-body (eigen kopie, Exh+Eng+Int, Stock/Street/Sport), installatie alleen als proefrun, stoppen."""
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from plugins import fh6_autoaudio as A  # noqa: E402


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("ok ", msg)


CAR = {"code": "NIS_SkylineGTR_99", "cyl": None, "fuel": "G",
       "Exhaust_Stock": "G_I6TT_Asian_Street_3_Exh", "Exhaust_Street": "G_I6TT_Asian_Street_3_Exh",
       "Exhaust_Sport": "G_I6TT_Asian_Street_3_Exh", "Exhaust_Race": "G_I6RST_NIS_RB26_Race_1_Exh",
       "Engine_Stock": "G_I6TT_Asian_Street_3_Eng", "Intake_Stock": "G_I6TT_Asian_Street_3_Int",
       "props": {"Backfire": "RST_BF_JP"},
       "parts": [{"name": "G_I6TT_Asian_Street_3_Exh", "channels": ["Exhaust"], "levels": ["Stock", "Street", "Sport"],
                  "zip": {"media": {}}},
                 {"name": "G_I6RST_NIS_RB26_Race_1_Exh", "channels": ["Exhaust"], "levels": ["Race"],
                  "zip": {"mediapc": {}}}]}
VIDEOS = [
    {"id": "aaaaaaaaaaa", "title": "Nissan Skyline GT-R R34 stock exhaust sound acceleration onboard", "channel": "AutoTopNL", "dur": 540},
    {"id": "bbbbbbbbbbb", "title": "1200HP Nissan Skyline GT-R straight pipe", "channel": "x", "dur": 300},
    {"id": "ccccccccccc", "title": "Forza Horizon 6 Skyline gameplay", "channel": "y", "dur": 600},
    {"id": "ddddddddddd", "title": "Nissan Skyline R34 cold start revving", "channel": "z", "dur": 120},
    {"id": "eeeeeeeeeee", "title": "Nissan Skyline 2 hour drive", "channel": "z", "dur": 7200},
]
HIGH = [{"id": "fffffffffff", "title": "Nissan Skyline GT-R R34 stock dyno pull", "channel": "d", "dur": 200}]


SUPRA = dict(CAR, code="TOY_SupraRZHE_98", Exhaust_Race="G_I6RST_TOY_2JZ_Race_1_Exh",
             parts=[dict(CAR["parts"][0]), dict(CAR["parts"][1], name="G_I6RST_TOY_2JZ_Race_1_Exh")])
SUPRA_VIDEO = {"id": "sssssssssss", "title": "Toyota Supra MK4 2JZ stock exhaust sound acceleration", "channel": "AutoTopNL",
               "dur": 400}
YT = {"fn": None, "queries": []}


def score_res(path):
    if "ffff" in path:   # dyno: lange trek tot de begrenzer
        return {"summary": "Acc 90", "roles": {"Acc": {"score": 90, "start": 80.0, "end": 85.0, "usable": {"n": 50},
                                                       "alts": [{"score": 50, "start": 90.0, "end": 91.0, "usable": {"n": 9}}]}}}
    good = "aaaa" in path or "ssss" in path
    return {"summary": "Acc 60 · Dec 55 · Idle 70" if good else "Acc 20 · Dec 10 · Idle 40",
            "roles": {
                "Acc": {"score": 60 if good else 20, "start": 10.0, "end": 13.0, "rpm_start": 1000, "rpm_end": 6000,
                        "usable": {"n": 3}, "alts": [{"score": 50, "start": 40.0, "end": 43.0, "usable": {"n": 30}},
                                                     {"score": 45, "start": 41.0, "end": 42.0, "usable": {"n": 20}},
                                                     {"score": 40, "start": 60.0, "end": 63.0, "usable": {"n": 25}}]},
                "Dec": {"score": 55 if good else 10, "start": 20.0, "end": 22.0, "usable": {"n": 40}, "alts": []},
                "Idle": {"score": 70 if good else 40, "start": 1.0, "end": 6.0, "rpm": 800, "alts": []},
                "AccLow": {"score": 30, "start": 70.0, "end": 73.0, "rpm_start": 900, "rpm_end": 3000}}}


def main():
    tmp = Path(tempfile.mkdtemp())
    calls = {"install": [], "build": [], "import": [], "split": [], "fetch": []}
    app = FastAPI()

    @app.get("/api/cars/{code}")
    def car(code: str):
        if code == SUPRA["code"]:
            return SUPRA
        if code != CAR["code"]:
            raise HTTPException(404, "auto niet gevonden")
        return CAR

    @app.get("/api/youtube/search")
    def yt(q: str, n: int = 10):
        calls.setdefault("queries", []).append(q)
        YT["queries"].append(q)
        if "dyno pull" in q or "autobahn" in q:   # aanvulling hoog toerengebied
            return {"results": HIGH if calls.get("hf") else []}
        if any(k in q for k in ("downshift", "lift off", "revving")):   # aanvulling gas los: hier niets
            return {"results": []}
        return {"results": YT["fn"](q) if YT["fn"] else VIDEOS}

    @app.post("/api/youtube/fetch")
    def fetch(body: dict):
        calls["fetch"].append(body["id"])
        return {"path": f"/data/uploads/yt{body['id']}.wav",
                "title": next(v["title"] for v in VIDEOS + HIGH + [SUPRA_VIDEO] if v["id"] == body["id"]),
                "url": "u", "channel": "c"}

    @app.post("/api/recsearch/score")
    def score(body: dict):
        return score_res(body["path"])

    @app.post("/api/audio/analyze-region")
    def region(body: dict):
        usable = {10.0: 3, 40.0: 30, 41.0: 20, 60.0: 25, 20.0: 70, 70.0: 12, 80.0: 50}.get(body["start"], 10)
        if body["start"] in (80.0, 90.0):
            return {"rpm_start": 2600 if body["start"] == 80.0 else 6000, "rpm_end": 7400, "usable": {"n": usable}}
        return {"rpm_start": 1500, "rpm_end": 6500, "usable": {"n": usable}, "guide": {"t": [0, 1], "r": [1500, 6500]}}

    @app.post("/api/audio/best-idle-loop")
    def idle(body: dict):
        if body.get("after_start") and not calls.get("start_ok"):   # ronde 9: geen motorstart in deze nepvideo
            raise HTTPException(400, "geen motorstart gevonden")
        return {"start": 2.0, "end": 6.5, "rpm_median": 1500 if "dddd" in body["path"] else 820}  # dddd = cold start

    @app.post("/api/audio/split")
    def split(body: dict):
        calls["split"].append(body)
        return {s["name"]: {"path": f"/data/uploads/split/{s['name']}.wav"} for s in body["segments"]}

    @app.post("/api/workbench/import-car")
    async def imp(body: dict):
        calls["import"].append(body)
        return {"bank": {"id": "ref" + str(len(calls["import"]))}, "xml_only": body.get("tree") != "mediapc"}

    @app.post("/api/workbench/build")
    async def build(body: dict):
        calls["build"].append(body)
        return {"id": "b0b0b0b0b0b0"}

    @app.get("/api/jobs/{jid}")
    def job(jid: str):
        return {"status": "done", "log": "  [Exh Acc] 94/273 granules bruikbaar, bereik 1717-6167 rpm -> sweep\n"
                                         "  [Exh Dec] 111/188 granules bruikbaar, bereik 1311-5161 rpm\n"
                                         "  [Exh] ! 3 loop(s) nog afwijkend: Acc 6713\n"}

    @app.post("/api/game/install")
    def install(body: dict):
        calls["install"].append(body)
        return {"dry_run": True, "files": [{"rel": "a"}, {"rel": "b"}], "effect": "x"}

    @app.post("/api/ai/audio/clean")
    def ai_clean(body: dict):
        calls.setdefault("clean", []).append(body)
        if Hook.mode == "fail":
            raise HTTPException(503, "AI-worker niet bereikbaar")
        calls["clean_paths"] = body["paths"]
        return {"ok": True, "done": False, "job": {"id": "q1"}, "voice": True, "denoise": 0.5}

    @app.get("/api/ai/queue/{jid}")
    def queue(jid: str):
        return {"status": "done", "result": {"map": {p: p.replace(".wav", "_clean.wav") for p in calls["clean_paths"]}}}

    class Hook:
        mode = "ok"
        waits = []

        @staticmethod
        def ask(plugin, system, user, wait_s=None):
            Hook.waits.append(wait_s)
            if Hook.mode == "fail":
                raise HTTPException(503, "AI niet bereikbaar")
            if Hook.mode == "busy":
                raise HTTPException(503, f"AI bezet (na {wait_s} s wachten): GPU in gebruik door een andere dienst (qwen3.5:9b)")
            if "identify real cars" in system:
                return ('{"model": "Nissan Skyline GT-R R34", "engine": "RB26DETT inline-6 twin-turbo", "cylinders": 6,'
                        '"queries": ["Nissan Skyline GT-R R34 RB26 exhaust", "Sony Xperia review", "Nissan R34 onboard"]}')
            if "choose one recording segment" in system:
                calls.setdefault("pick", []).append(system)
                return '{"index": 0, "why": "koude start met karakter"}'
            if "judge YouTube" in system:
                return '{"ranked": [{"id": "ddddddddddd", "score": 9, "why": "stock cold start"}, {"id": "aaaaaaaaaaa", "score": 8}]}'
            return '{"nl": "Samenvatting NL.", "en": "Summary EN."}'

    class C:
        DATA = tmp
        JOBS = tmp / "jobs"
        ai = Hook()

    # bewaarde build met ruwe opnames (voor "Herbouwen met huidige versie")
    bd = C.JOBS / "abcabcabcabc"
    (bd / "cfg").mkdir(parents=True)
    (bd / "raw").mkdir()
    (bd / "cfg" / "config.json").write_text('{"vehicle": "%s", "channels": {}}' % CAR["code"])
    (bd / "raw" / "1_ytaaaaaaaaaaa.wav").write_bytes(b"x")
    (bd / "raw" / "2_ytddddddddddd.wav").write_bytes(b"x")
    (bd / "raw" / "index.json").write_text('[{"file": "1_ytaaaaaaaaaaa.wav", "title": "Skyline onboard", "url": "u1"},'
                                           ' {"file": "2_ytddddddddddd.wav", "title": "cold", "query": "cold start"},'
                                           ' {"file": "3_weg.wav", "title": "bestaat niet"}]')

    A.register(app, C)
    with TestClient(app) as cl:
        run_all(cl, app, calls, Hook, region, job)


def run_all(cl, app, calls, Hook, region, job):

    # --- losse functies
    check(A.cyl_from("G_I6TT_Asian_Street_3_Exh") == 6 and A.cyl_from("G_V8NM_BMW_S54") == 8
          and A.cyl_from("G_F6RST_POR") == 6, "cilinders uit banknaam")
    mw = ["nissan"]
    s = {v["id"]: A.title_score(v, mw) for v in VIDEOS}
    check(s["aaaaaaaaaaa"] > s["ddddddddddd"] > s["bbbbbbbbbbb"] and s["ccccccccccc"] < 4 and s["eeeeeeeeeee"] == 0,
          f"titelregels: stock/onboard hoog, getuned/game/te lang laag {s}")
    pl = A.parse_build_log(job("x")["log"])
    check(pl["granules"]["Exh Acc"] == {"n": 94, "of": 273, "lo": 1717, "hi": 6167} and pl["odd"] == {"Exh": 3}, "buildlog lezen")

    def wait(jid):
        for _ in range(200):
            j = cl.get(f"/api/autoaudio/jobs/{jid}").json()
            if j["state"] != "running":
                return j
            time.sleep(0.05)
        raise AssertionError("taak blijft lopen")

    # --- R3-1: trimcodes uit de game (RZHE) eruit, wens telt mee
    check(A.simplify_name("Toyota Supra RZHE 1998") == "Toyota Supra 1998"
          and A.simplify_name("BMW M3 E46 CSL 2003") == "BMW M3 E46 CSL 2003", "trimcode weg, merk/CSL blijven")
    check(A.wish_terms("Supra MK4 (A80) met 2JZ-GTE") == ["Supra", "MK4", "A80", "2JZ-GTE"], "wens: namen/codes")
    rq = A.rule_queries("Toyota", "Toyota Supra RZHE 1998", "")
    check(rq and all("RZHE" not in q for q in rq), f"regels zoeken zonder trimcode: {rq}")
    rq = A.rule_queries("Toyota", "Toyota Supra RZHE 1998", "Supra MK4 (A80) met 2JZ-GTE")
    check(rq[0] == "Toyota Supra MK4 A80 2JZ-GTE exhaust sound", f"wens telt mee voor de regels: {rq}")
    t = {"title": "Toyota Supra MK4 2JZ cold start", "dur": 300}
    check(A.title_score(t, ["toyota"], "Supra MK4 met 2JZ") > A.title_score(t, ["toyota"], ""), "wens in titelscore")
    check(A.invented_numbers("Acc 94/273, 600 pk", '{"n": 94, "of": 273}') == ["600"], "verzonnen getallen herkend")

    # --- met AI
    check(cl.post("/api/autoaudio/start", json={"code": "XXX_Nope_99"}).status_code == 404, "onbekende auto: 404")
    check(cl.post("/api/autoaudio/start", json={"code": "bad code"}).status_code == 400, "ongeldige code: 400")
    r = cl.post("/api/autoaudio/start", json={"code": CAR["code"], "wish": "origineel", "max_videos": 2})
    check(r.status_code == 200, "gestart")
    j = wait(r.json()["id"])
    check(j["state"] == "done", f"klaar: {j.get('error')}")
    check(j["ai_used"] == ["auto", "titels", "idle", "opschonen", "uitleg"],
          f"AI gebruikt voor auto, titels, idle-keuze, opschonen, uitleg: {j['ai_used']}")
    check(j["car"]["model"] == "Nissan Skyline GT-R R34" and j["car"]["cyl"] == 6, "AI-model, cilinders uit bank")
    check(all("nissan" in q.lower() for q in j["car"]["queries"]) and len(j["car"]["queries"]) == 2,
          "zoekopdracht over een ander product weggelaten")
    check(calls["fetch"] == ["aaaaaaaaaaa", "ddddddddddd", "ddddddddddd"],
          f"regels + AI samen, max 2 video's, daarna de cold start-video: {calls['fetch']}")
    check(next(v for v in j["videos"] if v["id"] == "ddddddddddd")["ai"] == 9.0, "AI-oordeel per video bewaard")
    check(j["cuts"]["Acc"]["start"] == 40.0 and j["cuts"]["Acc"]["usable"] == 30,
          "Acc: beste stuk met te weinig bruikbare cycli overgeslagen")
    b = calls["build"][-1]
    acc = b["sources"]["Acc"]
    check(len(acc["extra"]) == 3 and acc["extra"][0]["path"].endswith("AccX1_clean.wav"), "extra Acc-stukken (AccLow eerst)")
    check(acc["path"].endswith("_clean.wav") and b["ai_clean"]["files"] == len(set(calls["clean_paths"])),
          "bestaande AI-bewerking (/api/ai/audio/clean) op alle knipsels")
    check(b["sources"]["Dec"]["gain_db"] == 6.0 and all(p["sources"]["Dec"]["gain_db"] == 6.0 for p in b["parts"])
          and "spectacle" not in b, "gas los +6 dB (bestaand 'Dec luider' per bron), geen spektakel bij wens 'origineel'")
    check(j["cuts"]["Idle"]["cold"] and j["cuts"]["Idle"]["measured_rpm"] == 1500 and b["sources"]["Idle"]["rpm"] == 850
          and b["sources"]["Idle"]["gain"] == 4.0, "cold start als idle: hoog koud stationair -> 850 rpm, x4")
    check(j["choices"]["Idle"].startswith("AI:") and j["cold_videos"], "AI koos het idle-stuk, cold start-video bewaard")
    starts = [c["start"] for sp in calls["split"] for c in sp["segments"] if c["name"].startswith("Acc")]
    check(41.0 not in starts and 70.0 in starts, f"overlappend alternatief niet gebruikt, AccLow wel: {starts}")
    check(b["own_copy"] and b["name"] == CAR["code"] and b["levels"] == ["Stock", "Street", "Sport"]
          and [p["part"] for p in b["parts"]] == ["Eng", "Int"] and b["cyl"] == 6, "build: eigen kopie Exh+Eng+Int")
    check(b["sources"]["Acc"]["guide"], "guide mee")
    check(b["reference_id"] == "ref" + str(len(calls["import"])), "referentiebank = laatste import (Exh)")
    check(calls["import"][0] == {"code": CAR["code"], "engine": "G_I6RST_NIS_RB26_Race_1_Exh", "tree": "mediapc"},
          "basis: niet-versleutelde mediapc-bank verkozen")
    check(calls["import"][-1]["engine"] == "G_I6RST_NIS_RB26_Race_1_Exh", "Exh-basis als laatste geïmporteerd")
    check(calls["install"] and all(x.get("dry_run") is True for x in calls["install"]), "installatie alleen als proefrun")
    check(len(j["install_plan"]["files"]) == 2 and j["summary"]["nl"] == "Samenvatting NL.", "proefrun + AI-samenvatting")
    check(j["quality"]["granules"]["Exh Dec"]["n"] == 111, "kwaliteit in de taak")

    # --- R3-9: AI-uitleg met verzonnen getallen -> sjabloon
    orig_ask = Hook.ask

    def lying(plugin, system, user):
        if "summary" in system:
            return '{"nl": "Deze R34 heeft 650 pk en een Akrapovic-uitlaat.", "en": "650 hp."}'
        return orig_ask(plugin, system, user)
    Hook.ask = staticmethod(lying)
    j = wait(cl.post("/api/autoaudio/start", json={"code": CAR["code"], "max_videos": 1}).json()["id"])
    check(j["state"] == "done" and "Gebouwd voor" in j["summary"]["nl"] and "uitleg" not in j["ai_used"]
          and any("getallen" in x["nl"] for x in j["log"]), "verzonnen uitleg geweigerd, sjabloon gebruikt")
    Hook.ask = staticmethod(orig_ask)

    # --- R3-1: Supra RZHE zonder wens: AI en regels vinden niets met RZHE -> eenvoudiger zoeken
    YT["fn"] = lambda q: [] if "RZHE" in q or "2JZ" not in q and "Supra 1998" not in q else [SUPRA_VIDEO]
    YT["queries"].clear()
    mode = Hook.mode
    Hook.mode = "fail"
    j = wait(cl.post("/api/autoaudio/start", json={"code": SUPRA["code"], "max_videos": 1}).json()["id"])
    check(j["state"] == "done", f"Supra zonder wens: klaar ({j.get('error')}), zoekopdrachten {YT['queries']}")
    check(not any("RZHE" in q for q in YT["queries"]), f"nooit op RZHE gezocht: {YT['queries']}")
    YT["fn"] = lambda q: []
    j = wait(cl.post("/api/autoaudio/start", json={"code": SUPRA["code"], "max_videos": 1}).json()["id"])
    check(j["state"] == "error" and "wens" in j["error"] and any("eenvoudiger" in x["nl"] for x in j["log"]),
          f"echt niets: terugval geprobeerd en tip over de wens: {j.get('error')}")
    YT["fn"] = None
    Hook.mode = mode

    # --- R9 1.12A: AI bezet -> eerste stap wacht lang, volgende kort; 'AI was bezet' in taak en log
    Hook.mode, Hook.waits = "busy", []
    j = wait(cl.post("/api/autoaudio/start", json={"code": CAR["code"], "max_videos": 1}).json()["id"])
    check(j["state"] == "done" and set(j["ai_used"]) <= {"opschonen"}, f"bezet: klaar met regels ({j.get('error')} {j['ai_used']})")
    check(j.get("ai_busy") and j["ai_busy"]["steps"][:2] == ["auto", "titels"] and "qwen3.5:9b" in j["ai_busy"]["reason"],
          f"bezet: stappen en reden bewaard {j.get('ai_busy')}")
    check(Hook.waits[0] == A.AI_BUSY_WAIT and all(w == A.AI_BUSY_WAIT_AGAIN for w in Hook.waits[1:]),
          f"bezet: eerst {A.AI_BUSY_WAIT} s wachten, daarna {A.AI_BUSY_WAIT_AGAIN} s: {Hook.waits}")
    check(any("was bezet" in x["nl"] for x in j["log"]) and any("was busy" in x["en"] for x in j["log"]), "bezet: log NL/EN")
    html = (ROOT / "ui/fh6-autoaudio.html").read_text()
    check("aibusy" in html and "j.ai_busy" in html, "pagina toont 'AI was bezet'")
    Hook.mode = "ok"

    # --- AI faalt -> regels
    Hook.mode = "fail"
    calls["fetch"].clear()
    j = wait(cl.post("/api/autoaudio/start", json={"code": CAR["code"], "max_videos": 1}).json()["id"])
    check(j["state"] == "done" and j["ai_used"] == [], "zonder AI: klaar met regels")
    check(calls["fetch"] == ["aaaaaaaaaaa", "ddddddddddd"], f"regels kiezen de stock-onboardvideo (+ cold start): {calls['fetch']}")
    check(j["choices"]["Idle"] == "cold start (regels)" and any("AI-bewerking niet gebruikt" in x["nl"] for x in j["log"])
          and not calls["build"][-1]["sources"]["Acc"]["path"].endswith("_clean.wav"),
          "zonder AI: cold start via regels, knipsels onbewerkt")
    check("Gebouwd voor" in j["summary"]["nl"] and "Built for" in j["summary"]["en"], "sjabloon-samenvatting NL/EN")
    check(any("AI (auto) niet gebruikt" in x["nl"] for x in j["log"]), "verslag meldt terugval")
    # use_ai uit
    Hook.mode = "ok"
    j = wait(cl.post("/api/autoaudio/start", json={"code": CAR["code"], "use_ai": False, "max_videos": 1}).json()["id"])
    check(j["ai_used"] == [], "AI uitgevinkt: niet gebruikt")
    # opties: geen cold start, spektakel via wens, idle-versterking, geen dec-boost
    n_clean = len(calls.get("clean", []))
    j = wait(cl.post("/api/autoaudio/start", json={"code": CAR["code"], "max_videos": 1, "wish": "rauw", "cold_start": False,
                                                   "idle_gain": 3, "dec_boost": False, "ai_clean": False}).json()["id"])
    b = calls["build"][-1]
    check(j["state"] == "done" and b["spectacle"] == "dec" and "gain_db" not in b["sources"]["Dec"], "wens 'rauw': spektakel bij gas los aan")
    check(b["sources"]["Idle"]["rpm"] == 820 and b["sources"]["Idle"]["gain"] == 3.0 and not j["cuts"]["Idle"]["cold"],
          "zonder cold start: gewoon stationair, eigen idle-versterking")
    check(len(calls.get("clean", [])) == n_clean, "AI-bewerking uitgevinkt: niet aangeroepen")
    check(cl.post("/api/autoaudio/start", json={"code": CAR["code"], "idle_gain": 20}).status_code == 400, "idle-versterking begrensd")
    check(A.wants_spectacle("lekker RAUW") and not A.wants_spectacle("origineel"), "spektakel-wens herkend")

    # --- hoog toerengebied aanvullen (les Mustang GT '24): lange dynotrek tot 7400 rpm erbij
    check(not j.get("high_fill") or not j["high_fill"]["added"], "zonder dynovideo: niets aangevuld")
    calls["hf"] = True
    j = wait(cl.post("/api/autoaudio/start", json={"code": CAR["code"], "max_videos": 1}).json()["id"])
    b = calls["build"][-1]
    ex = b["sources"]["Acc"]["extra"]
    check(j["state"] == "done" and j["high_fill"]["top_before"] == 6500 and len(j["high_fill"]["added"]) == 1
          and j["high_fill"]["added"][0]["rpm"] == [2600, 7400], f"hoog bereik aangevuld: {j.get('high_fill')}")
    check(ex[-1]["rpm_end"] == 7400 and len(ex) >= 2 and all(p["sources"]["Acc"]["extra"][-1]["rpm_end"] == 7400 for p in b["parts"]),
          "lange trek als extra Acc-stuk op alle onderdelen (boven MAX_EXTRA)")
    check(any(r.get("query") == "hoog bereik" for r in b["raw"]), "dynovideo in raw")
    check(A.high_fill_pick([{"rpm_start": 6000, "rpm_end": 7400, "usable": 40, "path": "p", "start": 0, "end": 1},
                            {"rpm_start": 2500, "rpm_end": 6700, "usable": 40, "path": "p", "start": 5, "end": 9},
                            {"rpm_start": 2500, "rpm_end": 7300, "usable": 3, "path": "p", "start": 20, "end": 25}], 6500) == [],
          "aanvullen: korte trek, te laag en te weinig cycli geweigerd")
    j = wait(cl.post("/api/autoaudio/start", json={"code": CAR["code"], "max_videos": 1, "high_fill": False}).json()["id"])
    check(j["state"] == "done" and not j.get("high_fill"), "hoog bereik aanvullen uitgevinkt")
    calls["hf"] = False

    # --- "Herbouwen met huidige versie": bewaarde ruwe opnames, geen nieuwe zoekopdracht
    nq, nf = len(calls["queries"]), len(calls["fetch"])
    r = cl.post("/api/autoaudio/start", json={"from_build": "abcabcabcabc"})
    check(r.status_code == 200, f"herbouwen gestart: {r.text[:200]}")
    j = wait(r.json()["id"])
    b = calls["build"][-1]
    q_new = calls["queries"][nq:]
    check(j["state"] == "done" and j["from_build"] == "abcabcabcabc" and j["code"] == CAR["code"], f"herbouwd: {j.get('error')}")
    check(not any(q.startswith("Nissan Skyline GT-R R34 RB26") for q in q_new) and any("cold start" in q for q in q_new),
          f"geen nieuwe videozoektocht, wel cold start opnieuw: {q_new}")
    check(calls["fetch"][nf:] == ["ddddddddddd"], f"alleen de cold start opnieuw opgehaald: {calls['fetch'][nf:]}")
    check(len(j["scores"]) == 1 and j["scores"][0]["title"] == "Skyline onboard", "bewaarde opname gescoord (cold start en ontbrekend bestand overgeslagen)")
    check(b["spectacle"] == "dec" if j["opts"]["spectacle"] else b["sources"]["Dec"]["gain_db"] == 6.0, "huidige pijplijn: dec +6")
    check(b["sources"]["Acc"]["path"].endswith("_clean.wav") and j["cuts"]["Idle"]["cold"], "huidige pijplijn: AI-bewerking en cold start")
    check(calls["install"][-1]["dry_run"] is True, "herbouwen installeert niets")
    check(cl.post("/api/autoaudio/start", json={"from_build": "nietbestaand"}).status_code == 400, "ongeldige build-id: 400")
    check(cl.post("/api/autoaudio/start", json={"from_build": "000000000000"}).status_code == 404, "build zonder ruwe opnames: 404")
    check(any(x.get("from_build") == "abcabcabcabc" for x in cl.get("/api/autoaudio/jobs").json()), "lijst toont herbouw")

    # --- geen bruikbaar Dec -> nette fout
    orig = score_res.__code__
    region_routes = [r for r in app.routes if getattr(r, "path", "") == "/api/audio/analyze-region"]

    def bad_region(body: dict):
        return {"rpm_start": 1500, "rpm_end": 6500, "usable": {"n": 2}, "guide": None}
    region_routes[0].endpoint = bad_region
    j = wait(cl.post("/api/autoaudio/start", json={"code": CAR["code"], "max_videos": 1}).json()["id"])
    check(j["state"] == "error" and "geen bruikbaar Acc-stuk" in j["error"], f"te weinig bruikbare cycli: duidelijke fout ({j.get('error')})")
    region_routes[0].endpoint = region

    # --- stoppen
    def slow_score(body: dict):
        time.sleep(0.6)
        return score_res(body["path"])
    [r for r in app.routes if getattr(r, "path", "") == "/api/recsearch/score"][0].endpoint = slow_score
    jid = cl.post("/api/autoaudio/start", json={"code": CAR["code"], "max_videos": 2}).json()["id"]
    check(cl.post("/api/autoaudio/start", json={"code": CAR["code"]}).status_code == 409, "tweede taak tegelijk: 409")
    cl.post(f"/api/autoaudio/jobs/{jid}/cancel")
    j = wait(jid)
    check(j["state"] == "cancelled", "gestopt")
    lst = cl.get("/api/autoaudio/jobs").json()
    check(len(lst) >= 10 and lst[0]["id"] == jid, f"lijst eerdere taken ({len(lst)})")
    html = (ROOT / "ui/fh6-autoaudio.html").read_text()
    check("/api/autoaudio/start" in html and "I18N.add" in html, "pagina NL/EN")
    check("fh6-autoaudio.html" in (ROOT / "ui/fh6.html").read_text()
          and "fh6-autoaudio.html" in (ROOT / "ui/fh6-audio.html").read_text(), "links op FH6 en FH6 Audio")
    check("cold_start" in html and "spectacle" in html and "ai_clean" in html and "high_fill" in html, "pagina: nieuwe opties")
    check("data-sv=\"refresh:" in (ROOT / "ui/fh6-audio.html").read_text() and "from_build" in (ROOT / "ui/fh6-audio.html").read_text()
          and "Herbouwen met huidige versie" in (ROOT / "ui/fh6-audio.html").read_text(), "Bewaarde mods: knop Herbouwen met huidige versie")
    au = (ROOT / "ui/fh6-audio.html").read_text()
    check("rbSpectacle" in au and "idle_source" in au, "Herbouwen: spektakel en idle vervangen in de UI")
    try:
        from plugins import audio_workbench as W
    except ImportError as e:
        print("(audio_workbench niet importeerbaar hier:", e, ")")
    else:
        check(W.spectacle_value("dec")["pop_density"] == 3.5 and W.spectacle_value("off") is None
              and W.spectacle_value("race") == "race", "spektakelwaarden")
        try:
            W.spectacle_value({"pop_density": 99})
            check(False, "spektakel buiten bereik geweigerd")
        except HTTPException:
            check(True, "spektakel buiten bereik geweigerd")
    print("ALLES OK")
    del orig


if __name__ == "__main__":
    main()
