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
watches.py — marcas de reloj y de dónde salen las carreras de cada una.

  - Garmin: directamente de Garmin Connect, con su clave API personal.
  - Las demás: de intervals.icu (gratis), que se conecta con cada marca y deja
    bajar el archivo original con la clave API de cada usuario.

La marca se guarda en la configuración de cada usuario; si no ha elegido
ninguna, es Garmin.
"""

import db

_CONNECT = ("En intervals.icu, entra en Settings → Connections, conecta {name} "
            "y activa la descarga de actividades.")
_PLANNED = ("En intervals.icu, entra en Settings → Connections, conecta {name} y activa la subida de "
            "entrenamientos planificados (planned workouts).")

# connect: cómo llegan las carreras a intervals.icu
# planned: cómo llegan las sesiones del plan al reloj
BRANDS = {
    "garmin": {"name": "Garmin", "connect": "", "planned": _PLANNED},
    "apple": {
        "name": "Apple Watch",
        "connect": "En el iPhone, instala una app que suba tus entrenamientos a intervals.icu (por ejemplo, "
                   "HealthFit), dale permiso para leer Salud y activa en ella la sincronización automática con intervals.icu.",
        "planned": "intervals.icu no puede mandar sesiones directamente al Apple Watch: hace falta una app del iPhone que las "
                   "recoja de allí (por ejemplo, HealthFit o Intervals.icu Companion).",
    },
    "polar": {
        "name": "Polar", "connect": _CONNECT,
        "planned": "Polar no admite recibir sesiones de intervals.icu: las verás en el calendario de intervals.icu, pero no en el reloj.",
    },
    "suunto": {"name": "Suunto", "connect": _CONNECT, "planned": _PLANNED},
    "coros": {"name": "COROS", "connect": _CONNECT, "planned": _PLANNED},
    "amazfit": {
        "name": "Amazfit (Zepp)", "connect": _CONNECT,
        "planned": _PLANNED + " Solo funciona con algunos modelos.",
    },
    "huawei": {
        "name": "Huawei", "connect": _CONNECT,
        "planned": "Las sesiones llegan al calendario de intervals.icu. Mira en Settings → Connections si tu Huawei admite "
                   "recibirlas (planned workouts); no está confirmado.",
    },
    "wahoo": {"name": "Wahoo", "connect": _CONNECT, "planned": _PLANNED},
    "otro": {
        "name": "Otra marca",
        "connect": "Haz que tus carreras lleguen a intervals.icu: mira si tu marca aparece en Settings → Connections, o sube allí los archivos .fit.",
        "planned": "Mira en intervals.icu, en Settings → Connections, si tu marca admite recibir entrenamientos planificados (planned workouts).",
    },
}


def current():
    """Marca elegida por el usuario activo."""
    brand = db.get_settings().get("watch_brand")
    return brand if brand in BRANDS else "garmin"


def choose(brand):
    if brand not in BRANDS:
        raise ValueError("No conozco esa marca de reloj.")
    db.save_settings({"watch_brand": brand})


def info():
    brand = current()
    row = BRANDS[brand]
    return {
        "brand": brand,
        "name": row["name"],
        "source": "garmin" if brand == "garmin" else "intervals",
        "connect": row["connect"].format(name=row["name"]),
        "planned": row["planned"].format(name=row["name"]),
        "brands": [{"id": k, "name": v["name"]} for k, v in BRANDS.items()],
    }
