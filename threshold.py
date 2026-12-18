# Bretoira — análisis y plan de entrenamientos de carrera y trail
# Copyright (C) 2026 Javier Casas
#
# Este programa es software libre: puede redistribuirlo y/o modificarlo bajo
# los términos de la Licencia Pública General Affero de GNU (GNU AGPL),
# versión 3, publicada por la Free Software Foundation.
#
# Si modifica este programa o lo usa en otro, el resultado también debe
# publicarse con su código fuente bajo esta misma licencia (incluso si solo
# se ofrece a otros como servicio web).
#
# Se distribuye SIN NINGUNA GARANTÍA. Vea el archivo LICENSE para el texto
# completo de la licencia (en inglés, versión oficial).
#
# SPDX-License-Identifier: AGPL-3.0-only

"""
threshold.py — análisis de una sesión respecto a tu ritmo umbral (LT2).

  * Modelo de 3 zonas por ritmo, con el pulso como techo (no como objetivo).
  * Meseta de pulso: en un tramo a ritmo constante cerca del umbral, compara la
    FC media de las dos mitades. 0-3 ppm = dentro del umbral; 4-7 = algo por
    encima; 8 o más = claramente por encima.
  * Desacople por ritmo / pulso.
  * RPE (1-10): se cruza con la meseta para confirmar o desconfiar.
  * Con calor (WBGT de 18 °C o más), una subida del pulso NO baja tu umbral: la
    sesión se marca como condicionada por estrés térmico.

Si todo encaja propone un ritmo umbral nuevo; al aceptarlo cambian las zonas y
los ritmos del plan. Nunca lo cambia sin preguntar.
"""

import re
from collections import deque
from datetime import timedelta

import analysis
import climate
import treadmill

RUNNING = {"running", "trail_running", "track_running"}
HEAT_WBGT = 18.0
DECOUPLING_LIMIT = 5.0

# Límites de las zonas en s/km respecto al ritmo umbral (+ = más lento)
Z1_FROM, Z2_TO, Z3_FROM = 45, 10, -5
Z1_HR_OF_LTHR = 0.89        # techo de pulso orientativo de la zona 1

MIN_BLOCK_M = 1900          # ~2000 m; con menos, el pulso aún está subiendo
MIN_BLOCK_S = 360
SAME_PACE = 0.03            # vueltas "a ritmo constante": ±3 %
MAX_GRADE_M_KM = 10         # más desnivel que esto falsea la comparación
WARMUP_S = 300              # al arrancar el pulso sube solo: no cuenta como deriva
TEST_RANGE = (-20, 15)      # s/km respecto al umbral en que el tramo lo valida


# ---------------------------------------------------------------------------
# Ajustes
# ---------------------------------------------------------------------------

def parse_pace(text):
    """'4:30' -> 270 s/km. Vacío -> None. Lanza ValueError si no vale."""
    text = re.sub(r"\s|/km|min", "", str(text or ""))
    if not text:
        return None
    m = re.fullmatch(r"(\d{1,2})[:.,'](\d{2})", text)
    secs = int(m.group(1)) * 60 + int(m.group(2)) if m and int(m.group(2)) < 60 else 0
    if not 150 <= secs <= 720:
        raise ValueError("Ritmo umbral: escríbelo como 4:30 (entre 2:30 y 12:00 min/km).")
    return secs


def validate_settings(values):
    """Comprueba los ajustes de umbral (los demás no se tocan)."""
    out = dict(values)
    if "threshold_pace" in out:
        secs = parse_pace(out["threshold_pace"])
        out["threshold_pace"] = fmt_pace(secs) if secs else None
    if out.get("threshold_hr") not in (None, ""):
        hr = analysis._to_float(out["threshold_hr"])
        if hr is None or not 80 <= hr <= 230:
            raise ValueError("FC de umbral: tiene que estar entre 80 y 230 lpm.")
    if "sex" in out and out["sex"] not in (None, "", "male", "female"):
        raise ValueError("Sexo: opción no válida.")
    return out


def validate_rpe(value):
    if value in (None, ""):
        return None
    if isinstance(value, bool) or not re.fullmatch(r"\d+", str(value)) or not 1 <= int(value) <= 10:
        raise ValueError("El esfuerzo percibido (RPE) va de 1 a 10.")
    return int(value)


def set_pace(settings):
    """Tu ritmo umbral guardado, en s/km (o None)."""
    try:
        return parse_pace(settings.get("threshold_pace"))
    except ValueError:
        return None


def fmt_pace(secs):
    secs = int(round(secs))
    return f"{secs // 60}:{secs % 60:02d}"


