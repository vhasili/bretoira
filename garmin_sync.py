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
garmin_sync.py — trae tus actividades (Garmin Connect o intervals.icu) al historial de Bretoira.

Cada usuario elige la marca de su reloj (watches.py): las de Garmin salen de
Garmin Connect con su clave API personal (solo lectura) y las demás, de
intervals.icu.

Dos usos:
  1. Sincronización automática: al abrir Bretoira y cada SYNC_INTERVAL_S,
     baja las CARRERAS de los últimos HISTORY_DAYS días (6 meses) que falten.
  2. "Buscar actividades que faltan": recorre TODO tu historial, devuelve las que
     no están en Bretoira y bajas las que elijas.

Cada actividad nueva se procesa de la más vieja a la más nueva (así la curva de
potencia y la CP de cada sesión se calculan con las anteriores): se baja el
original (.zip con el .fit) a data/garmin_fit/, se analiza y se guarda.
"""

import datetime
import io
import re
import threading
import time

import cross_training
import db
import garmin_personal_api
import intervals_client
import session_tools
import users
import watches

HISTORY_DAYS = 183  # 6 meses: lo que mira la sincronización y la búsqueda de faltantes
SYNC_DAYS = HISTORY_DAYS
SYNC_INTERVAL_S = 3600
PAGE_SIZE = 100
MAX_PAGES = 100  # tope de seguridad: 10.000 actividades

_states = {}  # id de usuario -> {"lock", "status"}: cada uno sincroniza por su lado
_states_lock = threading.Lock()


def _state():
    with _states_lock:
        return _states.setdefault(users.current(), {
            "lock": threading.Lock(),
            "status": {
                "running": False,
                "last_run": None,       # ISO de la última pasada terminada
                "last_error": None,
                "imported": [],         # [{activity_id, name, date}] de la última pasada
                "message": "Todavía no se sincronizó.",
                "progress": None,       # {"done": n, "total": m} mientras baja
                "note": None,           # aviso que no es un error
            },
        })


class SyncError(Exception):
    pass


# ---------------------------------------------------------------------------
# Conexión disponible
# ---------------------------------------------------------------------------

SOURCE_NAMES = {"api_key": "Garmin", "intervals": "intervals.icu"}


def connection():
    """De dónde salen las carreras del usuario activo, según su reloj:
    'api_key' (Garmin), 'intervals' (las demás marcas) o None si falta la clave."""
    if watches.info()["source"] == "garmin":
        return "api_key" if garmin_personal_api.is_configured() else None
    return "intervals" if intervals_client.status()["configured"] else None


def _list_page(start, limit, start_date=None, end_date=None):
    params = {"start": start, "limit": limit}
    if start_date:
        params.update(startDate=start_date, endDate=end_date or datetime.date.today().isoformat())
    resp = garmin_personal_api._get("/activitylist-service/activities/search/activities", params=params)
    if not resp.ok:
        raise SyncError(f"Garmin respondió {resp.status_code} al listar las actividades.")
    return resp.json() or []


def _download(activity_id):
    if str(activity_id).startswith(intervals_client.ID_PREFIX):
        return intervals_client.download_original(activity_id)
    return garmin_personal_api.download_original(activity_id)


def list_all(start_date=None):
    """Todas las actividades de tu cuenta (desde start_date si se indica), como
    filas {activity_id, name, type, start_local, distance_m, duration_s}."""
    conn = connection()
    if conn is None:
        raise SyncError("Primero conecta la cuenta de tu reloj.")
    if conn == "intervals":
        return intervals_client.list_activities(start_date)
    out = []
    for page_n in range(MAX_PAGES):
        page = _list_page(page_n * PAGE_SIZE, PAGE_SIZE, start_date)
        out.extend(_row(a) for a in page)
        if len(page) < PAGE_SIZE:
            break
    return out


# ---------------------------------------------------------------------------
# Qué falta
# ---------------------------------------------------------------------------

def is_running_activity(type_key):
    """Garmin: running, trail_running, virtual_run… intervals.icu: Run, TrailRun, VirtualRun."""
    t = (type_key or "").lower()
    return "running" in t or t in ("virtual_run", "ultra_run", "run", "trailrun", "virtualrun")


def is_training(a):
    """Lo que se baja solo: carreras y entrenamiento cruzado de interior."""
    return is_running_activity(a["type"]) or cross_training.is_sync_type(a["type"], a.get("trainer"))


def _activity_id_from_source(source_file):
    m = re.match(r"^(icu_i?\d+|\d+)", source_file or "")
    return m.group(1) if m else None


def saved_activity_ids():
    return {
        aid for aid in (_activity_id_from_source(s.get("source_file")) for s in db.list_sessions())
        if aid is not None
    }


def _row(a):
    return {
        "activity_id": str(a.get("activityId")),
        "name": a.get("activityName"),
        "type": (a.get("activityType") or {}).get("typeKey"),
        "start_local": a.get("startTimeLocal"),
        "distance_m": a.get("distance"),
        "duration_s": a.get("duration"),
    }


def history_start(days=HISTORY_DAYS):
    """Fecha (YYYY-MM-DD) desde la que se busca: hoy menos 6 meses."""
    return (datetime.date.today() - datetime.timedelta(days=days)).isoformat()


def find_missing(only_running=True, start_date=None):
    """Actividades de tu cuenta que no están en el historial de Bretoira, de la
    más reciente a la más vieja. También cuenta cuántas hay en total."""
    listed = list_all(start_date)
    all_acts = [a for a in listed if not a.get("unavailable")]
    saved = saved_activity_ids()
    candidates = [a for a in all_acts
                  if not only_running or is_training(a)]
    saved_sessions = db.list_sessions()

    def already_saved(a):
        if a["activity_id"] in saved:
            return True
        # misma actividad guardada con otro número (p. ej. de otra cuenta de Garmin)
        start = (a["start_local"] or "").replace(" ", "T")
        probe = {"distance_m": a["distance_m"], "duration_s": a["duration_s"]}
        for s in saved_sessions:
            local = (s.get("activity_date") or "")[:19]  # hora local sin huso
            if local and start and db.is_same_activity({**probe, "activity_date": start + "+00:00"},
                                                       {**s, "activity_date": local + "+00:00"}):
                return True
        return False

    missing = [a for a in candidates if not already_saved(a)]
    return {
        "source_name": SOURCE_NAMES[connection()],
        "total": len(all_acts),
        "unavailable": len(listed) - len(all_acts),  # recibidas de Strava
        "considered": len(candidates),
        "already_saved": len(candidates) - len(missing),
        "missing": missing,
    }


# ---------------------------------------------------------------------------
# Bajar y guardar
# ---------------------------------------------------------------------------

def _import(activities, parse_upload):
    """Baja, analiza y guarda una lista de actividades (filas de _row)."""
    _status = _state()["status"]
    fit_dir = users.data_dir() / "garmin_fit"
    pending = sorted(activities, key=lambda a: a.get("start_local") or "")
    fit_dir.mkdir(parents=True, exist_ok=True)
    errors = []
    _status["progress"] = {"done": 0, "total": len(pending)}
    for i, a in enumerate(pending, 1):
        aid = a["activity_id"]
        _status["message"] = f"Bajando {i} de {len(pending)}: {a.get('name') or aid}…"
        try:
            data, name = _download(aid)
            if str(aid).startswith(intervals_client.ID_PREFIX):
                session_tools.store_original(data, name)
            else:
                (fit_dir / name).write_bytes(data)
            result = parse_upload(io.BytesIO(data), name)
            db.save_session(result["session_summary"])
            _status["imported"].append({
                "activity_id": aid,
                "name": a.get("name"),
                "date": (a.get("start_local") or "")[:16],
            })
        except Exception as e:
            errors.append(f"{a.get('name') or aid}: {e}")
        _status["progress"] = {"done": i, "total": len(pending)}
        time.sleep(1)  # no saturar el servicio
    return errors


def _run(job, *args):
    """Ejecuta un trabajo de sincronización con el estado y el candado comunes."""
    _status, _lock = _state()["status"], _state()["lock"]
    if not _lock.acquire(blocking=False):
        return status()  # ya hay otra pasada en curso
    try:
        _status.update(running=True, last_error=None, imported=[], progress=None, note=None)
        errors = job(*args)
        n = len(_status["imported"])
        _status["message"] = (
            f"{n} actividad{'es' if n != 1 else ''} nueva{'s' if n != 1 else ''} guardada{'s' if n != 1 else ''} en tu historial."
            if n else "Tu historial ya está al día."
        )
        if errors:
            _status["last_error"] = "No se pudieron importar: " + " | ".join(errors)
    except Exception as e:
        _status["last_error"] = str(e)
        _status["message"] = "No se pudo sincronizar."
    finally:
        _status["running"] = False
        _status["progress"] = None
        _status["last_run"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        _lock.release()
    return status()


def _auto_job(parse_upload, days):
    st = _state()["status"]
    st["message"] = "Buscando entrenamientos nuevos…"
    start = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
    found = find_missing(only_running=True, start_date=start)
    if found["unavailable"] and not found["total"]:
        st["note"] = ("Tus actividades llegaron a intervals.icu desde Strava y Strava no permite "
                      "descargarlas: conecta tu reloj directamente con intervals.icu.")
    return _import(found["missing"], parse_upload)


def _selected_job(parse_upload, activity_ids):
    _state()["status"]["message"] = "Preparando la descarga…"
    wanted = {str(x) for x in activity_ids}
    rows = [a for a in list_all() if a["activity_id"] in wanted and not a.get("unavailable")]
    rows = [r for r in rows if r["activity_id"] not in saved_activity_ids()]
    return _import(rows, parse_upload)


def sync(parse_upload, days=SYNC_DAYS):
    """Pasada automática: carreras y entrenamiento cruzado de los últimos 'days' días que falten."""
    if connection() is None:
        return status()
    return _run(_auto_job, parse_upload, days)


def import_selected_in_background(parse_upload, activity_ids):
    users.start_thread(_run, _selected_job, parse_upload, activity_ids)


def sync_in_background(parse_upload):
    users.start_thread(sync, parse_upload)


def start_background(parse_upload, after=None):
    """Sincroniza a todos los usuarios al arrancar y después cada SYNC_INTERVAL_S."""
    def loop():
        while True:
            for user in users.list_users():
                try:
                    with users.use(user["id"]):
                        db.init_db()
                        sync(parse_upload)
                        if after:
                            after()
                except Exception:
                    pass  # el fallo de uno no deja sin sincronizar a los demás
            time.sleep(SYNC_INTERVAL_S)

    threading.Thread(target=loop, daemon=True, name="garmin-sync").start()


def status():
    _status, conn = _state()["status"], connection()
    return {**_status, "imported": list(_status["imported"]), "configured": conn is not None, "source_name": SOURCE_NAMES.get(conn)}
