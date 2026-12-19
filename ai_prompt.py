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
ai_prompt.py — genera un PROMPT listo para pegar en cualquier IA (ChatGPT,
Claude, Gemini…) y pedirle que haga de entrenador, sin instalar ninguna IA.

Tres variantes: una sesión concreta, varias sesiones elegidas, o el estado
general (historial + objetivo).

* Solo DATOS y métricas calculadas (con su definición), nunca las
  conclusiones, explicaciones ni el plan de este programa: la IA tiene que
  valorar por su cuenta a partir de lo que ve. Tampoco se nombra el programa.

* ANONIMIZADO: se mantienen las FECHAS reales (para que la IA vea la
  secuencia del entrenamiento), pero no van nombres de actividades (suelen
  llevar lugares), números de actividad ni de archivo de Garmin, coordenadas
  GPS, altitud absoluta (solo desnivel relativo al inicio), ni peso, altura,
  sexo o edad.
"""

from datetime import date, timedelta

import analysis
import climate
import cross_training
import session_tools
import training_plan
import treadmill

WEEKDAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
SPORTS = {"running": "carrera", "trail_running": "trail", "walking": "caminata", "hiking": "senderismo",
          "cycling": "ciclismo", "swimming": "natación"}
PRIVACY_NOTE = ("Los datos están anonimizados: no hay nombres, lugares, coordenadas ni identificadores; "
                "las fechas sí son reales.")
UNITS_NOTE = ("Unidades: distancias en km, ritmo en min/km, potencia de carrera en vatios, FC en latidos por "
              "minuto, cadencia en pasos por minuto (ambos pies). TSS: 100 = una hora a umbral; IF = potencia "
              "normalizada / FTP (o su equivalente por pulso). " + session_tools.ZONES_NOTE)


# ---------------------------------------------------------------------------
# Formato
# ---------------------------------------------------------------------------

def _f(v, nd=0, unit=""):
    if v is None or v == "" or (isinstance(v, float) and v != v):
        return "—"
    if isinstance(v, (int, float)):
        txt = f"{v:.{nd}f}".replace(".", ",")
    else:
        txt = str(v)
    return f"{txt}{unit}"


def _sport(s):
    return SPORTS.get(str(s or ""), str(s or "—"))


def _sport_of(s):
    if cross_training.is_cross(s):
        return f"{cross_training.label(s)} (cruzado)"
    return _sport(s.get("sport")) + (" en cinta" if treadmill.is_treadmill(s) else "")


def _pace(dist_m, secs):
    return session_tools._pace_from(dist_m, secs) or "—"


def _date(dt, with_time=False):
    """28/10/2026 (miércoles) [19:38]"""
    if dt is None:
        return "—"
    txt = f"{dt.strftime('%d/%m/%Y')} ({WEEKDAYS[dt.weekday()]})"
    return f"{txt} {dt.strftime('%H:%M')}" if with_time and hasattr(dt, "hour") else txt


def _table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def _when(s):
    return analysis._parse_date(s.get("activity_date"))


# ---------------------------------------------------------------------------
# Bloques
# ---------------------------------------------------------------------------

def _athlete_block(thresholds, cp):
    lines = ["## Umbrales del atleta",
             f"- FC máxima: {_f(thresholds.get('max_hr'), 0, ' lpm')}",
             f"- FC en reposo: {_f(thresholds.get('rest_hr'), 0, ' lpm')}",
             f"- FC de umbral (configurada o del reloj): {_f(thresholds.get('threshold_hr'), 0, ' lpm')}",
             f"- FTP de potencia de carrera (configurada o del reloj): {_f(thresholds.get('ftp_w') or thresholds.get('ftp'), 0, ' W')}",
             f"- Potencia Crítica (CP) estimada con las mejores potencias de las últimas semanas: {_f(cp, 0, ' W')}"]
    return "\n".join(lines)


def _goal_block(settings, ref_day):
    goal = training_plan.goal_from_settings(settings)
    if not goal:
        return None
    lines = ["## Objetivo",
             f"- Carrera: {goal['label']} ({_f(goal['distance_km'], 1, ' km')}"
             + (f", desnivel +{_f(goal['elevation_m'], 0, ' m')}" if goal.get("elevation_m") else "") + ")"]
    if goal.get("race_date"):
        days = (goal["race_date"] - ref_day).days
        lines.append(f"- Fecha: {_date(goal['race_date'])}"
                     + (f" — faltan {days} días (~{_f(days / 7, 1)} semanas) desde {_date(ref_day)}" if days >= 0 else " (ya pasó)"))
    if goal.get("target_s"):
        lines.append(f"- Tiempo objetivo: {training_plan.fmt_time(goal['target_s'])} "
                     f"(ritmo {training_plan.fmt_pace(goal['distance_km'] * 1000 / goal['target_s'])} min/km)")
    return "\n".join(lines)


def _load_lines(point):
    return [
        ("Forma (CTL, media exponencial del TSS diario, 42 días)", _f(point.get("ctl"), 1)),
        ("Fatiga (ATL, media exponencial del TSS diario, 7 días)", _f(point.get("atl"), 1)),
        ("Frescura (TSB = CTL − ATL del día anterior)", _f(point.get("tsb"), 1)),
        ("ACWR (ATL / CTL)", _f(point.get("acwr"), 2)),
        ("Rampa (cambio de CTL en 7 días)", _f(point.get("ramp"), 1)),
        ("Monotonía de Foster (7 días)", _f(point.get("monotony"), 2)),
        ("Strain de Foster (7 días)", _f(point.get("strain"), 0)),
        ("TSS acumulado en 7 días", _f(point.get("tss_7d"), 0)),
    ]


def _load_block(point, title):
    if not point:
        return None
    return f"## {title}\n" + "\n".join(f"- {k}: {v}" for k, v in _load_lines(point))


# Lo que en el entrenamiento cruzado no se puede comparar con correr
_RUN_ONLY = ("distance_m", "avg_power", "normalized_power", "avg_cadence_total", "avg_stance_time", "decoupling_pct")


def _session_row(s):
    if cross_training.is_cross(s):
        s = {**s, **dict.fromkeys(_RUN_ONLY)}
    d = _when(s)
    return [
        _date(d, with_time=True), _sport_of(s),
        _f(s["distance_m"] / 1000 if s.get("distance_m") else None, 1), _f((s.get("duration_s") or 0) / 60, 0),
        _pace(s.get("distance_m"), s.get("duration_s")), _f(s.get("avg_hr"), 0), _f(s.get("avg_power"), 0),
        _f(s.get("normalized_power"), 0), _f(s.get("avg_cadence_total"), 0), _f(s.get("avg_stance_time"), 0),
        _f(s.get("tss_estimate"), 0), _f(s.get("intensity_factor"), 2), _f(s.get("decoupling_pct"), 1),
        _f((climate.of(s) or {}).get("wbgt"), 0),
        _f(s.get("trimp"), 0), _f(s.get("rpe") or None, 0),
    ]


SESSION_HEADERS = ["Fecha", "Deporte", "Km", "Min", "Ritmo /km", "FC media", "Pot. media W", "Pot. norm. W",
                   "Cadencia", "GCT ms", "TSS", "IF", "Desacople %", "WBGT °C", "TRIMP", "RPE 1-10"]


TREADMILL_TABLE_NOTE = ("Nota: en las sesiones «en cinta» (interior) la potencia, el ritmo y el GCT no son comparables con los de "
                        "las sesiones al aire libre; su TSS se calcula por pulso.")


def _sessions_table(title, sessions):
    if not sessions:
        return None
    note = f"\n\n{TREADMILL_TABLE_NOTE}" if any(treadmill.is_treadmill(s) for s in sessions) else ""
    if any(cross_training.is_cross(s) for s in sessions):
        note += "\n\nNota sobre las sesiones «(cruzado)». " + session_tools.CROSS_NOTE
    return f"## {title}\n" + _table(SESSION_HEADERS, [_session_row(s) for s in sessions]) + note


def _previous_sessions(ref_dt, sessions, days=42):
    prev = [s for s in sessions if (d := _when(s)) and ref_dt and d < ref_dt and (ref_dt - d).days <= days]
    return _sessions_table("Sesiones de las 6 semanas anteriores", prev)


def _per_minute_series(result):
    """Serie reducida a un punto por minuto (medias), altitud relativa al inicio."""
    records = result.get("record_series") or []
    secs = session_tools._record_seconds(records)
    buckets, alt0 = {}, None
    for r, t in zip(records, secs):
        if t is None:
            continue
        alt = r.get("enhanced_altitude", r.get("altitude"))
        if alt0 is None and isinstance(alt, (int, float)):
            alt0 = alt
        b = buckets.setdefault(int(t // 60), {k: [] for k in ("hr", "pw", "v", "cad", "gct", "alt", "dist")})
        for key, val in (("hr", r.get("heart_rate")), ("pw", r.get("power")),
                         ("v", r.get("enhanced_speed", r.get("speed"))), ("cad", r.get("cadence_total")),
                         ("gct", r.get("stance_time")), ("alt", alt), ("dist", r.get("distance"))):
            if isinstance(val, (int, float)):
                b[key].append(val)
    avg = lambda xs: sum(xs) / len(xs) if xs else None
    rows = []
    for m in sorted(buckets):
        b = buckets[m]
        a = avg(b["alt"])
        rows.append([m + 1, _f(max(b["dist"]) / 1000 if b["dist"] else None, 2), _f(avg(b["hr"]), 0),
                     _f(avg(b["pw"]), 0), session_tools._pace(avg(b["v"])) or "—", _f(avg(b["cad"]), 0),
                     _f(avg(b["gct"]), 0), _f(a - alt0 if a is not None and alt0 is not None else None, 0)])
    if not rows:
        return None
    return ("Serie minuto a minuto (medias de cada minuto)\n"
            + _table(["Min", "Km acum.", "FC", "Potencia W", "Ritmo /km", "Cadencia ppm", "GCT ms", "Altitud rel. m"], rows))


def _session_detail(result, session, level="##", include_series=True):
    """Bloques de detalle de una sesión (resumen, vueltas, parciales, zonas,
    curva de potencia, carga de ese día y, opcionalmente, la serie)."""
    s = (result or {}).get("session_summary") or session
    me = _when(s)
    h = level
    parts = []
    summary = [
        ("Fecha y hora de inicio", _date(me, with_time=True)),
        ("Deporte", _sport_of({**s, "sport": s.get("sport") or (result or {}).get("sport")})),
        ("Distancia", _f((s.get("distance_m") or 0) / 1000, 2, " km")),
        ("Duración en movimiento", session_tools._fmt_duration(s.get("duration_s"))),
        ("Ritmo medio", _pace(s.get("distance_m"), s.get("duration_s")) + " min/km"),
        ("FC media / máxima", f"{_f(s.get('avg_hr'), 0)} / {_f(s.get('max_hr'), 0)} lpm"),
        ("Potencia media / normalizada / máxima", f"{_f(s.get('avg_power'), 0)} / {_f(s.get('normalized_power'), 0)} / {_f(s.get('max_power'), 0)} W"),
        ("Cadencia media", _f(s.get("avg_cadence_total"), 0, " ppm")),
        ("Tiempo de contacto (GCT) medio", _f(s.get("avg_stance_time"), 0, " ms")),
        ("GCT primer cuarto → último cuarto", f"{_f(s.get('stance_time_first_avg'), 0)} → {_f(s.get('stance_time_last_avg'), 0)} ms"),
        ("Oscilación vertical / ratio vertical", f"{_f(s.get('avg_vertical_oscillation'), 1)} mm / {_f(s.get('avg_vertical_ratio'), 1)} %"),
        ("Longitud de zancada media", _f(s.get("avg_step_length"), 0, " mm")),
        ("Desnivel + / −", f"{_f(s.get('total_ascent'), 0)} / {_f(s.get('total_descent'), 0)} m"),
        ("Eficiencia aeróbica (potencia o velocidad / FC)", _f(s.get("aerobic_efficiency_avg"), 2)),
        ("Desacople aeróbico (eficiencia 1ª mitad vs 2ª mitad)", _f(s.get("decoupling_pct"), 1, " %")),
        ("HRV (RMSSD) durante la sesión", _f(s.get("hrv_rmssd_ms"), 1, " ms")),
        ("TSS estimado / factor de intensidad", f"{_f(s.get('tss_estimate'), 0)} / {_f(s.get('intensity_factor'), 2)}"),
        ("Carga por pulso (TRIMP de Banister)", _f(s.get("trimp"), 0)),
        ("Esfuerzo percibido (RPE, 1-10)", _f(s.get("rpe") or None, 0)),
    ]
    w = climate.of(s)
    if w:
        summary.append(("Calor (WBGT medio / máximo; estimado para la zona)", f"{_f(w['wbgt'], 1)} / {_f(w['wbgt_max'], 1)} °C "
                        f"(aire {_f(w['dry'], 0)} °C, humedad {_f(w['humidity'], 0)} %, viento {_f(w['wind_kmh'], 0)} km/h, sol {_f(w['solar'], 0)} W/m²)"))
    if treadmill.is_treadmill(s):
        incline = s.get("treadmill_incline_pct")
        summary.insert(2, ("Cinta", f"inclinación {_f(incline, 1, ' %') if incline is not None else 'no indicada'}; distancia "
                                    f"{'según la cinta' if s.get('treadmill_distance_m') else 'estimada por el reloj'}. "
                                    + session_tools.TREADMILL_NOTE))
    cross = cross_training.is_cross(s)
    if cross:
        keep = ("Fecha", "Deporte", "Duración", "FC", "TSS", "Carga", "Esfuerzo", "Calor")
        summary = [(k, v) for k, v in summary if k.split(" ")[0] in keep]
        summary.insert(2, ("Nota", session_tools.CROSS_NOTE))
    parts.append(f"{h} Resumen de la sesión\n" + "\n".join(f"- {k}: {v}" for k, v in summary))
    if not result or not result.get("messages"):
        parts.append("(De esta sesión solo hay resumen: no está disponible el archivo con vueltas y parciales.)")
        return parts

    laps = session_tools.extract_laps(result)
    if laps and not cross:
        parts.append(f"{h} Vueltas (laps del reloj)\n" + _table(
            ["Vuelta", "Distancia m", "Duración", "Ritmo /km", "FC media", "FC máx", "Pot. media W", "Pot. norm. W", "Cadencia", "GCT ms", "Desnivel +"],
            [[l["lap"], _f(l["distance_m"], 0), session_tools._fmt_duration(l["duration_s"]), l["pace_min_km"] or "—",
              _f(l["avg_hr"], 0), _f(l["max_hr"], 0), _f(l["avg_power_w"], 0), _f(l["normalized_power_w"], 0),
              _f(l["avg_cadence_spm"], 0), _f(l["avg_gct_ms"], 0), _f(l["ascent_m"], 0)] for l in laps]))
    splits = session_tools.km_splits(result)
    if splits and not cross:
        parts.append(f"{h} Parciales por kilómetro\n" + _table(
            ["Km", "Tiempo", "Ritmo /km", "FC media", "Pot. media W", "Cadencia", "Desnivel m"],
            [[k["km"], session_tools._fmt_duration(k["duration_s"]), k["pace_min_km"] or "—", _f(k["avg_hr"], 0),
              _f(k["avg_power_w"], 0), _f(k["avg_cadence_spm"], 0), _f(k["elevation_change_m"], 0)] for k in splits]))
    if result.get("hr_zones"):
        parts.append(f"{h} Tiempo en las 3 zonas de pulso (según la FC de umbral: {_f(result['hr_zones_info']['threshold_hr'], 0)} lpm)\n"
                     + "\n".join(f"- {z['zone']}: {z['seconds'] / 60:.0f} min" for z in result["hr_zones"]))
    block = _threshold_block(result.get("threshold_analysis"), h)
    if block:
        parts.append(block)
    curve = result.get("power_curve") or []
    hist = result.get("historical_power_curve") or {}
    if curve:
        best = {p["duration_s"]: p["watts"] for p in (hist.get("best_curve") or [])}
        parts.append(f"{h} Mejor potencia media por duración (esta sesión vs mejor de las semanas previas)\n" + _table(
            ["Duración", "Esta sesión W", "Mejor reciente W"],
            [[session_tools._fmt_duration(p["duration_s"]), _f(p["watts"], 0), _f(best.get(p["duration_s"]), 0)] for p in curve]))
    if result.get("load_context"):
        parts.append(f"{h} Carga de entrenamiento ese día\n" + "\n".join(f"- {k}: {v}" for k, v in _load_lines(result["load_context"])))
    if include_series:
        series = _per_minute_series(result)
        if series:
            parts.append(f"{h} {series}")
    return parts


def _threshold_block(a, h):
    if not a or not (a["zones"] or a["blocks"]):
        return None
    lines = []
    if a["zones"]:
        lines.append(f"- Ritmo umbral {'indicado por el atleta' if a['pace_source'] == 'tuyo' else 'estimado'}: {a['pace']} min/km")
        lines += [f"- {z['label']} ({z['pace']} min/km"
                  + (f"; techo de pulso {z['hr_ceiling']} lpm" if z["hr_ceiling"] else "") + f"): {z['seconds'] / 60:.0f} min" for z in a["zones"]]
    lines += [f"- Tramo constante de {_f(b['distance_m'] / 1000, 1)} km a {b['pace']} min/km: FC media {b['hr_first']} → {b['hr_second']} lpm "
              f"entre mitades ({b['state_text'].lower()}{'; con desnivel, poco fiable' if b['hilly'] else ''})" for b in a["blocks"]]
    if a["decoupling_pace_pct"] is not None:
        lines.append(f"- Desacople por ritmo/pulso: {_f(a['decoupling_pace_pct'], 1)} %")
    if a["heat_conditioned"]:
        lines.append("- Sesión condicionada por estrés térmico: la subida del pulso se debe al calor; no bajar por ella el ritmo umbral.")
    return f"{h} Respecto al ritmo umbral\n" + "\n".join(lines)


def _cp_of(result):
    return ((result or {}).get("historical_power_curve") or {}).get("critical_power", {}) or {}


# ---------------------------------------------------------------------------
# Instrucciones
# ---------------------------------------------------------------------------

INSTRUCTIONS_SESSION = f"""Actúa como un entrenador experto en carrera de fondo y trail running, con conocimientos de fisiología del ejercicio y entrenamiento por potencia y por pulso.

