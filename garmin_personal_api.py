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
garmin_personal_api.py — acceso a tus datos con la API PERSONAL oficial de
Garmin Connect (clave API que creas en
https://connect.garmin.com/app/settings/personalApiToken).

Cómo funciona (documentación de Garmin):
  1. Con la clave se pide un "access token" (POST al endpoint de token, con
     la cabecera  Authorization: ApiKey <clave>). Dura 24 h; no hay refresh,
     se pide otro con la misma clave.
  2. Con el token (Authorization: Bearer <token>) se bajan los datos, entre
     ellos el archivo original .FIT de cada actividad.

La clave se guarda en data/garmin_api_key.bin CIFRADA con tu usuario de
Windows (DPAPI): copiada a otro ordenador u otro usuario no sirve.
El token se guarda solo en memoria.
"""

import base64
import contextlib
import ctypes
import json
import sys
import threading
import time

import requests

import users

BASE_URL = "https://personal.connectapi.garmin.com"
TOKEN_URL = BASE_URL + "/personalapitoken-service/personal-api/personal-api-key/token"
TIMEOUT = 60


class PersonalApiError(Exception):
    """Error con un mensaje listo para mostrar al usuario."""


# ---------------------------------------------------------------------------
# Cifrado de la clave con DPAPI (Windows). En otros sistemas queda en base64.
# ---------------------------------------------------------------------------

class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = _Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out))
    if not ok:
        raise OSError("DPAPI falló")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _encrypt(text: str) -> bytes:
    raw = text.encode("utf-8")
    if sys.platform == "win32":
        return b"DPAPI" + _dpapi(raw, True)
    return b"B64" + base64.b64encode(raw)


def _decrypt(data: bytes) -> str:
    if data.startswith(b"DPAPI"):
        return _dpapi(data[5:], False).decode("utf-8")
    if data.startswith(b"B64"):
        return base64.b64decode(data[3:]).decode("utf-8")
    raise ValueError("formato desconocido")


# ---------------------------------------------------------------------------

_lock = threading.Lock()
_tokens = {}  # id de usuario -> (token, vencimiento): cada uno con su cuenta


def _key_file():
    return users.data_dir() / "garmin_api_key.bin"


def _load_key():
    if not _key_file().exists():
        return None
    try:
        return _decrypt(_key_file().read_bytes())
    except Exception:
        return None  # p. ej. archivo copiado desde otro usuario de Windows


def is_configured():
    return _load_key() is not None


def _jwt_exp(token):
    """Vencimiento (epoch) leído del token JWT; si no se puede, 23 h."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return float(json.loads(base64.urlsafe_b64decode(payload))["exp"])
    except Exception:
        return time.time() + 23 * 3600


def _request_token(key):
    try:
        resp = requests.post(
            TOKEN_URL,
            headers={"Authorization": f"ApiKey {key}", "Accept": "*/*"},
            timeout=TIMEOUT,
        )
    except requests.RequestException as e:
        raise PersonalApiError(f"No se pudo conectar con Garmin: {e}") from e
    if resp.status_code in (401, 403):
        raise PersonalApiError(
            "Garmin rechazó la clave API (¿está completa, vencida o borrada?). "
            "Crea una nueva en Garmin Connect → Configuración → Clave de API personal."
        )
    if not resp.ok:
        raise PersonalApiError(f"Garmin respondió {resp.status_code} al pedir el token.")

    body = resp.text.strip()
    token, exp = None, None
    if body.startswith("{"):
        try:
            data = json.loads(body)
        except ValueError:
            data = {}
        token = data.get("access_token") or data.get("accessToken") or data.get("token")
        expires_in = data.get("expires_in") or data.get("expiresIn")
        if expires_in:
            exp = time.time() + float(expires_in)
    else:
        token = body.strip('"')
    if not token:
        raise PersonalApiError("Garmin no devolvió un token de acceso.")
    return token, exp or _jwt_exp(token)


def _get_token(force_new=False):
    token, exp = _tokens.get(users.current(), (None, 0.0))
    if not force_new and token and time.time() < exp - 300:
        return token
    key = _load_key()
    if key is None:
        raise PersonalApiError("No hay ninguna clave API de Garmin guardada.")
    _tokens[users.current()] = _request_token(key)
    return _tokens[users.current()][0]


def save_key(key):
    """Comprueba la clave pidiendo un token y, si sirve, la guarda cifrada."""
    key = (key or "").strip()
    if len(key) < 20:
        raise PersonalApiError("Esa clave parece incompleta. Cópiala entera desde Garmin Connect.")
    with _lock:
        token, exp = _request_token(key)
        _key_file().parent.mkdir(parents=True, exist_ok=True)
        _key_file().write_bytes(_encrypt(key))
        _tokens[users.current()] = (token, exp)


def delete_key():
    with _lock:
        _tokens.pop(users.current(), None)
        _key_file().unlink(missing_ok=True)


def _get(path, params=None, accept="application/json"):
    with _lock:
        for attempt in (0, 1):
            token = _get_token(force_new=attempt == 1)
            try:
                resp = requests.get(
                    BASE_URL + path,
                    params=params,
                    headers={"Authorization": f"Bearer {token}", "Accept": accept},
                    timeout=TIMEOUT,
                )
            except requests.RequestException as e:
                raise PersonalApiError(f"No se pudo conectar con Garmin: {e}") from e
            if resp.status_code == 401 and attempt == 0:
                continue  # token vencido: pedimos otro y reintentamos una vez
            return resp
    return resp


def download_original(activity_id):
    """Archivo original de la actividad: un .zip con el .fit o el .fit suelto.
    Devuelve (bytes, nombre_sugerido)."""
    resp = _get(
        f"/download-service/files/activity/{activity_id}",
        accept="application/x-zip-compressed, application/octet-stream, */*",
    )
    if resp.status_code == 404:
        raise PersonalApiError(f"Garmin no encontró la actividad {activity_id} en tu cuenta.")
    if resp.status_code == 403:
        # Pasa cuando la actividad es de OTRA cuenta (p. ej. un enlace compartido
        # por otra persona): si es pública se puede ver su ficha, pero la API
        # personal solo deja bajar los archivos de tu propia cuenta.
        name = None
        detail = _get(f"/activity-service/activity/{activity_id}")
        if detail.ok:
            with contextlib.suppress(Exception):
                name = detail.json().get("activityName")
        raise PersonalApiError(
            (f"La actividad {activity_id}" + (f" («{name}»)" if name else ""))
            + " no es de tu cuenta de Garmin: es de otra persona o de otra cuenta tuya. "
            "Con la clave API solo se pueden bajar las actividades de la cuenta que creó la clave. "
            "Si es de otra cuenta, pide que exporten el original (⚙ → Exportar original) "
            "y arrastra el .zip al recuadro."
        )
    if not resp.ok or not resp.content:
        raise PersonalApiError(f"Garmin respondió {resp.status_code} al bajar la actividad {activity_id}.")
    data = resp.content
    if data[:2] == b"PK":
        return data, f"{activity_id}.zip"
    if data[8:12] == b".FIT":
        return data, f"{activity_id}_ACTIVITY.fit"
    raise PersonalApiError("Garmin devolvió un archivo que no es .fit ni .zip.")


def recent_activities(limit=20):
    resp = _get(
        "/activitylist-service/activities/search/activities",
        params={"start": 0, "limit": limit},
    )
    if not resp.ok:
        raise PersonalApiError(f"Garmin respondió {resp.status_code} al listar las actividades.")
    out = []
    for a in resp.json() or []:
        out.append({
            "activity_id": a.get("activityId"),
            "name": a.get("activityName"),
            "type": (a.get("activityType") or {}).get("typeKey"),
            "start_local": a.get("startTimeLocal"),
            "distance_m": a.get("distance"),
            "duration_s": a.get("duration"),
        })
    return out
