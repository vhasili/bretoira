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
Bretoira - servidor local
========================================
Aplicacion web que corre en tu propio ordenador (nada se sube a internet).
Permite abrir un archivo .fit, verlo en tablas, en un mapa y en un grafico,
y descargarlo como CSV o JSON completo.

No necesitas saber programar para usarla: ejecuta "iniciar.bat" (ver README.md).
"""

import base64
import datetime
import io
import json
import os
import re
import threading
import time
import webbrowser
import zipfile
from pathlib import Path

from flask import Flask, jsonify, render_template, request

import analysis
import db
import garmin_client
import garmin_personal_api
import garmin_sync
import session_tools
import training_plan
import ai_prompt
import plan_exchange
import intervals_client

try:
    from fitparse import FitFile
except ImportError:
    raise SystemExit(
        "Falta la libreria 'fitparse'. Instálala con:\n"
        "    python -m pip install fitparse\n"
        "(si usaste iniciar.bat esto deberia haberse instalado solo)"
    )

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024  # 200 MB por archivo, de sobra para un .fit

db.init_db()

SEMICIRCLE_TO_DEGREES = 180.0 / (2 ** 31)


def _detect_utc_offset(messages):
    """Diferencia horaria del reloj al grabar la actividad.

    fitparse devuelve los 'timestamp' en UTC (sin zona horaria), pero el
    mensaje 'activity' trae además 'local_timestamp' (hora local del reloj).
    La resta de ambos es el huso horario real de esa actividad (incluye el
    horario de verano). Si el archivo no lo trae, devuelve None y se usa la
    zona horaria de este ordenador.
    """
    for message in messages:
        if message.name != "activity":
            continue
        utc = message.get_value("timestamp")
        local = message.get_value("local_timestamp")
        if isinstance(utc, datetime.datetime) and isinstance(local, datetime.datetime):
            offset = local - utc
            # redondeamos a 15 min (los husos reales son múltiplos de 15 min)
            minutes = round(offset.total_seconds() / 60 / 15) * 15
            if abs(minutes) <= 14 * 60:
                return datetime.timedelta(minutes=minutes)
    return None


def _to_local(dt, utc_offset):
    """Convierte un datetime UTC sin zona (como lo da fitparse) a hora local
    CON zona horaria explícita, p. ej. 2026-01-01T09:00:00+01:00."""
    utc_dt = dt.replace(tzinfo=datetime.timezone.utc)
    if utc_offset is not None:
        return utc_dt.astimezone(datetime.timezone(utc_offset))
    return utc_dt.astimezone()  # zona horaria de este ordenador


def _serialize_value(value, utc_offset=None, field_name=None):
    """Convierte valores que json no sabe serializar (fecha, bytes, tuplas...)."""
    if isinstance(value, datetime.datetime):
        if value.tzinfo is not None:
            return value.isoformat()
        if field_name == "local_timestamp":
            # ya es hora local del reloj: solo le agregamos el huso horario
            if utc_offset is not None:
                return value.replace(tzinfo=datetime.timezone(utc_offset)).isoformat()
            return value.isoformat()
        return _to_local(value, utc_offset).isoformat()
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, bytes):
        try:
            return base64.b64encode(value).decode("ascii")
        except Exception:
            return str(value)
    if isinstance(value, (tuple, list)):
        return [_serialize_value(v, utc_offset, field_name) for v in value]
    if isinstance(value, dict):
        return {k: _serialize_value(v, utc_offset, k) for k, v in value.items()}
    return value


def _power_window_days(settings):
    """Días de la ventana móvil para la curva de potencia (configurable)."""
    days = analysis._to_float(settings.get("power_window_days"))
    if days and days >= 1:
        return int(days)
    return analysis.DEFAULT_POWER_WINDOW_DAYS


def parse_fit(file_stream, filename):
    """Parsea un .fit completo y devuelve un dict listo para json.dumps.

    Incluye TODOS los tipos de mensaje del archivo (no solo 'record'), con
    valor, unidad y valor crudo de cada campo, para no perder informacion.
    Ademas arma 'record_series': una lista plana de los mensajes 'record'
    (con lat/long ya convertidos a grados) lista para graficar y mapear.
    """
    fitfile = FitFile(file_stream)
    fitfile.parse()
    fit_messages = list(fitfile.get_messages())
    utc_offset = _detect_utc_offset(fit_messages)

    messages_out = []
    type_counts = {}
    record_series = []

    for message in fit_messages:
        msg_dict = {
            "message_type": message.name,
            "mesg_num": message.mesg_num,
            "fields": {},
        }
        flat = {}

        for data in message:
            value = _serialize_value(data.value, utc_offset, data.name)
            field_info = {"value": value}

            if data.raw_value != data.value:
                field_info["raw_value"] = _serialize_value(data.raw_value, utc_offset, data.name)
            if data.units:
                field_info["units"] = data.units

            # Las coordenadas GPS en FIT vienen en "semicircles"; las convertimos
            # a grados decimales (lo que entiende cualquier mapa) sin descartar el valor original.
            if data.units == "semicircles" and isinstance(data.value, (int, float)):
                degrees = data.value * SEMICIRCLE_TO_DEGREES
                field_info["value_degrees"] = degrees
                flat[f"{data.name}_degrees"] = degrees

            if data.name in msg_dict["fields"]:
                existing = msg_dict["fields"][data.name]
                if isinstance(existing, list):
                    existing.append(field_info)
                else:
                    msg_dict["fields"][data.name] = [existing, field_info]
            else:
                msg_dict["fields"][data.name] = field_info

            flat[data.name] = value

        messages_out.append(msg_dict)
        type_counts[message.name] = type_counts.get(message.name, 0) + 1

        if message.name == "record":
            record_series.append(flat)

    # --- métricas derivadas de la sesión (cadencia corregida, eficiencia
    #     aeróbica, curva de potencia, HRV, zonas) ---
    sport = analysis.detect_sport(messages_out)
    record_series = analysis.enrich_record_series(record_series, sport)
    power_curve = analysis.compute_power_curve(record_series)
    np_value = analysis.compute_normalized_power(record_series)
    hrv_rmssd = analysis.compute_hrv_rmssd(messages_out)

    settings = db.get_settings()
    max_hr_setting = analysis._to_float(settings.get("max_hr"))
    ftp_setting = analysis._to_float(settings.get("ftp"))

    session_summary = analysis.build_session_summary(
        messages_out, record_series, filename, sport, power_curve, np_value, hrv_rmssd
    )
    # Carga (TSS) e intensidad (IF): con tus umbrales o, si no los cargaste,
    # con los que guarda el reloj en el propio archivo.
    load = analysis.compute_load(session_summary, settings)
    session_summary["tss_estimate"] = load["tss"]
    session_summary["intensity_factor"] = load["intensity_factor"]
    session_summary["tss_method"] = load["tss_method"]

    # Zonas: FC máxima / FTP de tu configuración; si no, los del reloj; y solo
    # en último caso los de esta sesión (FC máx.) o la estimación (FTP).
    hr_zones = analysis.build_hr_zones(
        record_series,
        max_hr_setting or session_summary.get("device_max_hr") or session_summary.get("max_hr"),
    )
    power_zones = analysis.build_power_zones(
        record_series,
        ftp_setting or session_summary.get("device_ftp") or session_summary.get("ftp_estimate_w"),
    )
    session_summary["hr_zone_seconds"] = [z["seconds"] for z in hr_zones] if hr_zones else None

    saved_sessions = db.list_sessions()
    historical_power_curve = analysis.compute_historical_power_curve(
        saved_sessions, power_curve, session_summary.get("activity_date"),
        _power_window_days(settings),
    )
    load_context = compute_load_context(session_summary, saved_sessions, settings)

    if utc_offset is not None:
        offset_min = int(utc_offset.total_seconds() // 60)
        timezone_info = {
            "utc_offset": f"{'+' if offset_min >= 0 else '-'}{abs(offset_min) // 60:02d}:{abs(offset_min) % 60:02d}",
            "source": "reloj (activity.local_timestamp)",
        }
    else:
        timezone_info = {"utc_offset": None, "source": "zona horaria de este ordenador"}

    result = {
        "source_file": filename,
        "timezone": timezone_info,
        "total_messages": len(messages_out),
        "message_type_counts": type_counts,
        "messages": messages_out,
        "record_series": record_series,
        "sport": sport,
        "power_curve": power_curve,
        "historical_power_curve": historical_power_curve,
        "normalized_power": np_value,
        "hrv_rmssd_ms": hrv_rmssd,
        "session_summary": session_summary,
        "hr_zones": hr_zones,
        "power_zones": power_zones,
        "load_context": load_context,
        "settings_used": settings,
    }
    result["explanation"] = session_tools.explain_session(result, session_summary, saved_sessions, settings)
    result["ai_prompt"] = ai_prompt.session_prompt(result, session_summary, saved_sessions, settings)
    return result


def _same_session(a, b):
    return a.get("source_file") == b.get("source_file") and a.get("activity_date") == b.get("activity_date")


def compute_load_context(summary, saved_sessions, settings):
    """Cómo llegabas a esta sesión: forma (CTL), fatiga (ATL), frescura (TSB),
    ACWR, rampa y monotonía ese día, contando las sesiones guardadas
    anteriores más esta (sin duplicarla si ya estaba guardada)."""
    day = analysis._local_day(summary.get("activity_date"))
    if day is None:
        return None
    me = analysis._parse_date(summary.get("activity_date"))
    previous = [s for s in recompute_loads(saved_sessions, settings)
                if not _same_session(s, summary)
                and (analysis._parse_date(s.get("activity_date")) or me) < me]
    series = analysis.compute_training_load(previous + [summary], until=day)
    point = analysis.load_on_date(series, day.isoformat())
    if not point:
        return None
    return {**point, "description": analysis.describe_load(point)}


def recompute_loads(sessions, settings):
    """TSS / IF de cada sesión recalculados con la configuración actual (y los
    umbrales del reloj de cada sesión, o de la más cercana si faltan)."""
    sessions = analysis.fill_device_thresholds([dict(s) for s in sessions])
    for s in sessions:
        load = analysis.compute_load(s, settings)
        s["tss_estimate"] = load["tss"]
        s["intensity_factor"] = load["intensity_factor"]
        s["tss_method"] = load["tss_method"]
    return sessions


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/licencia")
def license_text():
    """Texto completo de la licencia (GNU AGPL v3), enlazado desde el pie de página."""
    text = (Path(__file__).parent / "LICENSE").read_text(encoding="utf-8")
    header = (
        "Bretoira — Copyright (C) 2026 Javier Casas\n"
        "Licencia: GNU Affero General Public License v3 (AGPL-3.0-only).\n"
        "El código fuente completo es la carpeta del programa.\n\n"
    )
    return app.response_class(header + text, mimetype="text/plain")


MAX_FIT_BYTES = 200 * 1024 * 1024


def _fit_from_zip(file_stream):
    """Saca el .fit de un ZIP como el que baja Garmin Connect ("Exportar
    original"). Si hay varios, usa el más grande. Devuelve (stream, nombre)."""
    with zipfile.ZipFile(file_stream) as zf:
        fits = [i for i in zf.infolist()
                if not i.is_dir() and i.filename.lower().endswith(".fit")]
        if not fits:
            raise ValueError("el ZIP no contiene ningún archivo .fit")
        info = max(fits, key=lambda i: i.file_size)
        if info.file_size > MAX_FIT_BYTES:
            raise ValueError("el .fit dentro del ZIP es demasiado grande")
        data = zf.read(info)
    return io.BytesIO(data), os.path.basename(info.filename)


def _parse_upload(file_stream, filename):
    """Analiza un .fit o un .zip de Garmin Connect (con un .fit adentro)."""
    if filename.lower().endswith(".zip"):
        file_stream, filename = _fit_from_zip(file_stream)
    return parse_fit(file_stream, filename)


@app.route("/api/parse", methods=["POST"])
def api_parse():
    uploaded = request.files.get("file")
    if uploaded is None or uploaded.filename == "":
        return jsonify({"error": "No se recibió ningún archivo."}), 400

    if not uploaded.filename.lower().endswith((".fit", ".zip")):
        return jsonify({"error": "El archivo debe ser .fit o el .zip que baja Garmin Connect"}), 400

    try:
        stream, name = io.BytesIO(uploaded.read()), uploaded.filename
        if name.lower().endswith(".zip"):
            stream, name = _fit_from_zip(stream)
        session_tools.store_original(stream.getvalue(), name)  # para reabrirla desde el historial
        result = parse_fit(stream, name)
    except Exception as e:
        return jsonify({"error": f"No se pudo leer el archivo: {e}"}), 400

    return jsonify(result)


MAX_FITS_PER_ZIP = 2000


def _iter_fits(file_stream, filename):
    """Todos los .fit de una subida: el archivo mismo, o cada .fit de un ZIP
    (sirve también para la exportación completa de datos de Garmin)."""
    if not filename.lower().endswith(".zip"):
        yield file_stream, filename
        return
    with zipfile.ZipFile(file_stream) as zf:
        fits = [i for i in zf.infolist()
                if not i.is_dir() and i.filename.lower().endswith(".fit")
                and i.file_size <= MAX_FIT_BYTES]
        if not fits:
            raise ValueError("el ZIP no contiene ningún archivo .fit")
        for info in fits[:MAX_FITS_PER_ZIP]:
            yield io.BytesIO(zf.read(info)), os.path.basename(info.filename)


@app.route("/api/import-batch", methods=["POST"])
def api_import_batch():
    """Analiza varios .fit/.zip y guarda todos en el historial, en orden de
    fecha (para que la curva de potencia de cada sesión use las anteriores)
    y sin duplicar las que ya estaban."""
    uploads = [f for f in request.files.getlist("files") if f and f.filename]
    if not uploads:
        return jsonify({"error": "No se recibió ningún archivo."}), 400

    rows, parsed = [], []
    for up in uploads:
        if not up.filename.lower().endswith((".fit", ".zip")):
            rows.append({"file": up.filename, "status": "error", "detail": "no es .fit ni .zip"})
            continue
        try:
            for stream, name in _iter_fits(io.BytesIO(up.read()), up.filename):
                try:
                    session_tools.store_original(stream.getvalue(), name)
                    summary = parse_fit(stream, name)["session_summary"]
                    parsed.append(summary)
                except Exception as e:
                    rows.append({"file": name, "status": "error", "detail": str(e)})
        except Exception as e:
            rows.append({"file": up.filename, "status": "error", "detail": str(e)})

    parsed.sort(key=lambda s: analysis._parse_date(s.get("activity_date")) or datetime.datetime.min.replace(tzinfo=datetime.timezone.utc))
    for summary in parsed:
        already = db.find_session(summary.get("source_file"), summary.get("activity_date"))
        if already is None:
            db.save_session(summary)
        rows.append({
            "file": summary.get("source_file"),
            "date": summary.get("activity_date"),
            "sport": summary.get("sport"),
            "distance_m": summary.get("distance_m"),
            "duration_s": summary.get("duration_s"),
            "status": "ya estaba" if already is not None else "nueva",
        })
    return jsonify({
        "rows": rows,
        "saved": sum(1 for r in rows if r["status"] == "nueva"),
        "already": sum(1 for r in rows if r["status"] == "ya estaba"),
        "errors": sum(1 for r in rows if r["status"] == "error"),
    })


# ---------------------------------------------------------------------------
# Importar desde un enlace de Garmin Connect.
#
# Garmin no deja bajar el .fit sin iniciar sesión, y Bretoira NO maneja tu
# usuario ni contraseña. Por eso: el navegador (donde ya tienes la sesión de
# Garmin abierta) abre la descarga del "original" (un .zip con el .fit), y el
# programa lo busca en tu carpeta de Descargas y lo analiza.
# ---------------------------------------------------------------------------

GARMIN_DOWNLOAD_URL = "https://connect.garmin.com/modern/proxy/download-service/files/activity/{id}"


def _downloads_dir():
    """Carpeta de Descargas de Windows (aunque la hayas movido de lugar)."""
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        )
        value, _ = winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")
        path = Path(os.path.expandvars(value))
        if path.is_dir():
            return path
    except Exception:
        pass
    return Path.home() / "Downloads"