Te paso los datos de UNA sesión de entrenamiento de un atleta (exportados de su reloj Garmin) junto con su contexto de carga de las semanas anteriores. {PRIVACY_NOTE}

Basándote ÚNICAMENTE en estos datos, quiero que:
1. Valores la sesión: qué tipo de entrenamiento fue, si la intensidad y el reparto del esfuerzo fueron adecuados, y qué te dicen los parciales, el pulso, la potencia y la biomecánica (cadencia, tiempo de contacto).
2. Me digas qué indica sobre mi estado de forma y de fatiga, comparándola con las sesiones anteriores.
3. Señales positivas y señales de alerta (sobrecarga, deriva cardíaca, pérdida de técnica, etc.).
4. Me recomiendes qué hacer en los próximos 2-3 días y qué ajustaría en futuras sesiones de este tipo.

Indica cuándo una conclusión es incierta por falta de datos y pregúntame lo que necesites saber (sensaciones, sueño, calor, terreno…). {UNITS_NOTE}"""

INSTRUCTIONS_MULTI = f"""Actúa como un entrenador experto en carrera de fondo y trail running, con conocimientos de fisiología del ejercicio y entrenamiento por potencia y por pulso.

Te paso los datos de VARIAS sesiones de entrenamiento elegidas por el atleta (exportadas de su reloj Garmin), con una tabla comparativa y el detalle de cada una. {PRIVACY_NOTE}

