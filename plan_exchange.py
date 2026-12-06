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
plan_exchange.py — formato JSON de los planes de entrenamiento de Bretoira
("bretoira-plan", versión 1), para importar el plan que genere una IA (o
cualquier otra persona) y exportar el plan que estés viendo.

El formato usa claves en castellano para que a una IA le resulte fácil
seguirlo. Ejemplo mínimo:

    {
      "formato": "bretoira-plan", "version": 1,
      "titulo": "Media maratón en 1:40",
      "objetivo": {"carrera": "media", "distancia_km": 21.1,
                   "fecha": "2027-01-25", "tiempo_objetivo": "1:40:00"},
      "notas": "Enfoque del plan…",
      "dias": [
        {"fecha": "2026-12-08", "tipo": "calidad", "titulo": "Series 5×1000 m",
         "descripcion": "…", "motivo": "…",
         "tramos": [
           {"tipo": "calentamiento", "minutos": 15, "zona": "suave"},
           {"repetir": 5, "tramos": [
              {"tipo": "fuerte", "metros": 1000, "zona": "vo2",
               "ritmo": ["4:15", "4:25"], "potencia": [400, 425]},
              {"tipo": "recuperacion", "minutos": 2, "zona": "recuperacion"}]},
           {"tipo": "vuelta_calma", "minutos": 10, "zona": "recuperacion"}]},
        {"fecha": "2026-12-09", "tipo": "descanso", "titulo": "Descanso"}
      ]
    }

Al importar se es tolerante: si un tramo trae solo ritmo, se calcula la
potencia equivalente con la relación ritmo/potencia del atleta (y al revés);
si falta la zona, se deduce de la potencia respecto de la Potencia Crítica.
Lo que no se entiende se informa como aviso, sin descartar el plan entero.
"""

import json
import re
from datetime import date

import training_plan as tp

FORMAT = "bretoira-plan"
VERSION = 1
MAX_DAYS = 200
MAX_STEPS = 80
MAX_REPEAT = 60

DAY_KINDS = {  # tipo de día del JSON -> tipo interno
    "descanso": "rest", "suave": "easy", "rodaje": "easy", "calidad": "quality", "series": "quality",
    "larga": "long", "tirada_larga": "long", "carrera": "race", "competicion": "race",
    "otro": "easy", "cruzado": "easy", "fuerza": "rest",
}
DAY_KINDS_OUT = {"rest": "descanso", "easy": "suave", "quality": "calidad", "long": "larga", "race": "carrera"}

STEP_KINDS = {  # tipo de tramo del JSON -> tipo interno
    "calentamiento": "warmup", "vuelta_calma": "cooldown", "vuelta_a_la_calma": "cooldown",
    "enfriamiento": "cooldown", "recuperacion": "recovery", "descanso": "recovery",
    "fuerte": "interval", "intervalo": "interval", "serie": "interval",
    "carrera": "run", "continuo": "run", "rodaje": "run",
}
STEP_KINDS_OUT = {"warmup": "calentamiento", "cooldown": "vuelta_calma", "recovery": "recuperacion",
                  "interval": "fuerte", "run": "continuo"}

ZONE_NAMES = {  # nombre de zona del JSON -> zona interna (training_plan.ZONES)
    "recuperacion": "rec", "suave": "easy", "larga": "long", "alegre": "steady", "tempo": "tempo",
    "umbral": "thr", "vo2": "vo2", "vo2max": "vo2", "velocidad": "speed", "cuesta": "hill",
    "ritmo_carrera": "race", "carrera": "race",
}
ZONE_NAMES_OUT = {"rec": "recuperacion", "easy": "suave", "long": "larga", "steady": "alegre",
                  "tempo": "tempo", "thr": "umbral", "vo2": "vo2", "speed": "velocidad",
                  "hill": "cuesta", "race": "ritmo_carrera"}

RACE_NAMES = {"maraton": "maraton", "media": "media", "media_maraton": "media", "10k": "10k",
              "rapida": "rapida", "5k": "rapida", "trail": "trail"}


class PlanFormatError(ValueError):
    """El texto no es un plan que se pueda importar (mensaje para el usuario)."""


def _norm(text):
    """minúsculas, sin tildes y con _ en vez de espacios/guiones."""
    t = str(text or "").strip().lower()
    for a, b in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"), ("ñ", "n")):
        t = t.replace(a, b)
    return re.sub(r"[\s\-]+", "_", t)


# ---------------------------------------------------------------------------
# Leer el JSON (también si viene dentro de la respuesta de una IA)
# ---------------------------------------------------------------------------

def extract_json(text):
    """Saca el JSON de un texto: un bloque ```json …```, o el primer objeto
    { … } que se pueda leer. Así se puede pegar la respuesta entera de la IA."""
    if isinstance(text, dict):
        return text
    text = str(text or "").strip()
    if not text:
        raise PlanFormatError("No pegaste nada. Pega la respuesta de la IA o el contenido del archivo JSON.")
    candidates = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S)
    start = text.find("{")
    if start >= 0:
        candidates.append(text[start:text.rfind("}") + 1])
    for c in candidates:
        try:
            data = json.loads(c)
            if isinstance(data, dict):
                return data
        except ValueError:
            continue
    raise PlanFormatError(
        "No encontré un JSON válido en el texto. Asegúrate de copiar la respuesta completa de la IA "
        "(con el bloque que empieza por { y termina por }). Si la respuesta se cortó, pídele que "
        "«continúe el JSON» o que lo genere con menos semanas."
    )


# ---------------------------------------------------------------------------
# Importar: JSON -> plan interno (el mismo que dibuja la pestaña del plan)
# ---------------------------------------------------------------------------

def _parse_pace(value):
    """'4:30' o '4:30/km' o 4.5 (min) -> m/s."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        secs = float(value) * 60
    else:
        m = re.match(r"^\s*(\d{1,2})[:'.,](\d{1,2})", str(value))
        if not m:
            return None
        secs = int(m.group(1)) * 60 + int(m.group(2))
    return 1000 / secs if 90 <= secs <= 1200 else None  # entre 1:30 y 20:00 min/km