def _garmin_activity_id(text):
    text = (text or "").strip()
    m = re.search(r"/activity/(\d+)", text) or re.fullmatch(r"(\d{6,})", text)
    return m.group(1) if m else None


def _find_downloaded_activity(activity_id):
    """Busca en Descargas el archivo que bajó Garmin para esa actividad:
    1234567890.zip, "1234567890 (1).zip" o 1234567890_ACTIVITY.fit.
    Devuelve el más reciente, o None si todavía no está."""
    folder = _downloads_dir()
    pattern = re.compile(rf"^{activity_id}(_ACTIVITY)?( \(\d+\))?\.(zip|fit)$", re.IGNORECASE)
    try:
        candidates = [p for p in folder.iterdir() if p.is_file() and pattern.match(p.name)]
    except OSError:
        return None
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


@app.route("/api/garmin/link", methods=["POST"])
def garmin_link():
    payload = request.get_json(silent=True) or {}
    activity_id = _garmin_activity_id(payload.get("url"))
    if not activity_id:
        return jsonify({"error": "No reconozco ese enlace. Tiene que ser de una actividad de Garmin Connect "
                                 "(…connect.garmin.com/modern/activity/NÚMERO…)."}), 400

    # Con la clave API personal (oficial de Garmin), Bretoira baja el original directamente.
    if garmin_personal_api.is_configured():
        try:
            data, name = garmin_personal_api.download_original(activity_id)
            result = _parse_upload(io.BytesIO(data), name)
        except garmin_personal_api.PersonalApiError as e:
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            return jsonify({"error": f"Se bajó la actividad pero no se pudo leer: {e}"}), 400
        result["imported_from"] = f"Garmin Connect, API personal (actividad {activity_id})"
        return jsonify({"status": "ok", "activity_id": activity_id, "result": result})

    # Con la cuenta conectada (usuario y contraseña), también lo baja directamente.
    if garmin_client.status()["connected"]:
        try:
            data = garmin_client.download_original(activity_id)
            result = _parse_upload(io.BytesIO(data), f"{activity_id}.zip")
        except garmin_client.GarminError as e:
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            return jsonify({"error": f"Se bajó la actividad pero no se pudo leer: {e}"}), 400
        result["imported_from"] = f"Garmin Connect (actividad {activity_id})"
        return jsonify({"status": "ok", "activity_id": activity_id, "result": result})

    # Sin cuenta conectada: la descarga la hace el navegador (ver garmin_check).
    return jsonify({
        "status": "browser",
        "activity_id": activity_id,
        "download_url": GARMIN_DOWNLOAD_URL.format(id=activity_id),
        "downloads_dir": str(_downloads_dir()),
    })