Basándote ÚNICAMENTE en estos datos, quiero que:
1. Compares las sesiones entre sí: evolución del ritmo, del pulso y de la potencia para esfuerzos parecidos, de la eficiencia aeróbica, del desacople y de la biomecánica.
2. Me digas qué muestran sobre mi progresión, mi forma y mi fatiga a lo largo de esas fechas.
3. Señales positivas y señales de alerta.
4. Qué ajustarías en mi entrenamiento a partir de lo que ves.

Indica cuándo una conclusión es incierta por falta de datos y pregúntame lo que necesites saber. {UNITS_NOTE}"""

INSTRUCTIONS_GENERAL = f"""Actúa como un entrenador experto en carrera de fondo y trail running, con conocimientos de fisiología del ejercicio y entrenamiento por potencia y por pulso.

Te paso el resumen de mis últimas semanas de entrenamiento (exportado de mi reloj Garmin), mi estado de carga actual y mi objetivo. {PRIVACY_NOTE}

Basándote ÚNICAMENTE en estos datos, quiero que:
1. Evalúes mi estado actual de forma, fatiga y progresión (volumen, intensidad, carga, potencia).
2. Me digas si el reparto de intensidades y la progresión de carga son adecuados para mi objetivo, y qué riesgos ves.
3. Valores si mi objetivo es realista con el tiempo que falta.
4. Me propongas el entrenamiento de los próximos 7 días, día a día y con fecha, con cada sesión detallada por tramos: duración o distancia, ritmo (min/km) y potencia (W) objetivo de cada tramo, series y recuperaciones. Que las sesiones sean variadas y amenas.

