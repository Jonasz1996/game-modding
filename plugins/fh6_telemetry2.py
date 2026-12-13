"""Plugin: FH6 Telemetrie 2.0 (live dashboard, rondetijden met delta, ritten en rijlijn op de kaart).

Bouwt op de UDP-ontvanger van fh6_handling (officiële Data Out van de game, standaard poort 5685): elk pakket met
IsRaceOn komt via C.telemetry.listeners hier binnen. Raakt geen enkel game-bestand.

- Live: compacte waarden voor een telefoon of tweede scherm (/fh6-dash.html): snelheid, toeren met schakellicht,
  versnelling, pedalen, G-krachten, bandentemperaturen, ronde en delta.
- Rit (sessie): begint bij het eerste pakket en stopt na 30 s zonder pakketten of bij een andere auto. Bewaart de
  gereden lijn (positie X/Z, om de ~4 m), afstand, topsnelheid en rondes in data/telemetry2/sessions/<id>.json.
- Rondes: in een race telt de game zelf (LapNumber/LastLap); in de vrije wereld kun je een start/finish-lijn op je
  huidige plek zetten. Delta = verschil met je beste ronde (zelfde auto en zelfde lijn/race) op dezelfde afstand.
- Kaart: de rijlijn op de eigen kaarttegels (FH6 Kaart, /api/map/tile.png). De verhouding tussen game-coördinaten en
  de kaart is niet bekend; die stel je één keer in met 2-3 ijkpunten (positie in de game + klik op de kaart).
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import threading
import time
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import Response

ID = "fh6_telemetry2"
NAME = "FH6 Telemetrie 2.0"
OPS = []

GAP_S = 30.0            # zoveel seconden zonder pakket = rit voorbij
POINT_M = 4.0           # punt in de rijlijn om de zoveel meter ...
POINT_S = 2.0           # ... of minstens om de zoveel seconden als je stilstaat niet
LAP_STEP_M = 5.0        # punt in een ronde-spoor (voor de delta)
MIN_LAP_S = 10.0        # kortere 'rondes' (heen en weer over de lijn) tellen niet
GATE_HALF = 15.0        # halve breedte van de start/finish-lijn in meter
MAX_POINTS = 40000
SAVE_EVERY_S = 30.0
SID_RE = re.compile(r"\d{8}_\d{6}(_\d+)?")
CLASSES = {0: "D", 1: "C", 2: "B", 3: "A", 4: "S1", 5: "S2", 6: "R", 7: "X"}
_W = ("FL", "FR", "RL", "RR")


def f_to_c(f):
    return (f - 32.0) * 5.0 / 9.0


def r(x, nd=1):
    return round(x, nd) if isinstance(x, (int, float)) and math.isfinite(x) else None


def interp_time(trace, s):
    """Tijd op afstand s in een ronde-spoor [[s, t], ...] (oplopend), lineair; None buiten het bereik."""
    if not trace or s < trace[0][0] or s > trace[-1][0]:
        return None
    lo, hi = 0, len(trace) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if trace[mid][0] <= s:
            lo = mid
        else:
            hi = mid
    s0, t0 = trace[lo][0], trace[lo][1]
    s1, t1 = trace[hi][0], trace[hi][1]
    return t0 if s1 == s0 else t0 + (t1 - t0) * (s - s0) / (s1 - s0)


def fit_map(points):
    """IJkpunten [{x, z, u, v}] (u, v = 0..1 op de kaart) -> transformatie {m: [[a, b, c], [d, e, f]]} met
    u = a*x + b*z + c en v = d*x + e*z + f. Met 2 punten: zonder draaiing (u uit x, v uit z), vanaf 3: affien."""
    pts = [(float(p["x"]), float(p["z"]), float(p["u"]), float(p["v"])) for p in points]
    if len(pts) < 2:
        return None
    if len(pts) == 2:
        (x0, z0, u0, v0), (x1, z1, u1, v1) = pts
        if abs(x1 - x0) < 1 or abs(z1 - z0) < 1:
            raise ValueError("de twee punten moeten verder uit elkaar liggen (in beide richtingen)")
        a = (u1 - u0) / (x1 - x0)
        e = (v1 - v0) / (z1 - z0)
        m = [[a, 0.0, u0 - a * x0], [0.0, e, v0 - e * z0]]
        return {"kind": "axis", "m": m, "rms": 0.0, "n": 2}
    import numpy as np
    A = np.array([[x, z, 1.0] for x, z, _, _ in pts])
    U = np.array([[u, v] for _, _, u, v in pts])
    sol, *_ = np.linalg.lstsq(A, U, rcond=None)
    if np.linalg.matrix_rank(A) < 3:
        raise ValueError("de punten liggen op één lijn: kies punten verspreid over de kaart")
    m = [[float(sol[0][0]), float(sol[1][0]), float(sol[2][0])], [float(sol[0][1]), float(sol[1][1]), float(sol[2][1])]]
    res = A @ sol - U
    return {"kind": "affine", "m": m, "rms": float(np.sqrt((res ** 2).sum(axis=1).mean())), "n": len(pts)}


class Tracker:
    """Ritten, rondes en delta uit de stroom pakketten. Tijd komt van buiten (testbaar)."""

    def __init__(self, d: Path):
        self.dir = Path(d)
        (self.dir / "sessions").mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.s = None             # huidige rit
        self.p = None             # laatste pakket
        self.d = None
        self.t = None             # tijd van het laatste pakket
        self.last_save = 0.0
        self.gate = self._read("gate.json")
        self.bests = self._read("bests.json") or {}
        self.lap = None           # huidige ronde: {start_t, start_s, trace, source, track, n}
        self.last_lap = None      # {time, delta, best, n}
        self.prev_lapnum = None
        self.in_race = False
        self.prev_race_time = 0.0

    # ---------------------------------------------------------------- opslag
    def _read(self, name):
        try:
            return json.loads((self.dir / name).read_text())
        except (OSError, ValueError):
            return None

    def _write(self, name, obj):
        p = self.dir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(obj, separators=(",", ":")))
        os.replace(tmp, p)

    def save_session(self):
        if self.s and self.s["points"]:
            self._write(f"sessions/{self.s['id']}.json", self.s)

    # ---------------------------------------------------------------- invoer
    def feed(self, p, d, now):
        with self.lock:
            car = p["CarOrdinal"]
            if self.s and (now - self.t > GAP_S or car != self.s["car"]["ordinal"]):
                self.end(now_reason="gap" if now - self.t > GAP_S else "car")
            if not self.s:
                self.start(p, now)
            dt = 0.0 if self.t is None else min(max(now - self.t, 0.0), 0.5)
            s = self.s
            x, z = p["PositionX"], p["PositionZ"]
            speed = max(p["Speed"], 0.0)
            prev_xz = (s["_x"], s["_z"]) if s.get("_x") is not None else None
            s["dist_m"] += speed * dt
            if speed > 1:
                s["drive_s"] += dt
            s["max_kmh"] = max(s["max_kmh"], speed * 3.6)
            s["end"] = now
            last = s["points"][-1] if s["points"] else None
            if last is None or math.hypot(x - last[0], z - last[1]) >= POINT_M or now - s["start"] - last[3] >= POINT_S:
                s["points"].append([round(x, 1), round(z, 1), round(speed * 3.6), round(now - s["start"], 2)])
                if len(s["points"]) > MAX_POINTS:
                    s["points"] = s["points"][::2]
            s["_x"], s["_z"] = x, z
            self.p, self.d, self.t = p, d, now
            self._laps(p, now, prev_xz, (x, z), dt)
            if now - self.last_save > SAVE_EVERY_S:
                self.last_save = now
                self.save_session()

    def start(self, p, now):
        stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(now))
        sid, n = stamp, 1
        while (self.dir / "sessions" / f"{sid}.json").exists():
            n += 1
            sid = f"{stamp}_{n}"
        self.s = {"id": sid, "start": now, "end": now, "dist_m": 0.0, "drive_s": 0.0, "max_kmh": 0.0,
                  "car": {"ordinal": p["CarOrdinal"], "class": CLASSES.get(p["CarClass"], str(p["CarClass"])),
                          "pi": p["CarPerformanceIndex"], "drivetrain": {0: "FWD", 1: "RWD", 2: "AWD"}.get(p["DrivetrainType"], "?"),
                          "cylinders": p["NumCylinders"]},
                  "points": [], "laps": [], "_x": None, "_z": None}
        self.lap, self.prev_lapnum, self.in_race, self.last_lap = None, None, False, None
        self.prev_race_time = 0.0
        self.last_save = now

    def end(self, now_reason="manual"):
        with self.lock:
            if not self.s:
                return None
            s = self.s
            s["ended_by"] = now_reason
            s.pop("_x", None)
            s.pop("_z", None)
            self.save_session()
            self.s, self.lap = None, None
            return s["id"]

    # ---------------------------------------------------------------- rondes
    def _new_lap(self, now, source, track):
        n = (self.lap["n"] + 1) if self.lap else 1
        self.lap = {"start_t": now, "start_s": self.s["dist_m"], "trace": [[0.0, 0.0]], "xy": [],
                    "source": source, "track": track, "n": n}

    def _best_key(self, track):
        return f"{self.s['car']['ordinal']}|{track}"

    def _finish_lap(self, lap_time, now):
        lap = self.lap
        key = self._best_key(lap["track"])
        best = self.bests.get(key)
        delta = round(lap_time - best["time"], 3) if best else None
        is_best = not lap.get("partial") and (best is None or lap_time < best["time"] - 0.0005)
        rec = {"n": lap["n"], "time": round(lap_time, 3), "source": lap["source"], "track": lap["track"],
               "at": now, "dist_m": round(self.s["dist_m"] - lap["start_s"]), "delta": delta, "best": is_best,
               "xy": lap["xy"], "partial": bool(lap.get("partial"))}
        self.s["laps"].append(rec)
        if is_best:
            self.bests[key] = {"time": round(lap_time, 3), "trace": lap["trace"], "session": self.s["id"],
                               "at": now, "car": self.s["car"], "track": lap["track"], "source": lap["source"]}
            self._write("bests.json", self.bests)
        self.last_lap = {"n": lap["n"], "time": rec["time"], "delta": delta, "best": is_best}
        self.save_session()

    def _lap_sample(self, now):
        lap = self.lap
        ls = self.s["dist_m"] - lap["start_s"]
        if ls - lap["trace"][-1][0] >= LAP_STEP_M:
            lap["trace"].append([round(ls, 1), round(now - lap["start_t"], 3)])
            lap["xy"].append([round(self.s["_x"], 1), round(self.s["_z"], 1)])

    def _laps(self, p, now, prev, cur, dt):
        race = p["CurrentRaceTime"] > 0
        if race and self.in_race and p["CurrentRaceTime"] < self.prev_race_time - 1.0:
            self.in_race = False          # race opnieuw gestart
        self.prev_race_time = p["CurrentRaceTime"]
        if race:
            ln = p["LapNumber"]
            if not self.in_race:          # race begint (of we komen midden in een race binnen)
                self.in_race = True
                self.prev_lapnum = ln
                start = self.s["points"][-1][:2] if self.s["points"] else [0, 0]
                self._new_lap(now - max(p["CurrentLap"], 0.0), "race",
                              f"race@{int(start[0] // 50 * 50)},{int(start[1] // 50 * 50)}")
                self.lap["n"] = ln + 1
                self.lap["partial"] = p["CurrentLap"] > 1.0   # midden in een ronde binnengekomen
            elif ln != self.prev_lapnum:
                if ln > self.prev_lapnum and p["LastLap"] > 0:
                    self._finish_lap(p["LastLap"], now)
                track = self.lap["track"]
                self._new_lap(now - max(p["CurrentLap"], 0.0), "race", track)
                self.lap["n"] = ln + 1
                self.prev_lapnum = ln
            self._lap_sample(now)
            return
        if self.in_race:                  # race voorbij
            self.in_race = False
            self.lap = None
        g = self.gate
        if not g or prev is None:
            return
        hx, hz = g["hx"], g["hz"]
        s0 = (prev[0] - g["x"]) * hx + (prev[1] - g["z"]) * hz
        s1 = (cur[0] - g["x"]) * hx + (cur[1] - g["z"]) * hz
        if s0 < 0 <= s1:
            frac = -s0 / (s1 - s0) if s1 != s0 else 1.0
            cx, cz = prev[0] + (cur[0] - prev[0]) * frac, prev[1] + (cur[1] - prev[1]) * frac
            lat = abs((cx - g["x"]) * -hz + (cz - g["z"]) * hx)
            if lat <= g.get("half", GATE_HALF):
                tcross = now - (1 - frac) * dt
                if self.lap and self.lap["source"] == "gate" and tcross - self.lap["start_t"] >= MIN_LAP_S:
                    self._finish_lap(tcross - self.lap["start_t"], now)
                if not self.lap or tcross - self.lap["start_t"] >= MIN_LAP_S or self.lap["source"] != "gate":
                    self._new_lap(tcross, "gate", g["id"])
                return
        if self.lap and self.lap["source"] == "gate":
            self._lap_sample(now)

    # ---------------------------------------------------------------- uitlezen
    def delta_now(self):
        lap = self.lap
        if not lap or not self.s:
            return None
        best = self.bests.get(self._best_key(lap["track"]))
        if not best:
            return None
        ls = self.s["dist_m"] - lap["start_s"]
        ref = interp_time(best["trace"], ls)
        if ref is None:
            return None
        return round((self.t - lap["start_t"]) - ref, 2)

    def live(self, status):
        with self.lock:
            p = self.p
            if not p:
                return {"status": status, "car": None}
            rpm, mx, idle = p["CurrentEngineRpm"], p["EngineMaxRpm"], p["EngineIdleRpm"]
            frac = (rpm - idle) / (mx - idle) if mx > idle else 0.0
            lap = None
            if self.lap and self.s:
                best = self.bests.get(self._best_key(self.lap["track"]))
                lap = {"n": self.lap["n"], "source": self.lap["source"], "time": r(self.t - self.lap["start_t"], 2),
                       "delta": self.delta_now(), "best": best["time"] if best else None,
                       "last": self.last_lap}
            elif self.last_lap:
                lap = {"n": None, "source": None, "time": None, "delta": None, "best": None, "last": self.last_lap}
            s = self.s or {}
            return {
                "status": status, "age_s": r(time.time() - self.t, 1) if self.t else None,
                "car": s.get("car"), "speed_kmh": r(p["Speed"] * 3.6, 0), "rpm": r(rpm, 0), "rpm_max": r(mx, 0),
                "rpm_idle": r(idle, 0), "rpm_frac": r(max(0.0, min(1.0, frac)), 3), "gear": p["Gear"],
                "accel": p["Accel"], "brake": p["Brake"], "clutch": p["Clutch"], "handbrake": p["HandBrake"],
                "steer": p["Steer"], "g_lat": r(p["AccelerationX"] / 9.81, 2), "g_long": r(p["AccelerationZ"] / 9.81, 2),
                "power_kw": r(p["Power"] / 1000, 0), "torque_nm": r(p["Torque"], 0), "boost_psi": r(p["Boost"], 1),
                "fuel": r(p["Fuel"], 3), "tires_c": {w: r(f_to_c(p[f"TireTemp{w}"]), 0) for w in _W},
                "slip": {w: r(p[f"CombinedSlip{w}"], 2) for w in _W},
                "race": {"on": p["CurrentRaceTime"] > 0, "position": p["RacePosition"], "time": r(p["CurrentRaceTime"], 2),
                         "lap_number": p["LapNumber"]},
                "pos": {"x": r(p["PositionX"], 1), "y": r(p["PositionY"], 1), "z": r(p["PositionZ"], 1)},
                "lap": lap,
                "session": {"id": s.get("id"), "dist_km": r(s.get("dist_m", 0) / 1000, 2), "max_kmh": r(s.get("max_kmh", 0), 0),
                            "drive_s": r(s.get("drive_s", 0), 0), "laps": len(s.get("laps", []))} if s else None,
                "gate": bool(self.gate),
            }

    def track_tail(self, n=400):
        with self.lock:
            return list(self.s["points"][-n:]) if self.s else []

    def set_gate(self, half=GATE_HALF):
        with self.lock:
            pts = self.s["points"] if self.s else []
            if not self.p or len(pts) < 2:
                raise ValueError("rij eerst een stukje: de richting van de lijn volgt uit je rijrichting")
            x, z = self.p["PositionX"], self.p["PositionZ"]
            px, pz = next(((q[0], q[1]) for q in reversed(pts[:-1]) if math.hypot(x - q[0], z - q[1]) >= 2), (None, None))
            if px is None:
                raise ValueError("rij eerst een stukje: de richting van de lijn volgt uit je rijrichting")
            L = math.hypot(x - px, z - pz)
            g = {"id": time.strftime("gate%Y%m%d_%H%M%S"), "x": round(x, 2), "z": round(z, 2),
                 "hx": (x - px) / L, "hz": (z - pz) / L, "half": float(half), "at": time.time()}
            self.gate = g
            self._write("gate.json", g)
            if self.lap and self.lap["source"] == "gate":
                self.lap = None
            return g

    def clear_gate(self):
        with self.lock:
            self.gate = None
            try:
                (self.dir / "gate.json").unlink()
            except OSError:
                pass
            if self.lap and self.lap["source"] == "gate":
                self.lap = None


def register(app, C):
    D = C.DATA / "telemetry2"
    tr = Tracker(D)
    C.telemetry2 = tr

    def tel():
        t = getattr(C, "telemetry", None)
        if t is None:
            raise HTTPException(503, {"nl": "telemetrie niet beschikbaar (FH6 Handling niet geladen)",
                                      "en": "telemetry not available (FH6 Handling not loaded)"})
        return t

    t = getattr(C, "telemetry", None)
    if t is not None and hasattr(t, "listeners"):
        t.listeners.append(tr.feed)

    def car_names():
        out = {}
        for f in (C.DATA / "tuning").glob("*.json") if (C.DATA / "tuning").is_dir() else []:
            try:
                j = json.loads(f.read_text())
                if j.get("name"):
                    out[int(j["ordinal"])] = j["name"]
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return out

    def sid_ok(sid):
        if not SID_RE.fullmatch(sid or ""):
            raise HTTPException(400, {"nl": "ongeldige rit", "en": "invalid session"})
        f = D / "sessions" / f"{sid}.json"
        if not f.is_file():
            raise HTTPException(404, {"nl": "rit niet gevonden", "en": "session not found"})
        return f

    @app.get("/api/tele/live")
    def live(tail: int = 0):
        st = tel().status()
        out = tr.live(st)
        if out.get("car"):
            out["car"] = {**out["car"], "name": car_names().get(out["car"]["ordinal"])}
        if tail:
            out["tail"] = tr.track_tail(max(1, min(int(tail), 3000)))
        return out

    @app.post("/api/tele/session/end")
    def end_session():
        return {"ended": tr.end("manual")}

    @app.get("/api/tele/sessions")
    def sessions():
        with tr.lock:
            tr.save_session()   # de lopende rit ook tonen
        names = car_names()
        out = []
        for f in sorted((D / "sessions").glob("*.json"), reverse=True):
            try:
                s = json.loads(f.read_text())
            except (OSError, ValueError):
                continue
            laps = s.get("laps", [])
            out.append({"id": s["id"], "start": s["start"], "end": s["end"], "dist_km": r(s["dist_m"] / 1000, 2),
                        "drive_s": r(s.get("drive_s", 0), 0), "max_kmh": r(s["max_kmh"], 0), "car": s["car"],
                        "car_name": names.get(s["car"]["ordinal"]), "points": len(s.get("points", [])),
                        "laps": len(laps), "best_lap": min((l["time"] for l in laps), default=None),
                        "active": bool(tr.s and tr.s["id"] == s["id"])})
        return out

    @app.get("/api/tele/sessions/{sid}")
    def session(sid: str):
        f = sid_ok(sid)
        s = json.loads(f.read_text())
        s.pop("_x", None)
        s.pop("_z", None)
        s["car_name"] = car_names().get(s["car"]["ordinal"])
        return s

    @app.get("/api/tele/sessions/{sid}/csv")
    def session_csv(sid: str):
        s = json.loads(sid_ok(sid).read_text())
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["t_s", "x", "z", "speed_kmh"])
        for x, z, v, t in s.get("points", []):
            w.writerow([t, x, z, v])
        w.writerow([])
        w.writerow(["lap", "time_s", "delta_s", "best", "source"])
        for l in s.get("laps", []):
            w.writerow([l["n"], l["time"], l.get("delta"), l.get("best"), l.get("source")])
        return Response(buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="rit_{sid}.csv"'})

    @app.post("/api/tele/sessions/{sid}/delete")
    def session_delete(sid: str):
        f = sid_ok(sid)
        if tr.s and tr.s["id"] == sid:
            tr.end("deleted")
        f.unlink()
        return {"deleted": sid}

    @app.get("/api/tele/gate")
    def gate_get():
        return {"gate": tr.gate}

    @app.post("/api/tele/gate")
    def gate_set(body: dict):
        body = body or {}
        if body.get("clear"):
            tr.clear_gate()
            return {"gate": None}
        try:
            half = float(body.get("half") or GATE_HALF)
            if not 3 <= half <= 100:
                raise ValueError
        except (TypeError, ValueError):
            raise HTTPException(400, {"nl": "breedte moet tussen 3 en 100 m liggen", "en": "width must be between 3 and 100 m"})
        try:
            return {"gate": tr.set_gate(half)}
        except ValueError as e:
            raise HTTPException(409, {"nl": str(e), "en": "drive a bit first: the direction of the line follows your driving direction"})

    @app.get("/api/tele/bests")
    def bests():
        names = car_names()
        return [{"key": k, "time": v["time"], "track": v["track"], "source": v.get("source"), "at": v.get("at"),
                 "car": v.get("car"), "car_name": names.get((v.get("car") or {}).get("ordinal"))}
                for k, v in sorted(tr.bests.items(), key=lambda kv: kv[1].get("at") or 0, reverse=True)]

    @app.post("/api/tele/bests/delete")
    def bests_delete(body: dict):
        k = str((body or {}).get("key") or "")
        with tr.lock:
            if k not in tr.bests:
                raise HTTPException(404, {"nl": "niet gevonden", "en": "not found"})
            tr.bests.pop(k)
            tr._write("bests.json", tr.bests)
        return {"deleted": k}

    CAL = D / "mapcal.json"

    @app.get("/api/tele/mapcal")
    def mapcal_get():
        try:
            return json.loads(CAL.read_text())
        except (OSError, ValueError):
            return {"points": [], "fit": None, "season": "Summer"}

    @app.post("/api/tele/mapcal")
    def mapcal_set(body: dict):
        body = body or {}
        pts = body.get("points") or []
        if not isinstance(pts, list) or len(pts) > 20:
            raise HTTPException(400, {"nl": "ongeldige ijkpunten", "en": "invalid calibration points"})
        clean = []
        for p in pts:
            try:
                q = {k: float(p[k]) for k in ("x", "z", "u", "v")}
            except (KeyError, TypeError, ValueError):
                raise HTTPException(400, {"nl": "ijkpunt mist x, z, u of v", "en": "calibration point is missing x, z, u or v"})
            if not (0 <= q["u"] <= 1 and 0 <= q["v"] <= 1) or not all(math.isfinite(v) for v in q.values()):
                raise HTTPException(400, {"nl": "u en v moeten tussen 0 en 1 liggen", "en": "u and v must be between 0 and 1"})
            clean.append(q)
        try:
            fit = fit_map(clean)
        except ValueError as e:
            raise HTTPException(400, {"nl": str(e), "en": "the points are too close together or on one line"})
        season = body.get("season") if body.get("season") in ("Spring", "Summer", "Autumn", "Winter") else "Summer"
        out = {"points": clean, "fit": fit, "season": season, "at": time.time()}
        tmp = CAL.with_suffix(".tmp")
        CAL.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(out))
        os.replace(tmp, CAL)
        return out
