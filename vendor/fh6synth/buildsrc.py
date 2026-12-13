"""Bron-instellingen voor een build, gedeeld door de ModLab-plugins (fh6_audio en audio_workbench).

Twee extra's per Acc/Dec-bron naast het knipsel zelf:
  * guide: de toerentalcurve die de webinterface voor dat stuk toonde ({"t": [...], "r": [...]}, tijden vanaf het
    begin van het knipsel). De build knipt de cycli dan langs dezelfde curve (rpmtrack.segment_auto) in plaats
    van opnieuw te zoeken; dat werkt ook voor korte tikken op het gas.
  * extra: andere stukken uit dezelfde of een andere opname met hetzelfde soort toerentalverloop. Die vullen de
    pool met motorcycli aan (meer verschillende cycli per loop = minder hoorbare herhaling).
"""
import shutil

MAX_EXTRA = 4


def guide_cfg(g):
    """Controleer een meegestuurde curve en geef {'t': [...], 'r': [...]} terug, of None als ze onbruikbaar is."""
    if not isinstance(g, dict):
        return None
    t, r = g.get("t"), g.get("r")
    if not isinstance(t, list) or not isinstance(r, list) or len(t) != len(r) or len(t) < 2:
        return None
    try:
        t = [round(float(v), 3) for v in t[:20000]]
        r = [round(float(v), 1) for v in r[:20000]]
    except (TypeError, ValueError):
        return None
    if any(b < a for a, b in zip(t, t[1:])) or min(r) <= 0 or max(r) > 30000:
        return None
    return {"t": t, "r": r}


def extra_sweeps(items, cfgdir, stem, safe_path):
    """Kopieer extra Acc/Dec-stukken naar de build-map en geef de cfg-regels terug.

    items: [{"path": ..., "rpm_start": ..., "rpm_end": ..., "guide": {...}}, ...] (hoogstens MAX_EXTRA)."""
    out = []
    for i, e in enumerate((items or [])[:MAX_EXTRA], 1):
        if not isinstance(e, dict) or not e.get("path"):
            continue
        src = safe_path(e["path"])
        try:
            r0, r1 = float(e.get("rpm_start") or 0), float(e.get("rpm_end") or 0)
        except (TypeError, ValueError):
            r0 = r1 = 0
        if r0 <= 0 or r1 <= 0:
            raise ValueError(f"extra stuk {i}: begin- en eind-rpm ontbreken")
        dst = cfgdir / f"{stem}_extra{i}.wav"
        shutil.copyfile(src, dst)
        d = {"sweep": dst.name, "rpm_start": r0, "rpm_end": r1}
        g = guide_cfg(e.get("guide"))
        if g:
            d["guide"] = g
        out.append(d)
    return out
