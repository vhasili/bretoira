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
analysis.py — métricas derivadas de una sesión de entrenamiento a partir
de los mensajes ya parseados de un .fit (ver app.py: parse_fit).

Todo lo que hay aquí se calcula con los datos de UNA sola actividad.
Las comparaciones entre sesiones (historial, PMC) están en db.py + app.py.
"""

import math
from datetime import datetime, timedelta, timezone
from statistics import median

import cross_training
import treadmill

RUNNING_SPORTS = cross_training.RUNNING_SPORTS

POWER_CURVE_DURATIONS = [1, 5, 10, 30, 60, 120, 300, 600, 1200, 1800, 3600, 5400]

# Rango de duraciones donde el modelo hiperbólico de Potencia Crítica (CP) es
# válido: esfuerzos muy cortos (<2min) están dominados por lo anaeróbico/neuromuscular
# y esfuerzos muy largos (>20-30min) empiezan a decaer por fatiga, ambos rompen
# el supuesto del modelo de 2 parámetros. Usamos 2-20 min, el rango estándar.
CP_FIT_MIN_DURATION = 120
CP_FIT_MAX_DURATION = 1200


def _find_messages(messages, mtype):
    return [m for m in messages if m["message_type"] == mtype]


def _field(msg, name, default=None):
    f = msg["fields"].get(name)
    if f is None:
        return default
    if isinstance(f, list):
        f = f[0]
    return f.get("value", default)


def detect_sport(messages):
    sessions = _find_messages(messages, "session")
    if sessions:
        sport = _field(sessions[0], "sport")
        if sport:
            return str(sport)
    sports = _find_messages(messages, "sport")
    if sports:
        sport = _field(sports[0], "sport")
        if sport:
            return str(sport)
    return "desconocido"


def detect_sub_sport(messages):
    """Subdeporte del reloj (treadmill, trail, generic…); '' si no lo trae."""
    for mtype in ("session", "sport"):
        for m in _find_messages(messages, mtype):
            value = _field(m, "sub_sport")
            if value is not None:
                return str(value)
    return ""


def enrich_record_series(record_series, sport):
    """Agrega campos derivados a cada punto 'record': cadencia total
    (corrigiendo el mono-pie que reporta Garmin en carrera), y eficiencia
    aeróbica instantánea + suavizada (potencia u velocidad por pulsación)."""
    is_running = sport in RUNNING_SPORTS

    # --- cadencia ---
    for r in record_series:
        cadence = r.get("cadence")
        fractional = r.get("fractional_cadence") or 0
        if isinstance(cadence, (int, float)):
            combined = cadence + fractional
            r["cadence_total"] = combined * 2 if is_running else combined

    # --- eficiencia aeróbica instantánea (potencia/FC, o velocidad/FC si no hay potencia) ---
    for r in record_series:
        hr = r.get("heart_rate")
        if not isinstance(hr, (int, float)) or hr <= 0:
            continue
        power = r.get("power")
        if isinstance(power, (int, float)):
            r["aerobic_efficiency"] = power / hr
        else:
            speed = r.get("enhanced_speed") if isinstance(r.get("enhanced_speed"), (int, float)) else r.get("speed")
            if isinstance(speed, (int, float)):
                r["aerobic_efficiency"] = (speed * 1000) / hr  # escalado para que no sea un numero minusculo

    # --- version suavizada (media movil de ~30 muestras) para ver la tendencia sin ruido ---
    window = 30
    values = [r.get("aerobic_efficiency") for r in record_series]
    for i, r in enumerate(record_series):
        lo = max(0, i - window + 1)
        chunk = [v for v in values[lo:i + 1] if isinstance(v, (int, float))]
        if chunk:
            r["aerobic_efficiency_smoothed"] = sum(chunk) / len(chunk)

    return record_series


def compute_power_curve(record_series):
    """Curva de duración de potencia (mean-maximal power) calculada sobre
    ESTA actividad: para cada duración, el mejor promedio sostenido.
    Los segundos sin dato de potencia se tratan como 0 W."""
    points = [
        (r.get("timestamp"), r.get("power"))
        for r in record_series
        if r.get("timestamp") is not None
    ]
    points = [(t, p if isinstance(p, (int, float)) else 0) for t, p in points]
    if len(points) < 2:
        return []

    # parseamos timestamps a segundos relativos (soporta ISO string o numero)
    def to_seconds(t):
        if isinstance(t, (int, float)):
            return float(t)
        try:
            return datetime.fromisoformat(str(t).replace("Z", "+00:00")).timestamp()
        except Exception:
            return None

    secs = [to_seconds(t) for t, _ in points]
    if any(s is None for s in secs):
        return []

    start = secs[0]
    total_span = int(secs[-1] - start)
    if total_span < 1:
        return []

    # grilla uniforme de 1 segundo, relleno con 0 donde no hay dato
    grid = [0.0] * (total_span + 1)
    for (t, p), s in zip(points, secs):
        idx = int(round(s - start))
        if 0 <= idx <= total_span:
            grid[idx] = float(p)

    prefix = [0.0] * (len(grid) + 1)
    for i, v in enumerate(grid):
        prefix[i + 1] = prefix[i] + v

    curve = []
    n = len(grid)
    for d in POWER_CURVE_DURATIONS:
        if d > n:
            continue
        best = 0.0
        for i in range(0, n - d + 1):
            avg = (prefix[i + d] - prefix[i]) / d
            if avg > best:
                best = avg
        curve.append({"duration_s": d, "watts": round(best, 1)})

    return curve


def fit_critical_power(power_curve):
    """Modelo hiperbólico de Potencia Crítica de 2 parámetros (Monod-Scherrer):

        P = CP + W' / t   <=>   W = CP * t + W'      (W = trabajo = P * t)

    Se ajusta por regresión lineal de W (trabajo, en julios) contra t (segundos)
    usando los puntos de la curva de potencia entre 2 y 20 minutos (rango donde
    el modelo es válido). CP = pendiente (vatios sostenibles "para siempre"),
    W' = ordenada al origen (reserva anaeróbica, en julios).

    Necesita al menos 3 puntos en ese rango; si no hay suficientes, devuelve None.
    """
    points = [
        p for p in power_curve
        if CP_FIT_MIN_DURATION <= p["duration_s"] <= CP_FIT_MAX_DURATION and p["watts"] > 0
    ]
    if len(points) < 3:
        return None

    xs = [p["duration_s"] for p in points]
    ys = [p["duration_s"] * p["watts"] for p in points]  # trabajo en julios

    n = len(xs)
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n

    ss_xy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    ss_xx = sum((x - mean_x) ** 2 for x in xs)
    if ss_xx == 0:
        return None

    cp = ss_xy / ss_xx           # pendiente = CP (W)
    w_prime = mean_y - cp * mean_x  # ordenada al origen = W' (J)

    if cp <= 0:
        return None

    # R^2 del ajuste, para saber qué tan confiable es la estimación
    pred = [cp * x + w_prime for x in xs]
    ss_res = sum((y - p) ** 2 for y, p in zip(ys, pred))
    ss_tot = sum((y - mean_y) ** 2 for y in ys)
    r_squared = 1 - (ss_res / ss_tot) if ss_tot > 0 else None

    return {
        "cp_w": round(cp, 1),
        "w_prime_j": round(w_prime, 0),
        "w_prime_kj": round(w_prime / 1000, 1),
        "r_squared": round(r_squared, 3) if r_squared is not None else None,
        "points_used": len(points),
    }


def merge_power_curves(curves):
    """Combina varias curvas de potencia (una por sesión) quedándose, para
    cada duración, con el mejor (máximo) valor entre todas las sesiones."""
    best = {}
    for curve in curves:
        for p in curve or []:
            d = p["duration_s"]
            if d not in best or p["watts"] > best[d]:
                best[d] = p["watts"]
    return [{"duration_s": d, "watts": best[d]} for d in sorted(best)]


DEFAULT_POWER_WINDOW_DAYS = 42


def _sessions_in_window(sessions, end, window_days):
    """Sesiones con fecha en (end - window_days, end]. Así la curva refleja
    la potencia que tienes AHORA (adaptación reciente) y no tus mejores marcas
    de siempre: si dejas de entrenar una capacidad, la curva baja."""
    if end is None:
        return list(sessions)
    start = end - timedelta(days=window_days)
    result = []
    for s in sessions:
        d = _parse_date(s.get("activity_date"))
        if d is not None and start < d <= end:
            result.append(s)
    return result


def compute_critical_power_history(sessions_sorted_by_date, window_days=DEFAULT_POWER_WINDOW_DAYS):
    """Curva de potencia actual (mejor potencia por duración en los últimos
    'window_days' días hasta la última sesión guardada) + su evolución: para
    cada sesión, la CP calculada con la ventana de días que termina en ella."""
    all_sessions = sessions_sorted_by_date
    sessions_sorted_by_date = treadmill.outdoor_only(all_sessions)  # la potencia en cinta no es comparable
    evolution = []
    for s in sessions_sorted_by_date:
        end = _parse_date(s.get("activity_date"))
        window = _sessions_in_window(sessions_sorted_by_date, end, window_days) if end else [s]
        fit = fit_critical_power(merge_power_curves([w.get("power_curve") for w in window]))
        if fit:
            evolution.append({
                "date": (s.get("activity_date") or "")[:10],
                "sessions_in_window": len(window),
                **fit,
            })

    last_date = None
    for s in all_sessions:
        d = _parse_date(s.get("activity_date"))
        if d is not None and (last_date is None or d > last_date):
            last_date = d
    window = _sessions_in_window(sessions_sorted_by_date, last_date, window_days)
    current_curve = merge_power_curves([w.get("power_curve") for w in window])

    return {
        "window_days": window_days,
        "window_end": last_date.isoformat() if last_date else None,
        "best_curve": current_curve,
        "current": fit_critical_power(current_curve),
        "evolution": evolution,
        "sessions_used": len(window),
        "blocks": compute_power_curve_by_block(sessions_sorted_by_date),
    }


def _parse_date(value):
    """ISO string -> datetime con zona horaria. Las fechas viejas guardadas
    sin zona (versiones anteriores de Bretoira) estaban en UTC."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def compute_historical_power_curve(sessions, current_curve, activity_date,
                                   window_days=DEFAULT_POWER_WINDOW_DAYS, on_treadmill=False):
    """Curva de potencia de referencia para incluir en el análisis (y en el
    JSON exportado) de UNA actividad: la mejor potencia por duración entre las
    sesiones guardadas de los 'window_days' días previos a esa actividad, más
    la propia actividad. Es tu nivel actual (adaptación reciente), no tus
    mejores marcas de siempre. Para cada duración indica cuánto representa la
    marca de esta sesión respecto de esa referencia y si la supera.

    Las sesiones en cinta no cuentan: ni como referencia ni, si lo es esta
    ('on_treadmill'), como nueva marca."""
    limit = _parse_date(activity_date)
    previous = []
    for s in _sessions_in_window(treadmill.outdoor_only(sessions), limit, window_days):
        d = _parse_date(s.get("activity_date"))
        # la propia actividad (si ya estaba guardada) no cuenta como "anterior"
        if limit is not None and d is not None and abs((d - limit).total_seconds()) < 60:
            continue
        previous.append(s)

    previous_best = merge_power_curves([s.get("power_curve") for s in previous])
    best_curve = previous_best if on_treadmill else merge_power_curves([previous_best, current_curve or []])
    previous_by_d = {p["duration_s"]: p["watts"] for p in previous_best}

    comparison = []
    for p in current_curve or []:
        d = p["duration_s"]
        prev = previous_by_d.get(d)
        comparison.append({
            "duration_s": d,
            "session_watts": p["watts"],
            "previous_best_watts": prev,
            "pct_of_previous_best": round(p["watts"] / prev * 100, 1) if prev else None,
            "is_new_record": not on_treadmill and (prev is None or p["watts"] > prev),
        })

    return {
        "method": f"mejor potencia por duración en los últimos {window_days} días (ventana móvil)",
        "window_days": window_days,
        "up_to_date": activity_date,
        "sessions_used": len(previous) + (0 if on_treadmill else 1),
        "best_curve": best_curve,
        "critical_power": fit_critical_power(best_curve),
        "session_vs_best": comparison,
    }


