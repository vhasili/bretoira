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
users.py — varios usuarios independientes en el mismo Bretoira.

Cada usuario tiene su propia carpeta con su historial, su configuración, sus
claves de Garmin y de intervals.icu, sus .fit y su plan importado:

  data/                    -> el primer usuario («principal»); es donde estaba
                              todo antes de haber varios, así no se mueve nada
  data/usuarios/<id>/      -> los demás
  data/usuarios.json       -> la lista (id y nombre)

El usuario activo es una variable de CONTEXTO (contextvars): cada petición web
y cada hilo tiene el suyo, de modo que dos personas pueden usar Bretoira a la
vez. Si nadie lo ha fijado, data_dir() falla a propósito: es preferible un
error a leer o escribir en los datos de otra persona.

No hay contraseñas: separa los datos, no los protege de alguien que use el
mismo usuario de Windows.
"""

import contextlib
import contextvars
import json
import os
import re
import secrets
import shutil
import threading
from pathlib import Path

# BRETOIRA_DATA permite usar otra carpeta de datos (p. ej. para hacer pruebas)
ROOT = Path(os.environ.get("BRETOIRA_DATA") or Path(__file__).parent / "data")
MAIN = "principal"
MAX_NAME = 40

_current = contextvars.ContextVar("bretoira_user", default=None)
_lock = threading.RLock()


class UserError(Exception):
    """Error con un mensaje listo para mostrar al usuario."""


# ---------------------------------------------------------------------------
# Lista de usuarios
# ---------------------------------------------------------------------------

def _registry():
    return ROOT / "usuarios.json"


def list_users():
    with _lock:
        path = _registry()
        rows = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    if not any(u["id"] == MAIN for u in rows):
        rows.insert(0, {"id": MAIN, "name": "Usuario 1"})
    return rows


def _write(rows):
    ROOT.mkdir(parents=True, exist_ok=True)
    tmp = _registry().with_suffix(".tmp")
    tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(_registry())  # de golpe: nunca queda una lista a medias


def get(user_id):
    return next((u for u in list_users() if u["id"] == user_id), None)


def _clean_name(name, rows, own_id=None):
    name = re.sub(r"\s+", " ", str(name or "")).strip()
    if not name:
        raise UserError("Escribe un nombre para el usuario.")
    if len(name) > MAX_NAME:
        raise UserError(f"El nombre es demasiado largo (máximo {MAX_NAME} letras).")
    if any(u["name"].casefold() == name.casefold() and u["id"] != own_id for u in rows):
        raise UserError("Ya hay un usuario con ese nombre.")
    return name


def create(name):
    with _lock:
        rows = list_users()
        # el id es aleatorio: el nombre nunca forma parte de una ruta
        user = {"id": secrets.token_hex(4), "name": _clean_name(name, rows)}
        (ROOT / "usuarios" / user["id"]).mkdir(parents=True)
        _write(rows + [user])
    return user


def rename(user_id, name):
    with _lock:
        rows = list_users()
        user = next((u for u in rows if u["id"] == user_id), None)
        if user is None:
            raise UserError("Ese usuario ya no existe.")
        user["name"] = _clean_name(name, rows, user_id)
        _write(rows)
    return user


def delete(user_id, confirm_name):
    """Borra el usuario y TODOS sus datos. Hay que repetir su nombre."""
    with _lock:
        rows = list_users()
        user = next((u for u in rows if u["id"] == user_id), None)
        if user is None:
            raise UserError("Ese usuario ya no existe.")
        if user_id == MAIN:
            raise UserError("El primer usuario no se puede borrar.")
        if str(confirm_name or "").strip() != user["name"]:
            raise UserError("El nombre no coincide: no se ha borrado nada.")
        folder = ROOT / "usuarios" / user_id
        # primero fuera de la lista: desde aquí nadie puede volver a usarlo
        _write([u for u in rows if u["id"] != user_id])
        try:
            if folder.exists():
                shutil.rmtree(folder)
        except OSError as e:
            raise UserError(f"Usuario quitado, pero no se pudo borrar su carpeta {folder}: {e}") from e


# ---------------------------------------------------------------------------
# Usuario activo
# ---------------------------------------------------------------------------

def activate(user_id):
    """Fija el usuario de este contexto (None = ninguno)."""
    if user_id is not None and get(user_id) is None:
        raise UserError("Ese usuario ya no existe.")
    _current.set(user_id)


@contextlib.contextmanager
def use(user_id):
    if get(user_id) is None:
        raise UserError("Ese usuario ya no existe.")
    token = _current.set(user_id)
    try:
        yield
    finally:
        _current.reset(token)


def current():
    user_id = _current.get()
    if user_id is None:
        raise RuntimeError("No hay ningún usuario activo.")
    return user_id


def data_dir():
    """Carpeta de datos del usuario activo."""
    user_id = current()
    return ROOT if user_id == MAIN else ROOT / "usuarios" / user_id


def start_thread(target, *args):
    """Lanza un hilo que trabaja para el usuario activo AHORA (los hilos no
    heredan el contexto)."""
    user_id = current()

    def run():
        with use(user_id):
            target(*args)

    threading.Thread(target=run, daemon=True).start()
