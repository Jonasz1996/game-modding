"""Plugin: FH6 Handling.

Twee delen:
1. Telemetrie: luistert naar de officiële "Data Out"-functie van Forza Horizon 6 (UDP, 324 bytes per frame),
   toont live slip/vering/temperaturen en geeft tuning-advies voor het in-game tuningmenu. Leest of schrijft
   geen enkel game-bestand.
2. Ondergrond & FFB: bewerkt de gewone (onversleutelde) tekstbestanden
     media/Physics/NatalSurfaceTypes.xml        grip, off-road gedrag en stuurgevoel per ondergrond
     media/ControllerFFB.ini                     standaard force feedback
     media/wheeltunablesettingspc.zip            force feedback per stuurmodel
   en zet het resultaat in mediapc/ (wint van media/), met eerst een back-up op de game-pc (fh6_backup:
   ModLab-backups/<stempel>/ met sha256-manifest; zonder die plugin op de server). Schrijven wordt geweigerd als
   forzahorizon6.exe draait. Versleutelde bestanden
   (gamedbRC.slt, PhysicsSettings.ini, Suspension/*.xml, ...) worden bewust niet ontsleuteld.
"""
from __future__ import annotations

import difflib
import io
import json
import math
import os
import re
import socket
import struct
import threading
import time
import zipfile
from collections import deque
from pathlib import Path
import xml.etree.ElementTree as ET

from fastapi import HTTPException
from fastapi.responses import Response

from plugins import fh6_gamefiles as gf

ID = "fh6_handling"
NAME = "FH6 Handling"
OPS = []

# =====================================================================================================
# 1. Telemetrie (Data Out)
# =====================================================================================================
# Volgorde en types volgens de officiële FH6 Data Out-documentatie (support.forza.net, artikel 51744149102611).
_W = ("FL", "FR", "RL", "RR")
FIELDS = (
    [("IsRaceOn", "i"), ("TimestampMS", "I"),
     ("EngineMaxRpm", "f"), ("EngineIdleRpm", "f"), ("CurrentEngineRpm", "f"),
     ("AccelerationX", "f"), ("AccelerationY", "f"), ("AccelerationZ", "f"),
     ("VelocityX", "f"), ("VelocityY", "f"), ("VelocityZ", "f"),
     ("AngularVelocityX", "f"), ("AngularVelocityY", "f"), ("AngularVelocityZ", "f"),
     ("Yaw", "f"), ("Pitch", "f"), ("Roll", "f")]
    + [(f"SuspNorm{w}", "f") for w in _W]
    + [(f"SlipRatio{w}", "f") for w in _W]
    + [(f"WheelSpeed{w}", "f") for w in _W]
    + [(f"OnRumble{w}", "i") for w in _W]
    + [(f"InPuddle{w}", "i") for w in _W]
    + [(f"SurfaceRumble{w}", "f") for w in _W]
    + [(f"SlipAngle{w}", "f") for w in _W]
    + [(f"CombinedSlip{w}", "f") for w in _W]
    + [(f"SuspMeters{w}", "f") for w in _W]
    + [("CarOrdinal", "i"), ("CarClass", "i"), ("CarPerformanceIndex", "i"), ("DrivetrainType", "i"),
       ("NumCylinders", "i"), ("CarGroup", "I"), ("SmashableVelDiff", "f"), ("SmashableMass", "f"),
       ("PositionX", "f"), ("PositionY", "f"), ("PositionZ", "f"),
       ("Speed", "f"), ("Power", "f"), ("Torque", "f")]
    + [(f"TireTemp{w}", "f") for w in _W]
    + [("Boost", "f"), ("Fuel", "f"), ("DistanceTraveled", "f"),
       ("BestLap", "f"), ("LastLap", "f"), ("CurrentLap", "f"), ("CurrentRaceTime", "f"),
       ("LapNumber", "H"), ("RacePosition", "B"),
       ("Accel", "B"), ("Brake", "B"), ("Clutch", "B"), ("HandBrake", "B"), ("Gear", "B"),
       ("Steer", "b"), ("NormalizedDrivingLine", "b"), ("NormalizedAIBrakeDifference", "b")]
)
PACKET = struct.Struct("<" + "".join(t for _, t in FIELDS))   # 323 bytes; de game stuurt 324 (1 byte opvulling)
DRIVETRAIN = {0: "FWD", 1: "RWD", 2: "AWD"}


def parse_packet(data: bytes) -> dict | None:
    if len(data) < PACKET.size:
        return None
    vals = PACKET.unpack_from(data, 0)
    return {name: v for (name, _), v in zip(FIELDS, vals)}


def f_to_c(f):
    return (f - 32.0) * 5.0 / 9.0


def _fin(x, nd=3):
    return round(x, nd) if isinstance(x, float) and math.isfinite(x) else (x if not isinstance(x, float) else None)


# Drempels voor de (heuristische) analyse. Slip-waarden zijn genormaliseerd: rond 1,0 zit de band op zijn grens.
CORNER_YAW = 0.15        # rad/s draaisnelheid om als "in een bocht" te tellen
CORNER_SPEED = 8.0       # m/s (~29 km/u)
BALANCE_LIMIT = 0.20     # verschil gemiddelde |sliphoek| voor-achter
AXLE_BUSY = 0.60         # minstens deze sliphoek op de as die "te veel" slipt
SPIN_RATIO = 1.0         # slipratio aangedreven wielen bij gas
LOCK_RATIO = -1.0        # slipratio bij remmen
BOTTOM_NORM = 0.99       # genormaliseerde veerweg: 1 = volledig ingeveerd


def derive(p: dict) -> dict:
    """Afgeleide waarden van één pakket: balans, fase, spin, blokkeren, doorslaan."""
    sa = [abs(p[f"SlipAngle{w}"]) for w in _W]
    sr = [p[f"SlipRatio{w}"] for w in _W]
    front, rear = (sa[0] + sa[1]) / 2, (sa[2] + sa[3]) / 2
    speed = p["Speed"]
    yaw = abs(p["AngularVelocityY"])
    cornering = speed > CORNER_SPEED and yaw > CORNER_YAW
    acc, brk = p["Accel"], p["Brake"]
    phase = "entry" if brk > 50 else ("exit" if acc > 150 else "mid")
    balance = front - rear
    state = "neutraal"
    if cornering:
        if balance > BALANCE_LIMIT and front > AXLE_BUSY:
            state = "onderstuur"
        elif balance < -BALANCE_LIMIT and rear > AXLE_BUSY:
            state = "overstuur"
    dt = p["DrivetrainType"]
    driven = [0, 1] if dt == 0 else ([2, 3] if dt == 1 else [0, 1, 2, 3])
    spin = acc > 150 and max(sr[i] for i in driven) > SPIN_RATIO
    lock_f = brk > 100 and min(sr[0], sr[1]) < LOCK_RATIO
    lock_r = brk > 100 and min(sr[2], sr[3]) < LOCK_RATIO
    sn = [p[f"SuspNorm{w}"] for w in _W]
    return {"cornering": cornering, "phase": phase, "balance": balance, "state": state,
            "slip_front": front, "slip_rear": rear, "spin": spin, "lock_front": lock_f, "lock_rear": lock_r,
            "bottom_front": max(sn[0], sn[1]) >= BOTTOM_NORM, "bottom_rear": max(sn[2], sn[3]) >= BOTTOM_NORM,
            "airborne": max(sn) <= 0.001}