def compute_power_curve_by_block(sessions_sorted_by_date, max_blocks=6):
    """Agrupa las sesiones guardadas por mes calendario y arma la curva de
    potencia (mejor marca por duración) de cada bloque, para poder comparar
    visualmente si el perfil de potencia se desplazó hacia arriba de un mes
    a otro. Devuelve como máximo los últimos 'max_blocks' meses con datos."""
    by_month = {}
    for s in sessions_sorted_by_date:
        date_str = s.get("activity_date")
        if not date_str:
            continue
        month_key = str(date_str)[:7]  # "YYYY-MM"
        by_month.setdefault(month_key, []).append(s.get("power_curve") or [])

    months = sorted(by_month.keys())[-max_blocks:]
    blocks = []
    for month_key in months:
        curve = merge_power_curves(by_month[month_key])
        if curve:
            blocks.append({"block": month_key, "curve": curve})
    return blocks


def compute_fatigue_drift(record_series, key="stance_time"):
    """Compara el promedio de 'key' (por defecto GCT) en el primer 25% vs.
    el último 25% de la sesión (por cantidad de puntos, no por tiempo, para
    no depender de gaps). Sirve para ver si la técnica se degrada con la
    fatiga: en carreras largas o series, un GCT que sube mucho al final
    indica peor economía/resistencia muscular; si se mantiene estable o baja,
    es una buena señal.

    Devuelve None si hay muy pocos datos válidos (<20 puntos)."""
    values = [r.get(key) for r in record_series if isinstance(r.get(key), (int, float))]
    if len(values) < 20:
        return None

    chunk = max(5, len(values) // 4)
    first = values[:chunk]
    last = values[-chunk:]
    first_avg = sum(first) / len(first)
    last_avg = sum(last) / len(last)
    drift = last_avg - first_avg
    drift_pct = (drift / first_avg * 100) if first_avg else None

    return {
        "first_avg": round(first_avg, 1),
        "last_avg": round(last_avg, 1),
        "drift": round(drift, 1),
        "drift_pct": round(drift_pct, 1) if drift_pct is not None else None,
    }


def compute_hrv_trend(sessions_sorted_by_date, short_window_days=7, long_window_days=28):
    """Serie de HRV (RMSSD calculado en cada actividad) con medias móviles de
    7 y 28 días, calculadas sobre los días con sesión guardada (no es HRV
    matinal en reposo — ver nota en session_summary/UI).

    Las sesiones guardadas antes de descartar los latidos mal leídos no son
    comparables con las demás: en cuanto hay alguna bien calculada, no cuentan."""
    runs = [s for s in sessions_sorted_by_date if not cross_training.is_cross(s)]
    clean = [s for s in runs if s.get("hrv_artifact_pct") is not None]
    points = []
    for s in clean or runs:
        date_str = s.get("activity_date")
        hrv = s.get("hrv_rmssd_ms")
        if not date_str or hrv is None:
            continue
        try:
            day = datetime.fromisoformat(str(date_str).replace("Z", "+00:00")).date()
        except Exception:
            continue
        points.append((day, hrv))

    if not points:
        return []

    points.sort(key=lambda p: p[0])

    result = []
    for i, (day, hrv) in enumerate(points):
        short_vals = [h for d, h in points if 0 <= (day - d).days < short_window_days]
        long_vals = [h for d, h in points if 0 <= (day - d).days < long_window_days]
        result.append({
            "date": day.isoformat(),
            "hrv": round(hrv, 1),
            "hrv_7d_avg": round(sum(short_vals) / len(short_vals), 1),
            "hrv_28d_avg": round(sum(long_vals) / len(long_vals), 1),
        })
    return result


def compute_normalized_power(record_series):
    """NP clasico: media movil de 30s elevada a la 4ta, promedio, raiz 4ta."""
    powers = [r.get("power") for r in record_series if isinstance(r.get("power"), (int, float))]
    if len(powers) < 30:
        return None
    window = 30
    rolling = []
    running_sum = sum(powers[:window])
    rolling.append(running_sum / window)
    for i in range(window, len(powers)):
        running_sum += powers[i] - powers[i - window]
        rolling.append(running_sum / window)
    if not rolling:
        return None
    mean_4th = sum(v ** 4 for v in rolling) / len(rolling)
    return round(mean_4th ** 0.25, 1)


HRV_WINDOW = 5               # latidos a cada lado con los que se compara cada uno
HRV_MAX_JUMP = 0.2           # si se aparta más de un 20 % de ellos, es un latido mal leído
HRV_MIN_BEATS = 300          # con menos, no hay muestra suficiente
HRV_MAX_BAD_PCT = 5          # con más latidos mal leídos, el resultado no es fiable


def compute_hrv(messages):
    """(RMSSD en ms, % de latidos mal leídos) de los intervalos RR grabados.

    Es la variabilidad durante la propia sesión, no la HRV matinal en reposo.
    Corriendo es muy baja: unos pocos latidos perdidos o dobles la multiplican
    por diez, así que no cuentan los pares en los que hay uno."""
    rr = []
    for msg in _find_messages(messages, "hrv"):
        f = msg["fields"].get("time")
        for entry in (f if isinstance(f, list) else [f]):
            v = entry.get("value") if entry else None
            rr += [x * 1000.0 for x in (v if isinstance(v, list) else [v])
                   if isinstance(x, (int, float)) and x > 0]
    if len(rr) < HRV_MIN_BEATS:
        return None, None

    good = []
    for i, x in enumerate(rr):
        mid = median(rr[max(0, i - HRV_WINDOW):i + HRV_WINDOW + 1])
        good.append(abs(x - mid) <= HRV_MAX_JUMP * mid)
    diffs = [(rr[i] - rr[i - 1]) ** 2 for i in range(1, len(rr)) if good[i] and good[i - 1]]
    bad_pct = round(100 * (1 - sum(good) / len(good)), 1)
    if len(diffs) < HRV_MIN_BEATS or bad_pct > HRV_MAX_BAD_PCT:
        return None, bad_pct
    return round(math.sqrt(sum(diffs) / len(diffs)), 1), bad_pct


def compute_zone_summary(record_series, key, boundaries, labels):
    """Suma segundos por zona segun el valor de 'key' en cada punto,
    usando la diferencia de timestamp entre puntos consecutivos (o 1s)."""
    def to_seconds(t):
        if isinstance(t, (int, float)):
            return float(t)
        try:
            return datetime.fromisoformat(str(t).replace("Z", "+00:00")).timestamp()
        except Exception:
            return None

    totals = [0.0] * len(labels)
    prev_t = None
    for r in record_series:
        val = r.get(key)
        t = to_seconds(r.get("timestamp"))
        dt = 1.0
        if prev_t is not None and t is not None:
            delta = t - prev_t
            if 0 < delta <= 30:
                dt = delta
        if t is not None:
            prev_t = t
        if not isinstance(val, (int, float)):
            continue
        for i, hi in enumerate(boundaries):
            if val <= hi:
                totals[i] += dt
                break
        else:
            totals[-1] += dt

    return [{"zone": labels[i], "seconds": round(totals[i])} for i in range(len(labels))]


# Tres zonas según la FC de umbral: Z1 hasta el 88 %, Z2 del 92 al 100 % y Z3
# por encima. Entre el 88 y el 92 % hay una franja de transición.
HR_Z1_TOP, HR_Z2_FROM = 0.88, 0.92
HR_ZONE_LABELS = {"z1": "Z1 · Rodaje", "mid": "Transición", "z2": "Z2 · Controlado", "z3": "Z3 · Alta intensidad"}


def hr_zone_tops(threshold_hr):
    """Pulso más alto de Z1, de la transición y de Z2."""
    return {"z1": round(threshold_hr * HR_Z1_TOP), "mid": round(threshold_hr * HR_Z2_FROM) - 1, "z2": round(threshold_hr)}


def hr_zone_ranges(threshold_hr):
    t = hr_zone_tops(threshold_hr)
    return {"z1": f"hasta {t['z1']} lpm", "mid": f"{t['z1'] + 1}–{t['mid']} lpm",
            "z2": f"{t['mid'] + 1}–{t['z2']} lpm", "z3": f"más de {t['z2']} lpm"}


def hr_histogram(record_series):
    """{pulso: segundos}. Se guarda esto y no el tiempo por zona para que las
    zonas de todo el historial cambien al cambiar tu FC de umbral."""
    beats = sorted({round(r["heart_rate"]) for r in record_series
                    if isinstance(r.get("heart_rate"), (int, float)) and r["heart_rate"] > 0})
    if not beats:
        return {}
    rows = compute_zone_summary(record_series, "heart_rate", [b + 0.5 for b in beats], beats)
    return {str(r["zone"]): r["seconds"] for r in rows if r["seconds"]}


def hr_zone_seconds(histogram, threshold_hr):
    """Segundos en cada zona, o None si falta algún dato."""
    if not histogram or not threshold_hr:
        return None
    tops, totals = hr_zone_tops(threshold_hr), dict.fromkeys(HR_ZONE_LABELS, 0)
    for bpm, secs in histogram.items():
        totals[next((k for k in ("z1", "mid", "z2") if int(bpm) <= tops[k]), "z3")] += secs
    return totals


def threshold_hr_info(summary, sessions, settings):
    """FC de umbral que se usa para esta sesión, de dónde sale y, si no cuadra
    con los pulsos registrados, un aviso. None si no se conoce."""
    th = athlete_thresholds_for(summary, settings)
    value, source = th["threshold_hr"], th["threshold_hr_source"]
    if not value:
        value = next((v for s in reversed(sessions)
                      if not cross_training.is_cross(s) and (v := _to_float(s.get("device_threshold_hr")))), None)
    if not value:
        return None
    peaks = [v for s in sessions if (v := _to_float(s.get("max_hr")))]
    warning = None
    if len(peaks) >= 10 and value >= max(peaks):
        warning = (f"Tu FC de umbral ({value:.0f} lpm) no es menor que el pulso más alto de tus {len(peaks)} sesiones "
                   f"({max(peaks):.0f} lpm): casi todo saldrá como Z1. Compruébala con un test.")
    return {"threshold_hr": value, "source": source, "ranges": hr_zone_ranges(value), "warning": warning}


def build_hr_zones(histogram, info):
    """Zonas de una sesión para la página, o None."""
    totals = hr_zone_seconds(histogram, info and info["threshold_hr"])
    if totals is None:
        return None
    return [{"key": k, "zone": f"{HR_ZONE_LABELS[k]} ({info['ranges'][k]})", "seconds": totals[k]} for k in HR_ZONE_LABELS]


def build_session_summary(messages, record_series, source_file, sport, power_curve, np_value, hrv_rmssd):
    sessions = _find_messages(messages, "session")
    s = sessions[0] if sessions else {"fields": {}}

    def sfield(name, default=None):
        return _field(s, name, default)

    hrs = [r["heart_rate"] for r in record_series if isinstance(r.get("heart_rate"), (int, float))]
    powers = [r["power"] for r in record_series if isinstance(r.get("power"), (int, float))]
    cadences = [r["cadence_total"] for r in record_series if isinstance(r.get("cadence_total"), (int, float))]
    stances = [r["stance_time"] for r in record_series if isinstance(r.get("stance_time"), (int, float))]
    vo = [r["vertical_oscillation"] for r in record_series if isinstance(r.get("vertical_oscillation"), (int, float))]
    vr = [r["vertical_ratio"] for r in record_series if isinstance(r.get("vertical_ratio"), (int, float))]
    sl = [r["step_length"] for r in record_series if isinstance(r.get("step_length"), (int, float))]
    aero = [r["aerobic_efficiency"] for r in record_series if isinstance(r.get("aerobic_efficiency"), (int, float))]

    avg_hr = sfield("avg_heart_rate") or (sum(hrs) / len(hrs) if hrs else None)
    max_hr = sfield("max_heart_rate") or (max(hrs) if hrs else None)
    avg_power = sfield("avg_power") or (sum(powers) / len(powers) if powers else None)
    max_power = sfield("max_power") or (max(powers) if powers else None)
    duration_s = sfield("total_timer_time")
    distance_m = sfield("total_distance")

    ftp_estimate = None
    for point in power_curve:
        if point["duration_s"] == 1200:
            ftp_estimate = round(point["watts"] * 0.95, 1)
    if ftp_estimate is None:
        for point in power_curve:
            if point["duration_s"] == 3600:
                ftp_estimate = round(point["watts"] * 0.98, 1)

    cp_fit = fit_critical_power(power_curve)
    stance_drift = compute_fatigue_drift(record_series, "stance_time")
    device = device_thresholds(messages)
    decoupling = compute_decoupling(record_series)

    timestamp = None
    for r in record_series:
        if r.get("timestamp"):
            timestamp = r["timestamp"]
            break

    return {
        "source_file": source_file,
        "activity_date": timestamp,
        "sport": sport,
        "sub_sport": detect_sub_sport(messages),
        "duration_s": duration_s,
        "distance_m": distance_m,
        "avg_hr": avg_hr,
        "max_hr": max_hr,
        "avg_power": avg_power,
        "max_power": max_power,
        "normalized_power": np_value,
        "avg_cadence_total": (sum(cadences) / len(cadences)) if cadences else None,
        "avg_stance_time": (sum(stances) / len(stances)) if stances else None,
        "avg_vertical_oscillation": (sum(vo) / len(vo)) if vo else None,
        "avg_vertical_ratio": (sum(vr) / len(vr)) if vr else None,
        "avg_step_length": (sum(sl) / len(sl)) if sl else None,
        "total_ascent": sfield("total_ascent"),
        "total_descent": sfield("total_descent"),
        "aerobic_efficiency_avg": (sum(aero) / len(aero)) if aero else None,
        "hrv_rmssd_ms": hrv_rmssd,
        "ftp_estimate_w": ftp_estimate,
        "cp_estimate_w": cp_fit["cp_w"] if cp_fit else None,
        "w_prime_kj": cp_fit["w_prime_kj"] if cp_fit else None,
        "cp_r_squared": cp_fit["r_squared"] if cp_fit else None,
        "stance_time_drift_ms": stance_drift["drift"] if stance_drift else None,
        "stance_time_first_avg": stance_drift["first_avg"] if stance_drift else None,
        "stance_time_last_avg": stance_drift["last_avg"] if stance_drift else None,
        "tss_estimate": None,  # se calcula en app.py (compute_load)
        "power_curve": power_curve,
        # umbrales que tenía el reloj ese día (se usan si no cargaste los tuyos)
        "device_max_hr": device["max_hr"],
        "device_rest_hr": device["rest_hr"],
        "device_threshold_hr": device["threshold_hr"],
        "device_ftp": device["ftp"],
        "decoupling_pct": decoupling["pct"] if decoupling else None,
        "rpe": device_rpe(messages),
        "device_sex": next((v for m in _find_messages(messages, "user_profile")
                            if (v := _field(m, "gender")) in TRIMP_K), None),
    }


def device_rpe(messages):
    """Esfuerzo percibido que apuntaste en el reloj al terminar. Garmin lo
    guarda multiplicado por 10 en el campo 193 de la sesión (workout_rpe)."""
    for m in _find_messages(messages, "session"):
        v = _to_float(_field(m, "workout_rpe")) or _to_float(_field(m, "unknown_193"))
        if v and 10 <= v <= 100:
            return round(v / 10)
    return None


def device_thresholds(messages):
    """Umbrales que guarda el propio reloj en el .fit: FC máxima, FC de umbral
    y FTP (mensaje zones_target) y FC en reposo (user_profile)."""
    out = {"max_hr": None, "rest_hr": None, "threshold_hr": None, "ftp": None}
    for m in _find_messages(messages, "zones_target"):
        out["max_hr"] = _to_float(_field(m, "max_heart_rate")) or out["max_hr"]
        out["threshold_hr"] = _to_float(_field(m, "threshold_heart_rate")) or out["threshold_hr"]
        out["ftp"] = _to_float(_field(m, "functional_threshold_power")) or out["ftp"]
    for m in _find_messages(messages, "user_profile"):
        out["rest_hr"] = _to_float(_field(m, "resting_heart_rate")) or out["rest_hr"]
    return out


def compute_decoupling(record_series):
    """Desacople aeróbico (Pa:Hr / Pw:Hr) en %: eficiencia (potencia o
    velocidad por latido) de la 1ª mitad vs. la 2ª, solo con tramos en
    movimiento. <5 % = buena base aeróbica para ese esfuerzo; >5 % = la FC
    subió para el mismo ritmo (calor, fatiga, ritmo alto para tu base)."""
    def num(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool)

    records = [r for r in record_series if num(r.get("heart_rate")) and r["heart_rate"] > 0]
    if not records:
        return None
    use_power = sum(1 for r in records if num(r.get("power"))) > len(records) * 0.8
    if use_power:
        key = "power"
    elif any(num(r.get("enhanced_speed")) for r in records):
        key = "enhanced_speed"
    else:
        key = "speed"
    moving_min = 50 if use_power else 1.5
    records = [r for r in records if num(r.get(key)) and r[key] > moving_min]
    if len(records) < 600:  # < ~10 min en movimiento
        return None

    def eff(chunk):
        return (sum(r[key] for r in chunk) / len(chunk)) / (sum(r["heart_rate"] for r in chunk) / len(chunk))

    half = len(records) // 2
    a, b = eff(records[:half]), eff(records[half:])
    if not a:
        return None
    return {"pct": round((a - b) / a * 100, 1), "based_on": "potencia" if use_power else "velocidad"}


def athlete_thresholds_for(summary, settings):
    """Umbrales a usar para una sesión: los de tu configuración de Bretoira y,
    si no los cargaste, los que tenía el reloj en esa sesión."""
    def pick(setting_key, device_key):
        v = _to_float(settings.get(setting_key))
        if v:
            return v, "configuración"
        v = _to_float(summary.get(device_key))
        return v, ("reloj" if v else None)

    ftp, ftp_src = pick("ftp", "device_ftp")
    max_hr, max_src = pick("max_hr", "device_max_hr")
    rest_hr, rest_src = pick("rest_hr", "device_rest_hr")
    return {
        "ftp": ftp, "ftp_source": ftp_src,
        "max_hr": max_hr, "max_hr_source": max_src,
        "rest_hr": rest_hr, "rest_hr_source": rest_src,
        "threshold_hr": _to_float(settings.get("threshold_hr")) or _to_float(summary.get("device_threshold_hr")),
        "threshold_hr_source": "configuración" if _to_float(settings.get("threshold_hr")) else "reloj",
    }


TRIMP_K = {"male": 1.92, "female": 1.67}


def compute_trimp(summary, settings):
    """TRIMP de Banister: minutos x FCr x 0,64 x e^(k x FCr), con
    FCr = (FC media - reposo) / (FC máx. - reposo) y k según el sexo."""
    th = athlete_thresholds_for(summary, settings)
    hr, rest, top, secs = summary.get("avg_hr"), th["rest_hr"], th["max_hr"], summary.get("duration_s")
    if not (hr and rest and top and secs) or top <= rest:
        return None
    ratio = max(0.0, min(1.0, (hr - rest) / (top - rest)))
    k = TRIMP_K.get(settings.get("sex") or summary.get("device_sex"), TRIMP_K["male"])
    return round(secs / 60 * ratio * 0.64 * math.exp(k * ratio), 1)


def compute_load(summary, settings):
    """Carga de la sesión (TSS) y factor de intensidad (IF). 100 TSS = una
    hora a tu umbral.

    - Por potencia (si hay FTP y potencia normalizada):
          IF = NP / FTP ;  TSS = horas x IF^2 x 100
    - Si no, por pulso (hrTSS) con la FC de umbral del reloj:
          IF = (FC media - FC reposo) / (FC umbral - FC reposo)
    - Si tampoco hay FC de umbral: TRIMP de Banister con FC máx./reposo,
      escalado para que 100 ~ 1 h a umbral.
    En cinta se empieza por el pulso: la potencia que estima el reloj ahí no
    es comparable con tu FTP, y solo se usa si no hay datos de pulso. En el
    entrenamiento cruzado solo vale el pulso: su potencia no es de carrera.
    """
    empty = {"tss": None, "intensity_factor": None, "tss_method": None}
    duration_s = summary.get("duration_s")
    if not duration_s:
        return empty
    hours = duration_s / 3600.0
    th = athlete_thresholds_for(summary, settings)

    np_ = summary.get("normalized_power")
    by_power = empty
    if th["ftp"] and np_ and not cross_training.is_cross(summary):
        intensity = np_ / th["ftp"]
        by_power = {"tss": round(hours * intensity ** 2 * 100, 1),
                    "intensity_factor": round(intensity, 3),
                    "tss_method": f"potencia (FTP {th['ftp']:.0f} W, {th['ftp_source']})"}
        if not treadmill.is_treadmill(summary):
            return by_power

    avg_hr, rest_hr, lthr = summary.get("avg_hr"), th["rest_hr"], th["threshold_hr"]
    if avg_hr and rest_hr and lthr and lthr > rest_hr:
        intensity = max(0.0, (avg_hr - rest_hr) / (lthr - rest_hr))
        return {"tss": round(hours * intensity ** 2 * 100, 1),
                "intensity_factor": round(intensity, 3),
                "tss_method": f"pulso (FC umbral {lthr:.0f} lpm, {th['threshold_hr_source']})"}

    trimp = compute_trimp(summary, settings)
    if trimp is not None:
        return {"tss": round(trimp * 1.2, 1), "intensity_factor": None,
                "tss_method": "pulso (TRIMP con FC máx./reposo)"}
    return by_power


def estimate_tss(summary, settings):
    """Compatibilidad: solo el número de TSS (ver compute_load)."""
    return compute_load(summary, settings)["tss"]


def fill_device_thresholds(sessions):
    """Para sesiones sin umbrales del reloj (p. ej. subidas sin el original),
    usa los de la carrera más cercana en fecha que sí los tenga."""
    keys = ("device_max_hr", "device_rest_hr", "device_threshold_hr", "device_ftp")
    known = [(_parse_date(s.get("activity_date")), s) for s in sessions
             if s.get("device_max_hr") and not cross_training.is_cross(s)]
    known = [(d, s) for d, s in known if d]
    for s in sessions:
        if not known or (s.get("device_max_hr") and not cross_training.is_cross(s)):
            continue
        d = _parse_date(s.get("activity_date"))
        if d is None:
            continue
        _, nearest = min(known, key=lambda k: abs((k[0] - d).total_seconds()))
        for k in keys:
            s[k] = s.get(k) or nearest.get(k)
    return sessions


def _to_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _local_day(value):
    """Fecha local (día) de un ISO con zona horaria, sin pasarlo a UTC."""
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
    except Exception:
        return None


WARMUP_DAYS = 28  # días de historial antes de mostrar ACWR y rampa


def compute_training_load(sessions, until=None):
    """Carga día a día, desde la primera sesión con TSS hasta 'until' (hoy por
    defecto, para que la fatiga baje en los días de descanso):

      ctl       Forma / fitness: media exponencial del TSS diario (42 días).
      atl       Fatiga: media exponencial del TSS diario (7 días).
      tsb       Frescura con la que llegas a ese día = CTL - ATL del día anterior.
      acwr      Relación carga aguda : crónica = ATL / CTL. 0,8-1,3 zona
                óptima; >1,5 subida brusca de carga (más riesgo de lesión).
      ramp      Cuánto subió la CTL en los últimos 7 días (puntos/semana).
                Más de ~5-8 por semana es una subida agresiva.
      monotony  Monotonía (Foster): media / desviación del TSS diario de los
                últimos 7 días. >2 = semana muy repetitiva, sin días suaves.
      strain    Strain (Foster): TSS de los últimos 7 días x monotonía.
      trimp*    Lo mismo con la carga por pulso (TRIMP de Banister) en lugar del
                TSS. Su TSB es CTL - ATL del mismo día, al acabar el día.
    """
    daily, daily_trimp = {}, {}
    for s in sessions:
        if s.get("trimp") is not None and (d := _local_day(s.get("activity_date"))):
            daily_trimp[d] = daily_trimp.get(d, 0) + s["trimp"]
        day, tss = _local_day(s.get("activity_date")), s.get("tss_estimate")
        if day is None or tss is None:
            continue
        daily[day] = daily.get(day, 0) + tss
    if not daily:
        return []

    start = min(daily)
    end = max(max(daily), until or datetime.now().date())
    ctl = atl = t_ctl = t_atl = 0.0
    out, history_ctl, last7 = [], [], []
    day = start
    while day <= end:
        tss = daily.get(day, 0.0)
        tsb = ctl - atl  # frescura con la que llegas a este día
        ctl += (tss - ctl) / 42
        atl += (tss - atl) / 7
        trimp = daily_trimp.get(day, 0.0)
        t_ctl += (trimp - t_ctl) / 42
        t_atl += (trimp - t_atl) / 7
        history_ctl.append(ctl)
        last7 = (last7 + [tss])[-7:]
        mean7 = sum(last7) / len(last7)
        sd7 = math.sqrt(sum((x - mean7) ** 2 for x in last7) / len(last7))
        monotony = mean7 / sd7 if sd7 > 0 and len(last7) == 7 else None
        out.append({
            "date": day.isoformat(),
            "tss": round(tss, 1),
            "ctl": round(ctl, 1),
            "atl": round(atl, 1),
            "tsb": round(tsb, 1),
            # las primeras 4 semanas la "forma" arranca de cero: ACWR y rampa
            # saldrían disparados sin significado, así que no se calculan
            "acwr": round(atl / ctl, 2) if ctl >= 5 and len(history_ctl) > WARMUP_DAYS else None,
            "ramp": round(ctl - history_ctl[-8], 1) if len(history_ctl) > WARMUP_DAYS else None,
            "monotony": round(monotony, 2) if monotony is not None else None,
            "strain": round(sum(last7) * monotony) if monotony is not None else None,
            "tss_7d": round(sum(last7)),
            **({"trimp": round(trimp, 1), "trimp_ctl": round(t_ctl, 1), "trimp_atl": round(t_atl, 1),
                "trimp_tsb": round(t_ctl - t_atl, 1)} if daily_trimp else {}),
        })
        day += timedelta(days=1)
    return out


def compute_pmc(sessions_with_tss):
    """Compatibilidad: ver compute_training_load."""
    return compute_training_load(sessions_with_tss)


def load_on_date(series, day_iso):
    """Punto de la serie de carga de un día dado (o None)."""
    for p in series:
        if p["date"] == day_iso:
            return p
    return None


def describe_load(point):
    """Interpretación en lenguaje claro de un punto de compute_training_load."""
    if not point:
        return []
    out = []
    # redondeo "de toda la vida" (10,5 -> 11), igual que en la interfaz
    tsb = math.floor(point["tsb"] + 0.5)
    if tsb > 15:
        out.append(f"Frescura (TSB) {tsb:+.0f}: muy descansado; si dura muchos días, empiezas a perder forma.")
    elif tsb > 5:
        out.append(f"Frescura (TSB) {tsb:+.0f}: descansado, buen momento para una sesión exigente o una carrera.")
    elif tsb >= -10:
        out.append(f"Frescura (TSB) {tsb:+.0f}: equilibrio entre carga y recuperación.")
    elif tsb >= -30:
        out.append(f"Frescura (TSB) {tsb:+.0f}: cargado, zona típica de entrenamiento productivo; vigila el descanso.")
    else:
        out.append(f"Frescura (TSB) {tsb:+.0f}: fatiga acumulada alta; conviene bajar la carga unos días.")
    acwr = point.get("acwr")
    if acwr is not None:
        if acwr > 1.5:
            out.append(f"ACWR {acwr:.2f}: subiste la carga muy de golpe respecto de tus semanas previas (más riesgo de lesión).")
        elif acwr > 1.3:
            out.append(f"ACWR {acwr:.2f}: carga reciente por encima de lo habitual; precaución.")
        elif acwr >= 0.8:
            out.append(f"ACWR {acwr:.2f}: carga reciente acorde a tu forma (zona óptima 0,8-1,3).")
        else:
            out.append(f"ACWR {acwr:.2f}: estás entrenando menos de lo que venías haciendo (descarga o desentrenamiento).")
    ramp = point.get("ramp")
    if ramp is not None:
        if ramp > 8:
            out.append(f"Rampa {ramp:+.1f} puntos de forma (CTL) en 7 días: subida agresiva.")
        elif ramp > 0:
            out.append(f"Rampa {ramp:+.1f} puntos de forma (CTL) en 7 días: progresión.")
        else:
            out.append(f"Rampa {ramp:+.1f} puntos de forma (CTL) en 7 días: la forma se mantiene o baja.")
    mono = point.get("monotony")
    if mono is not None and mono > 2:
        out.append(f"Monotonía {mono:.1f}: semana muy repetitiva, sin días suaves; alterna días duros y fáciles.")
    return out


def compute_weekly_summary(sessions, settings):
    """Resumen por semana (lunes a domingo): sesiones, km, horas, TSS y
    distribución de intensidad por FC (minutos en Z1 / transición / Z2 / Z3)."""
    weeks = {}
    sessions = fill_device_thresholds([dict(s) for s in sessions])
    names = {"z1": "z1_min", "mid": "mid_min", "z2": "z2_min", "z3": "z3_min"}
    for s in sessions:
        day = _local_day(s.get("activity_date"))
        if day is None:
            continue
        monday = day - timedelta(days=day.weekday())
        w = weeks.setdefault(monday, {"week": monday.isoformat(), "sessions": 0, "km": 0.0, "hours": 0.0,
                                      "tss": 0.0, "treadmill_km": 0.0, "cross_hours": 0.0, **dict.fromkeys(names.values(), 0.0)})
        w["sessions"] += 1
        if cross_training.is_cross(s):   # sus km no son de carrera
            w["cross_hours"] += (s.get("duration_s") or 0) / 3600
        else:
            w["km"] += (s.get("distance_m") or 0) / 1000
        if treadmill.is_treadmill(s):
            w["treadmill_km"] += (s.get("distance_m") or 0) / 1000
        w["hours"] += (s.get("duration_s") or 0) / 3600
        w["tss"] += s.get("tss_estimate") or 0
        zones = hr_zone_seconds(s.get("hr_seconds"), athlete_thresholds_for(s, settings)["threshold_hr"]) or {}
        for key, secs in zones.items():
            w[names[key]] += secs / 60
    out = []
    for monday in sorted(weeks):
        w = weeks[monday]
        total = sum(w[n] for n in names.values())
        out.append({
            **{k: round(v, 1) if isinstance(v, float) else v for k, v in w.items()},
            **{f"{k}_pct": round(w[n] / total * 100) if total else None for k, n in names.items()},
        })
    return out
