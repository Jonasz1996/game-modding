"""FH6 tuning-blad per auto: advieswaarden voor het tuningmenu in de game, afgeleid uit de telemetrie (Data Out).

Raakt geen enkel game-bestand. Per auto (CarOrdinal uit de telemetrie) wordt in data/tuning/<ordinal>.json bewaard:
een naam, optioneel de autocode uit de autolijst, je huidige instellingen ("basis"), je eigen gekozen waarden,
notities en de laatste telemetrie-samenvatting. Het advies is een verandering t.o.v. de basis met de reden erbij;
zonder basis toont het blad alleen de richting. Export als CSV, JSON of afdrukbare pagina.

Heuristiek, bedoeld als richting: FH6 geeft geen camber-/bandentemperatuur per binnen-/buitenkant, dus camber en
toe volgen alleen uit het stuurgedrag, niet uit temperaturen.
"""
from __future__ import annotations

import csv
import html
import io
import json
import os
import re
import time

from fastapi import HTTPException
from fastapi.responses import HTMLResponse, Response

ID = "fh6_tuning"
NAME = "FH6 Tuning-blad"
OPS = []

# key, groep, label, eenheid, min, max, stap
FIELDS = [
    ("tire_f", "Banden", "Bandenspanning voor", "psi", 15, 55, 0.5),
    ("tire_r", "Banden", "Bandenspanning achter", "psi", 15, 55, 0.5),
    ("camber_f", "Uitlijning", "Camber voor", "°", -5, 5, 0.1),
    ("camber_r", "Uitlijning", "Camber achter", "°", -5, 5, 0.1),
    ("toe_f", "Uitlijning", "Toe voor", "°", -5, 5, 0.1),
    ("toe_r", "Uitlijning", "Toe achter", "°", -5, 5, 0.1),
    ("caster", "Uitlijning", "Caster", "°", 1, 7, 0.1),
    ("arb_f", "Stabilisatorstangen", "ARB voor", "", 1, 65, 0.1),
    ("arb_r", "Stabilisatorstangen", "ARB achter", "", 1, 65, 0.1),
    ("spring_f", "Veren", "Veer voor", "(eenheid zoals in de game)", 0, 10000, 0.1),
    ("spring_r", "Veren", "Veer achter", "(eenheid zoals in de game)", 0, 10000, 0.1),
    ("ride_f", "Veren", "Rijhoogte voor", "cm", 0, 50, 0.1),
    ("ride_r", "Veren", "Rijhoogte achter", "cm", 0, 50, 0.1),
    ("rebound_f", "Demping", "Rebound voor", "", 1, 20, 0.1),
    ("rebound_r", "Demping", "Rebound achter", "", 1, 20, 0.1),
    ("bump_f", "Demping", "Bump voor", "", 1, 20, 0.1),
    ("bump_r", "Demping", "Bump achter", "", 1, 20, 0.1),
    ("aero_f", "Aero", "Downforce voor", "kgf", 0, 1000, 1),
    ("aero_r", "Aero", "Downforce achter", "kgf", 0, 1000, 1),
    ("brake_bal", "Remmen", "Remverdeling (voor)", "%", 0, 100, 1),
    ("brake_press", "Remmen", "Remdruk", "%", 50, 200, 1),
    ("diff_acc_f", "Differentieel", "Voor-diff acceleratie", "%", 0, 100, 1),
    ("diff_dec_f", "Differentieel", "Voor-diff deceleratie", "%", 0, 100, 1),
    ("diff_acc_r", "Differentieel", "Achter-diff acceleratie", "%", 0, 100, 1),
    ("diff_dec_r", "Differentieel", "Achter-diff deceleratie", "%", 0, 100, 1),
    ("center", "Differentieel", "Koppelverdeling (achter)", "%", 0, 100, 1),
    ("final_drive", "Overbrenging", "Eindoverbrenging", "", 2, 6.1, 0.01),
]
FIELD = {f[0]: f for f in FIELDS}
REL = {"spring_f", "spring_r", "aero_f", "aero_r", "final_drive"}   # deze adviezen zijn een percentage
ORD_RE = re.compile(r"-?\d{1,9}")