Indica cuándo algo es incierto por falta de datos y pregúntame lo que necesites saber (días disponibles, molestias, sueño, terreno…). {UNITS_NOTE}"""


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

def session_prompt(result, session, sessions, settings):
    """Una sesión concreta, con todo su detalle y su contexto previo."""
    s = (result or {}).get("session_summary") or session
    me = _when(s)
    parts = [INSTRUCTIONS_SESSION, "---",
             _athlete_block(session_tools.athlete_thresholds(result, settings), _cp_of(result).get("cp_w"))]
    goal = _goal_block(settings, me.date() if me else date.today())
    if goal:
        parts.append(goal)
    parts += _session_detail(result, s, "##", include_series=True)
    prev = _previous_sessions(me, sessions)
    if prev:
        parts.append(prev)
    parts.append("Con todos estos datos, haz tu valoración como entrenador.")
    return "\n\n".join(parts)


def sessions_prompt(entries, sessions, settings):
    """Varias sesiones elegidas. entries = [(result_o_None, session_guardada)],
    en orden de fecha. Con hasta 2 sesiones se incluye también la serie
    minuto a minuto; con más, se omite para que el prompt no sea enorme."""
    entries = sorted(entries, key=lambda e: e[1].get("activity_date") or "")
    last_result = next((r for r, _ in reversed(entries) if r), None)
    last = entries[-1][1]
    th = (session_tools.athlete_thresholds(last_result, settings) if last_result
          else {k: v for k, v in analysis.athlete_thresholds_for(last, settings).items()})
    if "ftp" in th and "ftp_w" not in th:
        th["ftp_w"] = th["ftp"]
    parts = [INSTRUCTIONS_MULTI, "---", _athlete_block(th, _cp_of(last_result).get("cp_w"))]
    goal = _goal_block(settings, date.today())
    if goal:
        parts.append(goal)
    parts.append(_sessions_table(f"Tabla comparativa de las {len(entries)} sesiones elegidas", [s for _, s in entries]))
    with_series = len(entries) <= 2
    for i, (result, s) in enumerate(entries, 1):
        parts.append(f"## Sesión {i} de {len(entries)} — {_date(_when(s), with_time=True)}")
        parts += _session_detail(result, s, "###", include_series=with_series)
    first = _when(entries[0][1])
    prev = _previous_sessions(first, sessions)
    if prev:
        parts.append(prev.replace("## Sesiones de las 6 semanas anteriores",
                                  "## Contexto: sesiones de las 6 semanas anteriores a la primera elegida"))
    parts.append("Con todos estos datos, haz tu valoración como entrenador.")
    return "\n\n".join(p for p in parts if p)


def _state_blocks(sessions, settings, today):
    """Bloques de datos del estado general: umbrales, objetivo, carga de hoy,
    12 semanas, perfil de potencia y sesiones de las 6 semanas previas."""
    parts = []
    running = [s for s in sessions if (s.get("sport") or "") in analysis.RUNNING_SPORTS and not cross_training.is_cross(s)]
    window = int(analysis._to_float(settings.get("power_window_days")) or 42)
    cp_info = analysis.compute_critical_power_history(running, window)
    cp = (cp_info.get("current") or {}).get("cp_w")
    last = dict((running or sessions)[-1]) if sessions else {}
    th = analysis.athlete_thresholds_for(last, settings)
    parts.append(_athlete_block({"max_hr": th["max_hr"], "rest_hr": th["rest_hr"], "threshold_hr": th["threshold_hr"],
                                 "ftp_w": th["ftp"]}, cp))
    goal = _goal_block(settings, today)
    if goal:
        parts.append(goal)

    series = analysis.compute_training_load(sessions)
    if series:
        parts.append(_load_block(series[-1], "Carga de entrenamiento hoy"))

    weeks = analysis.compute_weekly_summary(sessions, settings)[-12:]
    if weeks:
        rows = [[f"{_date(date.fromisoformat(w['week']))}", w["sessions"], _f(w["km"], 1), _f(w["hours"], 1), _f(w["cross_hours"], 1),
                 _f(w["tss"], 0), *(_f(w[k], 0) for k in ("z1_pct", "mid_pct", "z2_pct", "z3_pct"))] for w in weeks]
        parts.append("## Resumen semanal (semana que empieza el lunes indicado; % del tiempo por zona de pulso según la FC de umbral: Z1 hasta el 88 %, transición 88-92 %, Z2 92-100 %, Z3 por encima)\n"
                     + _table(["Semana del", "Sesiones", "Km", "Horas", "Horas cruzado", "TSS", "% Z1", "% transición", "% Z2", "% Z3"], rows))

    if cp_info.get("best_curve"):
        parts.append(f"## Mejor potencia media por duración (últimos {window} días)\n" + _table(
            ["Duración", "Vatios"], [[session_tools._fmt_duration(p["duration_s"]), _f(p["watts"], 0)] for p in cp_info["best_curve"]]))
        evo = (cp_info.get("evolution") or [])[-8:]
        if evo:
            parts.append("## Evolución de la Potencia Crítica (últimas estimaciones)\n" + "\n".join(
                f"- {_date(date.fromisoformat(e['date']))}: {e['cp_w']:.0f} W" for e in evo))

    now = analysis._parse_date(today.isoformat() + "T23:59:59+00:00")
    prev = _previous_sessions(now, sessions)
    if prev:
        parts.append(prev)
    return parts


def general_prompt(sessions, settings):
    """Estado general: carga, semanas, perfil de potencia, objetivo y pedido de plan."""
    today = date.today()
    parts = [INSTRUCTIONS_GENERAL, "---", f"Fecha de hoy: {_date(today)}"]
    parts += _state_blocks(sessions, settings, today)
    parts.append("Con todos estos datos, haz tu valoración como entrenador y propón los 7 próximos días.")
    return "\n\n".join(parts)


INSTRUCTIONS_PLAN = f"""Actúa como un entrenador experto en carrera de fondo y trail running, con conocimientos de fisiología del ejercicio y entrenamiento por potencia y por pulso.

