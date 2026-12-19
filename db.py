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
db.py — historial local de sesiones (SQLite, sin dependencias externas).

Guarda un RESUMEN de cada actividad analizada (no el archivo .fit completo)
para poder comparar sesiones a lo largo del tiempo: evolución de FC, potencia,
eficiencia aeróbica, cadencia/GCT, HRV y una estimación de CTL/ATL/TSB (PMC).

Todo queda en data/history.db (o en la carpeta de cada usuario, ver users.py),
en tu propio ordenador.
"""

import json
from datetime import datetime, timezone
import sqlite3

import treadmill
import users


def _db_path():
    return users.data_dir() / "history.db"  # la del usuario activo


def _connect():
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def _ensure_columns(conn):
    """Agrega columnas nuevas a una base ya existente de una versión anterior
    de Bretoira, para que no se rompa al actualizar la aplicación."""
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(sessions)")}
    new_columns = {
        "cp_estimate_w": "REAL",
        "w_prime_kj": "REAL",
        "cp_r_squared": "REAL",
        "stance_time_drift_ms": "REAL",
        "stance_time_first_avg": "REAL",
        "stance_time_last_avg": "REAL",
        "device_max_hr": "REAL",
        "device_rest_hr": "REAL",
        "device_threshold_hr": "REAL",
        "device_ftp": "REAL",
        "intensity_factor": "REAL",
        "tss_method": "TEXT",
        "decoupling_pct": "REAL",
        "hr_zone_seconds": "TEXT",  # 5 zonas por FC máxima, de versiones anteriores: ya no se usa
        "hr_seconds": "TEXT",       # {pulso: segundos}
        "sub_sport": "TEXT",
        "treadmill": "INTEGER",  # 1 / 0 = lo marcaste tú; NULL = lo que diga el reloj
        "treadmill_distance_m": "REAL",
        "treadmill_incline_pct": "REAL",
        "cross_kind": "TEXT",     # entreno cruzado indicado a mano (cross_training.py)
        "rpe": "INTEGER",         # esfuerzo percibido, 1-10 (del reloj o tuyo)
        "hrv_artifact_pct": "REAL",  # latidos mal leídos; None = HRV calculada sin quitarlos
        "trimp": "REAL",
        "device_sex": "TEXT",     # solo para el TRIMP
        "weather": "TEXT",        # WBGT y tiempo que hacía (climate.py)
        "weather_point": "TEXT",  # salida redondeada a ~10 km; {} = sin GPS
    }
    for name, coltype in new_columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE sessions ADD COLUMN {name} {coltype}")


def init_db():
    conn = _connect()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_file TEXT,
            activity_date TEXT,
            sport TEXT,
            duration_s REAL,
            distance_m REAL,
            avg_hr REAL,
            max_hr REAL,
            avg_power REAL,
            max_power REAL,
            normalized_power REAL,
            avg_cadence_total REAL,
            avg_stance_time REAL,
            avg_vertical_oscillation REAL,
            avg_vertical_ratio REAL,
            avg_step_length REAL,
            total_ascent REAL,
            total_descent REAL,
            aerobic_efficiency_avg REAL,
            hrv_rmssd_ms REAL,
            ftp_estimate_w REAL,
            cp_estimate_w REAL,
            w_prime_kj REAL,
            cp_r_squared REAL,
            tss_estimate REAL,
            power_curve_json TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        )
    """)
    _ensure_columns(conn)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    conn.commit()
    conn.close()


SESSION_FIELDS = [
    "source_file", "activity_date", "sport", "duration_s", "distance_m",
    "avg_hr", "max_hr", "avg_power", "max_power", "normalized_power",
    "avg_cadence_total", "avg_stance_time", "avg_vertical_oscillation",
    "avg_vertical_ratio", "avg_step_length", "total_ascent", "total_descent",
    "aerobic_efficiency_avg", "hrv_rmssd_ms", "ftp_estimate_w",
    "cp_estimate_w", "w_prime_kj", "cp_r_squared", "tss_estimate",
    "stance_time_drift_ms", "stance_time_first_avg", "stance_time_last_avg",
    "device_max_hr", "device_rest_hr", "device_threshold_hr", "device_ftp",
    "intensity_factor", "tss_method", "decoupling_pct", "hr_zone_seconds",
    *treadmill.MARK_FIELDS, "weather", "weather_point",
    "rpe", "trimp", "device_sex", "hrv_artifact_pct", "hr_seconds",
]

JSON_FIELDS = {"hr_zone_seconds", "hr_seconds", "weather", "weather_point"}


def _to_db(field, value):
    if field in JSON_FIELDS and value is not None and not isinstance(value, str):
        return json.dumps(value)
    return value


def find_session(source_file, activity_date):
    """Id de la sesión ya guardada con ese archivo y fecha, o None."""
    conn = _connect()
    row = conn.execute(
        "SELECT id FROM sessions WHERE source_file = ? AND activity_date IS ?",
        (source_file, activity_date),
    ).fetchone()
    conn.close()
    return row["id"] if row else None


SAME_START_SECONDS = 120   # misma actividad: empezó con menos de 2 min de diferencia…
SAME_DISTANCE_RATIO = 0.02  # …y la distancia difiere menos de un 2 %


