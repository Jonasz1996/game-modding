"""Tests voor 'Opname zoeken' (plugin fh6_recsearch, testronde 4 deel 2).

    python tests/test_fh6_recsearch.py

- zoeknaam uit de autocode, startlijst per auto, voorkeurskanalen bewaren
- voor-score op titel/kanaal/duur met badges (onboard, muziek, praten, aftermarket, Doppler, game)
- 'eerder gebruikt' uit de ruwe opnames van een build voor dezelfde auto
- score na download op een synthetische opname (idle, sweep omhoog, sweep omlaag): regio's, clipping, praten"""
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
known = RS.load_known()
car, vids = RS.known_for(known, "BMW_M3_21")
check("startlijst: M3 G80 met 3 video's (AutoTopNL, Speedhaus, dyno)", car and car["model"] == "BMW M3 G80" and len(vids) == 3,
      [v["id"] for v in vids])
car, vids = RS.known_for(known, "MER_AMGGTR_17")
check("startlijst: AMG GT R met Automann-TV en Fi-varianten", car and {"Sve8Lz4iqHw", "SwH-X61k9AU", "WbvereK82iw"} <= {v["id"] for v in vids})
check("startlijst: 458 via codepatroon", RS.known_for(known, "FER_458Speciale_14")[0] is not None)
check("startlijst: andere auto heeft niets", RS.known_for(known, "AUD_R8_20") == (None, []))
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

# ---------------------------------------------------------------- voorkeurskanalen
cfg = client.get("/api/recsearch/config").json()
check("config: zoektermen per rol (Acc 4, Idle 2, Dec 3, fly-by met Doppler)",
      [len(cfg["terms"][k]) for k in ("Acc", "Idle", "Dec")] == [4, 2, 3] and cfg["terms"]["Dec"][2].get("doppler"))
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
check("score: oude methode geweigerd", client.post("/api/recsearch/score", json={"path": str(src), "method": "old"}).status_code == 400)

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