@app.route("/api/garmin/status")
def garmin_status():
    return jsonify({**garmin_client.status(), "api_key_configured": garmin_personal_api.is_configured()})


@app.route("/api/garmin/apikey", methods=["POST"])
def garmin_save_apikey():
    payload = request.get_json(silent=True) or {}
    try:
        garmin_personal_api.save_key(payload.get("key"))
    except garmin_personal_api.PersonalApiError as e:
        return jsonify({"error": str(e)}), 400
    garmin_sync.sync_in_background(_parse_upload)  # primera sincronización
    return garmin_status()


@app.route("/api/garmin/sync", methods=["GET"])
def garmin_sync_status():
    return jsonify(garmin_sync.status())


@app.route("/api/garmin/sync", methods=["POST"])
def garmin_sync_now():
    garmin_sync.sync_in_background(_parse_upload)
    return jsonify({**garmin_sync.status(), "running": True})


@app.route("/api/garmin/missing")
def garmin_missing():
    """Actividades de tu cuenta de Garmin que no están en el historial."""
    if garmin_sync.connection() is None:
        return jsonify({"error": "Primero guarda tu clave API de Garmin (o conecta tu cuenta)."}), 400
    only_running = request.args.get("all_types") != "1"
    # por defecto, los 6 meses previos; con ?all_history=1, todo el historial
    start = None if request.args.get("all_history") == "1" else garmin_sync.history_start()
    try:
        result = garmin_sync.find_missing(only_running=only_running, start_date=start)
        return jsonify({**result, "since": start})
    except Exception as e:
        return jsonify({"error": f"No se pudo consultar Garmin: {e}"}), 400