Te paso mi estado actual (forma, fatiga y carga), mis últimas semanas de entrenamiento y mis sesiones de las 6 semanas anteriores, exportados de mi reloj Garmin, junto con mi objetivo y mi disponibilidad. {PRIVACY_NOTE}

Basándote ÚNICAMENTE en estos datos, diseña mi plan de entrenamiento para el período indicado:
1. Ajusta el volumen y la intensidad a mi estado actual (no subas la carga semanal bruscamente) y a la fase en la que estoy según el tiempo que falta para la carrera.
2. Usa SOLO los días disponibles que indico; el resto, descanso. La tirada larga, en el día indicado.
3. Que las sesiones sean variadas y amenas (cambios de ritmo, pirámides, fartlek, cuestas, progresivos, bloques a ritmo de carrera…), con un reparto de intensidades sensato (la mayor parte del tiempo suave).
4. Cada sesión, detallada por tramos: calentamiento, partes principales, series con sus recuperaciones y vuelta a la calma, con duración o distancia, ritmo (min/km) y potencia (W) objetivo de cada tramo. Usa la tabla de equivalencias potencia–ritmo que te doy para que ambos objetivos sean coherentes con mis datos.
5. Si el objetivo no te parece realista con el tiempo disponible, dilo y propón uno alternativo, pero diseña igualmente el plan.

