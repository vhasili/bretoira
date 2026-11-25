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
garmin_sync.py — traer actividades de Garmin Connect al historial de Bretoira.

Funciona con cualquiera de las dos conexiones:
  * clave API personal (garmin_personal_api.py) — la recomendada,
  * correo y contraseña (garmin_client.py).

Dos usos:
  1. Sincronización automática: al abrir Bretoira y cada SYNC_INTERVAL_S,
     baja las CARRERAS de los últimos HISTORY_DAYS días (6 meses) que falten.
  2. "Buscar actividades que faltan": recorre TODO tu historial de Garmin
     (lo mismo que ves en connect.garmin.com/app/activity), devuelve las que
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
from pathlib import Path

import db
import garmin_client
import garmin_personal_api

FIT_DIR = Path(__file__).parent / "data" / "garmin_fit"
HISTORY_DAYS = 183  # 6 meses: lo que mira la sincronización y la búsqueda de faltantes
SYNC_DAYS = HISTORY_DAYS
SYNC_INTERVAL_S = 3600
PAGE_SIZE = 100
MAX_PAGES = 100  # tope de seguridad: 10.000 actividades

_lock = threading.Lock()
_status = {
    "running": False,
    "last_run": None,       # ISO de la última pasada terminada
    "last_error": None,
    "imported": [],         # [{activity_id, name, date}] de la última pasada
    "message": "Todavía no se sincronizó.",
    "progress": None,       # {"done": n, "total": m} mientras baja
}


class SyncError(Exception):
    pass


# ---------------------------------------------------------------------------
# Conexión disponible
# ---------------------------------------------------------------------------

def connection():
    """'api_key', 'password' o None."""
    if garmin_personal_api.is_configured():
        return "api_key"
    if garmin_client.status()["connected"]:
        return "password"
    return None


def _list_page(start, limit, start_date=None, end_date=None):
    conn = connection()
    if conn == "api_key":
        params = {"start": start, "limit": limit}
        if start_date:
            params.update(startDate=start_date, endDate=end_date or datetime.date.today().isoformat())
        resp = garmin_personal_api._get("/activitylist-service/activities/search/activities", params=params)
        if not resp.ok:
            raise SyncError(f"Garmin respondió {resp.status_code} al listar las actividades.")
        return resp.json() or []
    if conn == "password":
        page = garmin_client.list_activities(start, limit)
        if start_date:  # este método no filtra por fecha: cortamos aquí
            page = [a for a in page if (a.get("startTimeLocal") or "")[:10] >= start_date]
        return page
    raise SyncError("No hay ninguna conexión con Garmin (guarda tu clave API o conecta tu cuenta).")


def _download(activity_id):
    if connection() == "api_key":
        return garmin_personal_api.download_original(activity_id)
    data = garmin_client.download_original(activity_id)
    return data, f"{activity_id}.zip"


def list_all(start_date=None):
    """Todas las actividades de tu cuenta (desde start_date si se indica)."""
    out = []
    for page_n in range(MAX_PAGES):
        page = _list_page(page_n * PAGE_SIZE, PAGE_SIZE, start_date)
        out.extend(page)
        if len(page) < PAGE_SIZE:
            break
    return out


# ---------------------------------------------------------------------------
# Qué falta
# ---------------------------------------------------------------------------

def is_running_activity(type_key):
    """running, trail_running, treadmill_running, track_running, virtual_run…"""
    t = (type_key or "").lower()
    return "running" in t or t in ("virtual_run", "ultra_run")


def _activity_id_from_source(source_file):
    m = re.match(r"^(\d+)", source_file or "")
    return int(m.group(1)) if m else None


def saved_activity_ids():
    return {
        aid for aid in (_activity_id_from_source(s.get("source_file")) for s in db.list_sessions())
        if aid is not None
    }


