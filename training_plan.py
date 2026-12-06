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
training_plan.py — propuesta de entrenamiento para los próximos 7 días.

Combina:
  * tu objetivo: tipo de carrera, distancia, fecha y tiempo que quieres hacer,
  * tu nivel actual: Potencia Crítica (CP) de las últimas semanas y tu
    relación ritmo/potencia (cuántos m/s sacas por vatio, de tus sesiones),
  * tu estado de carga: forma (CTL), fatiga (ATL), frescura (TSB), ACWR y
    volumen de las últimas 4 semanas.

Según las semanas que faltan elige la fase (base, construcción, específica,
puesta a punto o semana de carrera), el volumen semanal y cuántas sesiones de
calidad tocan, y arma cada sesión en tramos (calentamiento, series,
recuperaciones…) con duración o distancia, ritmo y potencia objetivo.

Las sesiones varían: cada día tiene un número de "variante" y con otra
variante sale otra propuesta del mismo tipo.

Es una propuesta orientativa generada por reglas, no reemplaza a un
entrenador: escucha a tu cuerpo y ajusta si algo no encaja.
"""

import random
import re
import statistics
from datetime import date, datetime, timedelta

import analysis

RACE_TYPES = {
    "maraton": {"label": "Maratón", "distance_km": 42.195},
    "media": {"label": "Media maratón", "distance_km": 21.0975},
    "10k": {"label": "10K", "distance_km": 10.0},
    "rapida": {"label": "Carrera rápida (menos de 10K)", "distance_km": 5.0},
    "trail": {"label": "Trail", "distance_km": 21.0},
}

WEEKDAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]

# Intensidades en % de la Potencia Crítica (CP).
ZONES = {
    "rec":    {"label": "Recuperación", "pct": (0.62, 0.72), "color": "#9fb7c9"},
    "easy":   {"label": "Suave", "pct": (0.72, 0.80), "color": "#5fb38a"},
    "long":   {"label": "Tirada larga", "pct": (0.74, 0.83), "color": "#3f9d73"},
    "steady": {"label": "Ritmo alegre", "pct": (0.82, 0.88), "color": "#c9b23b"},
    "tempo":  {"label": "Tempo", "pct": (0.88, 0.93), "color": "#e0a03a"},
    "thr":    {"label": "Umbral", "pct": (0.96, 1.02), "color": "#e2772f"},
    "vo2":    {"label": "VO2máx", "pct": (1.05, 1.12), "color": "#d9482b"},
    "speed":  {"label": "Velocidad", "pct": (1.15, 1.25), "color": "#a4243b"},
    "hill":   {"label": "Cuesta (por potencia)", "pct": (1.05, 1.15), "color": "#8e3fa8"},
    "race":   {"label": "Ritmo objetivo de carrera", "pct": None, "color": "#2550d6"},
}
EASY_ZONES = {"rec", "easy", "long"}

# Fracción de la CP que se puede sostener según la duración de la carrera
# (aproximación de la curva de potencia de carrera).
RACE_POWER_FRACTION = [(15, 1.06), (30, 1.02), (60, 0.97), (90, 0.94),
                       (120, 0.91), (180, 0.88), (240, 0.85), (360, 0.80)]


# ---------------------------------------------------------------------------
# Utilidades de formato
# ---------------------------------------------------------------------------

def parse_time(text, short_race=False):
    """Tiempo objetivo -> segundos. Acepta 'h:mm:ss', 'mm:ss', '3h 15 minutos',
    '3h15', '3 horas 15', '45 min' o '45:30'. Con dos números separados por ':'
    ('1:45') se entiende h:mm en carreras largas y mm:ss en las cortas."""
    if not text:
        return None
    t = str(text).strip().lower()
    nums = [float(n.replace(",", ".")) for n in re.findall(r"\d+(?:[.,]\d+)?", t)]
    if not nums:
        return None
    if re.search(r"\d\s*(h|hora)", t):            # 3h 15 min / 3 horas 15
        h, m, sec = (nums + [0, 0])[:3]
        return h * 3600 + m * 60 + sec
    if re.search(r"\d\s*(min|')", t) and ":" not in t:  # 45 min / 45 min 30 s
        m, sec = (nums + [0])[:2]
        return m * 60 + sec
    if len(nums) >= 3:
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    if len(nums) == 2:
        return nums[0] * 60 + nums[1] if short_race else nums[0] * 3600 + nums[1] * 60
    return nums[0] * 60


def fmt_time(seconds):
    if seconds is None:
        return None
    s = int(round(seconds))
    h, r = divmod(s, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_pace(speed):
    """m/s -> 'm:ss' por km."""
    if not speed or speed <= 0:
        return None
    m, sec = divmod(int(round(1000 / speed)), 60)
    return f"{m}:{sec:02d}"


def _interp(points, x):
    if x <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return points[-1][1]


# ---------------------------------------------------------------------------
# Perfil del atleta a partir del historial
# ---------------------------------------------------------------------------

def athlete_profile(sessions, settings, window_days=42):
    running = [s for s in sessions if (s.get("sport") or "") in analysis.RUNNING_SPORTS]
    today = date.today()

    # relación velocidad / potencia (m/s por vatio)
    ratios = []
    for s in running[-30:]:
        if s.get("avg_power") and s.get("distance_m") and s.get("duration_s"):
            v = s["distance_m"] / s["duration_s"]
            if 1.5 < v < 7:
                ratios.append(v / s["avg_power"])
    k = statistics.median(ratios) if ratios else None

    cp_info = analysis.compute_critical_power_history(running, window_days)
    cp = (cp_info.get("current") or {}).get("cp_w")
    cp_source = "Potencia Crítica de tus últimas semanas"
    if not cp:
        cp = analysis._to_float(settings.get("ftp")) or next(
            (s.get("device_ftp") for s in reversed(running) if s.get("device_ftp")), None)
        cp_source = "FTP de tu configuración o del reloj"

    # volumen de las últimas 4 semanas
    last28 = [s for s in running if (d := analysis._local_day(s.get("activity_date"))) and 0 <= (today - d).days < 28]
    last7 = [s for s in last28 if (today - analysis._local_day(s["activity_date"])).days < 7]
    km28 = sum((s.get("distance_m") or 0) for s in last28) / 1000
    longest = max(((s.get("distance_m") or 0) / 1000 for s in last28), default=0)

    load_series = analysis.compute_training_load(sessions)
    load_today = load_series[-1] if load_series else None

    return {
        "cp_w": round(cp) if cp else None,
        "cp_source": cp_source if cp else None,
        "speed_per_watt": k,
        "weekly_km_avg": round(km28 / 4, 1),
        "km_last_7": round(sum((s.get("distance_m") or 0) for s in last7) / 1000, 1),
        "sessions_per_week": round(len(last28) / 4, 1),
        "longest_run_km": round(longest, 1),
        "load": load_today,
        "load_description": analysis.describe_load(load_today) if load_today else [],
    }


# ---------------------------------------------------------------------------
# Objetivo y predicción
# ---------------------------------------------------------------------------

def predict_race_time(distance_km, cp, k, elevation_m=0):
    """Tiempo estimado con tu CP actual (iterando la fracción sostenible)."""
    if not cp or not k:
        return None
    t = distance_km * 1000 / (k * cp)  # primera aproximación al 100 % de CP
    for _ in range(5):
        frac = _interp(RACE_POWER_FRACTION, t / 60)
        t = distance_km * 1000 / (k * cp * frac)
    # desnivel: ~ +1 min por cada 100 m positivos en llano equivalente (aprox.)
    return t + (elevation_m or 0) / 100 * 60 * 1.0


def phase_for(days_to_race):
    if days_to_race is None:
        return "base", "Base aeróbica (sin fecha de carrera)"
    weeks = days_to_race / 7
    if days_to_race <= 7:
        return "race_week", "Semana de carrera"
    if weeks <= 2:
        return "taper", "Puesta a punto (tapering)"
    if weeks <= 5:
        return "specific", "Fase específica"
    if weeks <= 10:
        return "build", "Fase de construcción"
    return "base", "Fase de base"


PHASE_VOLUME = {"base": 1.06, "build": 1.08, "specific": 1.04, "taper": 0.7, "race_week": 0.5}
LONG_CAP_KM = {"maraton": 32, "media": 21, "10k": 16, "rapida": 13, "trail": 30}


# ---------------------------------------------------------------------------
# Constructor de sesiones
# ---------------------------------------------------------------------------

class Builder:
    """Arma tramos con objetivos de potencia y ritmo a partir de la CP, la
    relación velocidad/potencia y el ritmo objetivo de carrera."""

    def __init__(self, cp, k, race_speed, trail=False):
        self.cp, self.k, self.race_speed, self.trail = cp, k, race_speed, trail

    def target(self, zone):
        z = ZONES[zone]
        if zone == "race":
            if not self.race_speed:
                return self.target("thr")
            lo_v, hi_v = self.race_speed * 0.985, self.race_speed * 1.015
            p = (lo_v / self.k, hi_v / self.k) if self.k else (None, None)
            return {"zone": zone, "zone_label": z["label"], "color": z["color"],
                    "power_w": [round(p[0]) if p[0] else None, round(p[1]) if p[1] else None],
                    "speed_mps": [round(lo_v, 3), round(hi_v, 3)],
                    "pace": [fmt_pace(lo_v), fmt_pace(hi_v)]}
        lo, hi = z["pct"]
        p = (self.cp * lo, self.cp * hi) if self.cp else (None, None)
        show_pace = self.k and self.cp and not (zone == "hill" or (self.trail and zone in ("long", "easy")))
        v = (p[0] * self.k, p[1] * self.k) if show_pace else (None, None)
        return {"zone": zone, "zone_label": z["label"], "color": z["color"],
                "power_w": [round(p[0]) if p[0] else None, round(p[1]) if p[1] else None],
                "speed_mps": [round(v[0], 3), round(v[1], 3)] if v[0] else [None, None],
                "pace": [fmt_pace(v[0]), fmt_pace(v[1])] if v[0] else [None, None]}

    def step(self, kind, zone, minutes=None, meters=None, note=None):
        st = {"type": "step", "kind": kind, **self.target(zone), "note": note}
        if meters:
            st["distance_m"] = int(meters)
        else:
            st["duration_s"] = int(round((minutes or 1) * 60))
        return st

    @staticmethod
    def repeat(n, steps, note=None):
        return {"type": "repeat", "times": int(n), "steps": steps, "note": note}

    def warmup(self, minutes=12, strides=0):
        out = [self.step("warmup", "easy", minutes, note="Empieza muy suave y sube de a poco.")]
        if strides:
            out.append(self.repeat(strides, [
                self.step("interval", "speed", 0.33, note="Aceleración progresiva y relajada (20 s)."),
                self.step("recovery", "rec", 0.67, note="Trote o caminata."),
            ], note="Rectas para despertar las piernas"))
        return out

    def cooldown(self, minutes=10):
        return [self.step("cooldown", "rec", minutes, note="Suelta, respira y estira al terminar.")]


def flatten(steps):
    for st in steps:
        if st["type"] == "repeat":
            for _ in range(st["times"]):
                yield from flatten(st["steps"])
        else:
            yield st


def session_totals(steps, cp):
    secs = dist = tss = 0.0
    for st in flatten(steps):
        v = st["speed_mps"][0] and (st["speed_mps"][0] + st["speed_mps"][1]) / 2
        p = st["power_w"][0] and (st["power_w"][0] + st["power_w"][1]) / 2
        if st.get("distance_m"):
            d = st["distance_m"]
            t = d / v if v else d / 3.0
        else:
            t = st["duration_s"]
            d = t * v if v else t * 2.8
        secs += t
        dist += d
        if p and cp:
            tss += t / 3600 * (p / cp) ** 2 * 100
    return {"duration_s": round(secs), "duration": fmt_time(secs),
            "distance_km": round(dist / 1000, 1), "tss": round(tss) if tss else None}


# --- catálogo de sesiones de calidad ----------------------------------------
# Cada función recibe (b, rnd, scale) y devuelve (título, descripción, pasos).
# 'scale' (0,5–1,2) acorta o alarga la parte principal según fase y fatiga.

def q_pyramid(b, rnd, scale):
    blocks = [1, 2, 3, 4, 3, 2, 1] if scale >= 1 else [1, 2, 3, 2, 1]
    main = []
    for m in blocks:
        main.append(b.step("interval", "vo2", m, note=f"{m} min fuerte, constante."))
        main.append(b.step("recovery", "rec", m / 2 + 0.5, note="Trote suave."))
    return ("Pirámide 1-2-3-2-1", "Subes y bajas la escalera de minutos: cada bloque cambia, así que la cabeza no se aburre.",
            b.warmup(12, 4) + main + b.cooldown(10))


def q_fartlek_semaforo(b, rnd, scale):
    n = max(4, round(6 * scale))
    main = [b.repeat(n, [
        b.step("interval", "thr", 2, note="Verde: ritmo de umbral."),
        b.step("interval", "vo2", 1, note="Amarillo: un cambio más."),
        b.step("recovery", "easy", 1.5, note="Rojo: frena a suave."),
    ], note="Fartlek semáforo")]
    return ("Fartlek semáforo", "Verde, amarillo y rojo: tres marchas que se repiten sin parar. Ideal para correr por sensaciones.",
            b.warmup(12) + main + b.cooldown(8))


def q_cruise(b, rnd, scale):
    reps = max(3, round(rnd.choice([4, 5]) * scale))
    dist = rnd.choice([1000, 1500, 2000])
    rec = 1 if dist == 1000 else 1.5
    main = [b.repeat(reps, [
        b.step("interval", "thr", meters=dist, note="Ritmo de umbral: cómodo-duro, podrías hablar con frases cortas."),
        b.step("recovery", "rec", rec, note="Trote muy suave."),
    ], note="Intervalos de crucero")]
    return (f"Crucero {reps}×{dist // 1000 if dist % 1000 == 0 else dist / 1000:g} km",
            "Intervalos largos a umbral con descansos cortos: subes el ritmo que puedes sostener mucho tiempo.",
            b.warmup(15) + main + b.cooldown(10))


def q_tempo_sandwich(b, rnd, scale):
    t = max(10, round(20 * scale))
    main = [b.step("interval", "tempo", t / 2, note="Tempo controlado."),
            b.step("interval", "thr", 4, note="Relleno del sándwich: un punto más rápido."),
            b.step("interval", "tempo", t / 2, note="Vuelves a tempo, sin aflojar.")]
    return ("Tempo sándwich", "Tempo – umbral – tempo: el cambio del medio te obliga a gestionar el esfuerzo.",
            b.warmup(15) + main + b.cooldown(10))


def q_progressive(b, rnd, scale):
    seg = max(8, round(12 * scale))
    main = [b.step("run", "easy", seg, note="Primera marcha: suave."),
            b.step("run", "steady", seg, note="Segunda marcha: alegre."),
            b.step("run", "tempo", max(6, seg - 2), note="Tercera marcha: tempo.")]
    return ("Progresivo en 3 marchas", "Empiezas tranquilo y terminas rápido: enseña a correr fuerte con las piernas cansadas.",
            main + b.cooldown(8))


def q_vo2_1000(b, rnd, scale):
    reps = max(3, round(rnd.choice([5, 6]) * scale))
    dist = rnd.choice([800, 1000, 1200])
    main = [b.repeat(reps, [
        b.step("interval", "vo2", meters=dist, note="Fuerte pero parejo: la última igual que la primera."),
        b.step("recovery", "rec", 2.5 if dist >= 1000 else 2, note="Trote suave."),
    ], note=f"{reps}×{dist} m")]
    return (f"Series {reps}×{dist} m", "Series clásicas de VO2máx: suben tu techo aeróbico.",
            b.warmup(15, 4) + main + b.cooldown(10))


def q_reloj_suizo(b, rnd, scale):
    reps = max(6, round(10 * scale))
    main = [b.repeat(reps, [
        b.step("interval", "vo2", meters=400, note="Reloj suizo: todas al mismo tiempo."),
        b.step("recovery", "rec", 1.5, note="Trote suave."),
    ], note=f"{reps}×400 m")]
    return (f"{reps}×400 m reloj suizo", "El reto: que todas salgan iguales, ni más rápido ni más lento. Precisión más que fuerza.",
            b.warmup(15, 4) + main + b.cooldown(10))


def q_speed_200(b, rnd, scale):
    reps = max(6, round(10 * scale))
    main = [b.repeat(reps, [
        b.step("interval", "speed", meters=200, note="Rápido y suelto, sin apretar los dientes."),
        b.step("recovery", "rec", 1.5, note="Caminata o trote."),
    ], note=f"{reps}×200 m")]
    return (f"Chispa: {reps}×200 m", "Velocidad pura con recuperación completa: mejora la economía y la zancada.",
            b.warmup(15, 3) + main + b.cooldown(10))


def q_hills(b, rnd, scale):
    reps = max(6, round(rnd.choice([8, 10]) * scale))
    secs = rnd.choice([45, 60, 75])
    main = [b.repeat(reps, [
        b.step("interval", "hill", secs / 60, note=f"Cuesta de {secs} s: brazos activos, pasos cortos y rápidos."),
        b.step("recovery", "rec", secs / 60 + 1, note="Baja trotando suave."),
    ], note=f"{reps} cuestas de {secs} s")]
    return (f"Cuestas {reps}×{secs} s", "Fuerza específica sin impacto de velocidad: trabajas potencia y técnica a la vez.",
            b.warmup(15) + main + b.cooldown(10))


def q_race_blocks(b, rnd, scale, label="ritmo de carrera"):
    n = max(2, round(rnd.choice([3, 4]) * scale))
    mins = rnd.choice([8, 10, 12])
    main = [b.repeat(n, [
        b.step("interval", "race", mins, note=f"Bloque a {label}: memoriza la sensación."),
        b.step("recovery", "easy", 3, note="Trote suave."),
    ], note=f"{n}×{mins} min a {label}")]
    return (f"Bloques a ritmo objetivo {n}×{mins} min", "Practicas el ritmo exacto del día de la carrera hasta que salga solo.",
            b.warmup(15) + main + b.cooldown(10))


def q_km_alternos(b, rnd, scale):
    n = max(3, round(5 * scale))
    main = [b.repeat(n, [
        b.step("interval", "race", meters=1000, note="Km a ritmo objetivo."),
        b.step("run", "steady", meters=1000, note="Km 'flotado' a ritmo alegre, sin parar."),
    ], note=f"{n}×(1 km objetivo + 1 km flotado)")]
    return ("Kilómetros alternos", "Sin pausas: alternas ritmo de carrera y ritmo alegre. Muy específico y entretenido.",
            b.warmup(15) + main + b.cooldown(10))


def q_uphill_tempo(b, rnd, scale):
    t = max(12, round(20 * scale))
    main = [b.step("interval", "tempo", t, note="Subida larga o terreno ondulado a tempo, controlando la potencia."),
            b.step("run", "easy", 10, note="Bajada técnica relajada: pasos cortos, mirada adelante.")]
    return ("Tempo en subida + bajada técnica", "Para trail: sostienes potencia en subida y practicas bajar rápido sin frenar.",
            b.warmup(15) + main + b.cooldown(8))


def q_opener(b, rnd, scale):
    main = [b.repeat(4, [
        b.step("interval", "race", 1, note="1 min a ritmo de carrera, relajado."),
        b.step("recovery", "easy", 1.5, note="Trote suave."),
    ], note="Activación")]
    return ("Activación pre-carrera", "Corto y con chispa: dejar las piernas despiertas sin cansarte.",
            b.warmup(15, 3) + main + b.cooldown(5))


QUALITY_POOLS = {
    # (tipo de carrera, fase) -> catálogo
    "base": [q_fartlek_semaforo, q_progressive, q_hills, q_pyramid, q_speed_200],
    "maraton": {"build": [q_cruise, q_tempo_sandwich, q_progressive, q_hills],
                "specific": [q_race_blocks, q_km_alternos, q_cruise, q_tempo_sandwich]},
    "media": {"build": [q_cruise, q_pyramid, q_tempo_sandwich, q_vo2_1000],
              "specific": [q_race_blocks, q_km_alternos, q_cruise, q_vo2_1000]},
    "10k": {"build": [q_vo2_1000, q_pyramid, q_cruise, q_hills],
            "specific": [q_race_blocks, q_vo2_1000, q_reloj_suizo, q_cruise]},
    "rapida": {"build": [q_reloj_suizo, q_vo2_1000, q_speed_200, q_hills],
               "specific": [q_race_blocks, q_reloj_suizo, q_speed_200, q_pyramid]},
    "trail": {"build": [q_hills, q_uphill_tempo, q_progressive, q_fartlek_semaforo],
              "specific": [q_uphill_tempo, q_hills, q_race_blocks, q_cruise]},
}


def quality_pool(race_type, phase):
    if phase == "base":
        pool = list(QUALITY_POOLS["base"])
        if race_type == "trail":
            pool = [q_hills, q_uphill_tempo, q_fartlek_semaforo, q_progressive]
        return pool
    key = "specific" if phase in ("specific", "taper") else "build"
    return list(QUALITY_POOLS.get(race_type, QUALITY_POOLS["10k"])[key])


def easy_session(b, km, k_speed, rnd, strides=False):
    minutes = max(22, round(km * 1000 / k_speed / 60)) if k_speed else round(km * 6)
    steps = [b.step("run", "easy", minutes, note="Conversacional: si no puedes hablar, frena.")]
    title = "Rodaje suave"
    desc = "Base aeróbica: suma kilómetros sin sumar fatiga."
    if strides:
        steps.append(b.repeat(rnd.choice([5, 6]), [
            b.step("interval", "speed", 0.33, note="Recta progresiva de 20 s."),
            b.step("recovery", "rec", 0.75, note="Caminata o trote."),
        ], note="Rectas al final"))
        title = "Rodaje suave + rectas"
        desc = "Rodaje tranquilo y unas rectas al final para mantener la chispa sin cansarte."
    return title, desc, steps


def long_session(b, km, k_speed, race_type, phase, rnd):
    minutes = max(50, round(km * 1000 / k_speed / 60)) if k_speed else round(km * 6)
    if race_type in ("maraton", "media") and phase in ("specific", "build") and minutes >= 70:
        finish = min(30 if race_type == "maraton" else 20, minutes // 3)
        steps = [b.step("run", "long", minutes - finish, note="Tirada larga a ritmo cómodo."),
                 b.step("interval", "race", finish, note="Final a ritmo objetivo: practica también hidratación y geles.")]
        return ("Tirada larga con final a ritmo", "La sesión clave de la semana: resistencia y ritmo de carrera con piernas cansadas.", steps)
    if race_type == "trail":
        return ("Tirada larga por montaña", "Por tiempo y sensaciones: subidas caminando fuerte si hace falta, bajadas sueltas. Practica la comida y la mochila.",
                [b.step("run", "long", minutes, note="Por tiempo: controla la potencia en las subidas, no el ritmo.")])
    if rnd.random() < 0.5 and minutes >= 60:
        return ("Tirada larga progresiva", "Larga y tranquila, con el último tramo un poco más vivo.",
                [b.step("run", "long", minutes - 15, note="Cómodo."), b.step("run", "steady", 15, note="Últimos 15 min a ritmo alegre.")])
    return ("Tirada larga", "Resistencia aeróbica: el pilar de cualquier carrera de fondo.",
            [b.step("run", "long", minutes, note="Ritmo cómodo y constante.")])


def race_session(b, goal):
    dist = goal["distance_km"] * 1000
    steps = [b.step("warmup", "easy", 10, note="Calentamiento corto (más largo cuanto más corta la carrera)."),
             b.step("interval", "race", meters=dist, note="¡A por ello! Primera parte un pelín conservadora.")]
    return (f"Carrera: {goal['label']}", "Día de carrera. Sal controlado, mantén el ritmo objetivo y aprieta al final si vas bien.", steps)


# ---------------------------------------------------------------------------
# Plan semanal
# ---------------------------------------------------------------------------

def _int(v, default):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def goal_from_settings(settings):
    rt = settings.get("goal_race_type") or ""
    if rt not in RACE_TYPES:
        return None
    dist = analysis._to_float(settings.get("goal_distance_km")) or RACE_TYPES[rt]["distance_km"]
    race_date = None
    try:
        race_date = date.fromisoformat(str(settings.get("goal_race_date"))) if settings.get("goal_race_date") else None
    except ValueError:
        race_date = None
    return {
        "race_type": rt,
        "label": RACE_TYPES[rt]["label"] if rt != "rapida" else f"Carrera de {dist:g} km",
        "distance_km": dist,
        "elevation_m": analysis._to_float(settings.get("goal_elevation_m")) or 0,
        "race_date": race_date,
        "target_s": parse_time(settings.get("goal_target_time"), short_race=rt in ("10k", "rapida")),
    }


def build_plan(sessions, settings, variants=None, start=None):
    """Plan de los 7 días que empiezan en 'start' (mañana por defecto)."""
    variants = variants or {}
    start = start or (date.today() + timedelta(days=1))
    goal = goal_from_settings(settings)
    prof = athlete_profile(sessions, settings, _int(settings.get("power_window_days"), 42))
    cp, k = prof["cp_w"], prof["speed_per_watt"]

    if not goal:
        return {"needs_goal": True, "athlete": prof}

    days_to_race = (goal["race_date"] - start).days + 1 if goal["race_date"] else None
    if days_to_race is not None and days_to_race < 0:
        days_to_race = None  # la carrera ya pasó
    phase, phase_label = phase_for(days_to_race)

    race_speed = goal["distance_km"] * 1000 / goal["target_s"] if goal["target_s"] else None
    predicted = predict_race_time(goal["distance_km"], cp, k, goal["elevation_m"])
    if not race_speed and predicted:
        race_speed = goal["distance_km"] * 1000 / predicted

    feasibility = None
    if predicted and goal["target_s"]:
        gap = (goal["target_s"] - predicted) / predicted * 100
        if gap < -8:
            feasibility = f"Muy ambicioso: tu nivel actual da {fmt_time(predicted)}; el objetivo pide {abs(gap):.0f} % más rápido. Si quedan pocas semanas, conviene ajustar el objetivo."
        elif gap < -3:
            feasibility = f"Ambicioso pero posible: tu nivel actual da {fmt_time(predicted)}; necesitas mejorar un {abs(gap):.0f} % de aquí a la carrera."
        elif gap <= 3:
            feasibility = f"Realista: tu nivel actual da alrededor de {fmt_time(predicted)}, en línea con tu objetivo."
        else:
            feasibility = f"Conservador: tu nivel actual da {fmt_time(predicted)}; podrías apuntar algo más rápido."
    if goal["race_type"] == "trail":
        feasibility = (feasibility or "") + " En trail la predicción es más incierta (terreno, desnivel, técnica)."

    # --- volumen y número de sesiones ---
    load = prof["load"] or {}
    fatigued = (load.get("acwr") or 0) > 1.3 or (load.get("tsb") or 0) < -25
    detrained = (load.get("acwr") or 1) < 0.8
    days_per_week = _int(settings.get("plan_days_per_week"), 0) or min(6, max(3, round(prof["sessions_per_week"] or 4)))
    base_km = prof["weekly_km_avg"] or 25
    target_km = base_km * PHASE_VOLUME[phase]
    state_note = None
    if fatigued:
        target_km *= 0.85
        state_note = "Vienes con fatiga alta o una subida brusca de carga: esta semana baja el volumen y hay menos calidad."
    elif detrained and phase not in ("taper", "race_week"):
        target_km = max(target_km, min(base_km * 1.15, prof["km_last_7"] * 1.3 + 5))
        state_note = "Vienes entrenando menos que antes: la semana sube de forma gradual, sin saltos."
    target_km = round(max(target_km, days_per_week * 5), 1)

    # con poco volumen semanal, una sola sesión de calidad (dos no entran sin
    # pasarse del volumen y sin dejar casi nada suave)
    n_quality = 2 if days_per_week >= 4 and target_km >= 30 else 1
    if fatigued or phase == "race_week":
        n_quality = 1
    if phase == "taper":
        n_quality = min(n_quality, 2)

    long_day = _int(settings.get("plan_long_run_day"), 6)  # 0 = lunes … 6 = domingo
    long_cap = LONG_CAP_KM.get(goal["race_type"], 20)
    # tirada larga: algo más que tu más larga reciente, sin pasar de ~45 % de
    # la semana (con poco volumen semanal la larga pesa más) ni del tope por carrera
    long_km = min(long_cap, max(8.0, min(prof["longest_run_km"] * 1.05 + 1, target_km * 0.45)))
    if phase == "taper":
        long_km *= 0.65
    if phase == "race_week":
        long_km = 0

    # --- reparto de días ---
    dates = [start + timedelta(days=i) for i in range(7)]
    race_idx = next((i for i, d in enumerate(dates) if goal["race_date"] and d == goal["race_date"]), None)
    layout = ["rest"] * 7
    if race_idx is not None:
        layout[race_idx] = "race"
    run_slots = days_per_week - (1 if race_idx is not None else 0)
    if long_km and race_idx is None:
        li = next((i for i, d in enumerate(dates) if d.weekday() == long_day), 6)
        layout[li] = "long"
        run_slots -= 1
    # calidad separada del largo y de la carrera
    def free_far(i_list, min_gap=2):
        used = [i for i, t in enumerate(layout) if t in ("long", "quality", "race")]
        return [i for i in i_list if layout[i] == "rest" and all(abs(i - u) >= min_gap for u in used)]
    for _ in range(min(n_quality, max(0, run_slots))):
        candidates = free_far(range(7)) or free_far(range(7), 1)
        if race_idx is not None:
            candidates = [i for i in candidates if i < race_idx - 1] or candidates
        if not candidates:
            break
        # preferimos martes/jueves (o lo más centrado posible)
        candidates.sort(key=lambda i: (dates[i].weekday() not in (1, 3), i))
        layout[candidates[0]] = "quality"
        run_slots -= 1
    for i in sorted(range(7), key=lambda i: (dates[i].weekday() in (0, 4), i)):
        if run_slots <= 0:
            break
        if layout[i] == "rest" and (race_idx is None or i != race_idx - 1 or run_slots > 1):
            layout[i] = "easy"
            run_slots -= 1

    easy_speed = (cp * sum(ZONES["easy"]["pct"]) / 2 * k) if cp and k else None
    long_speed = (cp * sum(ZONES["long"]["pct"]) / 2 * k) if cp and k else None

    b = Builder(cp, k, race_speed, trail=goal["race_type"] == "trail")
    scale = {"base": 0.9, "build": 1.0, "specific": 1.0, "taper": 0.6, "race_week": 0.5}[phase] * (0.8 if fatigued else 1)
    scale *= max(0.7, min(1.0, target_km / 35))  # semanas cortas: calidad más corta
    pool = quality_pool(goal["race_type"], phase)

    days, q_count, used = [None] * 7, 0, set()
    easy_km = 0.0
    order_idx = [i for i in range(7) if layout[i] != "easy"] + [i for i in range(7) if layout[i] == "easy"]
    for i in order_idx:
        d, kind = dates[i], layout[i]
        if kind == "easy" and not easy_km:
            # los rodajes se reparten los km que quedan del objetivo semanal
            done_km = sum(x["totals"]["distance_km"] for x in days if x)
            n_easy = layout.count("easy")
            easy_km = max(4.0, min(14.0, (target_km - done_km) / n_easy)) if n_easy else 0
        variant = _int(variants.get(d.isoformat()), 0)
        rnd = random.Random(f"{d.isoformat()}-{variant}-{goal['race_type']}")
        why = ""
        if kind == "rest":
            title, desc, steps = "Descanso", "Descanso o movilidad suave. La mejora ocurre cuando descansas.", []
            why = "Día libre para asimilar la carga."
        elif kind == "race":
            title, desc, steps = race_session(b, goal)
            why = "¡Es el día! Todo lo anterior fue para esto."
        elif kind == "long":
            title, desc, steps = long_session(b, long_km, long_speed, goal["race_type"], phase, rnd)
            why = f"Tirada larga de unos {long_km:.0f} km: tu más larga reciente fue de {prof['longest_run_km']:.0f} km."
        elif kind == "quality":
            if phase == "race_week" or (race_idx is not None and q_count == 0 and phase in ("taper",)):
                title, desc, steps = q_opener(b, rnd, scale)
            else:
                start_i = rnd.randrange(len(pool))
                order = [pool[(start_i + j) % len(pool)] for j in range(len(pool))]
                fn = next((f for f in order if f.__name__ not in used), order[0])
                used.add(fn.__name__)
                title, desc, steps = fn(b, rnd, scale)
            q_count += 1
            why = f"Sesión de calidad de la {phase_label.lower()}."
        else:
            strides = rnd.random() < 0.4 and phase != "race_week"
            title, desc, steps = easy_session(b, easy_km, easy_speed, rnd, strides)
            why = "Rodaje para sumar volumen aeróbico entre sesiones exigentes."
        totals = session_totals(steps, cp) if steps else {"duration_s": 0, "duration": "-", "distance_km": 0, "tss": 0}
        days[i] = ({
            "date": d.isoformat(),
            "weekday": WEEKDAYS[d.weekday()],
            "kind": kind,
            "variant": variant,
            "title": title,
            "description": desc,
            "why": why,
            "steps": steps,
            "totals": totals,
            "can_regenerate": kind in ("quality", "easy", "long"),
        })

    week_km = round(sum(dd["totals"]["distance_km"] for dd in days), 1)
    week_tss = sum(dd["totals"]["tss"] or 0 for dd in days)

    zones_table = []
    for key in ("rec", "easy", "long", "steady", "tempo", "thr", "vo2", "speed", "race"):
        t = b.target(key)
        zones_table.append({"zone": key, "label": ZONES[key]["label"], "color": ZONES[key]["color"],
                            "power_w": t["power_w"], "pace": t["pace"]})

    return {
        "goal": {
            **{k_: v for k_, v in goal.items() if k_ != "race_date"},
            "race_date": goal["race_date"].isoformat() if goal["race_date"] else None,
            "target_time": fmt_time(goal["target_s"]),
            "target_pace": fmt_pace(race_speed) if race_speed else None,
            "days_to_race": days_to_race,
            "weeks_to_race": round(days_to_race / 7, 1) if days_to_race is not None else None,
            "predicted_time": fmt_time(predicted),
            "feasibility": feasibility,
        },
        "phase": phase,
        "phase_label": phase_label,
        "state_note": state_note,
        "athlete": prof,
        "week": {"target_km": target_km, "planned_km": week_km, "planned_tss": round(week_tss),
                 "run_days": sum(1 for x in layout if x != "rest"), "quality_sessions": layout.count("quality")},
        "zones": zones_table,
        "days": days,
        "disclaimer": "Propuesta orientativa generada a partir de tus datos. Ajústala a cómo te sientes; ante dolor o molestias, descansa.",
    }


# ---------------------------------------------------------------------------
# Exportar a Garmin (formato de entrenamiento de Garmin Connect)
# ---------------------------------------------------------------------------

_STEP_TYPES = {"warmup": (1, "warmup"), "cooldown": (2, "cooldown"), "interval": (3, "interval"),
               "recovery": (4, "recovery"), "run": (3, "interval")}


def to_garmin_workout(day, prefer="power"):
    """Convierte una sesión del plan al JSON de entrenamiento de Garmin
    Connect (deporte: carrera), con objetivo de potencia (o de ritmo)."""
    order = [0]

    def nxt():
        order[0] += 1
        return order[0]

    def target_of(st):
        if prefer == "power" and st["power_w"][0]:
            return ({"workoutTargetTypeId": 2, "workoutTargetTypeKey": "power.zone", "displayOrder": 2},
                    float(st["power_w"][0]), float(st["power_w"][1]))
        if st["speed_mps"][0]:
            return ({"workoutTargetTypeId": 6, "workoutTargetTypeKey": "pace.zone", "displayOrder": 6},
                    float(st["speed_mps"][0]), float(st["speed_mps"][1]))
        if st["power_w"][0]:
            return ({"workoutTargetTypeId": 2, "workoutTargetTypeKey": "power.zone", "displayOrder": 2},
                    float(st["power_w"][0]), float(st["power_w"][1]))
        return ({"workoutTargetTypeId": 1, "workoutTargetTypeKey": "no.target", "displayOrder": 1}, None, None)

    def convert(steps):
        out = []
        for st in steps:
            if st["type"] == "repeat":
                out.append({
                    "type": "RepeatGroupDTO",
                    "stepOrder": nxt(),
                    "stepType": {"stepTypeId": 6, "stepTypeKey": "repeat", "displayOrder": 6},
                    "numberOfIterations": st["times"],
                    "smartRepeat": False,
                    "endCondition": {"conditionTypeId": 7, "conditionTypeKey": "iterations", "displayOrder": 7, "displayable": False},
                    "endConditionValue": float(st["times"]),
                    "workoutSteps": convert(st["steps"]),
                })
                continue
            type_id, type_key = _STEP_TYPES.get(st["kind"], (3, "interval"))
            ttype, v1, v2 = target_of(st)
            if st.get("distance_m"):
                cond = {"conditionTypeId": 3, "conditionTypeKey": "distance", "displayOrder": 3, "displayable": True}
                value = float(st["distance_m"])
            else:
                cond = {"conditionTypeId": 2, "conditionTypeKey": "time", "displayOrder": 2, "displayable": True}
                value = float(st["duration_s"])
            step = {
                "type": "ExecutableStepDTO",
                "stepOrder": nxt(),
                "stepType": {"stepTypeId": type_id, "stepTypeKey": type_key, "displayOrder": type_id},
                "endCondition": cond,
                "endConditionValue": value,
                "targetType": ttype,
                "description": (st.get("note") or "")[:500] or None,
            }
            if v1 is not None:
                step["targetValueOne"], step["targetValueTwo"] = v1, v2
            out.append({k_: v for k_, v in step.items() if v is not None})
        return out

    sport = {"sportTypeId": 1, "sportTypeKey": "running", "displayOrder": 1}
    return {
        "workoutName": f"{day['title']} ({day['date']})"[:80],
        "description": f"{day['description']} Generado por Bretoira."[:1000],
        "sportType": sport,
        "estimatedDurationInSecs": int(day["totals"]["duration_s"] or 0),
        "workoutSegments": [{"segmentOrder": 1, "sportType": sport, "workoutSteps": convert(day["steps"])}],
    }
