"""Tests voor 'Opname zoeken' (plugin fh6_recsearch, testronde 4 deel 2).

    python tests/test_fh6_recsearch.py

- zoeknaam uit de autocode, startlijst per auto, voorkeurskanalen bewaren
- voor-score op titel/kanaal/duur met badges (onboard, muziek, praten, aftermarket, Doppler, game)
- 'eerder gebruikt' uit de ruwe opnames van een build voor dezelfde auto
- score na download op een synthetische opname (idle, sweep omhoog, sweep omlaag): regio's, clipping, praten
- R5-9 rustig optrekken: zoekknop, voor-score met focus 'low', 'Acc laag' (1000-3500 rpm), turbo uit de autolijst
- R6-1 modelnaam en fabriekswaarde per auto, R6-2 tuning (stage, remap, vermogen boven de fabriekswaarde, merkkanalen)
- R6-3 score als achtergrondtaak: voortgang, snelle score bij lange opnames, daarna de volledige
- R8-2 geheugen (kwaliteitscontrole in blokken, float32), geheugenbudget voor zware analyses, curve op de achtergrond"""
import json
import os
import sys
import tempfile
import time
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "vendor" / "fh6synth"
TMP = Path(tempfile.mkdtemp(prefix="modlab_rs_"))
os.environ["MODLAB_DATA"] = str(TMP / "data")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TOOL))

from fastapi.testclient import TestClient  # noqa: E402
from scipy.signal import butter, lfilter  # noqa: E402

import app as modlab  # noqa: E402
from plugins import fh6_recsearch as RS  # noqa: E402

client = TestClient(modlab.app)
DATA, JOBS, UPLOAD = modlab.C.DATA, modlab.C.JOBS, modlab.C.UPLOAD
SR = 48000
fails = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FOUT ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        fails.append(name)