@app.route("/api/garmin/import", methods=["POST"])
def garmin_import_selected():
    ids = (request.get_json(silent=True) or {}).get("ids") or []
    ids = [i for i in ids if str(i).isdigit()]
    if not ids:
        return jsonify({"error": "No elegiste ninguna actividad."}), 400
    garmin_sync.import_selected_in_background(_parse_upload, ids)
    return jsonify({**garmin_sync.status(), "running": True})


@app.route("/api/garmin/apikey", methods=["DELETE"])
def garmin_delete_apikey():
    garmin_personal_api.delete_key()
    return garmin_status()


@app.route("/api/garmin/recent")
def garmin_recent():
    if not garmin_personal_api.is_configured():
        return jsonify({"error": "Primero guarda tu clave API de Garmin."}), 400
    try:
        return jsonify(garmin_personal_api.recent_activities())
    except garmin_personal_api.PersonalApiError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/garmin/login", methods=["POST"])
def garmin_login():
    payload = request.get_json(silent=True) or {}
    try:
        result = garmin_client.login(payload.get("email"), payload.get("password"))
    except garmin_client.GarminError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"status": result, **garmin_client.status(),
                    "api_key_configured": garmin_personal_api.is_configured()})


@app.route("/api/garmin/mfa", methods=["POST"])
def garmin_mfa():
    payload = request.get_json(silent=True) or {}
    try:
        garmin_client.submit_mfa(payload.get("code"))
    except garmin_client.GarminError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"status": "ok", **garmin_client.status(),
                    "api_key_configured": garmin_personal_api.is_configured()})