def _start(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def is_same_activity(a: dict, b: dict) -> bool:
    """¿Son la misma actividad aunque tengan otro archivo / número de Garmin?
    (p. ej. la misma carrera sincronizada en dos cuentas de Garmin)."""
    a, b = treadmill.raw(a), treadmill.raw(b)  # con la distancia del reloj, no la corregida
    sa, sb = _start(a.get("activity_date")), _start(b.get("activity_date"))
    if sa is None or sb is None or abs((sa - sb).total_seconds()) > SAME_START_SECONDS:
        return False
    da, db_ = a.get("distance_m") or 0, b.get("distance_m") or 0
    if da > 100 and db_ > 100:
        return abs(da - db_) / max(da, db_) <= SAME_DISTANCE_RATIO
    ta, tb = a.get("duration_s") or 0, b.get("duration_s") or 0
    return ta > 0 and tb > 0 and abs(ta - tb) / max(ta, tb) <= SAME_DISTANCE_RATIO


def find_similar_session(summary: dict):
    """Id de una sesión guardada que sea la misma actividad (o None)."""
    for s in list_sessions():
        if is_same_activity(summary, s):
            return s["id"]
    return None


def save_session(summary: dict) -> int:
    """Guarda la sesión. Si ya estaba (mismo archivo y fecha, o la misma
    actividad con otro número de Garmin) no la duplica: devuelve el id existente."""
    summary = treadmill.raw(summary)  # se guarda siempre lo que midió el reloj
    existing = find_session(summary.get("source_file"), summary.get("activity_date"))
    if existing is None:
        existing = find_similar_session(summary)
    if existing is not None:
        return existing
    conn = _connect()
    _ensure_columns(conn)
    params = {field: _to_db(field, summary.get(field)) for field in SESSION_FIELDS}
    params["power_curve_json"] = json.dumps(summary.get("power_curve") or [])

    columns = SESSION_FIELDS + ["power_curve_json"]
    placeholders = ", ".join(f":{c}" for c in columns)
    cur = conn.execute(
        f"INSERT INTO sessions ({', '.join(columns)}) VALUES ({placeholders})",
        params,
    )
    conn.commit()
    new_id = cur.lastrowid
    conn.close()
    return new_id


def list_sessions():
    """Sesiones por fecha, con los ajustes de cinta ya aplicados (treadmill.py)."""
    conn = _connect()
    rows = conn.execute(
        "SELECT * FROM sessions ORDER BY COALESCE(activity_date, created_at) ASC"
    ).fetchall()
    conn.close()
    result = []
    for row in rows:
        d = dict(row)
        try:
            d["power_curve"] = json.loads(d.pop("power_curve_json") or "[]")
        except Exception:
            d["power_curve"] = []
        for field in JSON_FIELDS:
            try:
                d[field] = json.loads(d[field]) if d.get(field) else None
            except ValueError:
                d[field] = None
        result.append(treadmill.apply(d))
    return result


def update_session(session_id: int, values: dict):
    """Actualiza algunos campos de una sesión guardada (solo campos conocidos)."""
    values = {k: _to_db(k, v) for k, v in values.items() if k in SESSION_FIELDS}
    if not values:
        return
    conn = _connect()
    _ensure_columns(conn)
    sets = ", ".join(f"{k} = :{k}" for k in values)
    conn.execute(f"UPDATE sessions SET {sets} WHERE id = :_id", {**values, "_id": session_id})
    conn.commit()
    conn.close()


def delete_duplicate_sessions(has_original=None):
    """Borra las sesiones repetidas: mismo archivo y fecha, o la misma
    actividad con otro número de Garmin (misma hora de inicio ±2 min y misma
    distancia ±2 %). De cada grupo se queda la que tiene el archivo original
    disponible (si se pasa 'has_original') y más datos; a igualdad, la más
    antigua. Antes copia la base a data/history_backup_antes_duplicados.db.
    Devuelve las sesiones borradas, cada una con el id de la que se queda."""
    sessions = list_sessions()

    def score(s):
        filled = sum(1 for k in SESSION_FIELDS if s.get(k) not in (None, "", []))
        return (1 if has_original and has_original(s) else 0, filled, -s["id"])

    groups, seen = [], set()
    for s in sessions:
        if s["id"] in seen:
            continue
        group = [s] + [o for o in sessions if o["id"] not in seen and o["id"] != s["id"] and
                       ((o.get("source_file") == s.get("source_file") and o.get("activity_date") == s.get("activity_date"))
                        or is_same_activity(s, o))]
        seen.update(g["id"] for g in group)
        if len(group) > 1:
            groups.append(group)

    removed = []
    for group in groups:
        keep = max(group, key=score)
        removed += [{"id": g["id"], "source_file": g.get("source_file"), "activity_date": g.get("activity_date"),
                     "kept_id": keep["id"], "kept_file": keep.get("source_file")} for g in group if g["id"] != keep["id"]]
    if removed:
        conn = _connect()
        backup = sqlite3.connect(_db_path().parent / "history_backup_antes_duplicados.db")
        conn.backup(backup)
        backup.close()
        conn.executemany("DELETE FROM sessions WHERE id = ?", [(r["id"],) for r in removed])
        conn.commit()
        conn.close()
    return removed


def delete_session(session_id: int):
    conn = _connect()
    conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
    conn.commit()
    conn.close()


def get_settings() -> dict:
    conn = _connect()
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    conn.close()
    return {row["key"]: row["value"] for row in rows}


def save_settings(values: dict):
    conn = _connect()
    for k, v in values.items():
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (k, "" if v is None else str(v)),
        )
    conn.commit()
    conn.close()
