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
treadmill.py — sesiones en cinta de correr.

Qué dicen los estudios (y por qué se tratan así):

  * Miller et al. 2019 (metaanálisis, 34 estudios, doi 10.1007/s40279-019-01087-9):
    a ritmos submáximos el consumo de oxígeno y la FC son parecidos en cinta y
    fuera; el rendimiento en cinta tiende a ser algo peor.
  * Jones y Doust 1996 (9 corredores, doi 10.1080/02640419608727717): sin
    resistencia del aire, la cinta al 0 % cuesta menos a ritmos rápidos; al 1 %
    iguala el coste de correr fuera entre 10,5 y 18 km/h. Por debajo de unos
    12 km/h no hubo diferencia entre el 0 % y el 1 %.
  * Van Hooren et al. 2020 (metaanálisis, 33 estudios,
    doi 10.1007/s40279-019-01237-z): biomecánica comparable en general, con
    menos desplazamiento vertical y unos 5 ms más de contacto en cinta.

No hay, por tanto, un factor fiable para «convertir» la potencia o la técnica
que mide un reloj en cinta en la de una salida real. Lo que se hace es:

  * el pulso, el tiempo y la carga valen (la carga se calcula por pulso);
  * la distancia se puede corregir con la que marcó la cinta, y con ella el
    ritmo y la zancada;
  * el desnivel del reloj no se usa (en cinta no significa nada);
  * potencia, eficiencia, técnica y ritmo NO entran en las tendencias, los
    récords ni los ritmos del plan, que salen solo de lo que corres fuera.

Los datos del reloj nunca se sobrescriben: se ajustan al leerlos y al quitar
la marca vuelven a ser los de antes.
"""

import cross_training

# Lo que el propio reloj llama cinta. «indoor_running» no está: también es la
# pista cubierta, que no es una cinta.
AUTO_SUB_SPORTS = {"treadmill", "virtual_activity"}
# La sesión, en el historial, guarda estos datos de la marca
MARK_FIELDS = ("sub_sport", "treadmill", "treadmill_distance_m", "treadmill_incline_pct", "cross_kind")

MIN_RATIO, MAX_RATIO = 0.5, 2.0   # distancia de la cinta / distancia del reloj


def is_treadmill(session):
    """Manda lo que marcaste tú; si no marcaste nada, lo que diga el reloj."""
    if cross_training.is_cross(session):
        return False
    manual = session.get("treadmill")
    if manual is not None:
        return bool(manual)
    return str(session.get("sub_sport") or "") in AUTO_SUB_SPORTS


def outdoor_only(sessions):
    """Solo lo corrido fuera: ni cinta ni entrenamiento cruzado."""
    return [s for s in sessions if not is_treadmill(s) and not cross_training.is_cross(s)]


def raw(session):
    """La sesión con los valores del reloj, sin los ajustes de cinta."""
    original = session.get("watch_values")
    if not original:
        return session
    return {k: v for k, v in {**session, **original}.items() if k != "watch_values"}


def distance_factor(session):
    """Distancia de la cinta / distancia del reloj (1 si no se corrigió)."""
    if not is_treadmill(session):
        return 1.0
    real = session.get("treadmill_distance_m")
    watch = raw(session).get("distance_m")
    return real / watch if real and watch else 1.0


def apply(session):
    """Ajusta (en el propio dict) los valores de una sesión en cinta y guarda
    los del reloj en 'watch_values'. Se puede llamar varias veces."""
    base = raw(session)
    if base is not session:
        session.clear()
        session.update(base)
    session["is_treadmill"] = is_treadmill(session)
    session["cross"] = cross_training.label(session)   # para la página
    if not session["is_treadmill"]:
        return session
    factor = distance_factor(session)
    changed = {"total_ascent": None, "total_descent": None}
    if session.get("treadmill_distance_m"):
        changed["distance_m"] = session["treadmill_distance_m"]
    if factor != 1.0:
        if session.get("avg_step_length"):
            changed["avg_step_length"] = session["avg_step_length"] * factor
        if session.get("avg_vertical_ratio"):
            changed["avg_vertical_ratio"] = session["avg_vertical_ratio"] / factor
    session["watch_values"] = {k: session.get(k) for k in changed}
    session.update(changed)
    return session


def scale_records(records, factor):
    """Corrige distancia, velocidad y zancada de cada punto."""
    if factor == 1.0:
        return
    for r in records:
        for key in ("distance", "speed", "enhanced_speed", "step_length"):
            if isinstance(r.get(key), (int, float)):
                r[key] = r[key] * factor
        if isinstance(r.get("vertical_ratio"), (int, float)):
            r["vertical_ratio"] = r["vertical_ratio"] / factor


def outdoor_speed_range(speed, incline_pct=None):
    """Velocidad (m/s) en llano y al aire libre con un gasto parecido, como
    margen (más lenta, más rápida), o None si no se puede estimar.

    Los estudios no coinciden en si la cinta equivale a correr fuera al 0 % o
    al 1 %, así que se dan los dos extremos. La pendiente se pasa a velocidad
    con la ecuación de carrera del ACSM: VO2 = 0,2·v + 0,9·v·pendiente."""
    if not speed or speed < 2:   # andando la ecuación es otra
        return None
    incline = (incline_pct or 0) / 100
    return speed * (1 + 4.5 * (incline - 0.01)), speed * (1 + 4.5 * incline)


def validate(body):
    """Cuerpo de la petición de marcar -> valores para guardar."""
    flag = body.get("treadmill")
    if flag not in (True, False, None):
        raise ValueError("Indica si la sesión es en cinta o no.")
    out = {"treadmill": None if flag is None else int(flag)}

    def number(key, low, high, label):
        value = body.get(key)
        if value in (None, ""):
            return None
        try:
            value = float(str(value).replace(",", "."))
        except ValueError:
            raise ValueError(f"{label}: escribe un número.")
        if not low <= value <= high:   # también descarta NaN
            raise ValueError(f"{label}: tiene que estar entre {low:g} y {high:g}.")
        return value

    if "distance_km" in body:
        km = number("distance_km", 0.1, 200, "Distancia de la cinta (km)")
        out["treadmill_distance_m"] = km * 1000 if km else None
    if "incline_pct" in body:
        out["treadmill_incline_pct"] = number("incline_pct", -5, 40, "Inclinación (%)")
    return out