class CarStats:
    """Tellers voor één auto (CarOrdinal) over de huidige sessie."""

    def __init__(self, p):
        self.ordinal = p["CarOrdinal"]
        self.info = {"ordinal": p["CarOrdinal"], "class": p["CarClass"], "pi": p["CarPerformanceIndex"],
                     "drivetrain": DRIVETRAIN.get(p["DrivetrainType"], str(p["DrivetrainType"])),
                     "cylinders": p["NumCylinders"]}
        self.n = 0
        self.corner = {"entry": 0, "mid": 0, "exit": 0}
        self.under = {"entry": 0, "mid": 0, "exit": 0}
        self.over = {"entry": 0, "mid": 0, "exit": 0}
        self.throttle = self.spin = 0
        self.braking = self.lock_f = self.lock_r = 0
        self.bottom_f = self.bottom_r = self.air = 0
        self.temp_sum = [0.0] * 4
        self.temp_max = [-1e9] * 4
        self.top_speed = 0.0
        self.max_power = 0.0
        self.started = time.time()

    def add(self, p, d):
        self.n += 1
        if d["cornering"]:
            ph = d["phase"]
            self.corner[ph] += 1
            if d["state"] == "onderstuur":
                self.under[ph] += 1
            elif d["state"] == "overstuur":
                self.over[ph] += 1
        if p["Accel"] > 150:
            self.throttle += 1
            self.spin += d["spin"]
        if p["Brake"] > 100:
            self.braking += 1
            self.lock_f += d["lock_front"]
            self.lock_r += d["lock_rear"]
        self.bottom_f += d["bottom_front"]
        self.bottom_r += d["bottom_rear"]
        self.air += d["airborne"]
        for i, w in enumerate(_W):
            t = p[f"TireTemp{w}"]
            self.temp_sum[i] += t
            self.temp_max[i] = max(self.temp_max[i], t)
        self.top_speed = max(self.top_speed, p["Speed"])
        self.max_power = max(self.max_power, p["Power"])

    def summary(self):
        def share(a, b):
            return round(a / b, 3) if b else 0.0
        n = max(self.n, 1)
        avg_f = [s / n for s in self.temp_sum]
        out = {
            "car": self.info, "samples": self.n, "seconds": round(time.time() - self.started),
            "corner_samples": dict(self.corner),
            "understeer": {k: share(self.under[k], self.corner[k]) for k in self.corner},
            "oversteer": {k: share(self.over[k], self.corner[k]) for k in self.corner},
            "wheelspin": share(self.spin, self.throttle),
            "lockup_front": share(self.lock_f, self.braking), "lockup_rear": share(self.lock_r, self.braking),
            "bottoming_front": share(self.bottom_f, self.n), "bottoming_rear": share(self.bottom_r, self.n),
            "airborne": share(self.air, self.n),
            "tire_temp_avg_c": [round(f_to_c(t), 1) for t in avg_f] if self.n else None,
            "tire_temp_max_c": [round(f_to_c(t), 1) for t in self.temp_max] if self.n else None,
            "top_speed_kmh": round(self.top_speed * 3.6, 1),
            "max_power_kw": round(self.max_power / 1000, 1),
        }
        out["advice"] = advise(out)
        return out


MIN_CORNER = 120   # minstens zoveel bocht-samples per fase voor een uitspraak (~2 s bij 60 fps)


def advise(s):
    """Tuning-advies in gewone taal. Heuristiek: bedoeld als richting, niet als exacte instelling."""
    tips = []
    dt = s["car"]["drivetrain"]
    us, os_, cs = s["understeer"], s["oversteer"], s["corner_samples"]

    def add(title, why, steps):
        tips.append({"title": title, "why": why, "steps": steps})

    if cs["entry"] >= MIN_CORNER and us["entry"] > 0.25:
        add("Onderstuur bij het insturen (remmen)", f"{us['entry']:.0%} van de bocht-ingangen schuift de voorkant.",
            ["Remverdeling 1–3% naar achter", "Voor-stabilisatorstang (ARB) zachter",
             "Diff 'deceleration' lager" + (" (voor-diff)" if dt != "RWD" else ""),
             "Iets meer negatief camber voor (bv. −0,2°)"])
    if cs["mid"] >= MIN_CORNER and us["mid"] > 0.25:
        add("Onderstuur midden in de bocht", f"{us['mid']:.0%} van de tijd in de bocht slipt de voorkant meer dan de achterkant.",
            ["Voor-ARB zachter of achter-ARB stijver", "Voorveren iets zachter",
             "Bandenspanning voor 0,5–1 psi lager", "Meer voor-aero (downforce) als je een spoiler hebt"])
    if cs["exit"] >= MIN_CORNER and us["exit"] > 0.25:
        if dt == "RWD":
            steps = ["Achter-diff 'acceleration' iets hoger", "Achter-ARB iets stijver", "Voor-ARB zachter"]
        else:
            steps = ["Voor-diff 'acceleration' lager", "Voor-ARB zachter"]
            if dt == "AWD":
                steps.insert(0, "Koppelverdeling (center balance) meer naar achter, bv. 65–75% achter")
        add("Onderstuur bij het uitaccelereren", f"{us['exit']:.0%} van de bocht-uitgangen duwt de neus naar buiten.", steps)
    if cs["entry"] >= MIN_CORNER and os_["entry"] > 0.15:
        add("Overstuur bij het insturen (remmen)", f"{os_['entry']:.0%} van de bocht-ingangen breekt de achterkant uit.",
            ["Remverdeling 1–3% naar voor", "Diff 'deceleration' hoger" + (" (achter-diff)" if dt != "FWD" else ""),
             "Achter-ARB zachter"])
    if cs["mid"] >= MIN_CORNER and os_["mid"] > 0.15:
        add("Overstuur midden in de bocht", f"{os_['mid']:.0%} van de tijd in de bocht slipt de achterkant meer.",
            ["Achter-ARB zachter of voor-ARB stijver", "Achterveren iets zachter",
             "Bandenspanning achter 0,5–1 psi lager", "Meer achter-aero (downforce)"])
    if cs["exit"] >= MIN_CORNER and os_["exit"] > 0.15:
        steps = ["Achter-diff 'acceleration' lager", "Achter-ARB en achterveren zachter", "Meer achter-aero", "Geleidelijker gas geven"]
        if dt == "AWD":
            steps.insert(0, "Koppelverdeling (center balance) meer naar voor")
        add("Overstuur bij het uitaccelereren", f"{os_['exit']:.0%} van de bocht-uitgangen breekt de achterkant uit.", steps)
    if s["wheelspin"] > 0.08:
        add("Wielspin bij gas", f"{s['wheelspin']:.0%} van de tijd met veel gas slippen de aangedreven wielen.",
            ["Diff 'acceleration' lager", "Eerste versnellingen langer (final drive of 1e/2e)",
             "Bredere banden of zachtere bandensoort op de aangedreven as", "Traction control aan als hulpmiddel"])
    lf, lr = s["lockup_front"], s["lockup_rear"]
    if max(lf, lr) > 0.05:
        axle = "voor" if lf >= lr else "achter"
        other = "achter" if axle == "voor" else "voor"
        add(f"Wielen blokkeren bij remmen ({axle})", f"voor {lf:.0%}, achter {lr:.0%} van de tijd met hard remmen.",
            ["Remdruk lager (bv. 90–95%)", f"Remverdeling iets meer naar {other}", "ABS aan als je zonder rijdt"])
    for axle, key in (("voor", "bottoming_front"), ("achter", "bottoming_rear")):
        if s[key] > 0.01:
            add(f"Vering slaat door ({axle})", f"{s[key]:.1%} van de tijd zit de {axle}vering op de aanslag.",
                [f"{axle.capitalize()}veren stijver", f"Rijhoogte {axle} iets omhoog", f"Bump-demping {axle} stijver"])
    t = s.get("tire_temp_avg_c")
    if t and s["samples"] > 600:
        f, r = (t[0] + t[1]) / 2, (t[2] + t[3]) / 2
        if f - r > 8:
            add("Voorbanden veel warmer dan achter", f"gemiddeld {f:.0f}°C voor tegen {r:.0f}°C achter.",
                ["Voorkant wordt zwaarder belast: voor-ARB/veren iets zachter", "Bandenspanning voor iets lager"])
        elif r - f > 8:
            add("Achterbanden veel warmer dan voor", f"gemiddeld {r:.0f}°C achter tegen {f:.0f}°C voor.",
                ["Achterkant wordt zwaarder belast (wielspin/overstuur): achter-ARB/veren zachter, diff accel lager"])
    if not tips:
        if sum(cs.values()) < MIN_CORNER:
            tips.append({"title": "Nog te weinig bochtdata", "why": "Rijd een paar minuten met echte bochten (bv. een circuit-race).",
                         "steps": []})
        else:
            tips.append({"title": "Geen duidelijke problemen", "why": "Balans, grip en vering blijven binnen de grenzen.",
                         "steps": ["Wil je meer draaivermogen: voor-ARB iets zachter of achter-ARB iets stijver"]})
    return tips


