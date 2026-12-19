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
session_tools.py — herramientas sobre una sesión ya guardada en el historial:

  * load_full_result(): vuelve a obtener el análisis COMPLETO de la sesión
    (el historial solo guarda un resumen). Busca el archivo original en:
      1. data/originals/  (copia de lo que subiste a Bretoira),
      2. data/garmin_fit/ (lo bajado de Garmin),
      3. Garmin Connect (si hay clave API o cuenta conectada; queda en caché),
      4. ../sesiones/<archivo>.json (JSON exportados antes).
  * build_coach_json(): JSON COMPACTO para pasarle a una IA que haga de
    entrenador (resumen, vueltas, parciales por km, zonas, curva de potencia,
    serie cada 10 s y contexto de las semanas previas). El JSON completo pesa
    ~20 MB; este, unos cientos de KB.
  * explain_session(): explicación en lenguaje claro de la sesión.
"""

import io
import json
import re
from datetime import timedelta
from pathlib import Path

import analysis
import climate
import threshold
import cross_training
import treadmill
import users

BASE_DIR = Path(__file__).parent


def _originals_dir():
    return users.data_dir() / "originals"


def _garmin_fit_dir():
    return users.data_dir() / "garmin_fit"


def _exported_json(source):
    """JSON exportado antes de haber varios usuarios: solo del principal."""
    if users.current() != users.MAIN:
        return None
    return BASE_DIR.parent / "sesiones" / f"{Path(source).stem}.json"


SERIES_STEP_S = 10
CONTEXT_DAYS = 42


# ---------------------------------------------------------------------------
# Originales
# ---------------------------------------------------------------------------

def _safe_name(name):
    return re.sub(r"[^A-Za-z0-9._-]", "_", Path(name or "").name)


def store_original(fit_bytes, fit_name):
    """Guarda una copia del .fit subido, para poder reabrir la sesión luego."""
    if not fit_name:
        return
    _originals_dir().mkdir(parents=True, exist_ok=True)
    path = _originals_dir() / _safe_name(fit_name)
    if not path.exists():
        path.write_bytes(fit_bytes)


def _activity_id(source_file):
    m = re.match(r"^(icu_i?\d+|\d{6,})", source_file or "")
    return m.group(1) if m else None


def has_local_original(session):
    """¿Está el archivo original de la sesión en este ordenador?"""
    source = session.get("source_file") or ""
    aid = _activity_id(source)
    paths = [_originals_dir() / _safe_name(source), _exported_json(source)]
    if aid:
        paths += [_garmin_fit_dir() / f"{aid}.zip", _garmin_fit_dir() / f"{aid}_ACTIVITY.fit"]
    return any(p is not None and p.exists() for p in paths)


def load_full_result(session, parse_upload, download=None):
    """Devuelve (resultado_completo, origen). Lanza ValueError si no hay forma
    de recuperar el archivo original de esa sesión."""
    source = session.get("source_file") or ""
    aid = _activity_id(source)

    candidates = [_originals_dir() / _safe_name(source)]
    if aid:
        candidates += [_garmin_fit_dir() / f"{aid}.zip", _garmin_fit_dir() / f"{aid}_ACTIVITY.fit"]
    for path in candidates:
        if path.exists():
            return parse_upload(io.BytesIO(path.read_bytes()), path.name), f"archivo local ({path.name})"

    if aid and download is not None:
        try:
            data, name = download(aid)
        except Exception:
            data = None
        if data and aid.startswith("icu_"):
            store_original(data, name)
            return parse_upload(io.BytesIO(data), name), "intervals.icu"
        if data:
            _garmin_fit_dir().mkdir(parents=True, exist_ok=True)
            (_garmin_fit_dir() / name).write_bytes(data)
            return parse_upload(io.BytesIO(data), name), "Garmin Connect"

    json_path = _exported_json(source)
    if json_path is not None and json_path.exists():
        with open(json_path, encoding="utf-8") as f:
            result = json.load(f)
        result.setdefault("session_summary", {k: v for k, v in treadmill.raw(session).items()
                                              if k not in ("id", "is_treadmill", "cross")})
        result.setdefault("power_curve", session.get("power_curve") or [])
        return result, f"JSON exportado ({json_path.name})"

    raise ValueError(
        "No encontré el archivo original de esta sesión: no hay copia en Bretoira, no se "
        "puede bajar con tu clave (¿es de otra cuenta?) y no hay JSON exportado. "
        "Vuelve a subir su .fit o .zip una vez (puedes subir varios juntos): la sesión no se "
        "duplica y el original queda guardado para poder verla."
    )


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------

def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _r(v, nd=1):
    v = _num(v)
    return round(v, nd) if v is not None else None


def _pace(speed_mps):
    """m/s -> 'M:SS' por km."""
    s = _num(speed_mps)
    if not s or s <= 0.3:
        return None
    sec = 1000 / s
    return f"{int(sec // 60)}:{int(round(sec % 60)):02d}"


def _pace_from(dist_m, secs):
    if not dist_m or not secs:
        return None
    return _pace(dist_m / secs)


def _fmt_duration(secs):
    secs = int(round(secs or 0))
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _field(msg, name):
    f = msg.get("fields", {}).get(name)
    if isinstance(f, list):
        f = f[0] if f else None
    return f.get("value") if isinstance(f, dict) else None


def _messages(result, mtype):
    return [m for m in result.get("messages", []) if m.get("message_type") == mtype]


def _device_thresholds(result):
    """Umbrales que guarda el propio reloj (zones_target / user_profile)."""
    out = {}
    for m in _messages(result, "zones_target"):
        out["max_hr"] = _num(_field(m, "max_heart_rate"))
        out["threshold_hr"] = _num(_field(m, "threshold_heart_rate"))
        out["ftp"] = _num(_field(m, "functional_threshold_power"))
    for m in _messages(result, "user_profile"):
        out["rest_hr"] = _num(_field(m, "resting_heart_rate"))
        out["weight_kg"] = _num(_field(m, "weight"))
    return {k: v for k, v in out.items() if v}


def athlete_thresholds(result, settings):
    """Configuración de Bretoira si la cargaste; si no, la del reloj."""
    dev = _device_thresholds(result)
    pick = lambda key, dev_key=None: analysis._to_float(settings.get(key)) or dev.get(dev_key or key)
    return {
        "max_hr": pick("max_hr"),
        "rest_hr": pick("rest_hr"),
        "ftp_w": pick("ftp"),
        "threshold_hr": pick("threshold_hr"),
        "weight_kg": dev.get("weight_kg"),
        "source": "configuración de Bretoira" if any(settings.get(k) for k in ("ftp", "max_hr", "rest_hr", "threshold_hr")) else "datos del reloj",
    }


def _is_running(result):
    return (result.get("sport") or (result.get("session_summary") or {}).get("sport")) in analysis.RUNNING_SPORTS


def _record_seconds(records):
    """Segundos desde el inicio para cada punto 'record' (None si no hay hora)."""
    secs = []
    start = None
    for r in records:
        dt = analysis._parse_date(r.get("timestamp"))
        if dt is None:
            secs.append(None)
            continue
        if start is None:
            start = dt
        secs.append((dt - start).total_seconds())
    return secs


# ---------------------------------------------------------------------------
# Vueltas, parciales por km, serie reducida
# ---------------------------------------------------------------------------

def extract_laps(result):
    running = _is_running(result)
    summary = result.get("session_summary") or {}
    on_treadmill, factor = treadmill.is_treadmill(summary), treadmill.distance_factor(summary)
    scaled = lambda v: v * factor if v is not None else None  # distancia corregida con la de la cinta
    laps = []
    for i, m in enumerate(_messages(result, "lap"), 1):
        dist = scaled(_num(_field(m, "total_distance")))
        secs = _num(_field(m, "total_timer_time"))
        speed = scaled(_num(_field(m, "enhanced_avg_speed")) or _num(_field(m, "avg_speed")))
        cad = _num(_field(m, "avg_running_cadence")) or _num(_field(m, "avg_cadence"))
        laps.append({
            "lap": i,
            "distance_m": _r(dist, 0),
            "duration_s": _r(secs, 0),
            "pace_min_km": _pace(speed) or _pace_from(dist, secs),
            "avg_hr": _num(_field(m, "avg_heart_rate")),
            "max_hr": _num(_field(m, "max_heart_rate")),
            "avg_power_w": _num(_field(m, "avg_power")),
            "normalized_power_w": _num(_field(m, "normalized_power")),
            "avg_cadence_spm": (cad * 2 if running and cad else cad),
            "avg_gct_ms": _r(_field(m, "avg_stance_time")),
            "avg_vertical_oscillation_mm": _r(_field(m, "avg_vertical_oscillation")),
            "avg_step_length_mm": _r(scaled(_num(_field(m, "avg_step_length")))),
            "ascent_m": None if on_treadmill else _num(_field(m, "total_ascent")),
            "intensity": _field(m, "intensity"),
            "trigger": _field(m, "lap_trigger"),
        })
    return laps


def km_splits(result):
    records = result.get("record_series") or []
    secs = _record_seconds(records)
    on_treadmill = treadmill.is_treadmill(result.get("session_summary") or {})
    splits, cur, next_km = [], [], 1000.0
    last_t, last_alt = 0.0, None

    def close(km, pts, t_end):
        nonlocal last_t, last_alt
        hr = [p["heart_rate"] for p in pts if _num(p.get("heart_rate"))]
        pw = [p["power"] for p in pts if _num(p.get("power"))]
        cad = [p["cadence_total"] for p in pts if _num(p.get("cadence_total"))]
        alts = [p.get("enhanced_altitude", p.get("altitude")) for p in pts]
        alts = [a for a in alts if _num(a) is not None]
        dur = t_end - last_t
        d = (pts[-1].get("distance") or 0) - ((km - 1) * 1000)
        splits.append({
            "km": km,
            "distance_m": round(min(1000, max(d, 0))),
            "duration_s": round(dur),
            "pace_min_km": _pace_from(min(1000, max(d, 1)), dur),
            "avg_hr": round(sum(hr) / len(hr)) if hr else None,
            "avg_power_w": round(sum(pw) / len(pw)) if pw else None,
            "avg_cadence_spm": round(sum(cad) / len(cad)) if cad else None,
            "elevation_change_m": round(alts[-1] - (last_alt if last_alt is not None else alts[0]), 1) if alts and not on_treadmill else None,
        })
        last_t = t_end
        if alts:
            last_alt = alts[-1]

    for r, t in zip(records, secs):
        if t is None or not _num(r.get("distance")):
            continue
        cur.append(r)
        if r["distance"] >= next_km:
            close(int(next_km // 1000), cur, t)
            cur, next_km = [], next_km + 1000
    if cur and len(cur) > 10:
        close(int(next_km // 1000), cur, secs[len(records) - 1] or last_t)
    return splits


def reduced_series(result, step=SERIES_STEP_S):
    records = result.get("record_series") or []
    secs = _record_seconds(records)
    out, next_t, alt0 = [], 0.0, None
    for r, t in zip(records, secs):
        alt = r.get("enhanced_altitude", r.get("altitude"))
        if alt0 is None and _num(alt) is not None:
            alt0 = alt
        if t is None or t < next_t:
            continue
        next_t = t + step
        speed = r.get("enhanced_speed", r.get("speed"))
        out.append({
            "t_s": int(t),
            "dist_km": _r((r.get("distance") or 0) / 1000, 3),
            "hr": _num(r.get("heart_rate")),
            "power_w": _num(r.get("power")),
            "pace_min_km": _pace(speed),
            "cadence_spm": _r(r.get("cadence_total"), 0),
            # relativa al inicio: la altitud absoluta puede delatar el lugar
            "alt_rel_m": _r(alt - alt0) if _num(alt) is not None and alt0 is not None else None,
            "gct_ms": _r(r.get("stance_time"), 0),
            "vert_osc_mm": _r(r.get("vertical_oscillation")),
            "step_length_mm": _r(r.get("step_length"), 0),
        })
    return out


# ---------------------------------------------------------------------------
# Métricas derivadas para la explicación
# ---------------------------------------------------------------------------

def decoupling(result):
    """Desacople aeróbico (Pa:Hr / Pw:Hr): compara la eficiencia (potencia o
    velocidad por latido) de la 1ª mitad contra la 2ª. <5 % = buena base
    aeróbica para ese esfuerzo; >5 % = la FC subió para el mismo ritmo."""
    records = [r for r in (result.get("record_series") or []) if _num(r.get("heart_rate"))]
    use_power = sum(1 for r in records if _num(r.get("power"))) > len(records) * 0.8
    key = "power" if use_power else "enhanced_speed"
    # solo tramos en movimiento: parado o caminando, la potencia/velocidad cae
    # pero el pulso tarda en bajar y falsea el desacople
    moving_min = 50 if use_power else 1.5
    records = [r for r in records if (_num(r.get(key)) or 0) > moving_min]
    if len(records) < 600:  # < ~10 min en movimiento
        return None

    def eff(chunk):
        num = [r.get(key) for r in chunk if _num(r.get(key))]
        hr = [r["heart_rate"] for r in chunk]
        return (sum(num) / len(num)) / (sum(hr) / len(hr)) if num and hr else None

    half = len(records) // 2
    a, b = eff(records[:half]), eff(records[half:])
    if not a or not b:
        return None
    return {"pct": round((a - b) / a * 100, 1), "based_on": "potencia" if use_power else "velocidad"}


def similar_sessions(session, sessions, days=60):
    """Sesiones previas parecidas (mismo deporte, distancia ±25 %; las de cinta
    solo con las de cinta)."""
    if cross_training.is_cross(session):
        return []
    mine = treadmill.is_treadmill(session)
    me = analysis._parse_date(session.get("activity_date"))
    dist = session.get("distance_m") or 0
    out = []
    for s in sessions:
        d = analysis._parse_date(s.get("activity_date"))
        if me is None or d is None or d >= me or (me - d).days > days:
            continue
        if cross_training.is_cross(s) or treadmill.is_treadmill(s) != mine or s.get("sport") != session.get("sport") or not s.get("distance_m") or not dist:
            continue
        if abs(s["distance_m"] - dist) / dist <= 0.25:
            out.append(s)
    return out


def _avg(values):
    vals = [v for v in values if _num(v)]
    return sum(vals) / len(vals) if vals else None


def threshold_analysis(result, session, sessions, settings):
    """Análisis respecto al ritmo umbral; se guarda en el resultado para que
    lo usen la página, la explicación y los datos para la IA."""
    if "threshold_analysis" not in result:
        result["threshold_analysis"] = threshold.analyze(result, session, sessions, settings)
    return result["threshold_analysis"]


def _context(session, sessions, days=CONTEXT_DAYS):
    me = analysis._parse_date(session.get("activity_date"))
    prev = []
    for s in sessions:
        d = analysis._parse_date(s.get("activity_date"))
        if me and d and me - timedelta(days=days) <= d < me:
            prev.append((d, s))

    def km_in(n_days):
        return round(sum((s.get("distance_m") or 0) for d, s in prev if (me - d).days < n_days and not cross_training.is_cross(s)) / 1000, 1)

    pmc_today = None
    pmc = analysis.compute_pmc([s for _, s in prev] + [session])
    if pmc:
        pmc_today = pmc[-1]
    return {
        "days": days,
        "sessions_count": len(prev),
        "km_last_7_days": km_in(7),
        "km_last_28_days": km_in(28),
        "training_load_pmc_today": pmc_today,
        "previous_sessions": [{
            "date": (s.get("activity_date") or "")[:16],
            "sport": s.get("sport"),
            "treadmill": treadmill.is_treadmill(s),
            "cross_training": cross_training.label(s),
            "wbgt_c": (climate.of(s) or {}).get("wbgt"),
            "distance_km": _r((s.get("distance_m") or 0) / 1000, 2),
            "duration_min": _r((s.get("duration_s") or 0) / 60, 0),
            "pace_min_km": _pace_from(s.get("distance_m"), s.get("duration_s")),
            "avg_hr": _r(s.get("avg_hr"), 0),
            "avg_power_w": _r(s.get("avg_power"), 0),
            "normalized_power_w": _r(s.get("normalized_power"), 0),
            "tss": _r(s.get("tss_estimate"), 0),
            "trimp": _r(s.get("trimp"), 0),
            "rpe": s.get("rpe") or None,
            "aerobic_efficiency": _r(s.get("aerobic_efficiency_avg"), 2),
        } for _, s in sorted(prev, key=lambda p: p[0])],
    }


# ---------------------------------------------------------------------------
# JSON para la IA
# ---------------------------------------------------------------------------

ZONES_NOTE = (
    "Para la intensidad usa SIEMPRE el sistema de 3 zonas de Luis del Águila, según la FC de umbral (no la máxima): "
    "Z1 rodaje, hasta el 88 %; Z2 controlado, del 92 al 100 %; Z3 alta intensidad, por encima del 100 %. Entre el 88 y el "
    "92 % hay una franja de transición que no es una zona. No uses sistemas de 5 ni de 7 zonas."
)

COACH_NOTES = (
    "Datos de UNA sesión de entrenamiento registrada con un reloj Garmin, anonimizados (sin nombres, "
    "lugares, coordenadas ni identificadores; la fecha es real), pensados para que una IA actúe como "
    "entrenador. Unidades: distancias en metros salvo "
    "que diga _km; tiempos en segundos (t_s = segundos desde el inicio); ritmo en min:seg por km; "
    "potencia en vatios (potencia de carrera de Garmin si es running); FC en latidos por minuto; "
    "cadencia en pasos por minuto contando ambos pies; GCT = tiempo de contacto con el suelo (ms). "
    "Fechas en hora local con huso horario. 'series_every_10s' es la serie reducida a un punto cada "
    "10 s. 'power_curve' = mejor potencia media de la sesión por duración; 'current_power_profile' = "
    "mejor potencia por duración en las semanas previas (nivel actual) y CP estimada (modelo de 2 "
    "parámetros). 'context' resume las sesiones de las semanas anteriores y 'load_on_session_day' "
    "la carga ese día: CTL (forma, 42 días), ATL (fatiga, 7 días), TSB (frescura con la que llegó = "
    "CTL - ATL del día anterior), ACWR (ATL/CTL; 0,8-1,3 óptimo, >1,5 riesgo), ramp (subida de CTL "
    "en 7 días), monotony y strain (Foster). TSS: 100 = 1 hora a umbral; intensity_factor = NP/FTP "
    "o su equivalente por pulso. " + ZONES_NOTE + " Tiempos en 'hr_zones_minutes' y FC de umbral en 'hr_zones_threshold_hr'. 'weather' = tiempo medio en la zona durante la sesión: wbgt (°C, "
    "0,7·húmeda natural + 0,2·globo + 0,1·seca), wet, globe, dry (°C), humidity (%), wind_kmh y solar (W/m²). trimp = TRIMP de Banister (carga por pulso); rpe = esfuerzo percibido, 1-10. "
    "'threshold_analysis' = respecto al ritmo umbral (pace): tiempo en 3 zonas por ritmo con su techo de pulso; blocks = tramos a ritmo "
    "constante con la FC media de cada mitad (diff 0-3 lpm: meseta, dentro del umbral; 4-7: algo por encima; 8 o más: claramente por "
    "encima); heat_conditioned = el pulso subió por el calor (WBGT de 18 °C o más), no por pérdida de forma. Las estimaciones (TSS, CP, HRV de sesión) son aproximadas."
)


TREADMILL_NOTE = (
    "Sesión en cinta (interior): el pulso y la duración son válidos; la potencia, el ritmo, la eficiencia y la "
    "biomecánica que estima el reloj en cinta no son comparables con los de correr fuera, no hay desnivel real y la "
    "carga se calcula por pulso. La distancia es la que marcó la cinta si se indica; si no, la estima el reloj."
)


CROSS_NOTE = (
    "Entrenamiento cruzado (no es carrera): cuenta para la carga, calculada por pulso con la FC de umbral de carrera, y para "
    "las horas y las zonas de pulso. Su distancia, potencia, cadencia y ritmo no son comparables con los de correr."
)


def treadmill_info(s):
    if not treadmill.is_treadmill(s):
        return None
    return {"note": TREADMILL_NOTE, "distance_source": "cinta" if s.get("treadmill_distance_m") else "reloj",
            "incline_pct": s.get("treadmill_incline_pct")}


def treadmill_lines(s):
    """Explicación de lo que se ajusta en una sesión en cinta."""
    out = ["Es una sesión en cinta: el pulso, el tiempo y la carga cuentan como siempre, pero su potencia, eficiencia, "
           "técnica y ritmo no entran en tus tendencias, en tu curva de potencia ni en los ritmos del plan, porque el "
           "reloj no los mide igual que fuera."]
    watch = treadmill.raw(s).get("distance_m")
    if s.get("treadmill_distance_m") and watch:
        out.append(f"Distancia y ritmo corregidos con lo que marcó la cinta: {s['distance_m'] / 1000:.2f} km "
                   f"(el reloj midió {watch / 1000:.2f} km).")
    elif not s.get("treadmill_distance_m"):
        out.append("La distancia es la que estimó el reloj sin GPS útil; si apuntas la que marcó la cinta, se corrigen "
                   "también el ritmo y los parciales.")
    if s.get("distance_m") and s.get("duration_s"):
        speeds = treadmill.outdoor_speed_range(s["distance_m"] / s["duration_s"], s.get("treadmill_incline_pct"))
        if speeds:
            incline = s.get("treadmill_incline_pct")
            at = f"al {incline:g} %".replace(".", ",") if incline is not None else "suponiendo la cinta al 0 %"
            out.append(f"Ritmo equivalente fuera, en llano ({at}): entre {_pace(speeds[1])} y {_pace(speeds[0])} min/km. "
                       "Es una estimación orientativa: los estudios no coinciden en si la cinta equivale a correr fuera "
                       "al 0 % o al 1 %.")
    return out


def build_coach_json(result, session, sessions, settings):
    s = result.get("session_summary") or {}
    hist = result.get("historical_power_curve") or {}
    return {
        "about": COACH_NOTES,
        "athlete": athlete_thresholds(result, settings),
        "session": {
            "date_local": s.get("activity_date"),
            "sport": s.get("sport") or result.get("sport"),
            "treadmill": treadmill_info(s),
            "cross_training": {"type": cross_training.label(s), "note": CROSS_NOTE} if cross_training.is_cross(s) else None,
            "distance_km": _r((s.get("distance_m") or 0) / 1000, 2),
            "duration": _fmt_duration(s.get("duration_s")),
            "duration_s": _r(s.get("duration_s"), 0),
            "avg_pace_min_km": _pace_from(s.get("distance_m"), s.get("duration_s")),
            "avg_hr": _r(s.get("avg_hr"), 0),
            "max_hr": _r(s.get("max_hr"), 0),
            "avg_power_w": _r(s.get("avg_power"), 0),
            "max_power_w": _r(s.get("max_power"), 0),
            "normalized_power_w": _r(s.get("normalized_power"), 0),
            "avg_cadence_spm": _r(s.get("avg_cadence_total"), 0),
            "avg_gct_ms": _r(s.get("avg_stance_time"), 0),
            "gct_first_vs_last_quarter_ms": [s.get("stance_time_first_avg"), s.get("stance_time_last_avg")],
            "avg_vertical_oscillation_mm": _r(s.get("avg_vertical_oscillation")),
            "avg_vertical_ratio_pct": _r(s.get("avg_vertical_ratio")),
            "avg_step_length_mm": _r(s.get("avg_step_length"), 0),
            "ascent_m": s.get("total_ascent"),
            "descent_m": s.get("total_descent"),
            "aerobic_efficiency": _r(s.get("aerobic_efficiency_avg"), 2),
            "aerobic_decoupling": decoupling(result),
            "hrv_rmssd_ms_during_session": s.get("hrv_rmssd_ms"),
            "tss_estimate": s.get("tss_estimate"),
            "intensity_factor": s.get("intensity_factor"),
            "tss_method": s.get("tss_method"),
            "weather": climate.of(s),
            "trimp": s.get("trimp"),
            "rpe_1_to_10": s.get("rpe") or None,
        },
        "threshold_analysis": threshold_analysis(result, session, sessions, settings),
        "laps": extract_laps(result),
        "km_splits": km_splits(result),
        "hr_zones_threshold_hr": (result.get("hr_zones_info") or {}).get("threshold_hr"),
        "hr_zones_minutes": [{"zone": z["zone"], "min": round(z["seconds"] / 60, 1)} for z in (result.get("hr_zones") or [])],
        "power_curve": result.get("power_curve") or s.get("power_curve") or [],
        "current_power_profile": {
            "window_days": hist.get("window_days"),
            "best_curve": hist.get("best_curve"),
            "critical_power": hist.get("critical_power"),
            "session_vs_profile": hist.get("session_vs_best"),
        },
        "context": _context(s or session, sessions),
        "load_on_session_day": result.get("load_context"),
        "series_every_10s": reduced_series(result),
    }


# ---------------------------------------------------------------------------
# Explicación en lenguaje claro
# ---------------------------------------------------------------------------

def _hr_zone_words(result):
    zones, info = result.get("hr_zones") or [], result.get("hr_zones_info")
    total = sum(z["seconds"] for z in zones)
    if not total or not info:
        return None
    top = max(zones, key=lambda z: z["seconds"])
    shares = ", ".join(f"{z['seconds'] / total * 100:.0f} % en {z['zone']}" for z in zones if z["seconds"] / total >= 0.01)
    return (f"Intensidad: sobre todo {top['zone'].split(' (')[0]}. Tiempo en las 3 zonas, según tu FC de umbral "
            f"({info['threshold_hr']:.0f} lpm, {info['source']}): {shares}.")


def explain_session(result, session, sessions, settings):
    s = result.get("session_summary") or session
    th = athlete_thresholds(result, settings)
    hist = result.get("historical_power_curve") or {}
    # con menos de 2 sesiones previas en la ventana, la "CP actual" y los
    # "récords" saldrían de esta misma sesión: no los usamos
    enough_history = (hist.get("sessions_used") or 0) >= 3
    cp = (hist.get("critical_power") or {}).get("cp_w") if enough_history else None
    out = []
    cross = cross_training.label(s)

    # --- qué hiciste ---
    dist_km = (s.get("distance_m") or 0) / 1000
    pace = _pace_from(s.get("distance_m"), s.get("duration_s"))
    line = (f"Entrenamiento cruzado ({cross.lower()}): {_fmt_duration(s.get('duration_s'))}" if cross
            else f"Hiciste {dist_km:.2f} km en {_fmt_duration(s.get('duration_s'))}")
    on_treadmill = treadmill.is_treadmill(s)
    if on_treadmill:
        line += " en cinta"
    if pace and _is_running(result) and not cross:
        line += f", a un ritmo medio de {pace} min/km"
    if s.get("avg_hr"):
        line += f", con FC media de {s['avg_hr']:.0f} lpm (máx. {s.get('max_hr') or 0:.0f})"
    if s.get("avg_power") and not cross:
        line += f" y potencia media de {s['avg_power']:.0f} W"
        if s.get("normalized_power"):
            line += f" (normalizada {s['normalized_power']:.0f} W)"
    out.append(line + ".")

    zones = _hr_zone_words(result)
    if zones:
        out.append(zones)
    if on_treadmill:
        out.extend(treadmill_lines(s))
    if cross:
        out.append("Cuenta para tu carga, tus horas y tus zonas de pulso, pero no para los kilómetros, las tendencias de carrera "
                   "ni los ritmos del plan.")
        if s.get("tss_estimate") is None:
            out.append("No tiene carga porque falta el pulso, o tu FC de umbral y de reposo.")

    # --- carga de la sesión ---
    if s.get("tss_estimate") is not None:
        line = f"Carga de la sesión: {s['tss_estimate']:.0f} TSS"
        if s.get("intensity_factor"):
            line += f", factor de intensidad {s['intensity_factor']:.2f}"
        if s.get("tss_method"):
            line += f" (calculado por {s['tss_method']})"
        out.append(line + ". Como referencia, 100 TSS equivale a una hora a tu umbral.")
    if s.get("trimp") is not None:
        out.append(f"Carga por pulso (TRIMP): {s['trimp']:.0f}. Junta los minutos y lo alto que fue el pulso entre tu reposo y tu máximo.")

    # --- cómo llegabas (forma / fatiga ese día) ---
    ctx = result.get("load_context")
    if ctx:
        out.append(
            f"Cómo llegabas: forma (CTL) {ctx['ctl']:.0f}, fatiga (ATL) {ctx['atl']:.0f} "
            f"y {ctx['tss_7d']} TSS acumulados en los 7 días hasta esta sesión (incluida)."
        )
        out.extend(ctx.get("description") or [])

    if cross:   # lo que sigue compara con tus carreras
        if s.get("rpe"):
            out.append(f"Esfuerzo percibido (RPE): {s['rpe']}/10.")
        return out

    # --- potencia ---
    if cp and s.get("normalized_power") and not on_treadmill:
        out.append(
            f"Tu potencia normalizada fue el {s['normalized_power'] / cp * 100:.0f} % de tu Potencia Crítica "
            f"actual ({cp:.0f} W, calculada con tus sesiones de las semanas previas)."
        )
    if th.get("threshold_hr") and s.get("avg_hr"):
        rel = s["avg_hr"] / th["threshold_hr"] * 100
        out.append(f"Tu FC media fue el {rel:.0f} % de tu FC de umbral ({th['threshold_hr']:.0f} lpm).")

    # --- estructura: series o continuo ---
    laps = extract_laps(result)
    if len(laps) >= 3:
        paces = [l["duration_s"] / (l["distance_m"] / 1000) for l in laps if l.get("distance_m") and l["distance_m"] > 150 and l.get("duration_s")]
        if paces:
            spread = (max(paces) - min(paces)) / min(paces)
            fmt = lambda sec: f"{int(sec // 60)}:{int(round(sec % 60)):02d}"
            if spread > 0.15:
                out.append(f"Estructura: {len(laps)} vueltas con ritmos muy distintos (de {fmt(min(paces))} a {fmt(max(paces))} min/km): parece una sesión de cambios o series, no un ritmo continuo.")
            else:
                out.append(f"Estructura: {len(laps)} vueltas con un ritmo bastante parejo (entre {fmt(min(paces))} y {fmt(max(paces))} min/km).")
    vi = (s.get("normalized_power") / s["avg_power"]) if s.get("normalized_power") and s.get("avg_power") else None
    if vi and vi > 1.08:
        out.append(f"La potencia fue irregular (índice de variabilidad {vi:.2f}): hubo cambios de ritmo, cuestas o paradas.")

    out.extend(climate.explain(s))
    analysis_ = threshold_analysis(result, session, sessions, settings)
    out.extend(threshold.explain(analysis_))
    hot = bool(analysis_ and analysis_["heat_conditioned"])

    # --- desacople y fatiga ---
    dec = decoupling(result)
    if dec:
        if dec["pct"] >= threshold.DECOUPLING_LIMIT and hot:
            out.append(f"Desacople aeróbico de {dec['pct']} % (comparando {dec['based_on']}/pulso entre la 1ª y la 2ª mitad): lo esperable con ese calor.")
        elif dec["pct"] >= threshold.DECOUPLING_LIMIT:
            out.append(f"Desacople aeróbico de {dec['pct']} % (comparando {dec['based_on']}/pulso entre la 1ª y la 2ª mitad): la FC subió para el mismo esfuerzo. Pasa con calor, deshidratación, fatiga acumulada o si el ritmo era alto para tu base aeróbica actual.")
        else:
            out.append(f"Desacople aeróbico de {dec['pct']} %: tu pulso se mantuvo estable respecto al esfuerzo durante toda la sesión, buena señal de base aeróbica para esta intensidad.")
    if s.get("stance_time_drift_ms") is not None:
        d = s["stance_time_drift_ms"]
        if d > 8:
            out.append(f"El tiempo de contacto con el suelo subió {d:.0f} ms del primer al último cuarto: la técnica se resintió con la fatiga.")
        elif d <= 0:
            out.append("El tiempo de contacto con el suelo no empeoró hacia el final: mantuviste la técnica.")

    # --- comparación con sesiones parecidas ---
    sims = similar_sessions(s, sessions)
    if sims:
        pace_prev = _avg([x["duration_s"] / (x["distance_m"] / 1000) for x in sims if x.get("duration_s") and x.get("distance_m")])
        pace_me = s["duration_s"] / dist_km if s.get("duration_s") and dist_km else None
        hr_prev = _avg([x.get("avg_hr") for x in sims])
        ae_prev = _avg([x.get("aerobic_efficiency_avg") for x in sims])
        bits = []
        if pace_prev and pace_me:
            diff = pace_prev - pace_me
            bits.append(f"{abs(diff):.0f} s/km {'más rápido' if diff > 0 else 'más lento'}")
        if hr_prev and s.get("avg_hr"):
            dh = s["avg_hr"] - hr_prev
            bits.append(f"con {abs(dh):.0f} lpm {'más' if dh > 0 else 'menos'} de FC media")
        if ae_prev and s.get("aerobic_efficiency_avg"):
            de = (s["aerobic_efficiency_avg"] - ae_prev) / ae_prev * 100
            bits.append(f"eficiencia aeróbica {de:+.0f} %")
        if bits:
            out.append(f"Comparado con tus {len(sims)} sesiones parecidas{' en cinta' if on_treadmill else ''} de los últimos 60 días (distancia similar): " + ", ".join(bits) + ".")

    # --- récords en la ventana actual ---
    recs = [p for p in hist.get("session_vs_best") or []
            if enough_history and p.get("is_new_record") and p.get("previous_best_watts")]
    if recs:
        labels = {1: "1 s", 5: "5 s", 10: "10 s", 30: "30 s", 60: "1 min", 120: "2 min", 300: "5 min",
                  600: "10 min", 1200: "20 min", 1800: "30 min", 3600: "60 min", 5400: "90 min"}
        out.append("Superaste tu mejor potencia de las semanas previas en: "
                   + ", ".join(f"{labels.get(p['duration_s'], p['duration_s'])} ({p['session_watts']:.0f} W)" for p in recs) + ".")

    # --- cadencia ---
    cad = s.get("avg_cadence_total")
    if cad and _is_running(result):
        if cad < 160:
            out.append(f"Cadencia media de {cad:.0f} pasos/min: algo baja; subirla un 5 % suele reducir el impacto por zancada.")
        else:
            out.append(f"Cadencia media de {cad:.0f} pasos/min.")

    if not cp and not on_treadmill:
        out.append("Para valorar la intensidad por potencia hace falta más historial previo a esta sesión "
                   "(al menos 2 sesiones en las semanas anteriores, con esfuerzos de 2 a 20 minutos).")
    return out
