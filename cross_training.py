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
cross_training.py — entrenamiento cruzado: elíptica, bici estática, cardio.

Cuenta para la carga (por pulso), las horas y las zonas de pulso. A diferencia
de la cinta, tampoco entra en los kilómetros: ni la distancia ni la potencia de
una máquina se pueden comparar con las de correr.

Lo reconoce por el deporte que grabó el reloj; si lo grabaste con otro perfil,
lo puedes indicar tú ('cross_kind'). El dato del reloj no se toca.
"""

RUNNING_SPORTS = {"running", "walking", "hiking", "trail_running", "track_running"}
KINDS = {"elliptical": "Elíptica", "indoor_bike": "Bici estática", "cardio": "Cardio"}
OTHER = {"cycling": "Ciclismo", "swimming": "Natación", "rowing": "Remo"}

_BIKE = {"indoor_cycling", "spin", "virtual_activity"}

# Cómo las llaman Garmin e intervals.icu en la lista de actividades
_SYNC_TYPES = {"elliptical", "indoor_cycling", "virtual_ride", "virtualride", "indoor_cardio"}


def kind(session):
    """'elliptical', 'indoor_bike', 'cardio', 'other' o None si es carrera."""
    manual = session.get("cross_kind")
    if manual in KINDS:
        return manual
    sport = str(session.get("sport") or "").lower()
    sub = str(session.get("sub_sport") or "").lower()
    if not sport or sport == "desconocido" or sport in RUNNING_SPORTS:
        return None
    if sub == "elliptical":
        return "elliptical"
    if sub in _BIKE and sport in ("cycling", "fitness_equipment"):
        return "indoor_bike"
    if sub == "cardio_training" or (sport in ("training", "fitness_equipment") and sub in ("", "generic")):
        return "cardio"
    return "other"


def is_cross(session):
    return kind(session) is not None


def is_indoor(session):
    """En interior seguro: el tiempo de la calle no vale."""
    return kind(session) in KINDS


def label(session):
    k = kind(session)
    if k is None:
        return None
    return KINDS.get(k) or OTHER.get(str(session.get("sport")).lower(), "Otro deporte")


def is_sync_type(type_key, trainer=False):
    """¿Se baja sola al sincronizar? 'trainer' = bici en rodillo o estática."""
    t = str(type_key or "").lower()
    return t in _SYNC_TYPES or (t == "ride" and bool(trainer))


def validate(value):
    if value in (None, ""):
        return None
    if value not in KINDS:
        raise ValueError("Tipo de entrenamiento no válido.")
    return value