@app.route("/api/garmin/logout", methods=["POST"])
def garmin_logout():
    garmin_client.logout()
    return garmin_status()


@app.route("/api/garmin/check/<activity_id>")
def garmin_check(activity_id):
    if not activity_id.isdigit():
        return jsonify({"error": "Identificador de actividad inválido."}), 400
    path = _find_downloaded_activity(activity_id)
    if path is None:
        return jsonify({"status": "waiting"})
    # si el navegador todavía está escribiendo el archivo, esperamos otra vuelta
    size = path.stat().st_size
    time.sleep(0.5)
    if size == 0 or path.stat().st_size != size:
        return jsonify({"status": "waiting"})
    try:
        with open(path, "rb") as f:
            result = _parse_upload(io.BytesIO(f.read()), path.name)
    except Exception as e:
        return jsonify({"error": f"Encontré {path.name} pero no se pudo leer: {e}"}), 400
    result["imported_from"] = str(path)
    return jsonify({"status": "ok", "result": result})


@app.route("/api/health")
def health():
    return jsonify({"status": "ok"})


# ---------------------------------------------------------------------------
# Configuración (FTP, FC máxima, FC en reposo) — se usa para zonas y TSS.
# ---------------------------------------------------------------------------

@app.route("/api/settings", methods=["GET"])
def get_settings():
    return jsonify(db.get_settings())


@app.route("/api/settings", methods=["POST"])
def post_settings():
    payload = request.get_json(silent=True) or {}
    allowed = {"ftp", "max_hr", "rest_hr", "power_window_days"} | PLAN_SETTINGS
    values = {k: v for k, v in payload.items() if k in allowed}
    db.save_settings(values)
    store_recomputed_loads()  # el TSS depende de FTP / FC: lo actualizamos al instante
    return jsonify(db.get_settings())


# ---------------------------------------------------------------------------
# Historial de sesiones (guardado local, para comparar entrenamientos).
# ---------------------------------------------------------------------------

@app.route("/api/sessions", methods=["GET"])
def get_sessions():
    return jsonify(db.list_sessions())


@app.route("/api/sessions", methods=["POST"])
def post_session():
    summary = request.get_json(silent=True)
    if not summary:
        return jsonify({"error": "Falta el resumen de la sesión a guardar."}), 400
    try:
        already = db.find_session(summary.get("source_file"), summary.get("activity_date"))
        new_id = db.save_session(summary)
    except Exception as e:
        return jsonify({"error": f"No se pudo guardar la sesión: {e}"}), 400
    return jsonify({"id": new_id, "already_saved": already is not None})


def _load_saved_session(session_id):
    sessions = db.list_sessions()
    session = next((s for s in sessions if s["id"] == session_id), None)
    if session is None:
        raise LookupError("No existe esa sesión en el historial.")
    downloader = garmin_sync._download if garmin_sync.connection() else None
    result, origin = session_tools.load_full_result(session, _parse_upload, downloader)
    return session, sessions, result, origin