REC_FIELDS = ["t", "speed_kmh", "rpm", "gear", "accel", "brake", "steer", "balance", "state", "phase",
              "slip_front", "slip_rear"] + [f"susp_{w}" for w in _W] + [f"temp_c_{w}" for w in _W] + \
             ["pos_x", "pos_z", "ordinal"]


class Telemetry:
    def __init__(self, data_dir: Path, port: int):
        self.dir = data_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self.port = port
        self.lock = threading.Lock()
        self.packets = 0
        self.bad = 0
        self.last_time = None
        self.last_from = None
        self.last = None
        self.last_derived = None
        self.cars: dict[int, CarStats] = {}
        self.current = None
        self.history = deque(maxlen=900)   # ~45 s bij 20 Hz
        self._hist_t = 0.0
        self.rec = None                    # (pad, bestand)
        self.error = None
        self.thread = None
        self.listeners = []                # fn(pakket, afgeleid, tijd) per pakket met IsRaceOn (fh6_telemetry2)

    # ---------------------------------------------------------------- ontvangen
    def start(self):
        if self.port <= 0 or self.thread:
            return
        self.thread = threading.Thread(target=self._loop, name="fh6-telemetry", daemon=True)
        self.thread.start()

    def _loop(self):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("0.0.0.0", self.port))
        except OSError as e:
            self.error = f"kan UDP-poort {self.port} niet openen: {e}"
            print(f"[fh6_handling] {self.error}")
            return
        while True:
            try:
                data, addr = s.recvfrom(2048)
            except OSError:
                time.sleep(0.5)
                continue
            self.feed(data, addr[0])

    def feed(self, data: bytes, source="?"):
        p = parse_packet(data)
        with self.lock:
            if p is None:
                self.bad += 1
                return
            self.packets += 1
            self.last_time = time.time()
            self.last_from = source
            if not p["IsRaceOn"]:
                return
            d = derive(p)
            self.last, self.last_derived = p, d
            o = p["CarOrdinal"]
            if o not in self.cars:
                self.cars[o] = CarStats(p)
            self.current = o
            self.cars[o].add(p, d)
            now = self.last_time
            if now - self._hist_t >= 0.05:
                self._hist_t = now
                row = self._row(p, d, now)
                self.history.append(row)
                if self.rec:
                    self.rec[1].write(",".join(str(row[k]) for k in REC_FIELDS) + "\n")
        for fn in self.listeners:   # buiten de lock: luisteraars hebben hun eigen lock
            try:
                fn(p, d, now)
            except Exception as e:  # een fout in een luisteraar mag de ontvangst niet stoppen
                print(f"[fh6_handling] telemetrie-luisteraar: {type(e).__name__}: {e}")

    @staticmethod
    def _row(p, d, now):
        r = {"t": round(now, 2), "speed_kmh": round(p["Speed"] * 3.6, 1), "rpm": round(p["CurrentEngineRpm"]),
             "gear": p["Gear"], "accel": p["Accel"], "brake": p["Brake"], "steer": p["Steer"],
             "balance": round(d["balance"], 3), "state": d["state"], "phase": d["phase"],
             "slip_front": round(d["slip_front"], 3), "slip_rear": round(d["slip_rear"], 3),
             "pos_x": round(p["PositionX"], 1), "pos_z": round(p["PositionZ"], 1), "ordinal": p["CarOrdinal"]}
        for w in _W:
            r[f"susp_{w}"] = round(p[f"SuspNorm{w}"], 3)
            r[f"temp_c_{w}"] = round(f_to_c(p[f"TireTemp{w}"]), 1)
        return r

    # ---------------------------------------------------------------- uitlezen
    def status(self):
        with self.lock:
            age = round(time.time() - self.last_time, 1) if self.last_time else None
            return {"port": self.port, "listening": bool(self.thread) and not self.error, "error": self.error,
                    "packets": self.packets, "bad_packets": self.bad, "last_age_s": age, "from": self.last_from,
                    "recording": self.rec[0].name if self.rec else None}

    def live(self):
        st = self.status()
        with self.lock:
            p, d = self.last, self.last_derived
            if not p:
                return {"status": st, "car": None}
            wheels = {w: {"slip_ratio": _fin(p[f"SlipRatio{w}"]), "slip_angle": _fin(p[f"SlipAngle{w}"]),
                          "combined": _fin(p[f"CombinedSlip{w}"]), "susp": _fin(p[f"SuspNorm{w}"]),
                          "susp_m": _fin(p[f"SuspMeters{w}"], 4), "temp_c": _fin(f_to_c(p[f"TireTemp{w}"]), 1),
                          "rumble": bool(p[f"OnRumble{w}"]), "puddle": bool(p[f"InPuddle{w}"])} for w in _W}
            return {"status": st,
                    "car": self.cars[p["CarOrdinal"]].info,
                    "speed_kmh": _fin(p["Speed"] * 3.6, 1), "rpm": _fin(p["CurrentEngineRpm"], 0),
                    "rpm_max": _fin(p["EngineMaxRpm"], 0), "gear": p["Gear"],
                    "power_kw": _fin(p["Power"] / 1000, 1), "torque_nm": _fin(p["Torque"], 0),
                    "boost_psi": _fin(p["Boost"], 1),
                    "inputs": {"accel": p["Accel"], "brake": p["Brake"], "clutch": p["Clutch"],
                               "handbrake": p["HandBrake"], "steer": p["Steer"]},
                    "g_lat": _fin(p["AccelerationX"] / 9.81, 2), "g_long": _fin(p["AccelerationZ"] / 9.81, 2),
                    "wheels": wheels, "derived": {k: (_fin(v) if isinstance(v, float) else v) for k, v in d.items()},
                    "history": list(self.history)[-600:]}

    def analysis(self, ordinal=None):
        with self.lock:
            o = self.current if ordinal is None else ordinal
            cars = [{"ordinal": c.ordinal, **c.info, "samples": c.n} for c in self.cars.values()]
            if o is None or o not in self.cars:
                return {"cars": cars, "current": None, "summary": None}
            return {"cars": cars, "current": o, "summary": self.cars[o].summary()}

    def reset(self):
        with self.lock:
            self.cars.clear()
            self.current = None
            self.history.clear()

    def record(self, on: bool):
        with self.lock:
            if on and not self.rec:
                path = self.dir / time.strftime("rit_%Y%m%d_%H%M%S.csv")
                f = path.open("w", buffering=1)
                f.write(",".join(REC_FIELDS) + "\n")
                self.rec = (path, f)
            elif not on and self.rec:
                self.rec[1].close()
                self.rec = None
        return self.status()

    def recordings(self):
        return [{"name": f.name, "size": f.stat().st_size, "mtime": f.stat().st_mtime}
                for f in sorted(self.dir.glob("rit_*.csv"), reverse=True)]