# ===================================================================================== pure functies (getest)
def tuning_advice(s):
    """Telemetrie-samenvatting (zoals CarStats.summary) -> {veld: {'delta', 'rel', 'why': [..]}}.
    rel=True: delta is een percentage van de basiswaarde; anders absoluut in de eenheid van het veld."""
    out = {}
    if not s:
        return out
    dt = (s.get("car") or {}).get("drivetrain", "")
    us, os_, cs = s.get("understeer", {}), s.get("oversteer", {}), s.get("corner_samples", {})
    MIN = 120

    def add(field, delta, why):
        if field in ("diff_acc_f", "diff_dec_f") and dt == "RWD":
            return
        if field in ("diff_acc_r", "diff_dec_r") and dt == "FWD":
            return
        if field == "center" and dt != "AWD":
            return
        e = out.setdefault(field, {"delta": 0.0, "rel": field in REL, "why": []})
        e["delta"] = round(e["delta"] + delta, 3)
        if why not in e["why"]:
            e["why"].append(why)

    def driven(kind):
        return {"FWD": [f"diff_{kind}_f"], "RWD": [f"diff_{kind}_r"]}.get(dt, [f"diff_{kind}_f", f"diff_{kind}_r"])

    if cs.get("entry", 0) >= MIN and us.get("entry", 0) > 0.25:
        w = f"onderstuur bij insturen ({us['entry']:.0%})"
        add("brake_bal", -2, w); add("arb_f", -3, w); add("camber_f", -0.2, w)
        add("diff_dec_f" if dt != "RWD" else "diff_dec_r", -5, w)
    if cs.get("mid", 0) >= MIN and us.get("mid", 0) > 0.25:
        w = f"onderstuur midden in de bocht ({us['mid']:.0%})"
        add("arb_f", -3, w); add("arb_r", 2, w); add("spring_f", -5, w); add("tire_f", -0.5, w); add("aero_f", 10, w)
    if cs.get("exit", 0) >= MIN and us.get("exit", 0) > 0.25:
        w = f"onderstuur bij uitaccelereren ({us['exit']:.0%})"
        if dt == "RWD":
            add("diff_acc_r", 5, w); add("arb_r", 2, w); add("arb_f", -2, w)
        else:
            add("diff_acc_f", -5, w); add("arb_f", -2, w)
            add("center", 5, w)
    if cs.get("entry", 0) >= MIN and os_.get("entry", 0) > 0.15:
        w = f"overstuur bij insturen ({os_['entry']:.0%})"
        add("brake_bal", 2, w); add("diff_dec_r", 5, w); add("arb_r", -3, w); add("toe_r", 0.1, w)
    if cs.get("mid", 0) >= MIN and os_.get("mid", 0) > 0.15:
        w = f"overstuur midden in de bocht ({os_['mid']:.0%})"
        add("arb_r", -3, w); add("arb_f", 2, w); add("spring_r", -5, w); add("tire_r", -0.5, w); add("aero_r", 10, w)
    if cs.get("exit", 0) >= MIN and os_.get("exit", 0) > 0.15:
        w = f"overstuur bij uitaccelereren ({os_['exit']:.0%})"
        add("diff_acc_r", -5, w); add("arb_r", -2, w); add("spring_r", -3, w); add("aero_r", 10, w)
        add("center", -5, w)
    if s.get("wheelspin", 0) > 0.08:
        w = f"wielspin bij gas ({s['wheelspin']:.0%})"
        for f in driven("acc"):
            add(f, -5, w)
        add("final_drive", -3, w)
    lf, lr = s.get("lockup_front", 0), s.get("lockup_rear", 0)
    if max(lf, lr) > 0.05:
        w = f"blokkeren bij remmen (voor {lf:.0%}, achter {lr:.0%})"
        add("brake_press", -5, w)
        add("brake_bal", -2 if lf >= lr else 2, w)
    for ax, key in (("f", "bottoming_front"), ("r", "bottoming_rear")):
        if s.get(key, 0) > 0.01:
            w = f"vering slaat door ({'voor' if ax == 'f' else 'achter'}, {s[key]:.1%})"
            add(f"spring_{ax}", 8, w); add(f"ride_{ax}", 0.5, w); add(f"bump_{ax}", 1, w)
    t = s.get("tire_temp_avg_c")
    if t and s.get("samples", 0) > 600:
        f, r = (t[0] + t[1]) / 2, (t[2] + t[3]) / 2
        if f - r > 8:
            w = f"voorbanden warmer ({f:.0f}°C tegen {r:.0f}°C)"
            add("tire_f", -0.5, w); add("arb_f", -1, w)
        elif r - f > 8:
            w = f"achterbanden warmer ({r:.0f}°C tegen {f:.0f}°C)"
            add("tire_r", -0.5, w); add("arb_r", -1, w)
    return {k: v for k, v in out.items() if v["delta"]}