def zone_limits(pace):
    """Filas (clave, nombre, ritmo más rápido, ritmo más lento, para qué)."""
    return [
        ("z1", "Zona 1 · Muy fácil", pace + Z1_FROM, None, "Rodajes, recuperación y tiradas largas"),
        ("mid", "Entre zonas 1 y 2", pace + Z2_TO, pace + Z1_FROM, "Ni suave ni umbral: solo de paso"),
        ("z2", "Zona 2 · Controlado", pace + Z3_FROM, pace + Z2_TO, "Umbral y ritmo sostenido"),
        ("z3", "Zona 3 · Fuerte", None, pace + Z3_FROM, "Series e intervalos (VO₂máx)"),
    ]


def zone_table(pace, threshold_hr=None, max_hr=None):
    rows = []
    for key, label, fast, slow, purpose in zone_limits(pace):
        if slow is None:
            text = f"{fmt_pace(fast)} o más lento"
        elif fast is None:
            text = f"{fmt_pace(slow)} o más rápido"
        else:
            text = f"{fmt_pace(fast)}–{fmt_pace(slow)}"
        ceiling = None
        if threshold_hr and key in ("z1", "z2"):
            ceiling = round(threshold_hr * (Z1_HR_OF_LTHR if key == "z1" else 1))
        elif key == "z3" and max_hr:
            ceiling = round(max_hr)
        rows.append({"key": key, "label": label, "pace": text, "purpose": purpose, "hr_ceiling": ceiling})
    return rows


# ---------------------------------------------------------------------------
# Datos punto a punto
# ---------------------------------------------------------------------------

def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _points(result):
    """(t, distancia, velocidad, FC, altitud) de cada punto con hora."""
    out, start = [], None
    for r in result.get("record_series") or []:
        when = analysis._parse_date(r.get("timestamp"))
        if when is None:
            continue
        start = start or when
        out.append(((when - start).total_seconds(), _num(r.get("distance")),
                    _num(r.get("enhanced_speed", r.get("speed"))), _num(r.get("heart_rate")),
                    _num(r.get("enhanced_altitude", r.get("altitude")))))
    return out


def _time_in_zones(points, pace, table):
    """Segundos en cada zona (ritmo suavizado a 30 s) y cuánto de ese tiempo
    fue con el pulso por encima del techo."""
    totals = {row["key"]: [0.0, 0.0] for row in table}
    ceilings = {row["key"]: row["hr_ceiling"] for row in table}
    window, speed_sum, last_t = deque(), 0.0, None
    for t, _d, v, hr, _a in points:
        dt = min(t - last_t, 10) if last_t is not None and t > last_t else 0
        last_t = t
        if v is None:
            continue
        window.append((t, v))
        speed_sum += v
        while t - window[0][0] > 30:
            speed_sum -= window.popleft()[1]
        speed = speed_sum / len(window)
        if v < 1.5 or speed < 1.5:      # parado o caminando
            continue
        delta = 1000 / speed - pace
        key = "z1" if delta >= Z1_FROM else "mid" if delta > Z2_TO else "z2" if delta > Z3_FROM else "z3"
        totals[key][0] += dt
        if hr and ceilings[key] and hr > ceilings[key]:
            totals[key][1] += dt
    return totals


def _pace_decoupling(points):
    """Desacople en % con velocidad / pulso de la 1ª y la 2ª mitad."""
    moving = [(v, hr) for _t, _d, v, hr, _a in points if v and v > 1.5 and hr]
    if len(moving) < 600:
        return None
    half = len(moving) // 2

    def efficiency(chunk):
        return sum(v for v, _ in chunk) / sum(hr for _, hr in chunk)

    first = efficiency(moving[:half])
    return round((first - efficiency(moving[half:])) / first * 100, 1)


def _lap_distances(result, factor):
    out = []
    for m in result.get("messages") or []:
        if m.get("message_type") == "lap":
            dist = analysis._to_float(analysis._field(m, "total_distance")) or 0
            secs = analysis._to_float(analysis._field(m, "total_timer_time")) or 0
            out.append((dist * factor, secs))
    return out