# =====================================================================================================
# 2. Ondergrond (NatalSurfaceTypes.xml) en force feedback (ini)
# =====================================================================================================
SURFACE_SRC = "media/Physics/NatalSurfaceTypes.xml"
SURFACE_DST = "mediapc/Physics/NatalSurfaceTypes.xml"
FFB_BASE_SRC = "media/ControllerFFB.ini"
FFB_BASE_DST = "mediapc/ControllerFFB.ini"
FFB_ZIP_SRC = "media/wheeltunablesettingspc.zip"
FFB_ZIP_DST_DIR = "mediapc/wheeltunablesettingspc"   # mediapc/<zipnaam>/ overschrijft de zip-inhoud
FFB_NAME = re.compile(r"ControllerFFB-(0[xX][0-9A-Fa-f]{1,8}|0{1,10})\.ini")
DRIVING = ("HardWorld", "SoftWorld", "RumbleStrip")

# Bewerkbare parameters per ondergrond: (tag, label, min, max, uitleg)
SURFACE_PARAMS = [
    ("FrictionScale", "Grip", 0.0, 3.0, "Hoofdgrip van de banden op deze ondergrond (asfalt = 1)."),
    ("HeatTireScale", "Bandopwarming", 0.0, 3.0, "Hoe snel banden hier opwarmen."),
    ("OffRoadness", "Off-road-mate", 0.0, 1.0, "0 = weg, 1 = volledig off-road; bandensoort weegt dan zwaarder."),
    ("OffRoadWetFrictionScale", "Grip nat (off-road)", 0.0, 2.0, "Grip-schaal als het nat is."),
    ("OffRoadDryPeakSA", "Piek-sliphoek droog (°)", 0.0, 45.0, "Sliphoek met de meeste grip. Hoger = later loslaten, meer glijden."),
    ("OffRoadWetPeakSA", "Piek-sliphoek nat (°)", 0.0, 45.0, "Idem bij nat weer."),
    ("VelPeak", "Snelheid grip-afname (m/s)", 0.0, 100.0, "Tot deze snelheid neemt de grip-afname hieronder toe."),
    ("LateralCoeff", "Grip-afname zijwaarts", 0.0, 1.0, "Hoeveel zijgrip wegvalt met snelheid."),
    ("LongCoeff", "Grip-afname lengte", 0.0, 1.0, "Hoeveel grip bij gas/remmen wegvalt met snelheid."),
    ("LinearDrag", "Sleepweerstand", 0.0, 2.0, "Afremming door de ondergrond (zand/gras hoger)."),
    ("AngularDrag", "Draaiweerstand", 0.0, 5.0, "Demping van rondtollen."),
    ("Frequency", "Hobbel-frequentie", 0.0, 2.0, "Hoe dicht de hobbels op elkaar liggen."),
    ("Scale", "Hobbel-hoogte", -0.3, 0.3, "Hoogte van de hobbels (negatief is normaal)."),
    ("Rumble", "Trilling", 0.0, 2.0, "Extra trilling/rumble."),
    ("FrictionTorqueScale", "Stuurkracht uit grip (FFB)", 0.0, 3.0, "Hoeveel van de bandgrip je in het stuur voelt."),
    ("SurfaceNoiseTorqueScale", "Ondergrond-ruis in stuur (FFB)", 0.0, 3.0, "Ruwheid van de ondergrond in het stuur."),
]
PARAM_KEYS = [p[0] for p in SURFACE_PARAMS]
PARAM_RANGE = {p[0]: (p[2], p[3]) for p in SURFACE_PARAMS}

FFB_HINTS = {
    "DynFFBScale": "Totale sterkte van de dynamische force feedback.",
    "DynFFBMaxForce": "Maximale kracht (1 = vol).",
    "ForceLinearity": "Hoe lineair de kracht oploopt (lager = meer detail bij kleine krachten).",
    "InRaceSpringScale": "Centreerveer tijdens het rijden.",
    "InRaceSpringMaxForce": "Maximale kracht van de centreerveer.",
    "InRaceDampingScale": "Demping (zwaarte) van het stuur.",
    "InRaceDampingMaxForce": "Maximale demping.",
    "MechanicalTrailScale": "Zelfrichtend moment door caster/geometrie.",
    "PneumaticTrailScale": "Zelfrichtend moment door de band (valt weg bij grip-verlies: zo voel je de grens).",
    "RoadFeelScaleAsphalt": "Wegdekgevoel op asfalt.",
    "RoadFeelScaleOffroad": "Wegdekgevoel off-road.",
    "RoadFeelScaleSnow": "Wegdekgevoel op sneeuw.",
    "RoadFeelTorqueClamp": "Maximum voor het wegdekgevoel.",
    "StationarySteerFriction": "Zwaarte van het stuur bij stilstand.",
    "SteerTorqueShouldSmooth": "Stuurkracht afvlakken (true/false).",
    "LeftVibrationAmplitude": "Sterkte trilmotor links (controller).",
    "RightVibrationAmplitude": "Sterkte trilmotor rechts (controller).",
    "DegreesOfRotation": "Stuurhoek (negatief = game-standaard per stuur).",
}


def _num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _fmt(x: float) -> str:
    s = f"{x:.6f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


def _surface_section(text: str):
    a = text.find("<SurfaceTypes>")
    b = text.find("</SurfaceTypes>")
    if a < 0 or b < 0:
        raise HTTPException(422, "NatalSurfaceTypes.xml: <SurfaceTypes> niet gevonden")
    return a, b


_BLOCK = re.compile(r'<([A-Za-z][A-Za-z0-9_]*)\s+Category="([^"]*)"\s*>')


def surface_blocks(text: str):
    """[(naam, categorie, start, eind)] van elke ondergrond binnen <SurfaceTypes>."""
    a, b = _surface_section(text)
    out, pos = [], a
    while True:
        m = _BLOCK.search(text, pos, b)
        if not m:
            break
        name = m.group(1)
        end = text.find(f"</{name}>", m.end(), b)
        if end < 0:
            raise HTTPException(422, f"NatalSurfaceTypes.xml: sluit-tag van {name} ontbreekt")
        out.append((name, m.group(2), m.start(), end))
        pos = end
    return out