def apply_advice(base, advice):
    """Basiswaarden + advies -> geadviseerde waarden (afgerond op de stap van het veld, binnen min/max)."""
    out = {}
    for k, a in advice.items():
        b = base.get(k)
        if b in (None, ""):
            continue
        b = float(b)
        _, _, _, _, lo, hi, step = FIELD[k]
        v = b * (1 + a["delta"] / 100) if a["rel"] else b + a["delta"]
        v = min(hi, max(lo, round(round(v / step) * step, 4)))
        out[k] = round(v, 2)
    return out


def describe(k, a):
    unit = "%" if a["rel"] else FIELD[k][3].split(" ")[0]
    sign = "+" if a["delta"] > 0 else "−"
    return f"{sign}{abs(a['delta']):g}{unit}".replace("+-", "−")


def clean_values(vals):
    out = {}
    for k, v in (vals or {}).items():
        if k not in FIELD or v in (None, ""):
            continue
        try:
            x = float(str(v).replace(",", "."))
        except ValueError:
            raise HTTPException(400, f"{FIELD[k][2]}: '{v}' is geen getal")
        lo, hi = FIELD[k][4], FIELD[k][5]
        if not lo <= x <= hi:
            raise HTTPException(400, f"{FIELD[k][2]}: {x:g} ligt buiten {lo:g}–{hi:g}")
        out[k] = x
    return out


def sheet_rows(sheet, advice):
    advised = apply_advice(sheet.get("base", {}), advice)
    rows = []
    for k, grp, label, unit, lo, hi, step in FIELDS:
        a = advice.get(k)
        rows.append({"key": k, "group": grp, "label": label, "unit": unit, "min": lo, "max": hi, "step": step,
                     "base": sheet.get("base", {}).get(k), "own": sheet.get("own", {}).get(k),
                     "advice": describe(k, a) if a else "", "advised": advised.get(k),
                     "why": "; ".join(a["why"]) if a else ""})
    return rows


