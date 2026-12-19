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
intervals_client.py — habla con intervals.icu en los dos sentidos:

  - BAJA las carreras de los relojes que no son Garmin (Apple Watch, Polar,
    Suunto, COROS…), con su archivo original;
  - ENVÍA las sesiones del plan a su calendario.

Si tu cuenta de intervals.icu está conectada a Garmin (con la
subida de entrenamientos planificados activada), intervals las pasa a tu
calendario de Garmin Connect y de ahí al reloj.

Se usa la API pública de intervals.icu con tu clave personal (Settings →
Developer Settings → API Key). La clave se guarda cifrada en data/, igual que
la de Garmin.

Los entrenamientos se escriben en el formato de texto del constructor de
entrenamientos de intervals.icu (el mismo que usa su web), p. ej.:

    - Suave 15m 4:50-5:20/km Pace

    3x
    - Umbral 1km 3:58-4:07/km Pace
    - Recuperacion 1m 5:30-6:10/km Pace

    - Suave 10m 5:30-6:10/km Pace
"""

import gzip
import io
import json
import re
import threading
import zipfile

import requests

import users
from garmin_personal_api import _decrypt, _encrypt

BASE_URL = "https://intervals.icu/api/v1"
TIMEOUT = 30
_lock = threading.Lock()


def _conf_file():
    return users.data_dir() / "intervals.bin"  # cada usuario con su cuenta


class IntervalsError(Exception):
    """Error con un mensaje listo para mostrar al usuario."""


# ---------------------------------------------------------------------------
# Configuración (clave API + id de atleta), cifrada
# ---------------------------------------------------------------------------

def _load():
    if not _conf_file().exists():
        return None
    try:
        return json.loads(_decrypt(_conf_file().read_bytes()))
    except Exception:
        return None


def status():
    conf = _load()
    return {"configured": bool(conf), "athlete_id": conf.get("athlete_id") if conf else None,
            "athlete_name": conf.get("athlete_name") if conf else None}


def shared_with():
    """Nombre de otro usuario de Bretoira que envía a esta misma cuenta de
    intervals.icu (o None): sus sesiones irían al mismo calendario."""
    mine = status()["athlete_id"]
    me = users.current()
    for u in users.list_users() if mine else []:
        if u["id"] != me:
            with users.use(u["id"]):
                if status()["athlete_id"] == mine:
                    return u["name"]
    return None


def _send_raw(method, path, key, **kw):
    try:
        return requests.request(method, BASE_URL + path, auth=("API_KEY", key), timeout=TIMEOUT, **kw)
    except requests.RequestException as e:
        raise IntervalsError(f"No se pudo conectar con intervals.icu: {e}") from e


def _send(method, path, key, **kw):
    resp = _send_raw(method, path, key, **kw)
    if resp.status_code in (401, 403):
        raise IntervalsError("intervals.icu rechazó la clave API. Entra en intervals.icu con la cuenta de esta persona "
                             "y copia de nuevo su clave desde Settings → Developer Settings.")
    return resp


def _request(method, path, key, **kw):
    resp = _send(method, path, key, **kw)
    if resp.status_code == 404:
        raise IntervalsError("intervals.icu no encuentra ese atleta. Revisa el número (empieza por «i»).")
    if not resp.ok:
        raise IntervalsError(f"intervals.icu respondió {resp.status_code}: {resp.text[:200]}")
    return resp.json() if resp.content else None


def save(key, athlete_id=""):
    """Comprueba la clave contra intervals.icu y, si sirve, la guarda cifrada."""
    key = (key or "").strip()
    typed = re.sub(r"\s+", "", athlete_id or "")
    if len(key) < 10:
        raise IntervalsError("Esa clave parece incompleta. Cópiala entera desde intervals.icu.")
    with _lock:
        info = _request("GET", "/athlete/0", key) or {}  # 0 = el atleta dueño de la clave
        own = str(info.get("id") or "0")
        # el número sobra si es el del dueño; se admite sin la «i» o en mayúsculas
        if typed and typed.lower() not in (own.lower(), own.lower().removeprefix("i")):
            info = _other_athlete(typed, own, key)  # un entrenador con permiso sobre otra cuenta
        real_id = str(info.get("id") or own)
        _conf_file().parent.mkdir(parents=True, exist_ok=True)
        _conf_file().write_bytes(_encrypt(json.dumps({"key": key, "athlete_id": real_id, "athlete_name": info.get("name")})))
    return status()


def _other_athlete(typed, own, key):
    if re.fullmatch(r"[iI]?\d+", typed):
        for candidate in dict.fromkeys((typed.lower(), "i" + typed.lower().removeprefix("i"))):
            resp = _send_raw("GET", f"/athlete/{candidate}", key)
            if resp.ok:
                return resp.json()
    raise IntervalsError(f"La clave es válida, pero es de la cuenta {own}, no de «{typed}». Si {own} es la cuenta de esta "
                         "persona, deja vacío el Athlete ID. Si no, entra en intervals.icu con su cuenta y copia su clave.")


def delete():
    with _lock:
        _conf_file().unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Bajar actividades (relojes que no son Garmin)
# ---------------------------------------------------------------------------

# Los ids de intervals.icu llevan este prefijo en Bretoira para no confundirlos
# con los de Garmin, que también empiezan el nombre del archivo.
ID_PREFIX = "icu_"
OLDEST = "2000-01-01"
MAX_FILE_BYTES = 200 * 1024 * 1024
_FIELDS = "id,name,type,source,start_date_local,distance,moving_time,trainer"


def _conf():
    conf = _load()
    if not conf:
        raise IntervalsError("Primero conecta tu cuenta de intervals.icu.")
    return conf


def list_activities(start_date=None):
    """Actividades de la cuenta, de la más reciente a la más antigua.
    Las que intervals.icu recibió de Strava vienen con unavailable=True: las
    condiciones de Strava no permiten bajarlas."""
    conf = _conf()
    rows = _request("GET", f"/athlete/{conf['athlete_id']}/activities", conf["key"],
                    params={"oldest": start_date or OLDEST, "fields": _FIELDS}) or []
    out = []
    for a in rows:
        if a.get("source") == "MANUAL" or not a.get("id"):
            continue  # apuntada a mano: no tiene archivo
        out.append({
            "activity_id": f"{ID_PREFIX}{a['id']}",
            "name": a.get("name"),
            "type": a.get("type"),
            "trainer": a.get("trainer"),
            "start_local": a.get("start_date_local"),
            "distance_m": a.get("distance"),
            "duration_s": a.get("moving_time"),
            "unavailable": a.get("source") == "STRAVA" or not a.get("type"),
        })
    return out


def _fit_bytes(data):
    """El .fit que haya en 'data' (suelto, .gz o .zip), o None si no es un .fit."""
    try:
        if data[:2] == b"\x1f\x8b":
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as gz:
                data = gz.read(MAX_FILE_BYTES + 1)
        if data[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                fits = [i for i in zf.infolist() if i.filename.lower().endswith(".fit") and i.file_size <= MAX_FILE_BYTES]
                data = zf.read(fits[0]) if fits else b""
    except (OSError, EOFError, ValueError, zipfile.BadZipFile):
        return None
    return data if data[8:12] == b".FIT" and len(data) <= MAX_FILE_BYTES else None


def download_original(activity_id):
    """(bytes, nombre) del .fit de una actividad. Primero el original; si era
    .gpx o .tcx, el .fit que genera intervals.icu con sus datos."""
    icu_id = str(activity_id).removeprefix(ID_PREFIX)
    if not re.fullmatch(r"i?\d+", icu_id):
        raise IntervalsError("Número de actividad de intervals.icu no válido.")
    key = _conf()["key"]
    codes = []
    for path in ("file", "fit-file"):
        resp = _send("GET", f"/activity/{icu_id}/{path}", key)
        fit = _fit_bytes(resp.content) if resp.ok else None
        if fit:
            return fit, f"{ID_PREFIX}{icu_id}.fit"
        codes.append(str(resp.status_code))
    raise IntervalsError(f"intervals.icu no tiene un archivo .fit de esta actividad (respuestas {', '.join(codes)}).")


# ---------------------------------------------------------------------------
# Sesión del plan → texto de entrenamiento de intervals.icu
# ---------------------------------------------------------------------------

def _fmt_duration(secs):
    secs = int(round(secs or 60))
    h, rest = divmod(secs, 3600)
    m, s = divmod(rest, 60)
    return "".join(f"{v}{u}" for v, u in ((h, "h"), (m, "m"), (s, "s")) if v) or "1m"


def _fmt_distance(meters):
    meters = int(round(meters))
    if meters >= 1000 and meters % 100 == 0:
        return f"{meters / 1000:g}km"
    return f"{meters}mtr"  # en intervals «m» son minutos; los metros son «mtr»


def _fmt_pace(speed):
    secs = int(round(1000 / speed))
    return f"{secs // 60}:{secs % 60:02d}"


# Frecuencia cardiaca de cada zona, en % de tu FC máxima. intervals.icu la
# convierte a pulsaciones con la FC máxima de tu perfil (la toma de Garmin).
HR_PCT_MAX = {
    "rec": (60, 70), "easy": (68, 76), "long": (70, 78), "steady": (77, 83),
    "tempo": (83, 87), "thr": (88, 92), "vo2": (92, 96), "speed": (93, 98),
    "hill": (88, 95), "race": (82, 89),
}
# en «automático», estos tramos van por pulso: son suaves y largos, y el pulso
# tiene tiempo de estabilizarse; en los de calidad el pulso llega tarde
EASY_ZONES = {"rec", "easy", "long", "steady"}
EASY_KINDS = {"warmup", "cooldown", "recovery"}

TARGETS = ("auto", "hr", "pace", "power")


def _power_t(st):
    power = st.get("power_w") or [None, None]
    if not power[0]:
        return ""
    lo, hi = int(power[0]), int(power[1] or power[0])
    return f"{lo}-{hi}w" if hi != lo else f"{lo}w"


def _pace_t(st):
    speed = st.get("speed_mps") or [None, None]
    if not speed[0]:
        return ""
    fast, slow = max(speed[0], speed[1] or speed[0]), min(speed[0], speed[1] or speed[0])
    a, b = _fmt_pace(fast), _fmt_pace(slow)
    return f"{a}-{b}/km Pace" if a != b else f"{a}/km Pace"


def _hr_t(st):
    lo, hi = HR_PCT_MAX.get(st.get("zone"), HR_PCT_MAX["easy"])
    return f"{lo}-{hi}% HR"


def _target(st, prefer):
    """Objetivo del tramo. prefer: «power», «pace», «hr» o «auto» (pulso en
    los tramos suaves; ritmo en los de calidad, o potencia si el tramo no
    tiene ritmo, como las cuestas o el trail)."""
    if prefer == "hr":
        return _hr_t(st)
    if prefer == "auto":
        if st.get("zone") in EASY_ZONES or st.get("kind") in EASY_KINDS:
            return _hr_t(st)
        return _pace_t(st) or _power_t(st) or _hr_t(st)
    if prefer == "power":
        return _power_t(st) or _pace_t(st) or _hr_t(st)
    return _pace_t(st) or _power_t(st) or _hr_t(st)


def _label(st):
    # el texto antes del objetivo es la etiqueta del paso; se evitan dígitos
    # sueltos y la «x» de repetición para que intervals no los interprete
    kinds = {"warmup": "Calentamiento", "cooldown": "Vuelta a la calma", "recovery": "Recuperacion"}
    text = kinds.get(st.get("kind")) or st.get("zone_label") or "Paso"
    return "".join(ch for ch in text if not ch.isdigit()).replace("×", "").strip() or "Paso"


def _step_line(st, prefer):
    amount = _fmt_distance(st["distance_m"]) if st.get("distance_m") else _fmt_duration(st.get("duration_s"))
    return " ".join(filter(None, ["-", _label(st), amount, _target(st, prefer)]))


def _expand(steps):
    """intervals.icu no admite repeticiones anidadas: las de dentro se desarrollan."""
    out = []
    for st in steps:
        if st.get("type") == "repeat":
            out += _expand(st["steps"]) * int(st["times"])
        else:
            out.append(st)
    return out


def workout_text(day, prefer="auto"):
    blocks, current = [], []
    for st in day.get("steps") or []:
        if st.get("type") == "repeat":
            if current:
                blocks.append("\n".join(current))
                current = []
            inner = [_step_line(s, prefer) for s in _expand(st["steps"])]
            blocks.append("\n".join([f"{int(st['times'])}x", *inner]))
        else:
            current.append(_step_line(st, prefer))
    if current:
        blocks.append("\n".join(current))
    # línea en blanco antes y después de cada bloque de repeticiones
    return "\n\n".join(blocks) + "\n"


# ---------------------------------------------------------------------------
# Envío
# ---------------------------------------------------------------------------

def send_day(day, prefer="auto"):
    """Crea (o actualiza, si ya se envió) la sesión de ese día en el
    calendario de intervals.icu."""
    conf = _load()
    if not conf:
        raise IntervalsError("Primero conecta tu cuenta de intervals.icu (clave API).")
    if not day.get("steps"):
        raise IntervalsError("Ese día no tiene una sesión para enviar.")
    # si dos usuarios comparten cuenta, que una sesión no pise a la del otro
    me = users.current()
    owner = "" if me == users.MAIN else f"{me}-"
    title = day.get("title") or "Entrenamiento Bretoira"
    if shared_with():
        title = f"{users.get(me)['name']}: {title}"
    event = {
        "category": "WORKOUT",
        "type": "Run",
        "start_date_local": f"{day['date']}T00:00:00",
        "name": title,
        "description": workout_text(day, prefer),
        # mismo día → misma sesión: si la vuelves a enviar, se reemplaza
        "external_id": f"bretoira-{owner}{day['date']}",
    }
    aid = conf["athlete_id"]
    result = _request("POST", f"/athlete/{aid}/events/bulk", conf["key"], params={"upsert": "true"}, json=[event])
    ev = (result or [{}])[0] if isinstance(result, list) else (result or {})
    return {"id": ev.get("id"), "url": "https://intervals.icu/calendar"}
