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
snapshot.py — copia de todo lo que muestra Bretoira, para la app de Android.

La app enseña la misma página que el ordenador, pero en vez de preguntarle al
servidor lee las respuestas guardadas en el teléfono. Aquí se preparan: se
piden una a una al propio Bretoira, se comprimen y se guardan por su huella
(sha256) en <datos del usuario>/movil/, de modo que el teléfono solo baja las
que han cambiado.

Analizar una sesión tarda unos segundos, así que cada análisis se reutiliza
mientras no cambien el programa, tu configuración ni las sesiones anteriores
(de las que depende).
"""

import gzip
import hashlib
import json
import re
import threading
import time
from pathlib import Path

import analysis
import db
import users

FORMAT = 1  # sube si la app instalada dejara de entender los datos
PAGES = [
    "/api/sessions", "/api/pmc", "/api/critical-power", "/api/hrv-trend", "/api/load",
    "/api/load/recompute", "/api/settings", "/api/watch", "/api/garmin/status", "/api/garmin/sync",
    "/api/intervals/status", "/api/plan", "/api/plan/imported",
]
RETRY_S = 24 * 3600  # una sesión sin archivo original se vuelve a intentar al día siguiente

_states = {}
_lock = threading.Lock()
_CODE = None


def _code_version():
    """Huella del programa: si se actualiza, se rehacen los análisis."""
    global _CODE
    if _CODE is None:
        h = hashlib.sha256()
        for name in ("analysis.py", "ai_prompt.py", "app.py", "session_tools.py", "snapshot.py", "treadmill.py", "cross_training.py",
                     "climate.py", "threshold.py"):
            h.update((Path(__file__).parent / name).read_bytes())
        _CODE = h.hexdigest()
    return _CODE


def _dir():
    return users.data_dir() / "movil"


def _state():
    with _lock:
        return _states.setdefault(users.current(), {"running": False, "done": 0, "total": 0, "error": None})


def _read_index():
    try:
        return json.loads((_dir() / "indice.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _store(data):
    """Guarda una respuesta comprimida. Devuelve {"hash", "size"}."""
    packed = gzip.compress(data, 6, mtime=0)
    digest = hashlib.sha256(packed).hexdigest()
    path = _dir() / f"{digest}.gz"
    if not path.exists():
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(packed)
        tmp.replace(path)
    return {"hash": digest, "size": len(packed)}


def _slim(result):
    """Quita del análisis lo que el teléfono no necesita: los mensajes «record»,
    que son casi todo el peso y ya están en record_series."""
    result["messages"] = [m for m in result.get("messages") or [] if m.get("message_type") != "record"]
    return result


def _session_key(session, sessions, settings):
    """De qué depende el análisis de una sesión."""
    me = analysis._parse_date(session.get("activity_date"))
    before = [s for s in sessions
              if s is session or me is None or ((d := analysis._parse_date(s.get("activity_date"))) and d <= me)]
    own = {k: settings.get(k) for k in ("ftp", "max_hr", "rest_hr", "power_window_days", "threshold_pace", "threshold_hr", "sex")}
    raw = json.dumps([_code_version(), own, session["id"], before], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def _prepare(app, header):
    user_id, st = users.current(), _state()
    client = app.test_client()

    def ask(path):
        resp = client.get(path, headers={header: user_id})
        users.activate(user_id)  # la petición de prueba deja el hilo sin usuario
        return resp

    try:
        _dir().mkdir(parents=True, exist_ok=True)
        old = _read_index()
        sessions, settings = db.list_sessions(), db.get_settings()
        items, keys = {}, {}
        st.update(total=len(PAGES) + len(sessions))
        for path in PAGES:
            resp = ask(path)
            if resp.status_code != 200:
                raise RuntimeError(f"{path} respondió {resp.status_code}")
            data = resp.data
            if path == "/api/intervals/status":  # puede llevar el nombre de otro usuario
                data = json.dumps({**resp.get_json(), "shared_with": None}, ensure_ascii=False).encode()
            items[path] = _store(data)
            st["done"] += 1
        for s in reversed(sessions):  # primero las más recientes
            path = f"/api/sessions/{s['id']}/analysis"
            key = _session_key(s, sessions, settings)
            known = (old.get("keys") or {}).get(path)
            if known and known["key"] == key and (
                    (known["item"] and (_dir() / f"{known['item']['hash']}.gz").exists())
                    or (not known["item"] and time.time() - known["at"] < RETRY_S)):
                keys[path] = known
            else:
                resp = ask(path)
                item = None
                if resp.status_code == 200:
                    item = _store(json.dumps(_slim(resp.get_json()), ensure_ascii=False,
                                             separators=(",", ":")).encode())
                keys[path] = {"key": key, "item": item, "at": time.time()}
            if keys[path]["item"]:
                items[path] = keys[path]["item"]
            st["done"] += 1
        index = {"format": FORMAT, "generated": time.strftime("%Y-%m-%dT%H:%M:%S"), "items": items, "keys": keys}
        tmp = _dir() / "indice.tmp"
        tmp.write_text(json.dumps(index), encoding="utf-8")
        tmp.replace(_dir() / "indice.json")
        # se conservan también los de la copia anterior, por si un teléfono la está bajando
        keep = {i["hash"] for i in items.values()} | {i["hash"] for i in (old.get("items") or {}).values()}
        for f in _dir().glob("*.gz"):
            if f.stem not in keep:
                f.unlink(missing_ok=True)
        st["error"] = None
    except Exception as e:
        st["error"] = f"No se pudo preparar la copia para el móvil: {e}"
    finally:
        st["running"] = False


def start(app, header):
    """Empieza a preparar la copia del usuario activo (si no se está haciendo)."""
    st = _state()
    with _lock:
        if st["running"]:
            return
        st.update(running=True, done=0, total=0, error=None)
    users.start_thread(_prepare, app, header)


def running():
    return _state()["running"]


def status():
    st = dict(_state())
    if not st["running"] and not st["error"]:
        index = _read_index()
        st.update(format=FORMAT, generated=index.get("generated"), items=index.get("items"))
    return st


def file_path(digest):
    """Ruta de un archivo de la copia, o None si no existe."""
    if not re.fullmatch(r"[0-9a-f]{64}", digest or ""):
        return None
    path = _dir() / f"{digest}.gz"
    return path if path.exists() else None