# ===================================================================================== plugin
def register(app, C):
    D = C.DATA / "tuning"
    D.mkdir(parents=True, exist_ok=True)

    def path(ordinal):
        if not ORD_RE.fullmatch(str(ordinal)):
            raise HTTPException(400, "ongeldig auto-nummer")
        return D / f"{int(ordinal)}.json"

    def load(ordinal):
        try:
            return json.loads(path(ordinal).read_text())
        except (OSError, ValueError):
            return {"ordinal": int(ordinal), "name": "", "code": "", "base": {}, "own": {}, "notes": "",
                    "summary": None, "summary_at": None}

    def save(sheet):
        p = path(sheet["ordinal"])
        sheet["updated"] = time.time()
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(sheet, indent=1))
        os.replace(tmp, p)

    def live_summary(ordinal):
        tel = getattr(C, "telemetry", None)
        if not tel:
            return None
        a = tel.analysis(int(ordinal))
        return a.get("summary") if a.get("current") == int(ordinal) else None

    def full(ordinal):
        sheet = load(ordinal)
        live = live_summary(ordinal)
        summ = live or sheet.get("summary")
        advice = tuning_advice(summ)
        return {**sheet, "live": bool(live), "summary_used": summ, "advice_count": len(advice),
                "rows": sheet_rows(sheet, advice),
                "tips": (summ or {}).get("advice", []),
                "fields": [{"key": f[0], "group": f[1], "label": f[2], "unit": f[3]} for f in FIELDS]}

    @app.get("/api/tuning/sheets")
    def sheets():
        out = {}
        for p in D.glob("*.json"):
            try:
                j = json.loads(p.read_text())
                out[j["ordinal"]] = {"ordinal": j["ordinal"], "name": j.get("name", ""), "code": j.get("code", ""),
                                     "updated": j.get("updated"), "saved": True,
                                     "samples": (j.get("summary") or {}).get("samples", 0)}
            except (OSError, ValueError, KeyError):
                continue
        tel = getattr(C, "telemetry", None)
        if tel:
            for c in tel.analysis().get("cars", []):
                e = out.setdefault(c["ordinal"], {"ordinal": c["ordinal"], "name": "", "code": "", "saved": False})
                e["session_samples"] = c.get("samples", 0)
                e["class"], e["pi"], e["drivetrain"] = c.get("class"), c.get("pi"), c.get("drivetrain")
        return sorted(out.values(), key=lambda x: (not x.get("session_samples"), x.get("name") or "", x["ordinal"]))

    @app.get("/api/tuning/sheet/{ordinal}")
    def sheet_get(ordinal: str):
        return full(ordinal)

    @app.post("/api/tuning/sheet/{ordinal}")
    def sheet_save(ordinal: str, body: dict):
        sheet = load(ordinal)
        for k in ("name", "code", "notes"):
            if k in body:
                sheet[k] = str(body[k] or "")[: (2000 if k == "notes" else 120)]
        if "base" in body:
            sheet["base"] = clean_values(body["base"])
        if "own" in body:
            sheet["own"] = clean_values(body["own"])
        if body.get("snapshot"):
            live = live_summary(ordinal)
            if not live:
                raise HTTPException(400, "geen telemetrie van deze auto in de huidige sessie: rijd eerst een stuk")
            sheet["summary"], sheet["summary_at"] = live, time.time()
        if body.get("take_advice"):
            advice = tuning_advice(live_summary(ordinal) or sheet.get("summary"))
            sheet["own"] = {**sheet.get("own", {}), **apply_advice(sheet.get("base", {}), advice)}
        save(sheet)
        return full(ordinal)

    @app.delete("/api/tuning/sheet/{ordinal}")
    def sheet_delete(ordinal: str):
        p = path(ordinal)
        if p.exists():
            p.unlink()
        return {"deleted": True}

    @app.get("/api/tuning/sheet/{ordinal}/export")
    def sheet_export(ordinal: str, fmt: str = "csv"):
        s = full(ordinal)
        name = re.sub(r"[^A-Za-z0-9_.-]+", "_", s.get("name") or f"auto_{s['ordinal']}")
        if fmt == "json":
            body = json.dumps({k: s[k] for k in ("ordinal", "name", "code", "base", "own", "notes", "summary",
                                                  "summary_at", "rows")}, indent=1)
            return Response(body, media_type="application/json",
                            headers={"Content-Disposition": f'attachment; filename="tuning_{name}.json"'})
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow(["groep", "instelling", "eenheid", "basis", "advies", "geadviseerd", "eigen waarde", "waarom"])
        for r in s["rows"]:
            w.writerow([r["group"], r["label"], r["unit"], r["base"] if r["base"] is not None else "", r["advice"],
                        r["advised"] if r["advised"] is not None else "", r["own"] if r["own"] is not None else "",
                        r["why"]])
        return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="tuning_{name}.csv"'})

    @app.get("/api/tuning/sheet/{ordinal}/print", response_class=HTMLResponse)
    def sheet_print(ordinal: str):
        s = full(ordinal)
        e = html.escape
        car = s.get("summary_used", {}) or {}
        info = car.get("car") or {}
        rows, grp = [], None
        for r in s["rows"]:
            if r["group"] != grp:
                grp = r["group"]
                rows.append(f'<tr class="g"><td colspan="5">{e(grp)}</td></tr>')
            fmt = lambda v: "" if v is None else f"{v:g}"  # noqa: E731
            rows.append(f"<tr><td>{e(r['label'])} <small>{e(r['unit'])}</small></td><td>{fmt(r['base'])}</td>"
                        f"<td><b>{fmt(r['own'])}</b></td><td>{e(r['advice'])} {fmt(r['advised'])}</td>"
                        f"<td><small>{e(r['why'])}</small></td></tr>")
        tips = "".join(f"<li><b>{e(t['title'])}</b> — {e(t['why'])}</li>" for t in s["tips"])
        title = e(s.get("name") or f"Auto {s['ordinal']}")
        return f"""<!doctype html><html lang="nl"><meta charset="utf-8"><title>Tuning-blad {title}</title>
<style>body{{font:13px system-ui,sans-serif;margin:24px;color:#111}}h1{{font-size:20px;margin:0}}table{{border-collapse:collapse;width:100%;margin-top:12px}}
td,th{{border-bottom:1px solid #ccc;padding:4px 6px;text-align:left;vertical-align:top}}tr.g td{{background:#eee;font-weight:700}}small{{color:#555}}
@media print{{button{{display:none}}}}</style>
<button onclick="print()">Afdrukken</button>
<h1>Tuning-blad: {title}</h1>
<div>auto-nummer {s['ordinal']}{(' · ' + e(s['code'])) if s.get('code') else ''} · klasse {e(str(info.get('class', '?')))} PI {e(str(info.get('pi', '?')))} · {e(str(info.get('drivetrain', '')))} · telemetrie: {car.get('samples', 0)} samples</div>
<table><tr><th>instelling</th><th>basis</th><th>eigen</th><th>advies</th><th>waarom</th></tr>{''.join(rows)}</table>
<h3>Advies uit de telemetrie</h3><ul>{tips or '<li>geen</li>'}</ul>
<h3>Notities</h3><p>{e(s.get('notes') or '')}</p>
<small>Gemaakt met ModLab. Heuristiek op basis van FH6 Data Out: een richting, geen exacte instelling.</small></html>"""