@app.route("/api/sessions/<int:session_id>/analysis")
def saved_session_analysis(session_id):
    """Análisis completo de una sesión guardada + explicación en lenguaje claro."""
    try:
        session, sessions, result, origin = _load_saved_session(session_id)
    except LookupError as e:
        return jsonify({"error": str(e)}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 400
    result["explanation"] = session_tools.explain_session(result, session, sessions, db.get_settings())
    result["ai_prompt"] = ai_prompt.session_prompt(result, session, sessions, db.get_settings())
    result["loaded_from"] = origin
    result["saved_session_id"] = session_id
    return jsonify(result)


@app.route("/api/sessions/<int:session_id>/coach-json")
def saved_session_coach_json(session_id):
    """JSON compacto de la sesión para pasárselo a una IA entrenadora."""
    try:
        session, sessions, result, origin = _load_saved_session(session_id)
    except LookupError as e:
        return jsonify({"error": str(e)}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 400
    data = session_tools.build_coach_json(result, session, sessions, db.get_settings())
    data["explanation"] = session_tools.explain_session(result, session, sessions, db.get_settings())
    date = (session.get("activity_date") or "")[:10]
    name = f"sesion_{date}_IA.json"  # sin el número de actividad de Garmin
    body = json.dumps(data, ensure_ascii=False, indent=1)
    return app.response_class(body, mimetype="application/json",
                              headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.route("/api/sessions/<int:session_id>/ai-prompt")
def saved_session_ai_prompt(session_id):
    """Prompt anónimo (solo datos) para pegar en cualquier IA entrenadora."""
    try:
        session, sessions, result, _origin = _load_saved_session(session_id)
    except LookupError as e:
        return jsonify({"error": str(e)}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"prompt": ai_prompt.session_prompt(result, session, sessions, db.get_settings())})


@app.route("/api/ai-prompt/sessions", methods=["POST"])
def selected_sessions_ai_prompt():
    """Prompt anónimo con varias sesiones elegidas (tabla comparativa y el
    detalle de cada una). Las que no tienen archivo original van solo con su
    resumen."""
    ids = [int(i) for i in (request.get_json(silent=True) or {}).get("ids") or [] if str(i).isdigit()]
    if not ids:
        return jsonify({"error": "Marca al menos una sesión en la tabla."}), 400
    sessions = db.list_sessions()
    chosen = [s for s in sessions if s["id"] in set(ids)]
    if not chosen:
        return jsonify({"error": "No encontré esas sesiones en el historial."}), 404
    downloader = garmin_sync._download if garmin_sync.connection() else None
    entries, missing = [], 0
    for s in chosen:
        try:
            result, _origin = session_tools.load_full_result(s, _parse_upload, downloader)
        except Exception:
            result, missing = None, missing + 1
        entries.append((result, s))
    settings = db.get_settings()
    if len(entries) == 1 and entries[0][0]:
        prompt = ai_prompt.session_prompt(entries[0][0], entries[0][1], sessions, settings)
    else:
        prompt = ai_prompt.sessions_prompt(entries, sessions, settings)
    return jsonify({"prompt": prompt, "sessions": len(entries), "summary_only": missing})


@app.route("/api/ai-prompt/general")
def general_ai_prompt():
    """Prompt anónimo con tu estado general, semanas y objetivo."""
    sessions = db.list_sessions()
    if not sessions:
        return jsonify({"error": "Todavía no hay sesiones guardadas."}), 400
    return jsonify({"prompt": ai_prompt.general_prompt(sessions, db.get_settings())})


@app.route("/api/sessions/duplicates", methods=["DELETE"])
def delete_duplicate_sessions():
    removed = db.delete_duplicate_sessions(has_original=session_tools.has_local_original)
    return jsonify({"removed": removed})


@app.route("/api/sessions/<int:session_id>", methods=["DELETE"])
def delete_session(session_id):
    db.delete_session(session_id)
    return jsonify({"status": "deleted"})


@app.route("/api/pmc", methods=["GET"])
def get_pmc():
    sessions = db.list_sessions()
    return jsonify(analysis.compute_pmc(sessions))


PLAN_SETTINGS = {"goal_race_type", "goal_race_date", "goal_target_time", "goal_distance_km",
                 "goal_elevation_m", "plan_days_per_week", "plan_long_run_day",
                 "plan_available_days", "plan_weeks", "plan_notes"}

IMPORTED_PLAN = Path(__file__).parent / "data" / "plan_importado.json"


def _load_imported_plan():
    """Plan importado guardado (formato JSON de Bretoira) ya listo para dibujar,
    con los ritmos/potencias completados según tu perfil actual. None si no hay."""
    if not IMPORTED_PLAN.exists():
        return None
    try:
        stored = json.loads(IMPORTED_PLAN.read_text(encoding="utf-8"))
        profile = training_plan.athlete_profile(db.list_sessions(), db.get_settings())
        plan = plan_exchange.plan_from_json(stored["plan"], profile)
    except Exception:
        return None
    plan["imported_at"] = stored.get("imported_at")
    return plan


def _plan_variants():
    raw = request.values.get("variants") or "{}"
    try:
        data = json.loads(raw)
        return {str(k): int(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


@app.route("/api/plan", methods=["GET"])
def get_plan():
    """Propuesta de entrenamiento para los próximos 7 días."""
    plan = training_plan.build_plan(db.list_sessions(), db.get_settings(), _plan_variants())
    plan["api_key_configured"] = garmin_personal_api.is_configured()
    return jsonify(plan)


@app.route("/api/ai-prompt/plan", methods=["POST"])
def plan_ai_prompt():
    """Prompt para que una IA diseñe el plan (con tu estado, tus 6 últimas
    semanas y tu objetivo) y lo devuelva en el JSON que Bretoira importa.
    De paso guarda el objetivo y la disponibilidad en tu configuración."""
    body = request.get_json(silent=True) or {}
    if body.get("goal_race_type") not in training_plan.RACE_TYPES:
        return jsonify({"error": "Elige el tipo de carrera."}), 400
    days = sorted({int(d) for d in body.get("days") or [] if str(d).isdigit() and 0 <= int(d) <= 6})
    if not days:
        return jsonify({"error": "Marca al menos un día en el que puedas entrenar."}), 400
    values = {k: body.get(k) for k in ("goal_race_type", "goal_distance_km", "goal_elevation_m",
                                        "goal_race_date", "goal_target_time", "plan_long_run_day",
                                        "plan_weeks", "plan_notes")}
    values["plan_available_days"] = ",".join(str(d) for d in days)
    values["plan_days_per_week"] = str(len(days))
    db.save_settings(values)
    try:
        start = datetime.date.fromisoformat(body.get("start")) if body.get("start") else None
    except ValueError:
        start = None
    weeks = body.get("plan_weeks")
    req = {
        "start": start,
        "weeks": int(weeks) if str(weeks or "").isdigit() else None,
        "days": days,
        "long_day": int(body["plan_long_run_day"]) if str(body.get("plan_long_run_day") or "").isdigit() else None,
        "notes": body.get("plan_notes") or "",
    }
    return jsonify({"prompt": ai_prompt.plan_prompt(db.list_sessions(), db.get_settings(), req)})


@app.route("/api/plan/import", methods=["POST"])
def import_plan():
    """Importa un plan en el formato JSON de Bretoira: la respuesta de la IA
    pegada tal cual (se busca el bloque JSON) o el contenido de un .json."""
    body = request.get_json(silent=True) or {}
    try:
        data = plan_exchange.extract_json(body.get("text"))
        profile = training_plan.athlete_profile(db.list_sessions(), db.get_settings())
        plan = plan_exchange.plan_from_json(data, profile)
    except plan_exchange.PlanFormatError as e:
        return jsonify({"error": str(e)}), 400
    IMPORTED_PLAN.parent.mkdir(parents=True, exist_ok=True)
    stored = {"imported_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
              "plan": plan_exchange.plan_to_json(plan)}
    IMPORTED_PLAN.write_text(json.dumps(stored, ensure_ascii=False, indent=1), encoding="utf-8")
    return jsonify(_load_imported_plan())


@app.route("/api/plan/imported", methods=["GET"])
def get_imported_plan():
    return jsonify(_load_imported_plan())


@app.route("/api/plan/imported", methods=["DELETE"])
def delete_imported_plan():
    IMPORTED_PLAN.unlink(missing_ok=True)
    return jsonify({"status": "deleted"})


@app.route("/api/plan/export")
def export_plan():
    """Descarga el plan (importado o la propuesta de Bretoira) en el formato
    JSON de Bretoira, para guardarlo, compartirlo o volver a importarlo."""
    if request.args.get("source") == "imported":
        plan = _load_imported_plan()
        if not plan:
            return jsonify({"error": "No hay ningún plan importado."}), 404
    else:
        plan = training_plan.build_plan(db.list_sessions(), db.get_settings(), _plan_variants())
        if plan.get("needs_goal"):
            return jsonify({"error": "Primero elige tu carrera objetivo en la pestaña Plan de entrenamiento."}), 400
    data = plan_exchange.plan_to_json(plan)
    first = (plan.get("days") or [{}])[0].get("date", "")
    name = f"plan_bretoira_{first}.json"
    return app.response_class(json.dumps(data, ensure_ascii=False, indent=2), mimetype="application/json",
                              headers={"Content-Disposition": f'attachment; filename="{name}"'})


def _plan_for(source, variants):
    if source == "imported":
        return _load_imported_plan() or {}
    return training_plan.build_plan(db.list_sessions(), db.get_settings(), variants)


@app.route("/api/intervals/status")
def intervals_status():
    return jsonify(intervals_client.status())


@app.route("/api/intervals/key", methods=["POST"])
def intervals_save_key():
    payload = request.get_json(silent=True) or {}
    try:
        return jsonify(intervals_client.save(payload.get("key"), payload.get("athlete_id")))
    except intervals_client.IntervalsError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/intervals/key", methods=["DELETE"])
def intervals_delete_key():
    intervals_client.delete()
    return jsonify(intervals_client.status())


@app.route("/api/plan/intervals", methods=["POST"])
def plan_to_intervals():
    """Envía una sesión del plan (o todas, con date=all) al calendario de
    intervals.icu, que la pasa a Garmin Connect si está conectado."""
    payload = request.get_json(silent=True) or {}
    variants = {str(k): int(v) for k, v in (payload.get("variants") or {}).items()}
    plan = _plan_for(payload.get("source"), variants)
    target = payload.get("target") if payload.get("target") in intervals_client.TARGETS else "auto"
    days = [d for d in plan.get("days", []) if d.get("steps")]
    if payload.get("date") != "all":
        days = [d for d in days if d["date"] == payload.get("date")]
    today = datetime.date.today().isoformat()
    days = [d for d in days if d["date"] >= today]  # al pasado no tiene sentido
    if not days:
        return jsonify({"error": "No hay sesiones de hoy en adelante para enviar."}), 400
    sent = []
    try:
        for d in days:
            sent.append({"date": d["date"], "title": d["title"], **intervals_client.send_day(d, target)})
    except intervals_client.IntervalsError as e:
        return jsonify({"error": str(e), "sent": sent}), 400
    return jsonify({"status": "ok", "sent": sent, "url": "https://intervals.icu/calendar"})


@app.route("/api/load", methods=["GET"])
def get_load():
    """Carga y fatiga: serie diaria (CTL/ATL/TSB, ACWR, rampa, monotonía,
    strain), estado de hoy con su explicación y resumen semanal."""
    sessions = db.list_sessions()
    series = analysis.compute_training_load(sessions)
    today = series[-1] if series else None
    sessions_with_tss = sum(1 for s in sessions if s.get("tss_estimate") is not None)
    return jsonify({
        "series": series,
        "today": {**today, "description": analysis.describe_load(today)} if today else None,
        "weekly": analysis.compute_weekly_summary(sessions),
        "sessions_total": len(sessions),
        "sessions_with_tss": sessions_with_tss,
        "sessions_missing_device_data": sum(1 for s in sessions if not s.get("device_max_hr")),
    })


# ---------------------------------------------------------------------------
# Recalcular la carga de las sesiones guardadas
# ---------------------------------------------------------------------------

def store_recomputed_loads():
    """Recalcula TSS / IF de todas las sesiones con la configuración actual
    (o los umbrales del reloj) y lo guarda. Es instantáneo: no relee archivos."""
    settings = db.get_settings()
    for s in recompute_loads(db.list_sessions(), settings):
        db.update_session(s["id"], {
            "tss_estimate": s["tss_estimate"],
            "intensity_factor": s["intensity_factor"],
            "tss_method": s["tss_method"],
        })


_backfill_status = {"running": False, "done": 0, "total": 0, "message": "", "errors": []}


def _backfill_job():
    """Relee el original de las sesiones a las que les faltan los umbrales del
    reloj, las zonas de FC o el desacople (guardadas con versiones anteriores),
    guarda esos datos y después recalcula el TSS de todas."""
    st = _backfill_status
    try:
        sessions = db.list_sessions()
        pending = [s for s in sessions if not s.get("device_max_hr") or s.get("hr_zone_seconds") is None]
        st.update(running=True, done=0, total=len(pending), errors=[],
                  message="Releyendo los archivos originales…")
        downloader = garmin_sync._download if garmin_sync.connection() else None
        for s in pending:
            try:
                result, _origin = session_tools.load_full_result(s, _parse_upload, downloader)
                summary = result.get("session_summary") or {}
                device = analysis.device_thresholds(result.get("messages") or [])
                if result.get("record_series"):
                    dec = analysis.compute_decoupling(result["record_series"])
                else:
                    dec = None
                # zonas con la FC máxima correcta (tu configuración o la del reloj),
                # no con la que traía un JSON viejo
                max_hr = (analysis._to_float(db.get_settings().get("max_hr"))
                          or summary.get("device_max_hr") or device["max_hr"] or summary.get("max_hr"))
                zones = analysis.build_hr_zones(result.get("record_series") or [], max_hr)
                db.update_session(s["id"], {
                    "device_max_hr": summary.get("device_max_hr") or device["max_hr"],
                    "device_rest_hr": summary.get("device_rest_hr") or device["rest_hr"],
                    "device_threshold_hr": summary.get("device_threshold_hr") or device["threshold_hr"],
                    "device_ftp": summary.get("device_ftp") or device["ftp"],
                    "decoupling_pct": summary.get("decoupling_pct", dec["pct"] if dec else None),
                    "hr_zone_seconds": [z["seconds"] for z in zones] if zones else None,
                })
            except Exception as e:
                st["errors"].append(f"{(s.get('activity_date') or '')[:10]} {s.get('source_file')}: {e}")
            st["done"] += 1
            st["message"] = f"Releyendo los archivos originales… {st['done']}/{st['total']}"
        store_recomputed_loads()
        with_tss = sum(1 for s in db.list_sessions() if s.get("tss_estimate") is not None)
        st["message"] = f"Listo: TSS recalculado. {with_tss} sesiones con carga."
    except Exception as e:
        st["message"] = f"No se pudo recalcular: {e}"
    finally:
        st["running"] = False


@app.route("/api/load/recompute", methods=["POST"])
def start_load_recompute():
    if not _backfill_status["running"]:
        _backfill_status["running"] = True
        threading.Thread(target=_backfill_job, daemon=True).start()
    return jsonify(_backfill_status)


@app.route("/api/load/recompute", methods=["GET"])
def load_recompute_status():
    return jsonify(_backfill_status)


@app.route("/api/critical-power", methods=["GET"])
def get_critical_power():
    sessions = db.list_sessions()  # ya vienen ordenadas por fecha ascendente
    return jsonify(analysis.compute_critical_power_history(
        sessions, _power_window_days(db.get_settings())
    ))


@app.route("/api/hrv-trend", methods=["GET"])
def get_hrv_trend():
    sessions = db.list_sessions()
    return jsonify(analysis.compute_hrv_trend(sessions))


def _open_browser():
    time.sleep(1.2)
    webbrowser.open("http://127.0.0.1:5000")


if __name__ == "__main__":
    threading.Thread(target=_open_browser, daemon=True).start()
    garmin_sync.start_background(_parse_upload)  # carreras nuevas de Garmin (si hay clave API)
    print("Bretoira iniciado.")
    print("Si el navegador no se abrió solo, entra a: http://127.0.0.1:5000")
    print("Para cerrar la aplicación, cierra esta ventana.")
    app.run(host="127.0.0.1", port=5000, debug=False)