def _pair(value, parse=float):
    """[a, b] / a / {"min":…, "max":…} -> (bajo, alto) ordenado o (None, None)."""
    if value in (None, "", []):
        return None, None
    if isinstance(value, dict):
        value = [value.get("min"), value.get("max")]
    if not isinstance(value, (list, tuple)):
        value = [value, value]
    vals = [parse(v) for v in value[:2] if v not in (None, "")]
    vals = [v for v in vals if v]
    if not vals:
        return None, None
    return min(vals), max(vals)


def _num(value):
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _zone_for_power(power, cp):
    if not power or not cp:
        return None
    pct = power / cp
    best = min((z for z in tp.ZONES if tp.ZONES[z]["pct"] and z not in ("hill", "long")),
               key=lambda z: 0 if tp.ZONES[z]["pct"][0] <= pct <= tp.ZONES[z]["pct"][1]
               else min(abs(pct - tp.ZONES[z]["pct"][0]), abs(pct - tp.ZONES[z]["pct"][1])))
    return best


DEFAULT_ZONE = {"warmup": "easy", "cooldown": "rec", "recovery": "rec", "interval": "thr", "run": "easy"}


def _step_from_json(raw, cp, k, where, warnings):
    """Un tramo del JSON -> tramo interno, o None si no se puede usar."""
    if not isinstance(raw, dict):
        warnings.append(f"{where}: tramo ignorado (no es un objeto).")
        return None
    if "repetir" in raw or "repeticiones" in raw:
        times = int(_num(raw.get("repetir", raw.get("repeticiones"))) or 0)
        inner = raw.get("tramos") or raw.get("pasos") or []
        steps = [s for s in (_step_from_json(r, cp, k, where, warnings) for r in inner[:MAX_STEPS]) if s]
        if times < 1 or not steps:
            warnings.append(f"{where}: repetición ignorada (sin número de veces o sin tramos).")
            return None
        return {"type": "repeat", "times": min(times, MAX_REPEAT), "steps": steps, "note": raw.get("nota")}

    kind = STEP_KINDS.get(_norm(raw.get("tipo")), "run")
    minutes = _num(raw.get("minutos", raw.get("duracion_min")))
    seconds = _num(raw.get("segundos"))
    meters = _num(raw.get("metros"))
    km = _num(raw.get("km", raw.get("kilometros")))
    if km and not meters:
        meters = km * 1000
    duration = (minutes or 0) * 60 + (seconds or 0)
    if not duration and not meters:
        warnings.append(f"{where}: tramo «{raw.get('tipo', '?')}» sin duración ni distancia; se ignora.")
        return None

    v_lo, v_hi = _pair(raw.get("ritmo"), _parse_pace)          # m/s: lento, rápido
    p_lo, p_hi = _pair(raw.get("potencia"), _num)              # vatios
    zone = ZONE_NAMES.get(_norm(raw.get("zona"))) or None
    # completar lo que falte con la relación ritmo/potencia del atleta
    if not p_lo and v_lo and k and zone != "hill":
        p_lo, p_hi = v_lo / k, v_hi / k
    if not v_lo and p_lo and k and zone != "hill":
        v_lo, v_hi = p_lo * k, p_hi * k
    if not zone:
        zone = _zone_for_power((p_lo + p_hi) / 2 if p_lo else None, cp) or DEFAULT_ZONE[kind]
    if not p_lo and not v_lo and cp:  # sin objetivos: los de la zona
        lo, hi = tp.ZONES[zone]["pct"] or tp.ZONES["thr"]["pct"]
        p_lo, p_hi = cp * lo, cp * hi
        if k and zone != "hill":
            v_lo, v_hi = p_lo * k, p_hi * k
    z = tp.ZONES[zone]
    step = {
        "type": "step", "kind": kind, "zone": zone, "zone_label": z["label"], "color": z["color"],
        "power_w": [round(p_lo) if p_lo else None, round(p_hi) if p_hi else None],
        "speed_mps": [round(v_lo, 3) if v_lo else None, round(v_hi, 3) if v_hi else None],
        "pace": [tp.fmt_pace(v_lo), tp.fmt_pace(v_hi)] if v_lo else [None, None],
        "note": raw.get("nota") or raw.get("descripcion"),
    }
    if meters:
        step["distance_m"] = int(round(meters))
    else:
        step["duration_s"] = int(round(duration))
    return step