def _blocks(result, points, factor):
    """Tramos a ritmo constante: una vuelta larga o varias seguidas al mismo
    ritmo. Se sitúan por distancia acumulada: la hora de las vueltas no siempre
    cuadra con la de los puntos."""
    merged, start = [], 0.0
    for dist, secs in _lap_distances(result, factor):
        end = start + dist
        if dist >= 300 and secs:
            speed = dist / secs
            last = merged[-1] if merged else None
            if last and abs(last["end"] - start) < 1 and abs(speed - last["dist"] / last["secs"]) <= SAME_PACE * last["dist"] / last["secs"]:
                last.update(end=end, dist=last["dist"] + dist, secs=last["secs"] + secs)
            else:
                merged.append({"start": start, "end": end, "dist": dist, "secs": secs})
        start = end
    warm = next((p[1] for p in points if p[0] >= WARMUP_S and p[1] is not None), 0)
    out = []
    for b in merged:
        if b["start"] < warm < b["end"]:
            kept = (b["end"] - warm) / b["dist"]
            b.update(start=warm, dist=b["dist"] * kept, secs=b["secs"] * kept)
        if b["dist"] < MIN_BLOCK_M or b["secs"] < MIN_BLOCK_S:
            continue
        pts = [p for p in points if p[1] is not None and b["start"] <= p[1] <= b["end"]]
        if len(pts) < 60 or max(q[0] - p[0] for p, q in zip(pts, pts[1:])) > 15:   # hubo una pausa
            continue
        middle = (b["start"] + b["end"]) / 2
        halves = [[p for p in pts if p[1] <= middle], [p for p in pts if p[1] > middle]]
        rows = []
        for half in halves:
            hrs = [p[3] for p in half if p[3]]
            if len(half) < 20 or len(hrs) < len(half) * 0.8 or half[-1][1] <= half[0][1]:
                break
            length = half[-1][1] - half[0][1]
            alts = [p[4] for p in half if p[4] is not None]
            rows.append({"pace": (half[-1][0] - half[0][0]) / length * 1000, "hr": sum(hrs) / len(hrs),
                         "grade": abs(alts[-1] - alts[0]) / length * 1000 if alts else 0})
        if len(rows) < 2 or abs(rows[0]["pace"] - rows[1]["pace"]) > SAME_PACE * rows[0]["pace"]:
            continue
        out.append({"distance_m": round(b["dist"]), "duration_s": round(b["secs"]),
                    "pace_s": (pts[-1][0] - pts[0][0]) / (pts[-1][1] - pts[0][1]) * 1000,
                    "hr_first": rows[0]["hr"], "hr_second": rows[1]["hr"], "hilly": max(r["grade"] for r in rows) > MAX_GRADE_M_KM})
    return out


# ---------------------------------------------------------------------------
# Umbral estimado y comparación con sesiones a ritmo parecido
# ---------------------------------------------------------------------------

