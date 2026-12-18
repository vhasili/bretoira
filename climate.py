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
climate.py — índice WBGT (temperatura de globo y bulbo húmedo) de cada sesión.

El WBGT mide el estrés térmico real al aire libre:

    WBGT = 0,7 · T húmeda + 0,2 · T globo + 0,1 · T seca

No se mide con un reloj: hacen falta la temperatura, la humedad, el viento y
la radiación solar del lugar y la hora. Se piden a Open-Meteo (gratis para uso
no comercial, datos con licencia CC BY 4.0), SOLO si el usuario lo activa, y
enviando el punto de salida redondeado a 0,1° (unos 10 km), la altitud a 50 m y
las fechas. Nada más.

La temperatura de globo y la húmeda natural (al sol y al viento) se calculan
con el balance de energía de Liljegren y otros, 2008
(doi 10.1080/15459620802310770), resuelto por bisección. La radiación directa,
la difusa y la presión vienen de los datos, en vez de estimarse.

Es el valor del ambiente en la zona, no el de tu piel: no cuenta el viento que
haces al correr, ni la sombra, ni el calor del asfalto de una calle concreta.
"""

import math
import threading
import time
from datetime import datetime, timedelta, timezone

import requests

import analysis
import db
import treadmill
import users

URL = "https://archive-api.open-meteo.com/v1/archive"
TIMEOUT = 30
RETRY_S = 6 * 3600          # si un día aún no tiene datos, se reintenta más tarde
MAX_GROUP_DAYS = 31
VARIABLES = ("temperature_2m", "relative_humidity_2m", "wind_speed_10m", "surface_pressure",
             "shortwave_radiation", "direct_radiation")

# Mismas franjas que las banderas de carrera que se atribuyen al ACSM
LEVELS = [
    (18.0, "green", "Bajo (verde)", "Condiciones seguras para la mayoría. Con esfuerzos muy intensos, el golpe de calor sigue siendo posible."),
    (23.0, "yellow", "Moderado (amarilla)", "Sube la fatiga por calor: baja un poco el ritmo objetivo y cuida la hidratación."),
    (28.0, "red", "Alto (roja)", "Riesgo elevado de agotamiento por calor. Sin aclimatar o con patologías previas, baja mucho la intensidad o déjalo para otra hora."),
    (float("inf"), "black", "Extremo (negra)", "Peligro de golpe de calor: se recomienda suspender las sesiones intensas y las carreras."),
]

# Mantzios y otros, 2022: mejor rendimiento entre 7,5 y 15 °C de WBGT; fuera de
# ahí, entre un 0,3 y un 0,4 % peor por grado (atletas de élite en competición).
OPTIMUM = (7.5, 15.0)
LOSS_PCT = (0.3, 0.4)


def level(wbgt):
    for limit, key, name, advice in LEVELS:
        if wbgt < limit:
            return {"key": key, "name": name, "advice": advice}


def performance_loss(wbgt):
    """(% mínimo, % máximo) de pérdida en competición, en corredores de élite."""
    degrees = max(0.0, wbgt - OPTIMUM[1])
    return tuple(round(degrees * p, 1) for p in LOSS_PCT)


# ---------------------------------------------------------------------------
# Modelo de Liljegren (2008)
# ---------------------------------------------------------------------------

SIGMA = 5.6696e-8
M_AIR, M_H2O = 28.97, 18.015
R_AIR = 8314.34 / M_AIR
CP = 1003.5
PR = CP / (CP + 1.25 * R_AIR)
SFC_ALBEDO, SFC_EMIS = 0.45, 0.999
GLOBE_D, GLOBE_ALBEDO, GLOBE_EMIS = 0.0508, 0.05, 0.95
WICK_D, WICK_L, WICK_ALBEDO, WICK_EMIS = 0.007, 0.0254, 0.4, 0.95
MIN_WIND = 0.13
WIND_10M_TO_2M = 0.748      # perfil logarítmico sobre hierba (FAO-56)


def _esat(t):
    """Presión de vapor de saturación (hPa), t en kelvin."""
    return 1.004 * 6.1121 * math.exp(17.502 * (t - 273.15) / (t - 32.18))


def _viscosity(t):
    omega = (t / 97.0 - 2.9) / 0.4 * -0.034 + 1.048
    return 2.6693e-6 * math.sqrt(M_AIR * t) / (3.617 ** 2 * omega)


def _conductivity(t):
    return (CP + 1.25 * R_AIR) * _viscosity(t)


def _diffusivity(t, p):
    pcrit13 = (36.4 * 218.0) ** (1 / 3)
    tcrit512 = (132.0 * 647.3) ** (5 / 12)
    tcrit12 = math.sqrt(132.0 * 647.3)
    mix = math.sqrt(1 / M_AIR + 1 / M_H2O)
    return 3.640e-4 * (t / tcrit12) ** 2.334 * pcrit13 * tcrit512 * mix / (p / 1013.25) * 1e-4


def _sky_emissivity(e):
    return 0.575 * e ** 0.143


def _reynolds(d, t, p, wind):
    return max(wind, MIN_WIND) * (p * 100 / (R_AIR * t)) * d / _viscosity(t)


def _solve(balance, low, high):
    """Temperatura en la que se anula 'balance' (decreciente)."""
    for _ in range(60):
        mid = (low + high) / 2
        if balance(mid) > 0:
            low = mid
        else:
            high = mid
    return (low + high) / 2


def wbgt(temp_c, humidity_pct, wind_2m, solar, direct_fraction, cos_zenith, pressure=1010.0):
    """WBGT y sus componentes en °C. solar: radiación global horizontal (W/m²)."""
    ta = temp_c + 273.15
    e = max(humidity_pct, 1.0) / 100 * _esat(ta)
    solar = max(0.0, solar or 0.0)
    cza = max(0.0, cos_zenith or 0.0)
    # con el sol casi en el horizonte la geometría se dispara: todo, difuso
    fdir = min(0.9, max(0.0, direct_fraction or 0.0)) if cza > 0.05 else 0.0
    beam = 1 / (2 * cza) - 1 if fdir else 0.0
    tan_z = math.sqrt(1 - min(cza, 1.0) ** 2) / cza if fdir else 0.0
    longwave = 0.5 * (_sky_emissivity(e) + SFC_EMIS) * ta ** 4

    def globe(t):
        tref = (t + ta) / 2
        nu = 2 + 0.6 * math.sqrt(_reynolds(GLOBE_D, tref, pressure, wind_2m)) * PR ** (1 / 3)
        h = nu * _conductivity(tref) / GLOBE_D
        return (longwave - h / (SIGMA * GLOBE_EMIS) * (t - ta)
                + solar / (2 * SIGMA * GLOBE_EMIS) * (1 - GLOBE_ALBEDO) * (fdir * beam + 1 + SFC_ALBEDO) - t ** 4)

    def wick(t):
        tref = (t + ta) / 2
        mu = _viscosity(tref)
        nu = 0.281 * _reynolds(WICK_D, tref, pressure, wind_2m) ** 0.6 * PR ** 0.44
        h = nu * _conductivity(tref) / WICK_D
        sc = mu / (pressure * 100 / (R_AIR * tref) * _diffusivity(tref, pressure))
        latent = (313.15 - tref) / 30 * -71100 + 2.4073e6
        ends = 0.25 * WICK_D / WICK_L
        gain = (SIGMA * WICK_EMIS * (longwave - t ** 4) + (1 - WICK_ALBEDO) * solar
                * ((1 - fdir) * (1 + ends) + fdir * (tan_z / math.pi + ends) + SFC_ALBEDO))
        ew = _esat(t)
        evaporation = latent / (CP * M_AIR / M_H2O) * (ew - e) / (pressure - ew) * (PR / sc) ** 0.56
        return ta - evaporation + gain / h - t

    tg = _solve(globe, ta - 30, ta + 90) - 273.15
    tw = _solve(wick, ta - 50, ta + 40) - 273.15
    return {"wbgt": 0.7 * tw + 0.2 * tg + 0.1 * temp_c, "wet": tw, "globe": tg, "dry": temp_c}


def cos_zenith(when, lat, lon):
    """Coseno del ángulo del sol con la vertical (NOAA, versión breve)."""
    utc = when.astimezone(timezone.utc)
    hour = utc.hour + utc.minute / 60 + utc.second / 3600
    g = 2 * math.pi / 365 * (utc.timetuple().tm_yday - 1 + (hour - 12) / 24)
    eqtime = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                       - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    angle = math.radians((hour * 60 + eqtime + 4 * lon) / 4 - 180)
    phi = math.radians(lat)
    return math.sin(phi) * math.sin(decl) + math.cos(phi) * math.cos(decl) * math.cos(angle)


# ---------------------------------------------------------------------------
# Tiempo que hizo en una sesión
# ---------------------------------------------------------------------------

def start_point(record_series):
    """Punto de salida redondeado (0,1° y 50 m), o None si no hay GPS."""
    for r in record_series:
        lat, lon = r.get("position_lat_degrees"), r.get("position_long_degrees")
        if lat is None or lon is None:
            continue
        alt = r.get("enhanced_altitude", r.get("altitude"))
        return {"lat": round(lat, 1), "lon": round(lon, 1),
                "alt": round(alt / 50) * 50 if isinstance(alt, (int, float)) else None}
    return None


def _fetch(point, first, last):
    params = {"latitude": point["lat"], "longitude": point["lon"], "start_date": first.isoformat(),
              "end_date": last.isoformat(), "hourly": ",".join(VARIABLES), "wind_speed_unit": "ms",
              "timeformat": "unixtime", "timezone": "GMT"}
    if point.get("alt") is not None:
        params["elevation"] = point["alt"]
    resp = requests.get(URL, params=params, timeout=TIMEOUT, headers={"User-Agent": "Bretoira"})
    if not resp.ok:
        raise RuntimeError(f"Open-Meteo respondió {resp.status_code}")
    return resp.json()["hourly"]


def _value(hourly, name, t):
    """Valor interpolado en el instante t (segundos). La radiación es la media
    de la hora anterior, así que corresponde a media hora antes."""
    times, values = hourly["time"], hourly[name]
    if name.endswith("radiation"):
        t += 1800
    i = int((t - times[0]) // 3600)
    if not 0 <= i < len(times) - 1 or values[i] is None or values[i + 1] is None:
        return None
    f = (t - times[i]) / 3600
    return values[i] * (1 - f) + values[i + 1] * f


def session_weather(hourly, point, start, duration_s):
    """Media de la sesión (un cálculo cada 10 min) y su máximo, o None si
    faltan datos."""
    steps = max(1, round((duration_s or 0) / 600))
    rows = []
    for n in range(steps + 1):
        when = start + timedelta(seconds=(duration_s or 0) * n / steps)
        v = {name: _value(hourly, name, when.timestamp()) for name in VARIABLES}
        if any(x is None for x in v.values()):
            return None
        solar = max(0.0, v["shortwave_radiation"])
        wind = v["wind_speed_10m"] * WIND_10M_TO_2M
        out = wbgt(v["temperature_2m"], v["relative_humidity_2m"], wind, solar,
                   v["direct_radiation"] / solar if solar > 1 else 0.0,
                   cos_zenith(when, point["lat"], point["lon"]), v["surface_pressure"])
        rows.append({**out, "humidity": v["relative_humidity_2m"], "wind_kmh": wind * 3.6, "solar": solar})
    result = {k: round(sum(r[k] for r in rows) / len(rows), 1) for k in rows[0]}
    result["wbgt_max"] = round(max(r["wbgt"] for r in rows), 1)
    return result


def of(session):
    """Tiempo de la sesión si se puede usar: en cinta, el de la calle no vale."""
    weather = session.get("weather")
    return weather if weather and weather.get("wbgt") is not None and not treadmill.is_treadmill(session) else None


def explain(session):
    """Frases para la explicación de la sesión."""
    w = of(session)
    if not w:
        return []
    n = lambda v: f"{v:.1f}".replace(".", ",")
    lv = level(w["wbgt"])
    text = (f"Calor: WBGT medio de {n(w['wbgt'])} °C (máximo {n(w['wbgt_max'])}), nivel {lv['name'].lower()}. Hacía {n(w['dry'])} °C, "
            f"con {w['humidity']:.0f} % de humedad, viento de {w['wind_kmh']:.0f} km/h y {w['solar']:.0f} W/m² de sol."
            + (f" {lv['advice']}" if w["wbgt"] >= 10 else ""))
    low, high = performance_loss(w["wbgt"])
    if high >= 0.5:
        text += (f" En competición, los atletas de élite pierden con ese calor entre un {n(low)} y un {n(high)} % de ritmo; "
                 "los corredores populares, normalmente más. Para el mismo ritmo, espera un pulso más alto.")
    elif w["wbgt"] < OPTIMUM[0]:
        text += " Está por debajo del rango de mejor rendimiento (7,5–15 °C): el frío también puede restar algo de ritmo."
    return [text]


# ---------------------------------------------------------------------------
# Calculadora (p. ej. para una carrera que vas a correr)
# ---------------------------------------------------------------------------

SUN = {"night": (0, 0.0), "cloudy": (150, 0.0), "partial": (450, 0.5), "sunny": (800, 0.8)}


def calculate(body):
    def number(key, low, high, label, optional=False):
        value = body.get(key)
        if value in (None, "") and optional:
            return None
        try:
            value = float(str(value).replace(",", "."))
        except ValueError:
            raise ValueError(f"{label}: escribe un número.")
        if not low <= value <= high:
            raise ValueError(f"{label}: tiene que estar entre {low:g} y {high:g}.")
        return value

    temp = number("temp_c", -30, 55, "Temperatura (°C)")
    humidity = number("humidity_pct", 1, 100, "Humedad (%)")
    wind = number("wind_kmh", 0, 120, "Viento (km/h)")
    if body.get("sun") not in SUN:
        raise ValueError("Elige cuánto sol hace.")
    solar, fdir = SUN[body["sun"]]
    # el viento de los partes es a 10 m; el sol, a unos 50° de altura
    out = wbgt(temp, humidity, wind / 3.6 * WIND_10M_TO_2M, solar, fdir, 0.766)
    low, high = performance_loss(out["wbgt"])
    result = {**{k: round(v, 1) for k, v in out.items()}, "level": level(out["wbgt"]), "loss_pct": [low, high]}
    pace = str(body.get("pace") or "").strip()
    if pace:
        parts = pace.replace(",", ":").replace(".", ":").split(":")
        if len(parts) != 2 or not all(p.isdigit() for p in parts) or not 120 <= int(parts[0]) * 60 + int(parts[1]) <= 900:
            raise ValueError("Ritmo: escríbelo como 5:10 (minutos y segundos por km).")
        secs = int(parts[0]) * 60 + int(parts[1])
        result["loss_s_km"] = [round(secs * low / 100), round(secs * high / 100)]
    return result


# ---------------------------------------------------------------------------
# Buscar el tiempo de las sesiones guardadas
# ---------------------------------------------------------------------------

_jobs = {}  # id de usuario -> estado
_jobs_lock = threading.Lock()


def enabled():
    return str(db.get_settings().get("weather_enabled") or "") == "1"


def status():
    st = _jobs.setdefault(users.current(), {"running": False, "error": None, "last": 0.0})
    sessions = db.list_sessions()
    return {"enabled": enabled(), "running": st["running"], "error": st["error"],
            "read": st.get("read", 0), "to_read": st.get("to_read", 0),
            "with_weather": sum(1 for s in sessions if of(s)),
            "no_place": sum(1 for s in sessions if s.get("weather_point") == {} and not treadmill.is_treadmill(s)),
            "total": sum(1 for s in sessions if not treadmill.is_treadmill(s))}


def start(load_result, force=False):
    """Completa en segundo plano las sesiones sin tiempo. load_result(sesión)
    vuelve a leer su archivo, para saber de dónde saliste."""
    if not enabled():
        return
    st = _jobs.setdefault(users.current(), {"running": False, "error": None, "last": 0.0})
    with _jobs_lock:
        if st["running"] or (not force and time.time() - st["last"] < RETRY_S and not _new_sessions(st)):
            return
        st.update(running=True, error=None)
    users.start_thread(_job, st, load_result)


def _pending(sessions):
    return [s for s in sessions if not s.get("weather") and s.get("weather_point") != {}
            and not treadmill.is_treadmill(s) and analysis._parse_date(s.get("activity_date"))]


def _new_sessions(st):
    return any(s["id"] not in st.get("tried", ()) for s in _pending(db.list_sessions()))


def _job(st, load_result):
    tried = set()
    try:
        groups = {}
        pending = _pending(db.list_sessions())
        st.update(read=0, to_read=len(pending))
        for s in pending:
            st["read"] += 1
            tried.add(s["id"])
            point = s.get("weather_point")
            if not point:
                try:
                    point = start_point(load_result(s).get("record_series") or [])
                except Exception:
                    point = None   # sin archivo original no se sabe dónde fue
                db.update_session(s["id"], {"weather_point": point or {}})
                if not point:
                    continue
            groups.setdefault((point["lat"], point["lon"], point.get("alt")), []).append((s, point))
        for rows in groups.values():
            rows.sort(key=lambda r: analysis._parse_date(r[0]["activity_date"]))
            while rows:
                first = _days(rows[0][0])[0]
                batch = [r for r in rows if (_days(r[0])[1] - first).days < MAX_GROUP_DAYS] or rows[:1]
                rows = rows[len(batch):]
                _store(batch)
                if not enabled():   # lo has desactivado a mitad
                    return
    except requests.RequestException:
        st["error"] = "No se pudo conectar con Open-Meteo. Se volverá a intentar más tarde."
    except Exception as e:
        st["error"] = f"No se pudo completar el tiempo de las sesiones: {e}"
    finally:
        st.update(running=False, last=time.time(), tried=tried)


def _days(s):
    """Primer y último día (UTC) que hay que pedir, con margen para interpolar."""
    start = analysis._parse_date(s["activity_date"]).astimezone(timezone.utc)
    end = start + timedelta(seconds=(s.get("duration_s") or 0) + 2 * 3600)
    return (start - timedelta(hours=1)).date(), min(end.date(), datetime.now(timezone.utc).date())


def _store(batch):
    point = batch[0][1]
    hourly = _fetch(point, _days(batch[0][0])[0], max(_days(s)[1] for s, _ in batch))
    for s, _ in batch:
        w = session_weather(hourly, point, analysis._parse_date(s["activity_date"]), s.get("duration_s"))
        if w:
            db.update_session(s["id"], {"weather": w})