def _param_re(tag):
    return re.compile(r'(<' + tag + r'\s+value=")([^"]*)(")')


def parse_surfaces(text: str):
    out = []
    for name, cat, s, e in surface_blocks(text):
        block = text[s:e]
        vals = {}
        for k in PARAM_KEYS:
            m = _param_re(k).findall(block)
            if len(m) == 1:
                vals[k] = _num(m[0][1])
        out.append({"name": name, "category": cat, "driving": cat in DRIVING, "params": vals})
    return out


def error_en(msg):
    """R6-8: Engelse versie van een foutmelding over NatalSurfaceTypes.xml (de XML-parser zelf meldt al Engels)."""
    out = str(msg or "")
    out = out.replace("<SurfaceTypes> niet gevonden", "<SurfaceTypes> not found")
    return re.sub(r"sluit-tag van (\S+) ontbreekt", r"closing tag of \1 is missing", out)


def validate_xml(text: str):
    try:
        ET.fromstring(text.lstrip("﻿").encode("utf-8"))
        return None
    except ET.ParseError as e:
        return str(e)


def apply_surface_edits(text: str, edits: dict):
    """edits = {ondergrond: {param: waarde}}. Past alleen de getallen aan; opmaak en commentaar blijven staan.
    Geeft (nieuwe tekst, lijst wijzigingen) terug."""
    blocks = {n: (s, e) for n, _, s, e in surface_blocks(text)}
    repl, changes = [], []
    for surf, params in (edits or {}).items():
        if surf not in blocks:
            raise HTTPException(400, f"onbekende ondergrond: {surf}")
        if not isinstance(params, dict):
            raise HTTPException(400, f"{surf}: verwacht een lijst parameters")
        s, e = blocks[surf]
        block = text[s:e]
        for k, v in params.items():
            if k not in PARAM_RANGE:
                raise HTTPException(400, f"{surf}: parameter {k} is niet bewerkbaar")
            x = _num(v)
            lo, hi = PARAM_RANGE[k]
            if x is None or not (lo <= x <= hi):
                raise HTTPException(400, f"{surf}.{k}: waarde moet tussen {lo} en {hi} liggen")
            ms = list(_param_re(k).finditer(block))
            if len(ms) != 1:
                raise HTTPException(422, f"{surf}.{k}: niet eenduidig gevonden in het bestand")
            m = ms[0]
            old = _num(m.group(2))
            if old is not None and abs(old - x) < 1e-9:
                continue
            repl.append((s + m.start(2), s + m.end(2), _fmt(x)))
            changes.append({"surface": surf, "param": k, "old": old, "new": x})
    repl.sort()
    out, last = [], 0
    for a, b, v in repl:
        out.append(text[last:a]); out.append(v); last = b
    out.append(text[last:])
    new = "".join(out)
    err = validate_xml(new)
    if err:
        raise HTTPException(500, f"interne fout: resultaat is geen geldige XML ({err})")
    return new, changes


_INI_LINE = re.compile(r"^(\s*)([A-Za-z_][A-Za-z0-9_]*)([ \t]+)(\S.*?)(\s*)$")


def parse_ini(text: str):
    out = []
    for line in text.splitlines():
        m = _INI_LINE.match(line)
        if m:
            out.append((m.group(2), m.group(4)))
    return out


def apply_ini_edits(text: str, edits: dict):
    known = dict(parse_ini(text))
    changes = []
    for k, v in (edits or {}).items():
        if k not in known:
            raise HTTPException(400, f"onbekende FFB-parameter: {k}")
        v = str(v).strip()
        old = known[k]
        if old.lower() in ("true", "false"):
            if v.lower() not in ("true", "false"):
                raise HTTPException(400, f"{k}: moet true of false zijn")
            v = v.lower()
        else:
            x = _num(v)
            if x is None or abs(x) > 100000:
                raise HTTPException(400, f"{k}: geen geldig getal")
            v = str(int(x)) if x == int(x) and "." not in old else _fmt(x)
        if v != old:
            changes.append({"param": k, "old": old, "new": v})
    if not changes:
        return text, []
    want = {c["param"]: c["new"] for c in changes}
    lines = text.split("\n")
    for i, line in enumerate(lines):
        cr = line.endswith("\r")
        body = line[:-1] if cr else line
        m = _INI_LINE.match(body)
        if m and m.group(2) in want:
            lines[i] = m.group(1) + m.group(2) + m.group(3) + want[m.group(2)] + m.group(5) + ("\r" if cr else "")
    return "\n".join(lines), changes


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def _encode(text: str, like: bytes) -> bytes:
    data = text.encode("utf-8")
    return (b"\xef\xbb\xbf" + data) if like.startswith(b"\xef\xbb\xbf") else data


ALLOWED_TARGET = re.compile(r"(mediapc/Physics/NatalSurfaceTypes\.xml|mediapc/ControllerFFB\.ini|"
                            r"mediapc/wheeltunablesettingspc/ControllerFFB-(0[xX][0-9A-Fa-f]{1,8}|0{1,10})\.ini)", re.I)