def _estimated_pace(result, session, sessions):
    """Ritmo a tu Potencia Crítica de esas semanas, o None sin datos."""
    hist = result.get("historical_power_curve") or {}
    cp = (hist.get("critical_power") or {}).get("cp_w")
    if not cp or (hist.get("sessions_used") or 0) < 3:
        return None
    ratios = sorted(s["distance_m"] / s["duration_s"] / s["avg_power"]
                    for s in treadmill.outdoor_only(sessions)
                    if s.get("sport") in RUNNING and s.get("avg_power") and s.get("distance_m") and s.get("duration_s"))
    if not ratios:
        return None
    pace = 1000 / (cp * ratios[len(ratios) // 2])
    return pace if 150 <= pace <= 720 else None


def _pace_history(session, sessions, days=60):
    """¿El pulso de hoy a este ritmo es una adaptación o un día puntual?"""
    me, dist, secs, hr = (analysis._parse_date(session.get("activity_date")), session.get("distance_m"),
                          session.get("duration_s"), session.get("avg_hr"))
    if not (me and dist and secs and hr):
        return None
    pace, mine, previous = secs / dist, treadmill.is_treadmill(session), []
    for s in sessions:
        when = analysis._parse_date(s.get("activity_date"))
        if (when and me - timedelta(days=days) <= when < me and s.get("sport") == session.get("sport") and s.get("avg_hr")
                and s.get("distance_m") and s.get("duration_s") and treadmill.is_treadmill(s) == mine
                and abs(s["duration_s"] / s["distance_m"] - pace) <= 0.04 * pace):
            previous.append((when, s["avg_hr"]))
    if len(previous) < 4:
        return None
    previous = [h for _, h in sorted(previous)]
    base = sum(previous[:-2]) / len(previous[:-2])
    today, recent = hr - base, sum(previous[-2:]) / 2 - base
    text = f"A un ritmo parecido (±4 %), en {len(previous)} sesiones de los {days} días anteriores: hoy tu pulso fue "
    if abs(today) < 3:
        return text + "el habitual."
    text += f"{abs(today):.0f} lpm más {'bajo' if today < 0 else 'alto'} que la media de las primeras"
    if today * recent > 0 and abs(recent) >= 2:
        return text + (", y en las dos últimas también: parece una adaptación real, no un día suelto." if today < 0
                       else ", y en las dos últimas también: mira si hay fatiga acumulada, calor o falta de descanso.")
    return text + "; en las dos últimas no pasaba, así que de momento es un día puntual."


# ---------------------------------------------------------------------------
# Análisis
# ---------------------------------------------------------------------------

STATES = {
    "plateau": "Meseta confirmada",
    "above": "Ligeramente por encima",
    "far_above": "Claramente por encima",
}


def _state(diff):
    return "plateau" if diff < 4 else "above" if diff < 8 else "far_above"


def analyze(result, session, sessions, settings):
    """None si no es una sesión de carrera."""
    s = result.get("session_summary") or session
    if (s.get("sport") or result.get("sport")) not in RUNNING:
        return None
    th = analysis.athlete_thresholds_for(s, settings)
    on_treadmill = treadmill.is_treadmill(s)
    # en cinta solo se conoce el ritmo si apuntaste la distancia que marcó
    pace_known = not on_treadmill or bool(s.get("treadmill_distance_m"))
    own = set_pace(settings)
    pace = own or _estimated_pace(result, s, sessions)
    points = _points(result)
    weather = climate.of(s)
    rpe = s.get("rpe")
    out = {"pace": fmt_pace(pace) if pace else None, "pace_source": "tuyo" if own else "estimado" if pace else None,
           "threshold_hr": th["threshold_hr"], "zones": [], "blocks": [], "rpe": rpe, "suggestion": None,
           "decoupling_pace_pct": _pace_decoupling(points), "heat_conditioned": False,
           "history": _pace_history(s, sessions)}

    if pace and pace_known:
        table = zone_table(pace, th["threshold_hr"], th["max_hr"])
        totals = _time_in_zones(points, pace, table)
        for row in table:
            secs, over = totals[row["key"]]
            out["zones"].append({**row, "seconds": round(secs),
                                 "over_ceiling_pct": round(over / secs * 100) if secs and row["hr_ceiling"] else None})

    near, raw = [], _blocks(result, points, treadmill.distance_factor(s))
    for b in raw:
        diff = b["hr_second"] - b["hr_first"]
        tests = bool(pace) and pace_known and not b["hilly"] and TEST_RANGE[0] <= b["pace_s"] - pace <= TEST_RANGE[1]
        row = {"distance_m": b["distance_m"], "duration_s": b["duration_s"], "pace": fmt_pace(b["pace_s"]),
               "hr_first": round(b["hr_first"]), "hr_second": round(b["hr_second"]), "diff": round(diff),
               "state": _state(round(diff)), "state_text": STATES[_state(round(diff))], "tests_threshold": tests, "hilly": b["hilly"]}
        out["blocks"].append(row)
        if tests:
            near.append((row, b["pace_s"]))
    blocks_by_pace = [(b["pace_s"], row["diff"]) for b, row in zip(raw, out["blocks"]) if not b["hilly"]]

    decoupled = max(s.get("decoupling_pct") or 0, out["decoupling_pace_pct"] or 0) >= DECOUPLING_LIMIT
    drifted = any(row["diff"] >= 4 for row, _ in near)
    out["heat_conditioned"] = bool(weather and weather["wbgt"] >= HEAT_WBGT and (decoupled or drifted))
    if near and not on_treadmill:
        out["suggestion"] = _suggest(near, blocks_by_pace, pace, bool(own), rpe, out["heat_conditioned"])
    return out


def _suggest(near, blocks, pace, own, rpe, heat):
    """Nuevo ritmo umbral a partir del tramo que más dice, o None. Solo se
    propone bajar el que pusiste tú: el estimado ya se corrige con tus datos."""
    if not heat:
        row, tested = max(near, key=lambda n: n[0]["diff"])
        if row["diff"] >= 4:
            # si ese día fuiste más rápido sin que el pulso subiera más, no era el ritmo
            if not own or any(p < tested - 2 and d <= row["diff"] for p, d in blocks):
                return None
            slower = 1.015 if row["diff"] < 8 else 1.04
            new = tested * slower
            if new <= pace + 1:     # lo probado era más rápido que tu umbral: no hay que bajarlo
                return None
            return {"pace": fmt_pace(new), "direction": "slower",
                    "reason": f"a {row['pace']} /km el pulso subió {row['diff']} lpm en la segunda mitad"
                              + ("" if row["diff"] < 8 else "; conviene repetir la prueba otro día")}
    steady = [n for n in near if n[0]["diff"] < 4]
    if not steady:
        return None
    row, tested = min(steady, key=lambda n: n[1])
    if tested < pace - 1 and rpe is not None and rpe <= 7:
        return {"pace": row["pace"], "direction": "faster",
                "reason": f"a {row['pace']} /km el pulso se mantuvo estable y tu esfuerzo percibido fue de {rpe}/10"}
    return None


# ---------------------------------------------------------------------------
# Explicación
# ---------------------------------------------------------------------------

def rpe_text(a):
    """Cruza el esfuerzo percibido con el pulso del tramo de umbral."""
    rpe = a.get("rpe")
    if not rpe:
        return None
    base = f"Esfuerzo percibido (RPE): {rpe}/10"
    tested = [b for b in a["blocks"] if b["tests_threshold"]]
    if not tested:
        easy = a["zones"] and sum(z["seconds"] for z in a["zones"] if z["key"] == "z1") > 0.8 * (sum(z["seconds"] for z in a["zones"]) or 1)
        if easy and rpe >= 7:
            return base + ". Es mucho para un ritmo suave: puede ser fatiga, calor, falta de sueño o que estés incubando algo."
        return base + "."
    stable = max(b["diff"] for b in tested) < 4
    if rpe <= 5:
        return base + (" con el pulso estable: ibas por debajo de tu umbral y tienes margen para subir el ritmo en la próxima prueba."
                       if stable else ", aunque el pulso fue subiendo: no cuadra del todo; repite la prueba antes de cambiar nada.")
    if rpe <= 7:
        return base + (" con el pulso estable: es lo que se espera en el umbral." if stable
                       else ", con el pulso subiendo: estabas en el límite de tu umbral o un poco por encima.")
    if stable:
        return base + " pero el pulso no subió: es una incoherencia típica de la fatiga (piernas o sistema nervioso). Descansa antes de otra sesión dura."
    return base + (" con el pulso subiendo, pero hacía calor: no lo tomes como una caída de tu umbral." if a["heat_conditioned"]
                   else " con el pulso subiendo: ibas por encima de tu umbral, o con fatiga sin recuperar.")


def explain(a):
    if not a:
        return []
    out = []
    zones = [z for z in a["zones"] if z["seconds"]]
    total = sum(z["seconds"] for z in zones)
    if total:
        share = {z["key"]: z["seconds"] / total * 100 for z in zones}
        names = {"z1": "muy fácil (Z1)", "mid": "entre Z1 y Z2", "z2": "controlado (Z2)", "z3": "fuerte (Z3)"}
        out.append(f"Zonas por ritmo, con tu umbral {'' if a['pace_source'] == 'tuyo' else 'estimado '}en {a['pace']} min/km: "
                   + ", ".join(f"{v:.0f} % {names[k]}" for k, v in share.items() if v >= 1) + ".")
        z1 = next((z for z in zones if z["key"] == "z1"), None)
        # tras una serie el pulso tarda en bajar: el techo solo dice algo en rodajes
        if z1 and share["z1"] >= 70 and z1["over_ceiling_pct"] is not None:
            over = z1["over_ceiling_pct"]
            out.append(f"Pulso como techo: en la zona fácil conviene no pasar de unos {z1['hr_ceiling']} lpm, y "
                       + (f"lo pasaste el {over} % del tiempo: aunque el ritmo fuera suave, para tu cuerpo no lo fue tanto."
                          if over > 15 else "lo respetaste."))
    for b in a["blocks"]:
        if not b["tests_threshold"]:
            continue
        text = (f"Meseta de pulso: {b['distance_m'] / 1000:.1f} km a {b['pace']} min/km, de {b['hr_first']} a {b['hr_second']} lpm entre "
                f"la primera y la segunda mitad ({b['diff']:+d}): {b['state_text'].lower()}").replace(".", ",", 1)
        out.append(text + {"plateau": ". Ese ritmo está dentro de tu umbral.",
                           "above": " de tu umbral.", "far_above": " de tu umbral: no era un ritmo estable."}[b["state"]])
    if a["heat_conditioned"]:
        out.append("Sesión condicionada por estrés térmico: con ese calor, el pulso sube porque tu cuerpo manda sangre a la piel para "
                   "enfriarse. No significa que hayas perdido forma, y tu ritmo umbral no se toca.")
    if (text := rpe_text(a)):
        out.append(text)
    if a["suggestion"]:
        sug = a["suggestion"]
        out.append(f"Propuesta: ritmo umbral de {sug['pace']} min/km (ahora {a['pace']}), porque {sug['reason']}.")
    if a["history"]:
        out.append(a["history"])
    return out