def write_wav(path, x):
    path.parent.mkdir(parents=True, exist_ok=True)
    y = np.clip(x, -1, 1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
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


def speech_like(sec, seed=0):
    """Spraakachtig testsignaal: stemhebbende lettergrepen (grondtoon 105-145 Hz, drie formanten) van 0,12-0,3 s
    in groepjes van 2-4, met korte pauzes ertussen en wat ruis (geen echte stem, wel het ritme)."""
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
            f0 = rng.uniform(105, 145)
            ph = np.cumsum(np.full(L, f0)) / SR
            exc = (np.diff(np.floor(ph), prepend=0) > 0).astype(float)
            seg = sum(reson(exc, rng.uniform(lo, hi), bw) for lo, hi, bw in ((300, 800, 80), (900, 2200, 120), (2400, 3000, 180)))
            if rng.random() < 0.4:
                b, a = butter(2, [3000 / (SR / 2), 6000 / (SR / 2)], "band")
                nz = lfilter(b, a, rng.standard_normal(L)) * 0.3
                nz[int(0.08 * SR):] = 0
                seg += nz
            out[i:i + L] += seg * np.sin(np.pi * np.arange(L) / L) ** 0.7
            i += L + int(rng.uniform(0.03, 0.08) * SR)
        i += int(rng.uniform(0.2, 0.5) * SR)
    out /= np.max(np.abs(out))
    return out + 0.01 * rng.standard_normal(n)


# ---------------------------------------------------------------- zoeknaam en startlijst
check("model uit code: BMW_M3_21 -> BMW M3 2021", RS.model_from_code("BMW_M3_21") == "BMW M3 2021", RS.model_from_code("BMW_M3_21"))
check("model uit code: FER_458Speciale_14 -> Ferrari 458 Speciale 2014",
      RS.model_from_code("FER_458Speciale_14") == "Ferrari 458 Speciale 2014", RS.model_from_code("FER_458Speciale_14"))
check("model uit code: onbekend merk blijft leesbaar", RS.model_from_code("XYZ_Foo") == "XYZ Foo", RS.model_from_code("XYZ_Foo"))
check("model uit code: C63AMGCoupe en GT3RS in losse woorden", RS.model_from_code("MER_C63AMGCoupe_16") == "Mercedes C63 AMG Coupe 2016"
      and RS.model_from_code("POR_911GT3RS_19") == "Porsche 911 GT3 RS 2019", (RS.model_from_code("MER_C63AMGCoupe_16"),
                                                                             RS.model_from_code("POR_911GT3RS_19")))
known = RS.load_known()
car, vids = RS.known_for(known, "BMW_M3_21")
check("startlijst: M3 G80 met 3 video's (AutoTopNL, Speedhaus, dyno)", car and car["model"] == "BMW M3 G80" and len(vids) == 3,
      [v["id"] for v in vids])
car, vids = RS.known_for(known, "MER_AMGGTR_17")
check("startlijst: AMG GT R met Automann-TV en Fi-varianten", car and {"Sve8Lz4iqHw", "SwH-X61k9AU", "WbvereK82iw"} <= {v["id"] for v in vids})
check("startlijst: 458 via codepatroon", RS.known_for(known, "FER_458Speciale_14")[0] is not None)
check("startlijst: andere auto heeft niets", RS.known_for(known, "AUD_R8_20") == (None, []))
car, vids = RS.known_for(known, "MER_C63AMGCoupe_16")
c63acc = next((v for v in vids if v["id"] == "KLFesRJsyX4"), {}).get("roles", {}).get("Acc", {})
check("startlijst: C63 (testronde 5) met AutoTopNL-Acc, bruikbaar pas vanaf 3697 rpm", car and car["model"] == "Mercedes-AMG C63 S Coupe"
      and {"KLFesRJsyX4", "ZMiihDXx8u0", "fw-1Jr4O8DE"} == {v["id"] for v in vids} and c63acc.get("usable_rpm") == [3697, 6598], vids)
check("startlijst: alleen metadata (geen audiobestanden)", all(set(v) <= {"id", "car", "channel", "dur", "title", "build", "roles",
                                                                         "aftermarket", "note", "note_en", "title_known"}
                                                                for v in known["videos"]))
check("youtube-id uit link", RS.yt_id("https://www.youtube.com/watch?v=O89GPMfQzRw&t=3") == "O89GPMfQzRw"
      and RS.yt_id("https://youtu.be/-2sEqf3erU4") == "-2sEqf3erU4" and RS.yt_id("geen link") is None)

# ---------------------------------------------------------------- voor-score
kid = {v["id"]: v for v in known["videos"]}
P = lambda title, ch="", dur=200, role="", model="", vid="x", aft=False: RS.prescore(  # noqa: E731
    {"id": vid, "title": title, "channel": ch, "dur": dur}, role, model, RS.DEFAULT_PREFS, kid, aft)
good = P("BMW M3 G80 Competition - SOUND ACCELERATION & TOP SPEED", "AutoTopNL", 216, "Acc", "BMW M3 G80", "O89GPMfQzRw")
check("voor-score: bekende goede Acc-video van voorkeurskanaal hoog", good["score"] >= 85, good)
check("voor-score: badges voorkeurskanaal + eerder beoordeeld", {"channel", "known"} <= {b["key"] for b in good["badges"]}, good["badges"])
plain = P("BMW M3 G80 acceleration onboard", "SomeChannel", 240, "Acc", "BMW M3 G80")
review = P("BMW M3 G80 review vs Mercedes C63 - is it worth it?", "SomeChannel", 900, "Acc", "BMW M3 G80")
check("voor-score: onboard 1-6 min boven review/vs", plain["score"] > review["score"] + 30, (plain["score"], review["score"]))
check("voor-score: review krijgt 'veel praten?'", "talk" in {b["key"] for b in review["badges"]})
check("voor-score: onboard-badge", "onboard" in {b["key"] for b in plain["badges"]})
music = P("BMW M3 G80 cinematic edit 4K (music)", "", 180, "Acc", "BMW M3 G80")
check("voor-score: muziek/edit lager en badge 'muziek?'", music["score"] < plain["score"] - 20 and "music" in {b["key"] for b in music["badges"]})
pure = P("BMW M3 G80 pure SOUND cold start", "Automann-TV", 215, "Idle", "BMW M3 G80")
check("voor-score: pure sound -> 'geen muziek?' en Idle hoog", "nomusic" in {b["key"] for b in pure["badges"]} and pure["score"] >= 80, pure)
aft = P("BMW M3 G80 with Akrapovic exhaust - REVS", "", 120, "Dec", "BMW M3 G80")
aft_ok = P("BMW M3 G80 with Akrapovic exhaust - REVS", "", 120, "Dec", "BMW M3 G80", aft=True)
check("voor-score: Akrapovic -> aftermarket-badge en lager", "aftermarket" in {b["key"] for b in aft["badges"]}
      and aft_ok["score"] - aft["score"] == 30, (aft["score"], aft_ok["score"]))
check("voor-score: 'Fi exhaust' en 'straight pipe' herkend", all(RS.AFTERMARKET_RX.search(t) for t in
      ("AMG GT R Fi Exhaust", "M3 straight piped", "decat downpipe", "custom exhaust")))
check("voor-score: 'Valvetronic' alleen is geen aftermarket (BMW-techniek)", not RS.AFTERMARKET_RX.search("BMW valvetronic engine"))
check("voor-score: bekende aftermarket-video krijgt de badge ook zonder woord in de titel",
      "aftermarket" in {b["key"] for b in P("VALVETRONIC BMW G80 M3 EXHAUST SOUND + INSTALL", "Speedhaus", 395, "Idle",
                                             "BMW M3 G80", "-2sEqf3erU4")["badges"]})
fly = P("BMW M3 G80 fly by sound", "", 90, "Dec", "BMW M3 G80")
check("voor-score: fly-by krijgt Doppler-waarschuwing", "doppler" in {b["key"] for b in fly["badges"]})
game = P("Forza Horizon 6 - BMW M3 G80 sound", "", 300, "Acc", "BMW M3 G80")
check("voor-score: game-video laag", game["score"] < 40 and "game" in {b["key"] for b in game["badges"]}, game["score"])
longv = P("BMW M3 G80 acceleration onboard", "", 3600, "Acc", "BMW M3 G80")
check("voor-score: video > 30 min 'te lang'", "long" in {b["key"] for b in longv["badges"]} and longv["score"] < plain["score"] - 40)
other = P("Audi RS6 acceleration onboard", "", 200, "Acc", "BMW M3 G80")
check("voor-score: ander model lager + badge", other["score"] < plain["score"] and "model" in {b["key"] for b in other["badges"]})
dyno = P("Stock 2022 g80 m3 Dyno", "", 600, "Acc", "BMW M3 G80", "e_4_S4gzaZ0")
check("voor-score: bekend onbruikbaar (dyno) laag", dyno["score"] < 20, dyno["score"])
nb = P("BMW M3 G80 acceleration onboard", "", None, "", "BMW M3 G80")
check("voor-score: zonder duur en zonder rol werkt (beste rol)", nb["score"] == max(nb["roles"].values()))

r = client.post("/api/recsearch/prescore", json={"role": "Acc", "model": "BMW M3 G80", "results": [
    {"id": "O89GPMfQzRw", "title": "BMW M3 G80 Competition - SOUND ACCELERATION & TOP SPEED", "channel": "AutoTopNL", "dur": 216},
    {"id": "aaaaaaaaaaa", "title": "BMW M3 review", "channel": "x", "dur": 1200}]})
check("API voor-score: 2 resultaten, goede eerst hoger", r.status_code == 200 and r.json()["results"][0]["score"]
      > r.json()["results"][1]["score"], r.text[:300])
check("API voor-score: zonder results -> 400", client.post("/api/recsearch/prescore", json={}).status_code == 400)

# R6-2: tuning en vermogen boven de fabriekswaarde
check("R6-2: vermogen uit de titel (HP, PS, 1.000 PS, kW, whp)", [RS.title_hp(t) for t in (
    "C63 983 HP BRUTAL", "C63 S 510 PS", "C63 S 1.000 PS Monster", "375 kW", "700+ whp E85", "0-280 km/h", "C63 S 2016")]
      == [983, 503, 986, 503, 824, None, None], [RS.title_hp(t) for t in ("C63 983 HP BRUTAL", "C63 S 510 PS", "C63 S 1.000 PS Monster",
                                                                           "375 kW", "700+ whp E85", "0-280 km/h", "C63 S 2016")])
check("R6-2: boven de fabriekswaarde pas vanaf +10 %", RS.over_factory("983 HP", 503) == 983 and RS.over_factory("510 PS", 503) is None
      and RS.over_factory("550 hp", 503) is None and RS.over_factory("560 hp", 503) == 560 and RS.over_factory("983 HP", None) is None)
T = lambda title, ch="AutoTopNL", role="Acc", hp=503, aft=False: RS.prescore(  # noqa: E731
    {"id": "t", "title": title, "channel": ch, "dur": 200}, role, "Mercedes-AMG C63 S Coupe", RS.DEFAULT_PREFS, {}, aft, "", hp)
stock_t, hp_t = T("Mercedes-AMG C63 S Coupe BRUTAL Acceleration!"), T("Mercedes-AMG C63 S Coupe 983 HP BRUTAL Acceleration!")
check("R6-2: '983 HP' bij 503 pk fabriek: badge 'getuned?' en 20 lager (ook als de rest al 100 haalt)",
      stock_t["score"] == 100 and hp_t["score"] == 80 and "tuned" in {b["key"] for b in hp_t["badges"]}
      and any("983 pk" in w[0] and "503" in w[0] for w in hp_t["why"]), (stock_t["score"], hp_t["score"], hp_t["why"]))
check("R6-2: zonder fabriekswaarde telt het vermogen niet", "tuned" not in {b["key"] for b in T(
    "Mercedes-AMG C63 S Coupe 983 HP BRUTAL Acceleration!", hp=None)["badges"]})
st1, st0 = T("C63 S AMG Stage 1 Launch Control"), T("C63 S AMG Launch Control")
check("R6-2: 'Stage 1' getuned en 20 lager", st0["score"] - st1["score"] == 20 and "tuned" in {b["key"] for b in st1["badges"]},
      (st0["score"], st1["score"]))
check("R6-2: stage 2, remap, E85, bigger turbos, ECU tune herkend als tuning", all(RS.TUNE_RX.search(t) for t in (
    "C63 Stage 2", "C63 stage2+", "remapped C63", "C63 on E85", "C63 bigger turbos", "ECU tune C63", "C63 chiptuning")))
check("R6-2: gewone titels zijn geen tuning", not any(RS.TUNE_RX.search(t) for t in (
    "C63 S acceleration onboard", "C63 cold start", "C63 0-280 km/h", "C63 Stage 4 rally")))
check("R6-2: 'Stage 2' is geen uitlaat-badge meer, wel getuned", {b["key"] for b in T("C63 S Stage 2 revs", role="Dec")["badges"]}
      & {"aftermarket", "tuned"} == {"tuned"})
arm, arm0 = T("Mercedes-AMG C63 S Coupe W205 cold start", "ARMYTRIX", "Idle"), T("Mercedes-AMG C63 S Coupe W205 cold start", "Iemand", "Idle")
check("R6-2: kanaal van Armytrix telt als aftermarket (-30)", "aftermarket" in {b["key"] for b in arm["badges"]}
      and arm0["score"] - arm["score"] == 30, (arm0["score"], arm["score"]))
check("R6-2: Akrapovič- en Capristo-kanaal ook", all("aftermarket" in {b["key"] for b in T("C63 cold start", ch, "Idle")["badges"]}
                                                    for ch in ("Akrapovič", "Capristo Exhaust Systems")))
both = T("Stage 2 C63 S AMG 750 HP with Armytrix decat")
check("R6-2: tuning + andere uitlaat samen -50", T("C63 S AMG")["score"] - both["score"] >= 45, both)
okt = T("Mercedes-AMG C63 S Coupe 983 HP BRUTAL Acceleration!", aft=True)
check("R6-2: 'ook aftermarket' haalt de strafpunten weg, de badge blijft", okt["score"] == 100 and "tuned" in {b["key"] for b in okt["badges"]})
r = client.post("/api/recsearch/prescore", json={"role": "Acc", "model": "Mercedes-AMG C63 S Coupe", "vehicle": "MER_C63AMGCoupe_16",
                                                  "results": [{"id": "a", "title": "Mercedes-AMG C63 S Coupe 983 HP BRUTAL Acceleration!",
                                                               "channel": "x", "dur": 200}]})
check("API voor-score: fabriekswaarde van de auto uit de startlijst (C63 503 pk)", r.status_code == 200 and r.json()["hp"] == 503
      and "tuned" in {b["key"] for b in r.json()["results"][0]["badges"]}, r.text[:300])
r = client.post("/api/recsearch/prescore", json={"role": "Acc", "hp": 1200, "vehicle": "MER_C63AMGCoupe_16",
                                                  "results": [{"id": "a", "title": "C63 983 HP", "channel": "x", "dur": 200}]})
check("API voor-score: meegegeven fabriekswaarde wint", r.json()["hp"] == 1200 and "tuned" not in {b["key"] for b in r.json()["results"][0]["badges"]})

# R5-9: rustig optrekken (focus 'low')
C63 = "Mercedes-AMG C63 S Coupe"
L = lambda title, dur=240, vid="x", focus="low": RS.prescore({"id": vid, "title": title, "channel": "", "dur": dur}, "Acc", C63,  # noqa: E731
                                                            RS.DEFAULT_PREFS, kid, False, focus)
lo_rpm = L("Mercedes-AMG C63 S Coupe low rpm acceleration sound")
pov = L("Mercedes-AMG C63 S Coupe POV drive | pure sound", 620)
launch = L("Mercedes-AMG C63 S launch control 0-300 km/h", 200)
check("rustig optrekken: 'low rpm' en 'POV drive' ruim boven launch/0-300", min(lo_rpm["score"], pov["score"]) >= launch["score"] + 25,
      (lo_rpm["score"], pov["score"], launch["score"]))
check("rustig optrekken: badges 'laag toerental' en 'vooral hoog toerental?'", "low" in {b["key"] for b in lo_rpm["badges"]}
      and "high" in {b["key"] for b in launch["badges"]} and lo_rpm.get("focus") == "low", (lo_rpm["badges"], launch["badges"]))
check("rustig optrekken: zonder focus blijft launch een goede Acc-titel", L("Mercedes-AMG C63 S launch control 0-300 km/h", 200,
      focus="")["score"] > launch["score"] + 20)
check("rustig optrekken: rit van 6-15 min telt niet tegen", pov["score"] >= L("Mercedes-AMG C63 S Coupe POV drive | pure sound", 240)["score"] - 5)
gtr = L("2019 AMG GT R (585hp) - 0-300 km/h RACE START", 294, "Sve8Lz4iqHw")
gtr0 = L("2019 AMG GT R (585hp) - 0-300 km/h RACE START", 294, "Sve8Lz4iqHw", "")
check("rustig optrekken: bekend Acc-stuk dat pas vanaf 3700 rpm bruikbaar is telt niet als laag", gtr0["roles"]["Acc"] - gtr["roles"]["Acc"] >= 30,
      (gtr0["roles"]["Acc"], gtr["roles"]["Acc"]))
check("rustig optrekken: andere rollen ongewijzigd", lo_rpm["roles"]["Idle"] == L("Mercedes-AMG C63 S Coupe low rpm acceleration sound",
                                                                                     focus="")["roles"]["Idle"])
r = client.post("/api/recsearch/prescore", json={"role": "Acc", "model": C63, "focus": "low", "results": [
    {"id": "launch00001", "title": "Mercedes-AMG C63 S launch control 0-300 km/h", "channel": "x", "dur": 200},
    {"id": "povdrive001", "title": "Mercedes-AMG C63 S Coupe POV drive | pure sound", "channel": "y", "dur": 620}]})
check("API voor-score met focus 'low'", r.status_code == 200 and r.json()["focus"] == "low"
      and r.json()["results"][1]["score"] > r.json()["results"][0]["score"], r.text[:300])

# ---------------------------------------------------------------- voorkeurskanalen
cfg = client.get("/api/recsearch/config").json()
check("config: zoektermen per rol (Acc 5, Idle 2, Dec 3, fly-by met Doppler)",
      [len(cfg["terms"][k]) for k in ("Acc", "Idle", "Dec")] == [5, 2, 3] and cfg["terms"]["Dec"][2].get("doppler"))
lowt = cfg["terms"]["Acc"][4]
check("config: R5-9 knop 'rustig optrekken 1000–3500 rpm' (focus laag, ook POV drive, turbo, NL/EN)",
      lowt.get("focus") == "low" and lowt.get("label") == "rustig optrekken 1000–3500 rpm" and lowt.get("label_en")
      and lowt.get("also") == ["{model} POV drive"] and lowt.get("turbo") and "{model}" in lowt["q"] and cfg.get("low_band") == [1000, 3500], lowt)
check("config: standaard voorkeurskanalen", cfg["prefs"]["channels"]["Acc"] == ["AutoTopNL", "Automann-TV"]
      and cfg["prefs"]["channels"]["Dec"] == ["Automann-TV", "Speedhaus"])
r = client.post("/api/recsearch/prefs", json={"channels": {"Acc": "AutoTopNL, Mijn Kanaal", "Idle": ["Speedhaus"], "Dec": []}})
check("voorkeurskanalen bewaren (ook als komma-tekst)", r.status_code == 200 and r.json()["channels"]["Acc"] == ["AutoTopNL", "Mijn Kanaal"]
      and client.get("/api/recsearch/config").json()["prefs"]["channels"]["Idle"] == ["Speedhaus"], r.text[:200])
check("voorkeurskanalen: bestand in data/audio-workbench", (DATA / "audio-workbench" / "recsearch.json").is_file())
check("voorkeurskanalen: fout formaat -> 400", client.post("/api/recsearch/prefs", json={"channels": {"Acc": 5}}).status_code == 400)
mine = RS.prescore({"id": "q", "title": "M3 sound", "channel": "mijn-kanaal", "dur": 100}, "Acc", "", client.get(
    "/api/recsearch/config").json()["prefs"], {}, False)
check("voorkeurskanaal telt mee (naam zonder hoofdletters/streepjes)", "channel" in {b["key"] for b in mine["badges"]})
client.post("/api/recsearch/prefs", json={"channels": RS.DEFAULT_PREFS["channels"]})

# ---------------------------------------------------------------- aanbevolen + eerder gebruikt
jid = "0123456789ab"
jd = JOBS / jid
(jd / "cfg").mkdir(parents=True, exist_ok=True)
(jd / "raw").mkdir(parents=True, exist_ok=True)
(jd / "cfg" / "config.json").write_text(json.dumps({"vehicle": "BMW_M3_21", "channels": {}}))
(jd / "raw" / "a.wav").write_bytes(b"RIFF")
(jd / "raw" / "index.json").write_text(json.dumps([
    {"file": "a.wav", "label": "x", "kind": "youtube", "url": "https://www.youtube.com/watch?v=O89GPMfQzRw", "title": "AutoTopNL M3",
     "channel": "AutoTopNL", "roles": ["Exh Acc"]},
    {"file": "a.wav", "label": "y", "kind": "youtube", "url": "https://www.youtube.com/watch?v=zzzzzzzzzzz", "title": "Eigen vondst",
     "channel": "Iemand", "roles": ["Exh Idle", "Exh Dec"]}]))
modlab.C.newjob(jid, "audio_workbench", "workbench-build", ["G_I6TT_BMW_M3_21_Mod_1"])
with __import__("contextlib").closing(modlab.C.db()) as db, db:
    db.execute("UPDATE jobs SET status='done' WHERE id=?", (jid,))
rec = client.get("/api/recsearch/recommended", params={"vehicle": "BMW_M3_21"}).json()
ids = [v["id"] for v in rec["videos"]]
check("aanbevolen: model uit de startlijst", rec["model"] == "BMW M3 G80", rec.get("model"))
check("aanbevolen: startlijst + eigen vondst uit een eerdere build", {"O89GPMfQzRw", "-2sEqf3erU4", "zzzzzzzzzzz"} <= set(ids), ids)
own = next(v for v in rec["videos"] if v["id"] == "zzzzzzzzzzz")
check("aanbevolen: eigen vondst als 'gebruikt' voor Idle en Dec, met buildnaam",
      own["roles"] == {"Idle": {"verdict": "gebruikt"}, "Dec": {"verdict": "gebruikt"}} and own["used_in"] == ["G_I6TT_BMW_M3_21_Mod_1"], own)
check("aanbevolen: bekende video krijgt de build ook", next(v for v in rec["videos"] if v["id"] == "O89GPMfQzRw")["used_in"]
      == ["G_I6TT_BMW_M3_21_Mod_1"])
check("aanbevolen: onbruikbare dyno-video onderaan", ids[-1] == "e_4_S4gzaZ0", ids)
check("aanbevolen: onbekende auto -> model uit code, geen video's",
      client.get("/api/recsearch/recommended", params={"vehicle": "AUD_R8_20"}).json()["model"] == "Audi R8 2020")
check("aanbevolen: zonder autolijst geen motorinfo", rec.get("engine") is None)
(DATA / "cars").mkdir(parents=True, exist_ok=True)
(DATA / "cars" / "index.json").write_text(json.dumps({"cars": [
    {"code": "MER_C63AMGCoupe_16", "aspiration": "biturbo", "layout": "V8", "fuel": "G"},
    {"code": "BMW_M3_21", "aspiration": "biturbo", "layout": "I6", "fuel": "G"},
    {"code": "FER_458Speciale_14", "aspiration": "atmosferisch", "layout": "V8", "fuel": "G"}]}))
jid2 = "0123456789cd"
jd2 = JOBS / jid2
(jd2 / "cfg").mkdir(parents=True, exist_ok=True)
(jd2 / "raw").mkdir(parents=True, exist_ok=True)
(jd2 / "cfg" / "config.json").write_text(json.dumps({"vehicle": "MER_C63AMGCoupe_16", "channels": {}}))
(jd2 / "raw" / "index.json").write_text(json.dumps([
    {"file": "a.wav", "label": "x", "kind": "youtube", "url": "https://www.youtube.com/watch?v=KLFesRJsyX4", "title": "C63",
     "channel": "AutoTopNL", "roles": ["Exh Acc", "Exh Dec"]},
    {"file": "b.wav", "label": "y", "kind": "youtube", "url": "https://www.youtube.com/watch?v=yyyyyyyyyyy", "title": "C63 rustig",
     "channel": "Iemand", "roles": ["Exh AccLow", "Eng AccLow"]}]))
modlab.C.newjob(jid2, "audio_workbench", "workbench-build", ["G_V8TT_MER_C63_Mod_1"])
with __import__("contextlib").closing(modlab.C.db()) as db, db:
    db.execute("UPDATE jobs SET status='done' WHERE id=?", (jid2,))
rc63 = client.get("/api/recsearch/recommended", params={"vehicle": "MER_C63AMGCoupe_16"}).json()
check("aanbevolen: turbo uit de autolijst (C63 biturbo)", (rc63.get("engine") or {}).get("turbo") is True
      and rc63["engine"]["aspiration"] == "biturbo" and rc63["model"] == C63, rc63.get("engine"))
check("aanbevolen: atmosferische 458 is geen turbo", client.get("/api/recsearch/recommended", params={
    "vehicle": "FER_458Speciale_14"}).json()["engine"]["turbo"] is False)
low_used = next((v for v in rc63["videos"] if v["id"] == "yyyyyyyyyyy"), {})
check("aanbevolen: extra stuk voor laag toerental uit een build telt als Acc 'gebruikt'",
      low_used.get("roles", {}).get("Acc", {}).get("verdict") == "gebruikt" and "laag toerental" in low_used["roles"]["Acc"].get("note", "")
      and low_used.get("used_in") == ["G_V8TT_MER_C63_Mod_1"], low_used)

# R6-4: 'gebruikt' uit een build toont het stuk (tijd, toerental) en wat de build kreeg (bruikbare cycli, bereik)
from plugins import audio_workbench as AW  # noqa: E402
regs = AW.clean_regions([{"role": "Exh Acc", "start": "315.7", "end": 319.1, "rpm_start": 1758.4, "rpm_end": 3291},
                         {"role": "Exh Idle", "start": 10, "end": 5, "rpm": 886}, {"role": ""}, "x",
                         {"role": "Exh Dec", "start": -1, "end": 99999, "rpm_start": 50}])
check("R6-4: geknipte stukken opgeschoond (tijd, toerental, ongeldige weg)", regs == [
    {"role": "Exh Acc", "start": 315.7, "end": 319.1, "rpm_start": 1758, "rpm_end": 3291},
    {"role": "Exh Idle", "rpm": 886}, {"role": "Exh Dec"}], regs)
jid3 = "0123456789ef"
jd3 = JOBS / jid3
(jd3 / "cfg").mkdir(parents=True, exist_ok=True)
(jd3 / "raw").mkdir(parents=True, exist_ok=True)
(jd3 / "cfg" / "config.json").write_text(json.dumps({"vehicle": "MER_C63AMGCoupe_16", "channels": {
    "Exh": {"Acc": {"rpm_start": 1758, "rpm_end": 3291}, "Dec": {"rpm_start": 4970, "rpm_end": 1473}, "Idle": {"rpm": 886}},
    "Eng": {"Dec": {"rpm_start": 4900, "rpm_end": 1500}}}}))
(jd3 / "log.txt").write_text("Engine Audio Workbench build\n  [Exh Acc] 54/59 granules bruikbaar, bereik 1758-3291 rpm -> sweep 400 granules\n"
                             "  [Exh Dec] 34/44 granules bruikbaar, bereik 1473-4970 rpm -> sweep 300 granules (opgeslagen ...)\n"
                             "  [Eng Dec] 30/44 granules bruikbaar, bereik 1500-4900 rpm -> sweep 300 granules\n")
(jd3 / "raw" / "index.json").write_text(json.dumps([
    {"file": "a.wav", "label": "nieuw", "kind": "youtube", "url": "https://www.youtube.com/watch?v=newdec00001", "title": "C63 Dec nieuw",
     "channel": "Iemand", "roles": ["Exh Dec", "Eng Dec"], "regions": [{"role": "Exh Dec", "start": 291.4, "end": 293.6,
                                                                         "rpm_start": 4970, "rpm_end": 1473},
                                                                        {"role": "Eng Dec", "start": 291.4, "end": 293.6}]},
    {"file": "b.wav", "label": "oud", "kind": "youtube", "url": "https://www.youtube.com/watch?v=oldacc00001", "title": "C63 Acc oud",
     "channel": "Iemand", "roles": ["Exh Acc"]},
    {"file": "c.wav", "label": "laag", "kind": "youtube", "url": "https://www.youtube.com/watch?v=lowacc00001", "title": "C63 laag",
     "channel": "Iemand", "roles": ["Exh AccLow"], "regions": [{"role": "Exh AccLow", "start": 315.7, "end": 319.1,
                                                                 "rpm_start": 1758, "rpm_end": 3291}]},
    {"file": "d.wav", "label": "idle", "kind": "youtube", "url": "https://www.youtube.com/watch?v=ZMiihDXx8u0", "title": "C63 idle",
     "channel": "Automann-TV", "roles": ["Exh Idle"], "regions": [{"role": "Exh Idle", "start": 12.0, "end": 17.0, "rpm": 886}]}]))
modlab.C.newjob(jid3, "audio_workbench", "workbench-build", ["G_V8TT_MER_C63_Mod_2"])
with __import__("contextlib").closing(modlab.C.db()) as db, db:
    db.execute("UPDATE jobs SET status='done' WHERE id=?", (jid3,))
rc6 = client.get("/api/recsearch/recommended", params={"vehicle": "MER_C63AMGCoupe_16"}).json()
V6 = {v["id"]: v for v in rc6["videos"]}
nd = V6.get("newdec00001", {}).get("roles", {}).get("Dec", {})
check("R6-4: nieuwe build: Dec met tijd, toerental en bruikbare cycli uit het buildlog (Exh)", nd == {
    "verdict": "gebruikt", "start": 291.4, "end": 293.6, "rpm_start": 4970, "rpm_end": 1473, "usable": [34, 44],
    "usable_rpm": [1473, 4970]}, nd)
oa = V6.get("oldacc00001", {}).get("roles", {}).get("Acc", {})
check("R6-4: oude build zonder geknipte stukken: wel toerental en bruikbaar, geen tijd", oa.get("usable") == [54, 59]
      and oa.get("rpm_start") == 1758 and oa.get("usable_rpm") == [1758, 3291] and "start" not in oa, oa)
la = V6.get("lowacc00001", {}).get("roles", {}).get("Acc", {})
check("R6-4: extra stuk voor laag toerental met zijn eigen tijd en toerental (niet het buildlog van het Acc-stuk)",
      la.get("start") == 315.7 and la.get("rpm_end") == 3291 and "usable" not in la and "laag toerental" in la.get("note", ""), la)
zi = V6.get("ZMiihDXx8u0", {}).get("roles", {}).get("Idle", {})
check("R6-4: startlijst-video zonder stuk krijgt de tijd uit de build, oordeel blijft", zi.get("verdict") == "goed"
      and zi.get("start") == 12.0 and zi.get("end") == 17.0 and zi.get("rpm") == 886, zi)
check("R6-4: geen interne velden in de rollen", not any(k in x for v in rc6["videos"] for x in v["roles"].values()
                                                         for k in ("part", "build", "low")))

# R6-1: modelnaam en fabriekswaarde per auto
check("R6-1: C63 uit de startlijst (naam + 503 pk)", rc63["model"] == C63 and rc63["model_src"] == "startlijst"
      and rc63["hp"] == 503 and rc63["hp_src"] == "startlijst", {k: rc63.get(k) for k in ("model", "model_src", "hp", "hp_src")})
r8 = client.get("/api/recsearch/recommended", params={"vehicle": "AUD_R8_20"}).json()
check("R6-1: onbekende auto: naam uit de autocode, pk onbekend", r8["model"] == "Audi R8 2020" and r8["model_src"] == "autocode"
      and r8["hp"] is None, r8)
r = client.post("/api/recsearch/car", json={"vehicle": "AUD_R8_20", "model": "  Audi R8   V10 Plus ", "hp": "610"})
check("R6-1: eigen modelnaam + pk bewaren", r.status_code == 200 and r.json()["model"] == "Audi R8 V10 Plus" and r.json()["model_src"] == "eigen"
      and r.json()["hp"] == 610 and r.json()["model_default"] == "Audi R8 2020", r.text[:300])
r8 = client.get("/api/recsearch/recommended", params={"vehicle": "aud_r8_20"}).json()
check("R6-1: daarna in 'aanbevolen' (autocode zonder hoofdletters)", r8["model"] == "Audi R8 V10 Plus" and r8["hp"] == 610 and r8["hp_src"] == "eigen", r8)
client.post("/api/recsearch/prefs", json={"channels": RS.DEFAULT_PREFS["channels"]})
pf = json.loads((DATA / "audio-workbench" / "recsearch.json").read_text())
check("R6-1: voorkeurskanalen bewaren laat de namen per auto staan", pf.get("cars", {}).get("aud_r8_20", {}).get("model") == "Audi R8 V10 Plus"
      and pf.get("channels"), pf)
r = client.post("/api/recsearch/car", json={"vehicle": "MER_C63AMGCoupe_16", "model": C63, "hp": 503})
check("R6-1: gelijk aan de standaard = niets eigens bewaren", r.json()["model_src"] == "startlijst" and r.json()["hp_src"] == "startlijst"
      and "mer_c63amgcoupe_16" not in json.loads((DATA / "audio-workbench" / "recsearch.json").read_text()).get("cars", {}), r.json())
r = client.post("/api/recsearch/car", json={"vehicle": "MER_C63AMGCoupe_16", "hp": 650})
check("R6-1: alleen pk aanpassen, naam blijft uit de startlijst", r.json()["model"] == C63 and r.json()["model_src"] == "startlijst"
      and r.json()["hp"] == 650 and r.json()["hp_src"] == "eigen", r.json())
r = client.post("/api/recsearch/car", json={"vehicle": "AUD_R8_20", "model": "", "hp": ""})
check("R6-1: leegmaken = terug naar de standaard", r.json()["model"] == "Audi R8 2020" and r.json()["model_src"] == "autocode"
      and r.json()["hp"] is None and "aud_r8_20" not in json.loads((DATA / "audio-workbench" / "recsearch.json").read_text()).get("cars", {}))
check("R6-1: zonder auto of met onzin-pk -> 400", [client.post("/api/recsearch/car", json=b).status_code for b in (
    {"model": "x"}, {"vehicle": "AUD_R8_20", "hp": 5}, {"vehicle": "AUD_R8_20", "hp": "veel"}, {"vehicle": "../x", "model": "x"})] == [400] * 4)
client.post("/api/recsearch/car", json={"vehicle": "MER_C63AMGCoupe_16"})

# R6-8: Engelse uitleg en waarschuwingen van de toerentalherkenning
from plugins import fh6_audio as FA  # noqa: E402
import re as _re  # noqa: E402
NLW = _re.compile(r"\b(de|het|een|van|past|schaal|opname|controleer|toerental|stationair|marge|kies|cycli|bruikbaar)\b")
notes = ["schaal handmatig gekozen (x1/2)",
         "lijnenpatroon van 8 cilinders past duidelijk het best (marge 16.1 dB) en het ordespectrum over de hele opname bevestigt de schaal (marge 12.5 dB)",
         "lijnenpatroon past bijna even goed bij x2 (1600-13000 rpm, buiten het toerentalbereik); controleer cilinders, motortype en max. toerental",
         "het ordespectrum over de hele opname past beter bij x1/2 (800-6500 rpm, marge 4.2 dB); controleer cilinders en kies die schaal als dat klopt",
         "de lijnen per venster wijzen op deze schaal, maar over de hele opname is het verschil met een andere schaal klein; luister of het toerental klopt en kies anders de schaal zelf",
         "laagste toerental ~812 rpm past bij stationair van dit motortype",
         "opname clipt (7.2 % van de samples in afgevlakte toppen): kies stukken zonder clipping, anders klinkt het in-game vervormd",
         "de herkenning volgt maar 31.2 % van de opname duidelijk (vage stukken in de golfvorm): controleer daar het toerental",
         "maar 25 van 63 cycli bruikbaar; de bruikbare cycli dekken 4159-5496 rpm, de curve zegt 8611->1039 rpm. De build gebruikt alleen dat stuk: kies een rustiger stuk (minder knallen/wind), controleer cilinders en RPM-schaal, of laat extra Acc/Dec-stukken meegaan.",
         "1450 rpm ligt buiten het gebruikelijke stationair van dit motortype (600-1100 rpm): controleer de selectie, het motortype en de RPM-schaal"]
bad_en = [FA.note_en(n) for n in notes if NLW.search(FA.note_en(n))]
check("R6-8: uitleg en waarschuwingen van de herkenning hebben een Engelse versie", not bad_en, bad_en)
check("R6-8: getallen blijven staan", FA.note_en(notes[1]) == "the line pattern of 8 cylinders clearly fits best (margin 16.1 dB) and the order "
      "spectrum over the whole recording confirms the scale (margin 12.5 dB)", FA.note_en(notes[1]))

# ---------------------------------------------------------------- R8-1: Supra (modelnaam-alias, aanzuiging uit de bank)
import carindex as CI  # noqa: E402
SUP = "TOY_SupraRZHE_98"
check("R8-1: autocode zonder alias gaf een onbruikbare zoeknaam", RS.model_from_code(SUP) == "Toyota Supra RZHE 1998", RS.model_from_code(SUP))
rsup = client.get("/api/recsearch/recommended", params={"vehicle": SUP}).json()
check("R8-1: Supra-alias uit de startlijst (naam + 320 pk)", rsup["model"] == "Toyota Supra MK4 RZ 2JZ-GTE" and rsup["model_src"] == "startlijst"
      and rsup["hp"] == 320, {k: rsup.get(k) for k in ("model", "model_src", "hp")})
vs = {v["id"]: v for v in rsup["videos"]}
check("R8-1: 'aanbevolen' niet meer leeg: AutoTopNL-opname met het advies over het rustigere Acc-stuk",
      "fb1wzYpkduI" in vs and vs["fb1wzYpkduI"]["roles"].get("Acc", {}).get("verdict") == "gebruikt"
      and "rustigere" in vs["fb1wzYpkduI"]["roles"]["Acc"].get("note", ""), list(vs))
jid4 = "0123456789aa"
jd4 = JOBS / jid4
(jd4 / "cfg").mkdir(parents=True, exist_ok=True)
(jd4 / "raw").mkdir(parents=True, exist_ok=True)
(jd4 / "cfg" / "config.json").write_text(json.dumps({"vehicle": SUP, "channels": {}}))
(jd4 / "raw" / "index.json").write_text(json.dumps([
    {"file": "a.wav", "label": "x", "kind": "youtube", "url": "https://www.youtube.com/watch?v=fb1wzYpkduI",
     "title": "Toyota Supra MK4 Sound | Acceleration", "channel": "AutoTopNL", "roles": ["Exh Acc", "Exh Idle"],
     "regions": [{"role": "Exh Idle", "start": 20.0, "end": 25.0, "rpm": 900}]}]))
modlab.C.newjob(jid4, "audio_workbench", "workbench-build", [SUP + "R"])
with __import__("contextlib").closing(modlab.C.db()) as db, db:
    db.execute("UPDATE jobs SET status='done' WHERE id=?", (jid4,))
vs = {v["id"]: v for v in client.get("/api/recsearch/recommended", params={"vehicle": SUP}).json()["videos"]}
sv = vs.get("fb1wzYpkduI", {})
check("R8-1: startlijst zonder echte titel krijgt die uit de build; rol die alleen de build kent komt erbij",
      sv.get("title") == "Toyota Supra MK4 Sound | Acceleration" and sv.get("used_in") == [SUP + "R"]
      and sv["roles"].get("Idle") == {"verdict": "gebruikt", "start": 20.0, "end": 25.0, "rpm": 900}
      and sv["roles"]["Acc"].get("verdict") == "gebruikt" and "rustigere" in sv["roles"]["Acc"].get("note", ""), sv)
check("R8-1: bekende video met echte titel houdt die (M3)", next(v for v in rec["videos"] if v["id"] == "O89GPMfQzRw")["title"]
      == "BMW M3 G80 Competition - SOUND ACCELERATION & TOP SPEED")
# aanzuiging: zegt de auto-xml turbo/compressor, dan beslist de bank van de auto welke; atmosferisch blijft atmosferisch (N11)
RA = CI.resolve_aspiration
check("R8-1: xml compressor + bank biturbo = biturbo", RA({"aspiration": "compressor", "Exhaust_Stock": "G_I6TTM_JDM_Sport_2_Exh"}) == "biturbo")
check("R8-1: xml atmosferisch + turbobank blijft atmosferisch (N11)",
      RA({"aspiration": "atmosferisch", "Exhaust_Stock": "G_I6TM_European_Sport_3_Exh"}) == "atmosferisch")
check("R8-1: RST-bank zegt niets: eerste bank die wel iets zegt (ook een ander level)",
      RA({"aspiration": "compressor", "Exhaust_Stock": "G_I6RST_TOY_2JZ_Race_1_Exh", "Exhaust_Race": "G_I6TTM_JDM_Race_1_Exh"}) == "biturbo"
      and RA({"aspiration": "compressor", "Exhaust_Stock": "G_I6RST_TOY_2JZ_Race_1_Exh"}) == "compressor"
      and RA({"aspiration": "turbo", "Exhaust_Stock": "G_I6NM_JDM_Sport_1_Exh", "Exhaust_Race": "G_V8SCM_US_Race_1_Exh"}) == "turbo")
check("R8-1: compressor-bank + xml-compressor blijft compressor; xml turbo + bank turbo blijft turbo",
      RA({"aspiration": "compressor", "Exhaust_Stock": "G_V8SCM_US_Sport_1_Exh"}) == "compressor"
      and RA({"aspiration": "turbo", "Exhaust_Stock": "G_I4TM_JDM_Sport_1_Exh"}) == "turbo")
gm = TMP / "game_r81"
mcd = gm / "media" / "Audio" / "ModularCars"
mcd.mkdir(parents=True)
(mcd / f"{SUP}-Engine.xml").write_text('<ModularCar><GranularEngine>'
                                       '<Channel Name="Exhaust" Stock="G_I6TTM_JDM_Sport_2_Exh" Race="G_I6TTM_JDM_Race_1_Exh" />'
                                       '<Channel Name="SuperCSC" Profile="CSC_I6" /><Channel Name="Turbo" Profile="TBO_I6TT" />'
                                       '</GranularEngine></ModularCar>')
ix = {c["code"]: c for c in CI.build_index(str(gm))}
check("R8-1: scan: Supra biturbo (bank), xml-oordeel compressor bewaard", ix[SUP]["aspiration"] == "biturbo"
      and ix[SUP]["xml_aspiration"] == "compressor" and ix[SUP]["bank_aspiration"] == "biturbo",
      {k: ix[SUP].get(k) for k in ("aspiration", "xml_aspiration", "bank_aspiration")})
# oude autolijst (scan van voor R8-1): alleen 'aspiration' = xml-oordeel; motorinfo in 'aanbevolen' past de bank toe
idx_old = json.loads((DATA / "cars" / "index.json").read_text())
idx_old["cars"].append({"code": SUP, "aspiration": "compressor", "bank_aspiration": "biturbo", "layout": "I6", "fuel": "G",
                        "Exhaust_Stock": "G_I6TTM_JDM_Sport_2_Exh"})
(DATA / "cars" / "index.json").write_text(json.dumps(idx_old))
os.utime(DATA / "cars" / "index.json", (time.time() + 5, time.time() + 5))
eng = client.get("/api/recsearch/recommended", params={"vehicle": SUP}).json().get("engine") or {}
check("R8-1: motorinfo Supra: biturbo en turbo, met wat de auto-xml zei", eng.get("aspiration") == "biturbo" and eng.get("turbo") is True
      and eng.get("xml") == "compressor", eng)
e63 = client.get("/api/recsearch/recommended", params={"vehicle": "MER_C63AMGCoupe_16"}).json().get("engine") or {}
check("R8-1: C63 ongewijzigd (geen xml-verschil)", e63.get("aspiration") == "biturbo" and e63.get("xml") == "", e63)

# ---------------------------------------------------------------- praat-detectie (ritme 3-8 Hz)
n = SR * 20
idle = engine_like(np.full(n, 800.0), 8, var=0.15)
idle /= np.max(np.abs(idle))
ct = np.arange(0, 20, 0.02)
crr = np.full(len(ct), 800.0)
sp = speech_like(20)
tw = RS.talk_windows(idle, ct, crr)
tw2 = RS.talk_windows(idle + sp, ct, crr)
check("praten: stationair alleen -> geen praten", RS.share_in(tw, 0, 20) < 0.15, RS.share_in(tw, 0, 20))
check("praten: stationair + stem -> praten", RS.share_in(tw2, 0, 20) >= 0.4, RS.share_in(tw2, 0, 20))
lope = engine_like(np.full(n, 750.0), 4, seed=7, var=0.35)
check("praten: ongelijk lopende 4-cilinder (cyclusritme 6 Hz) is geen praten",
      RS.share_in(RS.talk_windows(lope / np.max(np.abs(lope)), ct, np.full(len(ct), 750.0)), 0, 20) < 0.15)

# ---------------------------------------------------------------- score na download (synthetische opname)
parts = [np.full(int(8 * SR), 800.0), np.geomspace(800, 6500, int(4 * SR)), np.full(int(0.5 * SR), 6500.0),
         np.geomspace(6500, 1200, int(3 * SR)), np.geomspace(1200, 800, int(0.5 * SR)), np.full(int(6 * SR), 800.0)]
curve = np.concatenate(parts)
x = engine_like(curve, 8, var=0.08)
x = 0.5 * x / np.max(np.abs(x))
src = UPLOAD / "rs_clean.wav"
write_wav(src, x)
t0 = time.time()
r = client.post("/api/recsearch/score", json={"path": str(src), "cyl": 8, "engine": "petrol"})
check("score: API werkt", r.status_code == 200, r.text[:300])
d = r.json() if r.status_code == 200 else {"roles": {}}
R = d.get("roles", {})
print("     ", d.get("summary"), f"({time.time() - t0:.1f} s)", {k: (v.get("start"), v.get("end"), v.get("why")) for k, v in R.items()})
check("score: samenvatting 'Acc N · Dec N · Idle N'", str(d.get("summary", "")).startswith("Acc ") and " · Dec " in d.get("summary", ""))
acc, dec, idl = R.get("Acc", {}), R.get("Dec", {}), R.get("Idle", {})
check("score: Acc-sweep herkend in 8-12 s en goed (>= 70)", acc.get("score", 0) >= 70 and 7.5 <= acc.get("start", 0) <= 9.5
      and 10.5 <= acc.get("end", 0) <= 12.6, acc)
check("score: Dec-sweep herkend in 12,5-16 s (>= 50)", dec.get("score", 0) >= 50 and 12.0 <= dec.get("start", 0) <= 13.5, dec)
check("score: Idle 5 s stabiel rond 800 rpm (>= 80)", idl.get("score", 0) >= 80 and abs((idl.get("end", 0) - idl.get("start", 0)) - 5) < 0.1
      and abs(idl.get("rpm", 0) - 800) < 60, idl)
check("score: bruikbare cycli voor de Acc-sweep", (acc.get("usable") or {}).get("n", 0) >= 30, acc.get("usable"))
check("score: geen praten of clipping in een schone opname", d.get("shares", {}).get("talk", 1) < 0.2 and acc.get("clip_pct", 1) < 0.1, d.get("shares"))
r2 = client.post("/api/recsearch/score", json={"path": str(src), "cyl": 8, "engine": "petrol"})
check("score: tweede keer uit het geheugen", r2.status_code == 200 and r2.json() == d)

# zelfde opname met een stem over het stationair en harde clipping in de sweep
y = x.copy()
sp = speech_like(8, seed=3)
y[:len(sp)] += 0.5 * sp[:int(8 * SR)]
pk = float(np.max(np.abs(y)))  # clipping zoals bij een te luide opname: op het hoogste niveau van de hele opname
y[int(8 * SR):int(12 * SR)] = np.clip(y[int(8 * SR):int(12 * SR)] * 3, -pk, pk)
src2 = UPLOAD / "rs_dirty.wav"
write_wav(src2, y)
d2 = client.post("/api/recsearch/score", json={"path": str(src2), "cyl": 8, "engine": "petrol"}).json()
R2 = d2.get("roles", {})
print("     ", d2.get("summary"), {k: v.get("why") for k, v in R2.items()})
check("score: clipping in de Acc-sweep kost punten", R2.get("Acc", {}).get("score", 100) < acc.get("score", 0)
      and R2.get("Acc", {}).get("clip_pct", 0) >= 1, R2.get("Acc"))
idle2 = R2.get("Idle", {})
check("score: idle-voorstel kiest het stuk zonder praten (na de sweep)", idle2.get("start", 0) >= 16.0
      and idle2.get("talk", 1) < 0.2 and idle2.get("score", 0) >= 80, idle2)
talky = [a for a in idle2.get("alts", []) if a.get("start", 99) < 8]
check("score: het stuk met praten staat lager, met reden", talky and talky[0]["score"] < idle2.get("score", 0)
      and any("praten" in w[0] for w in talky[0]["why"]), talky)
check("score: fout pad -> 400", client.post("/api/recsearch/score", json={"path": "/etc/passwd"}).status_code == 400)
check("score: 'Acc laag' aanwezig met band 1000-3500", R.get("AccLow", {}).get("band") == [1000, 3500] and d.get("low_band") == [1000, 3500])
rb = client.post("/api/recsearch/score", json={"path": str(src), "cyl": 8, "engine": "petrol", "method": "blip"})
check("score: methode hoort bij de cache-sleutel (blip is een eigen berekening)", rb.status_code == 200 and rb.json().get("method") == "blip"
      and d.get("method") == "new", (rb.status_code, rb.json().get("method"), d.get("method")))

# R5-9: volgas-opname van een turbomotor (pas vanaf ~3700 rpm) en een rustige optrekker 1000->3600 rpm
f_ = lambda v, sec: np.full(int(sec * SR), float(v))  # noqa: E731
g_ = lambda a, b, sec: np.geomspace(a, b, int(sec * SR))  # noqa: E731
turbo = np.concatenate([f_(750, 6), g_(750, 3700, 0.3), g_(3700, 6600, 3), f_(6600, .3), g_(6600, 1500, 3), g_(1500, 750, .5), f_(750, 5)])
gentle = np.concatenate([f_(750, 5), g_(750, 1000, .5), g_(1000, 3600, 8), f_(3600, 1), g_(3600, 1200, 4), g_(1200, 750, .5), f_(750, 5)])
outs = {}
for nm, cv, seed in (("rs_turbo.wav", turbo, 1), ("rs_gentle.wav", gentle, 2)):
    xx = engine_like(cv, 8, seed=seed, var=0.08)
    write_wav(UPLOAD / nm, 0.5 * xx / np.max(np.abs(xx)))
    rr = client.post("/api/recsearch/score", json={"path": str(UPLOAD / nm), "cyl": 8, "engine": "petrol"})
    outs[nm] = rr.json()["roles"] if rr.status_code == 200 else {}
    print("     ", nm, {k: (v.get("score"), (v.get("usable") or {}).get("lo"), (v.get("usable") or {}).get("hi"), v.get("cover"))
                        for k, v in outs[nm].items()})
ta, tl_ = outs["rs_turbo.wav"].get("Acc", {}), outs["rs_turbo.wav"].get("AccLow", {})
ga, gl = outs["rs_gentle.wav"].get("Acc", {}), outs["rs_gentle.wav"].get("AccLow", {})
check("R5-9: volgas-turbo: Acc goed maar pas vanaf ~3700 rpm bruikbaar, geen 'Acc laag'", ta.get("score", 0) >= 70
      and (ta.get("usable") or {}).get("lo", 0) >= 3400 and tl_.get("score", 99) < 20, (ta, tl_))
check("R5-9: rustige optrekker dekt 1000-3500 rpm ('Acc laag' >= 80)", gl.get("score", 0) >= 80 and gl.get("cover", 0) >= 0.8
      and (gl.get("usable") or {}).get("lo", 9999) <= 1300 and gl.get("n_band", 0) >= 60, gl)
check("R5-9: 'Acc laag' noemt hetzelfde stuk als Acc als dat de rustige optrekker is", gl.get("same_as_acc") is True
      and gl.get("start") == ga.get("start"))
cv, nb_ = RS.band_cover(np.geomspace(1000, 3500, 200))
cv2, _ = RS.band_cover(np.geomspace(2000, 3500, 80))
check("band_cover: heel band 100 %, 2000-3500 rpm ~45 %, boven het band niets", cv == 1.0 and nb_ == 200 and 0.4 <= cv2 <= 0.5
      and RS.band_cover([3600, 5000]) == (0.0, 0), (cv, cv2))
s_hi, _ = RS.low_score(1.0, 120, True)
s_lo, why_lo = RS.low_score(0.3, 10, True)
check("low_score: heel band met veel cycli goed, klein stukje zwak, niets = 0", s_hi >= 95 and s_lo < 45 and RS.low_score(0, 0, True)[0] == 0,
      (s_hi, s_lo, why_lo))
check("score: oude methode geweigerd", client.post("/api/recsearch/score", json={"path": str(src), "method": "old"}).status_code == 400)

# R6-3: score als achtergrondtaak met voortgang; lange opnames eerst een snelle score (kwart van de meetpunten)
import rpmtrack as _rt  # noqa: E402  (vendor/fh6synth staat in sys.path)
seen = []
c_p = _rt.curve2(x, 8, "petrol", progress=seen.append)
c_n = _rt.curve2(x, 8, "petrol")
check("R6-3: curve2 meldt voortgang (stijgend tot 1) zonder de uitkomst te veranderen", len(seen) > 20 and seen[-1] == 1.0
      and all(b >= a for a, b in zip(seen, seen[1:])) and np.array_equal(c_p["rpms"], c_n["rpms"])
      and np.array_equal(c_p["conf"], c_n["conf"]), (len(seen), seen[-3:]))
ra = client.post("/api/recsearch/score", json={"path": str(src), "cyl": 8, "engine": "petrol", "async": True}).json()
check("R6-3: async met de score al in het geheugen: meteen klaar met hetzelfde resultaat", ra.get("state") == "done"
      and ra.get("pct") == 100 and ra.get("result") == d, {k: ra.get(k) for k in ("state", "pct", "stage")})


def poll(job, limit=180):
    hist, st, t_end = [], {}, time.time() + limit
    while time.time() < t_end:
        st = client.get("/api/recsearch/score/status", params={"job": job}).json()
        hist.append(st)
        if st.get("state") != "running":
            break
        time.sleep(0.2)
    return st, hist


rb2 = client.post("/api/recsearch/score", json={"path": str(src2), "cyl": 8, "engine": "petrol", "method": "blip",
                                                "async": True}).json()
st_b, _ = poll(rb2.get("job"))
check("R6-3: korte opname (< 90 s): geen snelle ronde, wel klaar met resultaat", rb2.get("quick_pass") is False
      and st_b.get("state") == "done" and "quick" not in st_b and st_b.get("result", {}).get("method") == "blip",
      {k: st_b.get(k) for k in ("state", "stage", "error")})
RS.QUICK_MIN_S = 30.0  # lange opname nabootsen zonder minuten te rekenen
xl = engine_like(np.concatenate([curve, curve, curve]), 8, seed=5, var=0.08)  # ~66 s
write_wav(UPLOAD / "rs_long.wav", 0.5 * xl / np.max(np.abs(xl)))
ql = {"path": str(UPLOAD / "rs_long.wav"), "cyl": 8, "engine": "petrol"}
r1 = client.post("/api/recsearch/score", json={**ql, "async": True}).json()
r1b = client.post("/api/recsearch/score", json={**ql, "async": True}).json()
check("R6-3: taak loopt met snelle ronde; dezelfde vraag geeft dezelfde taak", r1.get("state") == "running"
      and r1.get("quick_pass") is True and r1b.get("job") == r1.get("job"), (r1, r1b.get("job")))
st_l, hist_l = poll(r1.get("job"))
stages, pcts = [h.get("stage") for h in hist_l], [h.get("pct", 0) for h in hist_l]
qk = st_l.get("quick") or {}
check("R6-3: snelle score -> toerentalcurve -> klaar, voortgang loopt nooit terug", st_l.get("state") == "done"
      and ("quick" in stages or "quick_score" in stages) and pcts == sorted(pcts) and pcts[-1] == 100,
      (stages[:3], stages[-3:], pcts[-3:], st_l.get("error")))
check("R6-3: snelle score met rollen, gemarkeerd als snel", qk.get("quick") is True and str(qk.get("summary", "")).startswith("Acc ")
      and qk.get("roles", {}).get("Acc", {}).get("score", 0) > 0, qk.get("summary"))
sync_l = client.post("/api/recsearch/score", json=ql).json()
check("R6-3: volledige score = gewone score (uit het geheugen)", st_l.get("result") == sync_l and "quick" not in sync_l,
      sync_l.get("summary"))
print("      snel:", qk.get("summary"), "| volledig:", sync_l.get("summary"))
check("R6-3: onbekende taak -> 404", client.get("/api/recsearch/score/status", params={"job": "bestaatniet"}).status_code == 404)
pg = client.get("/api/audio/rpm-curve/progress", params={"path": ql["path"], "cyl": 8}).json()
pn = client.get("/api/audio/rpm-curve/progress", params={"path": ql["path"], "cyl": 6}).json()
check("R6-3: voortgang RPM-curve: klaar voor deze instellingen, niets voor andere", pg.get("state") == "done"
      and pn.get("state") == "none", (pg, pn))
RS.QUICK_MIN_S = 90.0

# R8-2: opname van 24 min gaf een 502: de curve piekte op 3,4 GB en de aanvraag duurde minuten. Kwaliteitscontrole in
# blokken (zelfde uitkomst), audio in float32, zware analyses binnen een geheugenbudget, curve op de achtergrond (bg=1)
from scipy.signal import welch as _welch  # noqa: E402
import core as _core  # noqa: E402
rng8 = np.random.default_rng(8)
xq = rng8.standard_normal(SR * 130 + 123) * 3000.0
xq[SR * 40:SR * 40 + SR // 2] = 32000.0  # 0,5 s clipping (~0,4 %)
q8 = _rt.audio_quality(xq)
f8, P8 = _welch(xq, SR, nperseg=8192)
low8 = round(100 * float(P8[(f8 >= 20) & (f8 < 60)].sum()) / float(P8[f8 >= 20].sum()), 1)
check("R8-2: kwaliteitscontrole in blokken = welch over de hele opname, ook in float32", q8["low_pct"] == low8
      and _rt.audio_quality(xq.astype(np.float32)) == q8 and q8["clip_pct"] > 0, (q8, low8))
x32 = FA.load_curve_audio(_core, str(UPLOAD / "rs_long.wav"))
check("R8-2: curve-audio als float32 met exact dezelfde waarden als core.load_audio", x32.dtype == np.float32
      and np.array_equal(x32.astype(np.float64), _core.load_audio(str(UPLOAD / "rs_long.wav"))))
g8 = FA.AnalysisGate(1000)
t1, t2 = g8.enqueue(600), g8.enqueue(600)
t3 = g8.enqueue(100)
ok1 = g8.acquire(t1, timeout=0.1)
ok2 = g8.acquire(t2, timeout=0.1)
ok3 = g8.acquire(t3, timeout=0.1)  # past wel, maar t2 staat voor (FIFO)
g8.release(t1)
ok2b, ok3b = g8.acquire(t2, timeout=0.5), g8.acquire(t3, timeout=0.5)
g8.release(t2)
g8.release(t3)
tb = g8.enqueue(5000)
okb = g8.acquire(tb, timeout=0.5)  # groter dan het budget: mag als er niets anders loopt
g8.release(tb)
check("R8-2: geheugenbudget: naast elkaar tot het budget, daarna op volgorde; te groot = alleen", ok1 and not ok2 and not ok3
      and ok2b and ok3b and okb and g8.used == 0 and not g8.queue, (ok1, ok2, ok3, ok2b, ok3b, okb, g8.used))
check("R8-2/1.9: schatting piekgeheugen ~0,45 MB per seconde audio (66 s)", 120 < FA.analysis_mb(str(UPLOAD / "rs_long.wav")) < 140
      and FA.analysis_mb(str(UPLOAD / "rs_long.wav"), quick=True) < FA.analysis_mb(str(UPLOAD / "rs_long.wav")))
# curve op de achtergrond: meteen 202 met voortgang, daarna de curve (gelijk aan de gewone aanvraag)
xb8 = engine_like(np.concatenate([curve, curve]), 8, seed=9, var=0.08)
write_wav(UPLOAD / "rs_bg.wav", 0.5 * xb8 / np.max(np.abs(xb8)))
qb = {"path": str(UPLOAD / "rs_bg.wav"), "cyl": 8, "engine": "petrol"}
r0 = client.get("/api/audio/rpm-curve", params={**qb, "bg": 1})
codes, body = [r0.status_code], r0.json()
t_end = time.time() + 120
while codes[-1] == 202 and time.time() < t_end:
    time.sleep(0.3)
    rr = client.get("/api/audio/rpm-curve", params={**qb, "bg": 1})
    codes.append(rr.status_code)
    body = rr.json()
check("R8-2: curve op de achtergrond: eerst 202 met voortgang, daarna de curve", codes[0] == 202 and codes[-1] == 200
      and "state" in r0.json() and len(body.get("times") or []) > 100, (codes[:3], codes[-2:], r0.json()))
check("R8-2: achtergrondcurve = gewone aanvraag (uit het geheugen)", client.get("/api/audio/rpm-curve", params=qb).json() == body)
write_wav(UPLOAD / "rs_kort.wav", 0.01 * np.ones(int(0.1 * SR)))
qk8 = {"path": str(UPLOAD / "rs_kort.wav"), "cyl": 8, "engine": "petrol", "bg": 1}
ck = [client.get("/api/audio/rpm-curve", params=qk8) for _ in range(1)]
t_end = time.time() + 20
while ck[-1].status_code == 202 and time.time() < t_end:
    time.sleep(0.2)
    ck.append(client.get("/api/audio/rpm-curve", params=qk8))
check("R8-2: fout op de achtergrond (te kort) komt bij de volgende vraag als 400 met de reden", ck[-1].status_code == 400
      and "te kort" in ck[-1].text, (ck[-1].status_code, ck[-1].text[:200]))
# volgorde: met een klein budget loopt alles na elkaar; de snelle ronde van de score staat vóór de curve van de pagina
RS.QUICK_MIN_S = 30.0
budget0 = FA.GATE.budget
FA.GATE.budget = 1.0
xw8 = engine_like(np.concatenate([curve, curve, curve]), 8, seed=11, var=0.08)
write_wav(UPLOAD / "rs_wacht.wav", 0.5 * xw8 / np.max(np.abs(xw8)))
qw = {"path": str(UPLOAD / "rs_wacht.wav"), "cyl": 8, "engine": "petrol"}
jw = client.post("/api/recsearch/score", json={**qw, "async": True}).json()
seen_q = set()
cw = client.get("/api/audio/rpm-curve", params={**qw, "bg": 1})
t_end = time.time() + 180
stw = jw
while time.time() < t_end:
    stw = client.get("/api/recsearch/score/status", params={"job": jw["job"]}).json()
    cs8 = client.get("/api/audio/rpm-curve/progress", params={"path": qw["path"], "cyl": 8}).json()
    seen_q.add((stw.get("stage"), cs8.get("state")))
    if stw.get("state") != "running":
        break
    time.sleep(0.2)
FA.GATE.budget = budget0
RS.QUICK_MIN_S = 90.0
check("R8-2: klein budget: curve wacht ('queued') terwijl de snelle ronde loopt, daarna beide klaar", stw.get("state") == "done"
      and stw.get("quick") and any(s in ("quick", "quick_score") and c == "queued" for s, c in seen_q)
      and FA.GATE.used == 0 and not FA.GATE.queue, (sorted(seen_q), stw.get("state"), stw.get("error"), FA.GATE.used))

# losse scoreregels
s_full, _ = RS.sweep_score("Acc", 3.0, 1.5, {"n": 220, "of": 286, "lo": 2486, "hi": 6847}, True)
s_short, why = RS.sweep_score("Acc", 0.6, 1.0, {"n": 12, "of": 30, "lo": 3000, "hi": 4200}, False)
check("sweep-score: M3-trek (220/286, 2486-6847) goed, korte onzekere tik zwak", s_full >= 85 and s_short < 45, (s_full, s_short, why))
s_dec, _ = RS.sweep_score("Dec", 3.08, 1.85, {"n": 104, "of": 154, "lo": 1250, "hi": 4250}, True)
s_dec_m, _ = RS.sweep_score("Dec", 1.1, 1.2, {"n": 11, "of": 23, "lo": 2500, "hi": 4300}, True)
check("sweep-score: Speedhaus-Dec (104/154) goed, AMG pure sound (11/23) matig", s_dec >= 70 and 30 <= s_dec_m < 70, (s_dec, s_dec_m))
i_ok, _ = RS.idle_score(5.0, 0.02, 0.9, True)
i_bad, _ = RS.idle_score(1.5, 0.12, 0.5, False)
check("idle-score: 5 s stabiel goed, kort en schommelend zwak", i_ok >= 90 and i_bad < 30, (i_ok, i_bad))

print()
print("ALLES OK" if not fails else f"{len(fails)} FOUT(EN): " + ", ".join(fails))
sys.exit(1 if fails else 0)