def _row(a):
    return {
        "activity_id": a.get("activityId"),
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
    """Actividades de Garmin que no están en el historial de Bretoira, de la
    más reciente a la más vieja. También cuenta cuántas hay en total."""
    all_acts = list_all(start_date)
    saved = saved_activity_ids()
    candidates = [a for a in all_acts
                  if not only_running or is_running_activity((a.get("activityType") or {}).get("typeKey"))]
    saved_sessions = db.list_sessions()

    def already_saved(a):
        if a.get("activityId") in saved:
            return True
        # misma actividad guardada con otro número (p. ej. de otra cuenta de Garmin)
        start = (a.get("startTimeLocal") or "").replace(" ", "T")
        probe = {"distance_m": a.get("distance"), "duration_s": a.get("duration")}
        for s in saved_sessions:
            local = (s.get("activity_date") or "")[:19]  # hora local sin huso
            if local and start and db.is_same_activity({**probe, "activity_date": start + "+00:00"},
                                                       {**s, "activity_date": local + "+00:00"}):
                return True
        return False

    missing = [_row(a) for a in candidates if not already_saved(a)]
    return {
        "connection": connection(),
        "total_in_garmin": len(all_acts),
        "considered": len(candidates),
        "already_saved": len(candidates) - len(missing),
        "missing": missing,
    }


# ---------------------------------------------------------------------------
# Bajar y guardar
# ---------------------------------------------------------------------------

def _import(activities, parse_upload):
    """Baja, analiza y guarda una lista de actividades (filas de _row)."""
    pending = sorted(activities, key=lambda a: a.get("start_local") or "")
    FIT_DIR.mkdir(parents=True, exist_ok=True)
    errors = []
    _status["progress"] = {"done": 0, "total": len(pending)}
    for i, a in enumerate(pending, 1):
        aid = a["activity_id"]
        _status["message"] = f"Bajando {i} de {len(pending)}: {a.get('name') or aid}…"
        try:
            data, name = _download(aid)
            (FIT_DIR / name).write_bytes(data)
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
        time.sleep(1)  # no saturar a Garmin
    return errors


def _run(job, *args):
    """Ejecuta un trabajo de sincronización con el estado y el candado comunes."""
    if not _lock.acquire(blocking=False):
        return status()  # ya hay otra pasada en curso
    try:
        _status.update(running=True, last_error=None, imported=[], progress=None)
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
        _status["message"] = "No se pudo sincronizar con Garmin."
    finally:
        _status["running"] = False
        _status["progress"] = None
        _status["last_run"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        _lock.release()
    return status()


def _auto_job(parse_upload, days):
    _status["message"] = "Buscando carreras nuevas en Garmin…"
    start = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
    return _import(find_missing(only_running=True, start_date=start)["missing"], parse_upload)


def _selected_job(parse_upload, activity_ids):
    _status["message"] = "Preparando la descarga…"
    wanted = {int(x) for x in activity_ids}
    rows = [_row(a) for a in list_all() if a.get("activityId") in wanted]
    rows = [r for r in rows if r["activity_id"] not in saved_activity_ids()]
    return _import(rows, parse_upload)


def sync(parse_upload, days=SYNC_DAYS):
    """Pasada automática: carreras de los últimos 'days' días que falten."""
    if connection() is None:
        return status()
    return _run(_auto_job, parse_upload, days)


def import_selected_in_background(parse_upload, activity_ids):
    threading.Thread(target=_run, args=(_selected_job, parse_upload, activity_ids), daemon=True).start()


def sync_in_background(parse_upload):
    threading.Thread(target=sync, args=(parse_upload,), daemon=True).start()


def start_background(parse_upload):
    """Sincroniza al arrancar y después cada SYNC_INTERVAL_S."""
    def loop():
        while True:
            try:
                sync(parse_upload)
            except Exception:
                pass
            time.sleep(SYNC_INTERVAL_S)

    threading.Thread(target=loop, daemon=True, name="garmin-sync").start()


def status():
    return {**_status, "imported": list(_status["imported"]), "configured": connection() is not None}