{UNITS_NOTE}"""


def _pace_power_table(k, cp):
    """Equivalencias potencia -> ritmo observadas en las sesiones del atleta."""
    if not k or not cp:
        return None
    rows = []
    for pct in (0.65, 0.72, 0.80, 0.88, 0.92, 0.97, 1.00, 1.05, 1.10, 1.20):
        w = cp * pct
        rows.append([f"{pct * 100:.0f} % CP", _f(w, 0), training_plan.fmt_pace(w * k)])
    return ("## Equivalencias potencia–ritmo en llano (calculadas con la relación entre potencia y "
            "velocidad de mis sesiones)\n" + _table(["Intensidad", "Potencia W", "Ritmo /km"], rows))


def plan_prompt(sessions, settings, req):
    """Prompt para que una IA diseñe el plan y lo devuelva en el formato JSON
    que Bretoira puede importar (ver plan_exchange.py).
    req: start (date), weeks (int o None = hasta la carrera), days (lista de
    0=lunes … 6=domingo), long_day (int), notes (texto libre)."""
    import plan_exchange  # evita importación circular al cargar el módulo

    today = date.today()
    start = req.get("start") or today + timedelta(days=1)
    goal = training_plan.goal_from_settings(settings)
    if req.get("weeks"):
        end = start + timedelta(days=7 * int(req["weeks"]) - 1)
    elif goal and goal.get("race_date") and goal["race_date"] >= start:
        end = goal["race_date"]
    else:
        end = start + timedelta(days=27)
    days = sorted(set(req.get("days") or []))
    prof = training_plan.athlete_profile(sessions, settings)

    parts = [INSTRUCTIONS_PLAN, "---", f"Fecha de hoy: {_date(today)}"]
    parts += _state_blocks(sessions, settings, today)
    table = _pace_power_table(prof.get("speed_per_watt"), prof.get("cp_w"))
    if table:
        parts.append(table)

    cond = ["## Condiciones del plan",
            f"- Período a planificar: del {_date(start)} al {_date(end)} ({(end - start).days + 1} días), "
            "un elemento en «dias» por CADA fecha del período, también los de descanso."]
    if days:
        cond.append("- Días que puedo entrenar: " + ", ".join(WEEKDAYS[d] for d in days)
                    + f" ({len(days)} por semana). El resto, descanso.")
    if req.get("long_day") is not None:
        cond.append(f"- Día preferido para la tirada larga: {WEEKDAYS[int(req['long_day'])]}.")
    if goal and goal.get("race_date") and start <= goal["race_date"] <= end:
        cond.append(f"- El día de la carrera ({_date(goal['race_date'])}) incluye la carrera como sesión de tipo «carrera».")
    notes = (req.get("notes") or "").strip()
    if notes:
        cond.append(f"- Otras indicaciones mías: {notes[:1500]}")
    parts.append("\n".join(cond))

    parts.append(
        "## Formato de la respuesta (IMPORTANTE)\n"
        "Primero explica en pocas frases el enfoque del plan. Después devuelve el plan COMPLETO en un único "
        "bloque ```json``` que siga EXACTAMENTE este formato (es el que importa mi aplicación):\n\n"
        "```json\n" + plan_exchange.SCHEMA_EXAMPLE + "\n```\n\n"
        "Reglas del JSON:\n"
        "- «fecha» en formato AAAA-MM-DD; un día por fecha, en orden, sin saltar ninguno.\n"
        "- «tipo» del día: descanso, suave, calidad, larga o carrera.\n"
        "- «tipo» del tramo: calentamiento, continuo, fuerte, recuperacion o vuelta_calma.\n"
        "- Cada tramo lleva «minutos» o «metros» (no ambos), y «zona»: recuperacion, suave, larga, alegre, "
        "tempo, umbral, vo2, velocidad, cuesta o ritmo_carrera.\n"
        "- «ritmo» como [\"rápido\", \"lento\"] en min:seg por km y «potencia» como [mínimo, máximo] en vatios.\n"
        "- Las series van dentro de {\"repetir\": N, \"tramos\": [...]}.\n"
        "- Los días de descanso, sin «tramos».\n"
        "- Sin comentarios dentro del JSON. Si el plan es largo, no lo resumas ni lo cortes: escríbelo entero."
    )
    return "\n\n".join(parts)
