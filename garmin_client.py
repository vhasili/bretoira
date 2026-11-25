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
garmin_client.py — conexión con tu cuenta de Garmin Connect para bajar el
archivo original (.fit) de una actividad a partir de su enlace.

Tu contraseña se usa UNA sola vez para iniciar sesión y NO se guarda en
ningún lado. Lo que queda guardado es el "token" de sesión que entrega Garmin
(como cuando marcas "recordarme" en la web), en
fit_viewer/data/garmin_tokens/garmin_tokens.json. Dura meses y se renueva
solo; si lo borras (botón "Desconectar"), hay que volver a iniciar sesión.

Usa la librería no oficial 'garminconnect'. Garmin puede cambiar su sistema
de login en cualquier momento y romperla; en ese caso actualízala con
    python -m pip install -U garminconnect
"""

import contextlib
import threading
from pathlib import Path

try:
    from garminconnect import (
        Garmin,
        GarminConnectAuthenticationError,
        GarminConnectTooManyRequestsError,
    )
except ImportError:  # el resto de Bretoira funciona igual sin esta librería
    Garmin = None
    GarminConnectAuthenticationError = GarminConnectTooManyRequestsError = Exception

TOKEN_DIR = Path(__file__).parent / "data" / "garmin_tokens"


class GarminError(Exception):
    """Error con un mensaje listo para mostrar al usuario."""


_lock = threading.Lock()
_client = None          # sesión activa (objeto Garmin ya autenticado)
_pending_mfa = None     # (Garmin, estado) mientras se espera el código de verificación


def _require_library():
    if Garmin is None:
        raise GarminError(
            "Falta la librería 'garminconnect'. Cierra Bretoira y vuelve a abrirlo "
            "con iniciar.bat para que se instale."
        )


def _friendly(e):
    if isinstance(e, GarminConnectTooManyRequestsError):
        return GarminError("Garmin bloqueó temporalmente los intentos de inicio de sesión. Espera unos minutos y prueba de nuevo.")
    if isinstance(e, GarminConnectAuthenticationError):
        return GarminError("Garmin rechazó el inicio de sesión: revisa el correo y la contraseña (o el código de verificación).")
    return GarminError(f"No se pudo conectar con Garmin: {e}")


def _save_tokens(client):
    TOKEN_DIR.mkdir(parents=True, exist_ok=True)
    client.client.dump(str(TOKEN_DIR))


def _client_from_saved_tokens():
    """Recupera la sesión desde el token guardado (sin contraseña)."""
    global _client
    if _client is not None:
        return _client
    if Garmin is None or not (TOKEN_DIR / "garmin_tokens.json").exists():
        return None
    client = Garmin()
    try:
        client.login(tokenstore=str(TOKEN_DIR))
    except Exception:
        return None  # token vencido o inválido: hay que volver a iniciar sesión
    _client = client
    return _client


def status():
    with _lock:
        client = _client_from_saved_tokens()
        return {
            "library_installed": Garmin is not None,
            "connected": client is not None,
            "name": client.get_full_name() if client else None,
            "waiting_mfa": _pending_mfa is not None,
        }


def login(email, password):
    """Inicia sesión. Devuelve "ok" o "needs_mfa" (si tu cuenta tiene
    verificación en dos pasos: Garmin te manda un código por correo/SMS)."""
    global _client, _pending_mfa
    _require_library()
    if not email or not password:
        raise GarminError("Introduce el correo y la contraseña de Garmin Connect.")
    with _lock:
        _pending_mfa = None
        client = Garmin(email, password, return_on_mfa=True)
        try:
            result, state = client.login()
        except Exception as e:
            raise _friendly(e) from e
        if result == "needs_mfa":
            _pending_mfa = (client, state)
            return "needs_mfa"
        try:
            _save_tokens(client)
        except Exception as e:
            raise _friendly(e) from e
        _client = None
        if _client_from_saved_tokens() is None:
            raise GarminError("Se inició sesión pero no se pudo recuperar el perfil de Garmin. Prueba de nuevo.")
        return "ok"


def submit_mfa(code):
    global _client, _pending_mfa
    with _lock:
        if _pending_mfa is None:
            raise GarminError("No hay ningún inicio de sesión esperando código. Vuelve a ingresar tu correo y contraseña.")
        client, state = _pending_mfa
        try:
            client.resume_login(state, (code or "").strip())
            _save_tokens(client)
        except Exception as e:
            raise _friendly(e) from e
        _pending_mfa = None
        _client = client
        return "ok"


def logout():
    global _client, _pending_mfa
    with _lock:
        _client = None
        _pending_mfa = None
        with contextlib.suppress(FileNotFoundError):
            (TOKEN_DIR / "garmin_tokens.json").unlink()


def download_original(activity_id):
    """Baja el "original" de la actividad: un .zip con el .fit adentro."""
    with _lock:
        client = _client_from_saved_tokens()
        if client is None:
            raise GarminError("No estás conectado a Garmin Connect.")
        try:
            data = client.download_activity(
                activity_id, dl_fmt=Garmin.ActivityDownloadFormat.ORIGINAL
            )
        except Exception as e:
            raise GarminError(
                f"Garmin no dejó bajar la actividad {activity_id} (¿es tuya y existe?): {e}"
            ) from e
        # el token puede haberse renovado durante la descarga: lo guardamos
        with contextlib.suppress(Exception):
            _save_tokens(client)
        return data


def list_activities(start=0, limit=100):
    """Una página de actividades (la más reciente primero), mismo formato JSON
    que la lista de la web de Garmin Connect."""
    with _lock:
        client = _client_from_saved_tokens()
        if client is None:
            raise GarminError("No estás conectado a Garmin Connect.")
        try:
            return client.get_activities(start, limit) or []
        except Exception as e:
            raise _friendly(e) from e


def upload_and_schedule(workout, date_str):
    """Crea el entrenamiento en tu cuenta de Garmin Connect y lo agenda en el
    calendario ese día (después se sincroniza solo al reloj)."""
    with _lock:
        client = _client_from_saved_tokens()
        if client is None:
            raise GarminError(
                "Para enviar entrenamientos al calendario hay que conectar la cuenta con correo y "
                "contraseña (Opción 2): la clave API personal de Garmin solo permite leer datos."
            )
        try:
            created = client.upload_workout(workout)
            workout_id = (created or {}).get("workoutId")
            if not workout_id:
                raise GarminError("Garmin no devolvió el identificador del entrenamiento creado.")
            client.schedule_workout(workout_id, date_str)
        except GarminError:
            raise
        except Exception as e:
            raise _friendly(e) from e
        return {"workout_id": workout_id,
                "url": f"https://connect.garmin.com/modern/workout/{workout_id}"}