# =====================================================================================================
# registratie
# =====================================================================================================
def register(app, C):
    port = int(os.environ.get("MODLAB_TELEMETRY_PORT", "5685") or 0)
    tel = Telemetry(C.DATA / "telemetry", port)
    tel.start()
    C.telemetry = tel
    BACKUPS = C.DATA / "backups" / "handling"

    # ---------------------------------------------------------------- telemetrie
    @app.get("/api/handling/telemetry/status")
    def tel_status():
        return tel.status()

    @app.get("/api/handling/telemetry/live")
    def tel_live():
        return tel.live()

    @app.get("/api/handling/telemetry/analysis")
    def tel_analysis(ordinal: int | None = None):
        return tel.analysis(ordinal)

    @app.post("/api/handling/telemetry/reset")
    def tel_reset():
        tel.reset()
        return {"ok": True}

    @app.post("/api/handling/telemetry/record")
    def tel_record(body: dict):
        return tel.record(bool(body.get("on")))

    @app.get("/api/handling/telemetry/recordings")
    def tel_recordings():
        return tel.recordings()

    @app.get("/api/handling/telemetry/recordings/{name}")
    def tel_recording(name: str):
        if not re.fullmatch(r"rit_\d{8}_\d{6}\.csv", name):
            raise HTTPException(400, "ongeldige naam")
        f = tel.dir / name
        if not f.is_file():
            raise HTTPException(404)
        return Response(f.read_bytes(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    # ---------------------------------------------------------------- game-bestanden
    def fs():
        if not getattr(C, "game_fs", None):
            raise HTTPException(503, "game-bron niet beschikbaar (FH6 Audio-plugin niet geladen)")
        return C.game_fs()

    def read_rel(f, rel):
        real = f.find(rel)
        if not real:
            return None, None
        try:
            return real, f.read_bytes(real)
        except Exception as e:
            raise HTTPException(502, f"lezen mislukt: {rel}: {type(e).__name__}: {e}")

    def surface_state():
        f = fs()
        _, raw = read_rel(f, SURFACE_SRC)
        if raw is None:
            raise HTTPException(404, f"{SURFACE_SRC} niet gevonden in de game-map")
        cur_real, cur_raw = read_rel(f, SURFACE_DST)
        return f, raw, cur_real, cur_raw

    @app.get("/api/handling/surfaces")
    def surfaces():
        f, raw, cur_real, cur_raw = surface_state()
        orig = parse_surfaces(_decode(raw))
        cur = None
        status = {"exists": cur_raw is not None, "path": cur_real or SURFACE_DST, "valid": None, "error": None}
        if cur_raw is not None:
            ct = _decode(cur_raw)
            status["error"] = validate_xml(ct)
            status["valid"] = status["error"] is None
            if status["error"]:
                m = re.search(r"line (\d+)", status["error"])
                if m:  # R5-5: de regel zelf tonen, zodat te zien is wat er kapot is (vaak een mod van Vortex)
                    ln = int(m.group(1))
                    lines = ct.splitlines()
                    status["line"] = ln
                    status["context"] = [{"n": i + 1, "text": lines[i][:200]} for i in range(max(0, ln - 3), min(len(lines), ln + 2))]
            if status["valid"]:
                try:
                    cur = {s["name"]: s["params"] for s in parse_surfaces(ct)}
                except HTTPException as e:
                    status["valid"], status["error"] = False, e.detail
            status["error_en"] = error_en(status["error"]) if status["error"] else None
        for s in orig:
            s["current"] = (cur or {}).get(s["name"])
        return {"source": f.desc, "mediapc": status, "surfaces": orig,
                "params": [{"key": k, "label": l, "min": lo, "max": hi, "hint": h} for k, l, lo, hi, h in SURFACE_PARAMS]}

    def ffb_profiles(f):
        out = []
        _, base = read_rel(f, FFB_BASE_SRC)
        if base is not None:
            out.append({"id": "ControllerFFB.ini", "name": "Standaard (controller en onbekende sturen)",
                        "src": FFB_BASE_SRC, "target": FFB_BASE_DST})
        _, zraw = read_rel(f, FFB_ZIP_SRC)
        zf = None
        if zraw is not None:
            try:
                zf = zipfile.ZipFile(io.BytesIO(zraw))
            except zipfile.BadZipFile:
                zf = None
        if zf:
            for i in zf.infolist():
                if not FFB_NAME.fullmatch(i.filename) or i.compress_type not in (0, 8):
                    continue
                txt = _decode(zf.read(i))
                name = dict(parse_ini(txt)).get("FriendlyName") or i.filename
                out.append({"id": i.filename, "name": name, "src": FFB_ZIP_SRC + ":" + i.filename,
                            "target": f"{FFB_ZIP_DST_DIR}/{i.filename}"})
        return out, base, zf

    def ffb_read(f, pid):
        profiles, base, zf = ffb_profiles(f)
        prof = next((p for p in profiles if p["id"] == pid), None)
        if not prof:
            raise HTTPException(404, "onbekend FFB-profiel")
        raw = base if pid == "ControllerFFB.ini" else zf.read(pid)
        cur_real, cur_raw = read_rel(f, prof["target"])
        return prof, raw, cur_real, cur_raw

    @app.get("/api/handling/ffb")
    def ffb_list():
        f = fs()
        profiles, _, _ = ffb_profiles(f)
        for p in profiles:
            p["override"] = bool(f.find(p["target"]))
        return {"source": f.desc, "profiles": profiles}

    @app.get("/api/handling/ffb/{pid}")
    def ffb_get(pid: str):
        f = fs()
        prof, raw, cur_real, cur_raw = ffb_read(f, pid)
        cur = dict(parse_ini(_decode(cur_raw))) if cur_raw is not None else {}
        rows = [{"key": k, "value": v, "current": cur.get(k), "hint": FFB_HINTS.get(k)}
                for k, v in parse_ini(_decode(raw))]
        return {**prof, "override": cur_raw is not None, "override_path": cur_real, "params": rows}

    # ---------------------------------------------------------------- bouwen / installeren
    def build(body):
        kind = body.get("kind")
        f = fs()
        if kind == "surfaces":
            _, raw, _, _ = surface_state()
            new, changes = apply_surface_edits(_decode(raw), body.get("edits") or {})
            return f, [{"target": SURFACE_DST, "data": _encode(new, raw), "changes": changes, "base": raw}]
        if kind == "ffb":
            prof, raw, _, _ = ffb_read(f, str(body.get("profile") or ""))
            new, changes = apply_ini_edits(_decode(raw), body.get("edits") or {})
            return f, [{"target": prof["target"], "data": _encode(new, raw), "changes": changes, "base": raw}]
        raise HTTPException(400, "kind moet 'surfaces' of 'ffb' zijn")

    def view(files):
        return [{"target": x["target"], "size": len(x["data"]), "changes": x["changes"]} for x in files]

    def diff_of(f, x):
        """Tekst-diff tussen wat de game nu gebruikt (mediapc-versie, anders het origineel) en het nieuwe bestand."""
        _, cur = read_rel(f, x["target"])
        old = _decode(cur if cur is not None else x["base"])
        new = _decode(x["data"])
        name = x["target"].rsplit("/", 1)[-1]
        return "".join(difflib.unified_diff(old.replace("\r\n", "\n").splitlines(True),
                                            new.replace("\r\n", "\n").splitlines(True),
                                            fromfile=f"{name} (nu in de game)", tofile=f"{name} (nieuw)", n=1))

    @app.post("/api/handling/preview")
    def preview(body: dict):
        f, files = build(body)
        out = view(files)
        for v, x in zip(out, files):
            v["exists"] = bool(f.find(x["target"]))
            v["diff"] = diff_of(f, x)
        return {"source": f.desc, "files": out, "game_running": gf.game_running(f)}

    @app.post("/api/handling/download")
    def download(body: dict):
        _, files = build(body)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for x in files:
                z.writestr(x["target"], x["data"])
            z.writestr("LEESMIJ.txt", "Kopieer de map 'mediapc' naar de FH6-map (naast forzahorizon6.exe).\n"
                                      "Gemaakt met ModLab FH6 Handling. Wijzigingen:\n" +
                       "\n".join(f"- {x['target']}: " + ", ".join(
                           f"{c.get('surface', '')}{'.' if c.get('surface') else ''}{c['param']} {c['old']} -> {c['new']}"
                           for c in x["changes"]) for x in files) + "\n")
        return Response(buf.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="modlab_handling_{body.get("kind")}.zip"'})

    def backup_and_write(f, writes, removes, label):
        """writes = [(pad, bytes)], removes = [pad]. Alles wat overschreven of verwijderd wordt, gaat eerst naar
        data/backups/handling/<stempel>/."""
        for rel in [w[0] for w in writes] + list(removes):
            if not ALLOWED_TARGET.fullmatch(rel):
                raise HTTPException(400, f"schrijven naar {rel} is niet toegestaan")
        stamp = time.strftime("%Y%m%d_%H%M%S")
        bdir = BACKUPS / stamp
        n = 1
        while bdir.exists():
            n += 1
            bdir = BACKUPS / f"{stamp}_{n}"
        (bdir / "files").mkdir(parents=True)
        man = {"id": bdir.name, "label": label, "source": f.desc, "created": time.time(),
               "backed_up": [], "added": [], "removed": []}

        def save():
            (bdir / "manifest.json").write_text(json.dumps(man, indent=1))
        try:
            for rel, data in writes:
                real = f.find(rel)
                if real:
                    dst = bdir / "files" / real
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.write_bytes(f.read_bytes(real))
                    man["backed_up"].append(real)
                target = real or (f.find(rel.rsplit("/", 1)[0]) or rel.rsplit("/", 1)[0]) + "/" + rel.rsplit("/", 1)[1]
                f.write_bytes(target, data)
                if f.size(target) != len(data):
                    raise HTTPException(502, f"controle mislukt: {target} heeft na het schrijven een andere grootte")
                if not real:
                    man["added"].append(target)
                save()
            for rel in removes:
                real = f.find(rel)
                if not real:
                    continue
                dst = bdir / "files" / real
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(f.read_bytes(real))
                man["backed_up"].append(real)
                f.remove(real)
                man["removed"].append(real)
                save()
        except HTTPException:
            man["error"] = "onderbroken"
            save()
            raise
        except Exception as e:
            man["error"] = str(e)[:300]
            save()
            raise HTTPException(502, f"schrijven mislukt: {type(e).__name__}: {e}")
        save()
        return man

    def safe_write(f, writes, removes, label):
        """Zoals backup_and_write, maar de back-up gaat naar de game-pc (zelfde map, manifest en herstel als
        'Back-up alles') als die plugin geladen is. Anders: server-back-up zoals voorheen."""
        if not getattr(C, "backup_to_game", None):
            man = backup_and_write(f, writes, removes, label)
            return {**man, "where": "server"}
        for rel in [w[0] for w in writes] + list(removes):
            if not ALLOWED_TARGET.fullmatch(rel):
                raise HTTPException(400, f"schrijven naar {rel} is niet toegestaan")
        man = C.backup_to_game([w[0] for w in writes] + list(removes), label)
        try:
            for rel, data in writes:
                real = f.find(rel)
                target = real or (f.find(rel.rsplit("/", 1)[0]) or rel.rsplit("/", 1)[0]) + "/" + rel.rsplit("/", 1)[1]
                f.write_bytes(target, data)
                if f.size(target) != len(data):
                    raise HTTPException(502, f"controle mislukt: {target} heeft na het schrijven een andere grootte")
            for rel in removes:
                real = f.find(rel)
                if real:
                    f.remove(real)
        except HTTPException as e:
            raise HTTPException(e.status_code, f"{e.detail} (terugzetten: back-up {man['id']})")
        except Exception as e:
            raise HTTPException(502, f"schrijven mislukt: {type(e).__name__}: {e} (terugzetten: back-up {man['id']})")
        return {**man, "where": "game-pc"}

    @app.post("/api/handling/install")
    def install(body: dict):
        """Schrijf naar mediapc/ in de game-map. dry_run (standaard true) toont alleen wat er zou gebeuren."""
        f, files = build(body)
        plan = view(files)
        for p in plan:
            p["exists"] = bool(f.find(p["target"]))
        if body.get("dry_run", True):
            return {"dry_run": True, "source": f.desc, "files": plan}
        if not any(x["changes"] for x in files):
            raise HTTPException(400, "geen wijzigingen ten opzichte van het origineel")
        gf.refuse_if_running(f)
        man = safe_write(f, [(x["target"], x["data"]) for x in files], [],
                         f"handling {body.get('kind')}: " + ", ".join(x["target"] for x in files))
        return {"dry_run": False, "backup": man["id"], "where": man["where"], "source": f.desc, "files": plan}

    @app.post("/api/handling/repair")
    def repair(body: dict):
        """R5-5: herstel een kapotte eigen versie door het origineel uit media/ als eigen kopie in mediapc/ te zetten
        (met back-up van de kapotte versie). Zo blijft er een eigen versie staan om later op verder te bouwen."""
        if body.get("kind") != "surfaces":
            raise HTTPException(400, "alleen kind 'surfaces' kan hersteld worden")
        f, raw, cur_real, cur_raw = surface_state()
        if cur_raw is not None and validate_xml(_decode(cur_raw)) is None and not body.get("force"):
            return {"repaired": False, "note": "de eigen versie in mediapc is geldig; niets hersteld"}
        if validate_xml(_decode(raw)):
            raise HTTPException(409, f"{SURFACE_SRC} in media is zelf ook ongeldig; niets geschreven")
        if body.get("dry_run"):
            return {"repaired": False, "dry_run": True, "target": SURFACE_DST, "size": len(raw)}
        gf.refuse_if_running(f)
        man = safe_write(f, [(SURFACE_DST, raw)], [], f"handling hersteld uit media: {SURFACE_DST}")
        return {"repaired": True, "backup": man["id"], "where": man["where"], "target": SURFACE_DST}

    @app.post("/api/handling/remove")
    def remove(body: dict):
        """Haal een eigen versie in mediapc/ weg (met back-up), zodat de game het origineel uit media/ gebruikt."""
        kind = body.get("kind")
        f = fs()
        if kind == "surfaces":
            target = SURFACE_DST
        elif kind == "ffb":
            pid = str(body.get("profile") or "")
            if pid == "ControllerFFB.ini":
                target = FFB_BASE_DST
            elif FFB_NAME.fullmatch(pid):
                target = f"{FFB_ZIP_DST_DIR}/{pid}"
            else:
                raise HTTPException(400, "onbekend FFB-profiel")
        else:
            raise HTTPException(400, "kind moet 'surfaces' of 'ffb' zijn")
        if not f.find(target):
            return {"removed": False, "note": "er staat geen eigen versie in mediapc"}
        gf.refuse_if_running(f)
        man = safe_write(f, [], [target], f"handling verwijderd: {target}")
        return {"removed": True, "backup": man["id"], "where": man["where"], "target": target}

    def read_backup(bid):
        if not re.fullmatch(r"\d{8}_\d{6}(_\d+)?", bid or ""):
            raise HTTPException(400, "ongeldig back-up-id")
        try:
            return BACKUPS / bid, json.loads((BACKUPS / bid / "manifest.json").read_text())
        except (OSError, ValueError):
            raise HTTPException(404, "back-up niet gevonden")

    @app.get("/api/handling/backups")
    def backups():
        out = []
        for m in sorted(BACKUPS.glob("*/manifest.json"), reverse=True):
            try:
                j = json.loads(m.read_text())
                out.append({"id": j["id"], "label": j.get("label"), "created": j.get("created"),
                            "overwritten": len(j.get("backed_up", [])), "added": len(j.get("added", [])),
                            "restored": bool(j.get("restored")), "error": j.get("error")})
            except (OSError, ValueError, KeyError):
                continue
        for x in out:
            x["where"] = "server"
        if getattr(C, "list_game_backups", None):
            try:
                for b in C.list_game_backups()["items"]:
                    if str(b.get("label", "")).startswith(("handling", "automatisch vóór herstel")) and b.get("kind") == "partial":
                        out.append({"id": b["id"], "label": b.get("label"), "created": b.get("created"),
                                    "overwritten": b.get("files", 0), "added": b.get("absent", 0),
                                    "restored": bool(b.get("restores")), "error": None, "where": "game-pc"})
            except HTTPException:
                pass
        return sorted(out, key=lambda x: x["id"], reverse=True)

    @app.post("/api/handling/restore")
    def restore(body: dict):
        if body.get("where") == "game-pc":
            if not getattr(C, "restore_game_backup", None):
                raise HTTPException(503, "back-up-plugin niet geladen")
            r = C.restore_game_backup(str(body.get("id") or ""))
            return {"restored": True, "actions": [f"{r['written']} bestand(en) teruggezet, {r['removed']} verwijderd",
                                                   f"staat van daarvoor: back-up {r['auto_backup']}"]}
        bdir, man = read_backup(str(body.get("id") or ""))
        f = fs()
        done = []
        try:
            for rel in man.get("backed_up", []):
                if not ALLOWED_TARGET.fullmatch(rel):
                    continue
                f.write_bytes(rel, (bdir / "files" / rel).read_bytes())
                done.append("terug: " + rel)
            for rel in man.get("added", []):
                if ALLOWED_TARGET.fullmatch(rel) and f.find(rel):
                    f.remove(f.find(rel))
                    done.append("verwijderd: " + rel)
        except Exception as e:
            raise HTTPException(502, f"terugzetten mislukt: {type(e).__name__}: {e}")
        man["restored"] = time.time()
        (bdir / "manifest.json").write_text(json.dumps(man, indent=1))
        return {"restored": True, "actions": done}


    # ---------------------------------------------------------------- automap inpakken (zoals FTS Zipper)
    CAR_NAME = re.compile(r"[A-Za-z0-9_.\-]{1,80}")
    GAME_EXE = "forzahorizon6.exe"

    def share():
        if not getattr(C, "share_fs", None):
            raise HTTPException(503, "game-bron niet beschikbaar (FH6 Audio-plugin niet geladen)")
        return C.share_fs()

    def clean_rel(rel):
        parts = [x for x in re.split(r"[\\/]+", rel or "") if x and x != "."]
        if any(x == ".." for x in parts):
            raise HTTPException(400, "ongeldig pad")
        return "/".join(parts)

    def locked(f, rel):
        """True als een ander programma het bestand open heeft (SMB: exclusief openen lukt niet),
        False als het vrij is, None als dit niet te bepalen is (lokale bron of bestand ontbreekt)."""
        sm = getattr(f, "_smb", None)
        if not sm:
            return None
        try:
            with f._smb().open_file(f._unc(rel), mode="rb", share_access=None, **f._kw()):
                return False
        except Exception as e:
            low = (type(e).__name__ + str(e)).lower()
            if "sharing" in low or "c0000043" in low:
                return True
            return None

    def game_running(g):
        exe = g.find(GAME_EXE)
        return locked(g, exe) if exe else None

    def walk(f, rel, out, dirs, depth=0):
        if depth > 12:
            raise HTTPException(400, "map te diep genest")
        for e in f.listdir(rel):
            r = f"{rel}/{e.name}" if rel else e.name
            if e.is_dir:
                dirs.append(r)
                walk(f, r, out, dirs, depth + 1)
            else:
                out.append((r, e.size))

    @app.post("/api/handling/pack/browse")
    def pack_browse(body: dict):
        f = share()
        rel = clean_rel(body.get("path", ""))
        try:
            ents = f.listdir(rel)
        except Exception as e:
            raise HTTPException(502, f"map lezen mislukt: {type(e).__name__}: {e}")
        return {"path": rel, "parent": (rel.rsplit("/", 1)[0] if "/" in rel else "") if rel else None,
                "dirs": [e.name for e in ents if e.is_dir],
                "files": len([e for e in ents if not e.is_dir]),
                "looks_like_car": any(e.name.lower().endswith(".carbin") for e in ents)}

    def pack_plan(body):
        f = share()
        src = clean_rel(body.get("source", ""))
        if not src:
            raise HTTPException(400, "kies een bronmap")
        name = src.rsplit("/", 1)[-1]
        if not CAR_NAME.fullmatch(name):
            raise HTTPException(400, f"mapnaam '{name}' bevat tekens die niet in een zipnaam horen")
        gp = C.game_path() if getattr(C, "game_path", None) else ""
        g = fs()
        cars_dir = g.find("mediapc/cars") or "mediapc/Cars"
        if gp and (src.lower() + "/").startswith((gp + "/" + cars_dir).lower() + "/"):
            raise HTTPException(400, "de bronmap mag niet in mediapc/Cars zelf liggen")
        files, dirs = [], []
        try:
            walk(f, src, files, dirs)
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(502, f"bronmap lezen mislukt: {type(e).__name__}: {e}")
        if not files:
            raise HTTPException(400, "de bronmap is leeg")
        target = f"{cars_dir}/{name}.zip"
        exists = bool(g.find(target))
        bak = None
        if exists:
            bak = f"{target}.bak"
            n = 0
            while g.find(bak):
                n += 1
                bak = f"{target}.bak.{n}"
        return {"f": f, "g": g, "src": src, "name": name, "files": files, "dirs": dirs, "target": target,
                "exists": exists, "bak": bak, "running": game_running(g),
                "target_locked": locked(g, g.find(target)) if exists else False,
                "carbin": any(r.lower().endswith(".carbin") for r, _ in files)}

    def plan_view(p):
        return {k: p[k] for k in ("src", "name", "target", "exists", "bak", "running", "target_locked", "carbin")} | {
            "files": len(p["files"]), "dirs": len(p["dirs"]), "bytes": sum(s or 0 for _, s in p["files"])}

    @app.post("/api/handling/pack")
    def pack(body: dict):
        """Pak een automap (bv. uit ForzaTechStudio) in als <map>.zip en zet die in <game>/mediapc/Cars.
        Een bestaande zip wordt eerst hernoemd naar .bak (.bak.1, ...). dry_run (standaard true) toont alleen het plan."""
        p = pack_plan(body)
        view = plan_view(p)
        if body.get("dry_run", True):
            return {"dry_run": True, **view}
        if p["running"]:
            raise HTTPException(409, "FH6 draait nog (forzahorizon6.exe is in gebruik). Sluit de game en probeer opnieuw.")
        if p["target_locked"]:
            raise HTTPException(409, f"{p['target']} is in gebruik door een ander programma.")
        f, g = p["f"], p["g"]
        log, skipped = [], []
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            pre = p["src"] + "/"
            for d in p["dirs"]:
                z.writestr(d[len(pre):] + "/", b"")
            for rel, _ in p["files"]:
                try:
                    z.writestr(rel[len(pre):], f.read_bytes(rel))
                except Exception as e:
                    skipped.append(f"{rel[len(pre):]} ({type(e).__name__})")
        data = buf.getvalue()
        log.append(f"{len(p['files']) - len(skipped)} bestanden ingepakt, {len(data) / 1e6:.1f} MB")
        if skipped:
            log.append("overgeslagen (in gebruik of onleesbaar): " + ", ".join(skipped[:20]))
        if p["exists"] and getattr(C, "backup_to_game", None):
            man = C.backup_to_game([g.find(p["target"])], f"handling auto inpakken: {p['target']}")
            log.append(f"back-up op de game-pc: {man['id']}")
        try:
            if p["exists"]:
                g.rename(g.find(p["target"]), p["bak"])
                log.append(f"bestaande zip hernoemd naar {p['bak'].rsplit('/', 1)[1]}")
            g.write_bytes(p["target"], data)
            if g.size(p["target"]) != len(data):
                raise HTTPException(502, f"controle mislukt: {p['target']} heeft na het schrijven een andere grootte")
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(502, f"installeren mislukt: {type(e).__name__}: {e}")
        log.append(f"geplaatst in {p['target']}")
        return {"dry_run": False, **view, "size": len(data), "log": log, "skipped": skipped}