def plan_from_json(data, profile=None):
    """JSON (dict) -> plan interno listo para dibujar y para enviar a Garmin.
    Lanza PlanFormatError si no es un plan; los problemas menores van a
    plan["warnings"]."""
    if not isinstance(data, dict):
        raise PlanFormatError("El JSON no es un plan de Bretoira (se esperaba un objeto con «dias»).")
    raw_days = data.get("dias") or data.get("days")
    if not isinstance(raw_days, list) or not raw_days:
        raise PlanFormatError("El plan no tiene días: falta la lista «dias».")
    if len(raw_days) > MAX_DAYS:
        raise PlanFormatError(f"El plan tiene demasiados días ({len(raw_days)}; máximo {MAX_DAYS}).")

    profile = profile or {}
    cp, k = profile.get("cp_w"), profile.get("speed_per_watt")
    warnings, days, seen = [], [], set()
    for i, raw in enumerate(raw_days, 1):
        if not isinstance(raw, dict):
            warnings.append(f"Día {i}: ignorado (no es un objeto).")
            continue
        try:
            d = date.fromisoformat(str(raw.get("fecha", raw.get("date", "")))[:10])
        except ValueError:
            warnings.append(f"Día {i}: ignorado (fecha «{raw.get('fecha')}» no válida; usa AAAA-MM-DD).")
            continue
        if d in seen:
            warnings.append(f"{d.isoformat()}: aparece dos veces; se usa la primera.")
            continue
        seen.add(d)
        kind = DAY_KINDS.get(_norm(raw.get("tipo")))
        where = f"{d.isoformat()}"
        steps = [s for s in (_step_from_json(r, cp, k, where, warnings)
                             for r in (raw.get("tramos") or [])[:MAX_STEPS]) if s]
        if kind is None:
            kind = "easy" if steps else "rest"
        if kind != "rest" and not steps:
            warnings.append(f"{where}: «{raw.get('titulo', 'sesión')}» no trae tramos; se muestra sin esquema.")
        days.append({
            "date": d.isoformat(),
            "weekday": tp.WEEKDAYS[d.weekday()],
            "kind": kind,
            "variant": 0,
            "title": str(raw.get("titulo") or ("Descanso" if kind == "rest" else "Sesión"))[:120],
            "description": str(raw.get("descripcion") or "")[:1500],
            "why": str(raw.get("motivo") or "")[:800],
            "steps": steps,
            "totals": tp.session_totals(steps, cp) if steps else
                      {"duration_s": 0, "duration": "-", "distance_km": 0, "tss": 0},
            "can_regenerate": False,
        })
    if not days:
        raise PlanFormatError("Ningún día del plan tiene una fecha válida (formato AAAA-MM-DD).")
    days.sort(key=lambda x: x["date"])

    goal = data.get("objetivo") or {}
    week_km = round(sum(x["totals"]["distance_km"] for x in days), 1)
    return {
        "source": "imported",
        "title": str(data.get("titulo") or "Plan importado")[:150],
        "notes": str(data.get("notas") or "")[:4000],
        "goal_json": {
            "carrera": RACE_NAMES.get(_norm(goal.get("carrera")), goal.get("carrera")),
            "distancia_km": _num(goal.get("distancia_km")),
            "fecha": goal.get("fecha"),
            "tiempo_objetivo": goal.get("tiempo_objetivo"),
        },
        "days": days,
        "summary": {"days": len(days), "run_days": sum(1 for x in days if x["kind"] != "rest"),
                    "planned_km": week_km, "planned_tss": round(sum(x["totals"]["tss"] or 0 for x in days)),
                    "first": days[0]["date"], "last": days[-1]["date"]},
        "athlete": {"cp_w": cp, "speed_per_watt": k},
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Exportar: plan interno -> JSON
# ---------------------------------------------------------------------------

def _step_to_json(st):
    if st["type"] == "repeat":
        out = {"repetir": st["times"], "tramos": [_step_to_json(s) for s in st["steps"]]}
        if st.get("note"):
            out["nota"] = st["note"]
        return out
    out = {"tipo": STEP_KINDS_OUT.get(st["kind"], "continuo")}
    if st.get("distance_m"):
        out["metros"] = st["distance_m"]
    else:
        secs = st.get("duration_s") or 0
        out["minutos"] = round(secs / 60, 2) if secs % 60 else secs // 60
    out["zona"] = ZONE_NAMES_OUT.get(st.get("zone"), "suave")
    pace = st.get("pace") or [None, None]
    if pace[0]:
        out["ritmo"] = [pace[1], pace[0]]  # [rápido, lento]
    power = st.get("power_w") or [None, None]
    if power[0]:
        out["potencia"] = [power[0], power[1]]
    if st.get("note"):
        out["nota"] = st["note"]
    return out


def plan_to_json(plan, goal=None):
    """Plan interno (propuesta de Bretoira o importado) -> JSON del formato."""
    goal = goal or plan.get("goal_json") or {}
    g = plan.get("goal") or {}
    objetivo = {
        "carrera": goal.get("carrera") or g.get("race_type"),
        "distancia_km": goal.get("distancia_km") or g.get("distance_km"),
        "fecha": goal.get("fecha") or g.get("race_date"),
        "tiempo_objetivo": goal.get("tiempo_objetivo") or g.get("target_time"),
    }
    return {
        "formato": FORMAT,
        "version": VERSION,
        "titulo": plan.get("title") or plan.get("phase_label") or "Plan de entrenamiento",
        "objetivo": {k_: v for k_, v in objetivo.items() if v not in (None, "")},
        "notas": plan.get("notes") or plan.get("state_note") or "",
        "dias": [{
            "fecha": d["date"],
            "tipo": DAY_KINDS_OUT.get(d["kind"], "suave"),
            "titulo": d["title"],
            "descripcion": d.get("description") or "",
            "motivo": d.get("why") or "",
            "tramos": [_step_to_json(s) for s in d.get("steps") or []],
        } for d in plan.get("days") or []],
    }


SCHEMA_EXAMPLE = json.dumps({
    "formato": FORMAT, "version": VERSION,
    "titulo": "Título corto del plan",
    "objetivo": {"carrera": "media", "distancia_km": 21.1, "fecha": "AAAA-MM-DD", "tiempo_objetivo": "h:mm:ss"},
    "notas": "Enfoque general del plan en 2-4 frases.",
    "dias": [
        {"fecha": "AAAA-MM-DD", "tipo": "calidad", "titulo": "Series 5×1000 m",
         "descripcion": "Qué es la sesión y cómo hacerla.", "motivo": "Para qué sirve en este momento.",
         "tramos": [
             {"tipo": "calentamiento", "minutos": 15, "zona": "suave", "ritmo": ["5:50", "6:20"], "potencia": [275, 305]},
             {"repetir": 5, "tramos": [
                 {"tipo": "fuerte", "metros": 1000, "zona": "vo2", "ritmo": ["4:15", "4:25"], "potencia": [400, 425],
                  "nota": "Constante, la última igual que la primera."},
                 {"tipo": "recuperacion", "minutos": 2, "zona": "recuperacion"}]},
             {"tipo": "vuelta_calma", "minutos": 10, "zona": "recuperacion"}]},
        {"fecha": "AAAA-MM-DD", "tipo": "descanso", "titulo": "Descanso", "descripcion": "Descanso o movilidad suave."},
    ],
}, ensure_ascii=False, indent=2)
