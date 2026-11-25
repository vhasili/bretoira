# Bretoira — análisis y plan de entrenamientos de carrera y trail
# Copyright (C) 2026 Javier Casas
# SPDX-License-Identifier: AGPL-3.0-only
"""Genera el logo de Bretoira: la niebla (brétema) se abre, aparece el camino
de montaña en zigzag y un corredor sube hasta la cumbre.

Uso (desde la carpeta del programa):
    python static/brand/generar_logo.py
Crea en static/brand/: bretoira_logo.gif, bretoira_icon.gif,
bretoira_logo.png, bretoira_icon.png y favicon.png.
Necesita Pillow y la fuente Bahnschrift (incluida en Windows 10/11).
"""
import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).parent


def interpolate(start, end, t, easing="linear"):
    """Interpolación con suavizado (ease_out, ease_in_out o lineal)."""
    t = max(0.0, min(1.0, t))
    if easing == "ease_out":
        t = 1 - (1 - t) ** 3
    elif easing == "ease_in_out":
        t = 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2
    return start + (end - start) * t


FONT = "C:/Windows/Fonts/bahnschrift.ttf"

ASFALTO = (20, 32, 43)
PISTA = (33, 72, 192)
TARTAN = (217, 87, 43)
CAL = (238, 242, 244)
SKY_TOP = (205, 216, 227)
SKY_BOTTOM = (241, 244, 246)
RIDGE_FAR = (166, 182, 197)
RIDGE_MID = (101, 125, 147)
FOG = (247, 249, 250)

SS = 2  # supersampling


def font(size, style="Bold Condensed"):
    f = ImageFont.truetype(FONT, size)
    f.set_variation_by_name(style)
    return f


def lerp(a, b, t):
    return a + (b - a) * t


def clamp01(x):
    return max(0.0, min(1.0, x))


def phase(t, start, end):
    return clamp01((t - start) / (end - start))


# --- geometría en coordenadas normalizadas de la "caja de montaña" (0..1) ---
PEAK = (0.50, 0.04)
BASE_L, BASE_R = (-0.02, 1.0), (1.02, 1.0)
FAR = [(-0.1, 1.0), (0.0, 0.55), (0.14, 0.38), (0.26, 0.50), (0.36, 0.36), (0.5, 0.6), (0.7, 0.30), (0.84, 0.42), (1.0, 0.33), (1.1, 1.0)]
MID = [(-0.1, 1.0), (0.0, 0.70), (0.12, 0.56), (0.24, 0.68), (0.5, 0.9), (0.74, 0.58), (0.88, 0.50), (1.0, 0.62), (1.1, 1.0)]
PATH = [(0.54, 1.0), (0.66, 0.82), (0.40, 0.66), (0.62, 0.48), (0.45, 0.33), (0.57, 0.18), (0.50, 0.06)]


def to_px(p, box):
    x0, y0, x1, y1 = box
    return (x0 + p[0] * (x1 - x0), y0 + p[1] * (y1 - y0))


def catmull_rom(points, samples=14):
    """Curva suave que pasa por los puntos (para que el camino parezca un
    sendero con curvas y no un zigzag de rectas)."""
    pts = [points[0]] + list(points) + [points[-1]]
    out = []
    for i in range(1, len(pts) - 2):
        p0, p1, p2, p3 = pts[i - 1], pts[i], pts[i + 1], pts[i + 2]
        for j in range(samples):
            t = j / samples
            t2, t3 = t * t, t * t * t
            out.append(tuple(0.5 * ((2 * p1[k]) + (-p0[k] + p2[k]) * t + (2 * p0[k] - 5 * p1[k] + 4 * p2[k] - p3[k]) * t2
                                    + (-p0[k] + 3 * p1[k] - 3 * p2[k] + p3[k]) * t3) for k in range(2)))
    out.append(points[-1])
    return out


def path_points(box):
    return catmull_rom([to_px(p, box) for p in PATH])


def partial_path(pts, frac):
    """Prefijo de la polilínea hasta la fracción 'frac' de su longitud, y el
    punto final (posición del corredor)."""
    segs = [math.dist(a, b) for a, b in zip(pts, pts[1:])]
    total = sum(segs)
    target = frac * total
    out = [pts[0]]
    acc = 0.0
    for (a, b), L in zip(zip(pts, pts[1:]), segs):
        if acc + L >= target:
            k = (target - acc) / L if L else 0
            end = (lerp(a[0], b[0], k), lerp(a[1], b[1], k))
            out.append(end)
            return out, end
        out.append(b)
        acc += L
    return out, pts[-1]


def gradient(w, h, top, bottom):
    img = Image.new("RGB", (w, h), top)
    d = ImageDraw.Draw(img)
    for y in range(h):
        k = y / max(1, h - 1)
        d.line([(0, y), (w, y)], fill=tuple(int(lerp(top[i], bottom[i], k)) for i in range(3)))
    return img


def fog_layer(w, h, drift, density, bands, blur):
    """Bandas de niebla blanca, difuminadas, que se desplazan en horizontal
    (con repetición, para que el bucle no salte)."""
    # fondo transparente BLANCO: si fuera negro, al difuminar se colaría en
    # los bordes y la niebla saldría con franjas grises
    layer = Image.new("RGBA", (w, h), FOG + (0,))
    d = ImageDraw.Draw(layer)
    for (yk, hk, speed, alpha, phase_k) in bands:
        a = int(255 * clamp01(alpha * density))
        if a <= 0:
            continue
        y = yk * h
        bh = hk * h
        period = w * 0.9
        off = ((drift * speed + phase_k) % 1.0) * period
        x = -period + off
        while x < w + period:
            d.ellipse([x, y - bh / 2, x + period * 0.95, y + bh / 2], fill=FOG + (a,))
            x += period * 0.62
    return layer.filter(ImageFilter.GaussianBlur(blur))


def draw_scene(size, t, with_text):
    W = H = size * SS
    img = gradient(W, H, SKY_TOP, SKY_BOTTOM).convert("RGBA")
    d = ImageDraw.Draw(img)

    if with_text:
        box = (0.10 * W, 0.12 * H, 0.90 * W, 0.66 * H)
    else:
        box = (0.04 * W, 0.10 * H, 0.96 * W, 0.92 * H)
    x0, y0, x1, y1 = box

    # sol tenue detrás de la niebla
    sun_r = 0.07 * W
    sx, sy = x0 + 0.78 * (x1 - x0), y0 + 0.20 * (y1 - y0)
    d.ellipse([sx - sun_r, sy - sun_r, sx + sun_r, sy + sun_r], fill=(250, 236, 222, 255))

    d.polygon([to_px(p, box) for p in FAR], fill=RIDGE_FAR)
    d.polygon([to_px(p, box) for p in MID], fill=RIDGE_MID)
    mountain = [to_px(BASE_L, box), to_px(PEAK, box), to_px(BASE_R, box)]
    d.polygon(mountain, fill=ASFALTO)
    # cara iluminada del lado del sol (derecha), para dar volumen
    lit = [to_px(PEAK, box), to_px(BASE_R, box), to_px((0.78, 1.0), box), to_px((0.60, 0.42), box), to_px((0.66, 0.30), box)]
    d.polygon(lit, fill=(38, 54, 69))
    # nieve / roca clara en la cumbre
    cap = [to_px((0.43, 0.16), box), to_px(PEAK, box), to_px((0.57, 0.16), box), to_px((0.52, 0.13), box), to_px((0.48, 0.17), box)]
    d.polygon(cap, fill=(206, 216, 224))

    if with_text:  # suelo
        d.rectangle([0, y1, W, H], fill=CAL)

    # camino que aparece
    pts = path_points(box)
    reveal = interpolate(0, 1, phase(t, 0.12, 0.42), "ease_out")
    lw = int(0.018 * W)
    if reveal > 0:
        seg, _ = partial_path(pts, reveal)
        d.line(seg, fill=CAL, width=lw, joint="curve")

    # corredor
    climb = phase(t, 0.30, 0.78)
    if 0.28 < t < 0.93:
        _, pos = partial_path(pts, interpolate(0, 1, climb, "ease_in_out"))
        r = 0.026 * W
        if climb >= 1:  # pulso en la cumbre
            r *= 1 + 0.18 * math.sin(phase(t, 0.78, 0.93) * math.pi * 3)
        glow = Image.new("RGBA", (W, H), TARTAN + (0,))
        ImageDraw.Draw(glow).ellipse([pos[0] - 2.2 * r, pos[1] - 2.2 * r, pos[0] + 2.2 * r, pos[1] + 2.2 * r], fill=TARTAN + (90,))
        img = Image.alpha_composite(img, glow.filter(ImageFilter.GaussianBlur(r)))
        d = ImageDraw.Draw(img)
        d.ellipse([pos[0] - r * 1.35, pos[1] - r * 1.35, pos[0] + r * 1.35, pos[1] + r * 1.35], fill=(255, 255, 255))
        d.ellipse([pos[0] - r, pos[1] - r, pos[0] + r, pos[1] + r], fill=TARTAN)

    # texto
    if with_text:
        k = interpolate(0, 1, phase(t, 0.42, 0.60), "ease_out")
        if k > 0:
            txt = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            td = ImageDraw.Draw(txt)
            f_big = font(int(0.20 * W))
            word = "BRETOIRA"
            bbox = td.textbbox((0, 0), word, font=f_big)
            tw = bbox[2] - bbox[0]
            ty = y1 + 0.035 * H + (1 - k) * 0.04 * H
            td.text(((W - tw) / 2 - bbox[0], ty - bbox[1]), word, font=f_big, fill=ASFALTO + (int(255 * k),))
            # subrayado tartán como la línea de un camino
            uy = ty + (bbox[3] - bbox[1]) + 0.028 * H
            ul = tw * k
            td.rounded_rectangle([(W - tw) / 2, uy, (W - tw) / 2 + ul, uy + 0.012 * H], radius=int(0.006 * H), fill=TARTAN + (int(255 * k),))
            f_small = font(int(0.052 * W), "SemiLight Condensed")
            tag = "el camino de montaña entre la niebla"
            b2 = td.textbbox((0, 0), tag, font=f_small)
            td.text(((W - (b2[2] - b2[0])) / 2 - b2[0], uy + 0.035 * H - b2[1]), tag, font=f_small, fill=(91, 107, 120, int(255 * k)))
            img = Image.alpha_composite(img, txt)

    # niebla: un velo denso que se abre (y se vuelve a cerrar al final del
    # bucle) + jirones de brétema en el valle que se quedan, al pie del monte
    if t < 0.42:
        veil = interpolate(1.0, 0.0, phase(t, 0.0, 0.42), "ease_in_out")
    elif t < 0.84:
        veil = 0.0
    else:
        veil = interpolate(0.0, 1.0, phase(t, 0.84, 1.0), "ease_in_out")
    bands = [
        (0.18, 0.20, 1, 1.00, 0.10), (0.34, 0.22, -1, 1.00, 0.55), (0.50, 0.24, 1, 1.00, 0.30),
        (0.66, 0.24, -1, 1.00, 0.80), (0.82, 0.26, 1, 1.00, 0.20), (0.96, 0.22, -1, 0.95, 0.65),
    ]
    if veil > 0:
        wash = Image.new("RGBA", (W, H), FOG + (int(255 * 0.78 * veil),))  # bruma uniforme
        img = Image.alpha_composite(img, wash)
        img = Image.alpha_composite(img, fog_layer(W, H, t, veil * 1.1, bands, blur=0.05 * W))
    valley = [((y0 + k * (y1 - y0)) / H, hh, sp, al, ph) for k, hh, sp, al, ph in
              ((0.72, 0.10, 1, 0.55, 0.15), (0.86, 0.12, -1, 0.70, 0.60), (0.99, 0.10, 1, 0.65, 0.35))]
    img = Image.alpha_composite(img, fog_layer(W, H, t, 1.0, valley, blur=0.045 * W))

    return img.convert("RGB").resize((size, size), Image.LANCZOS)


def build(size, with_text, frames, fps, path, colors):
    imgs = [draw_scene(size, i / frames, with_text) for i in range(frames)]
    pal = [im.quantize(colors=colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE) for im in imgs]
    pal[0].save(path, save_all=True, append_images=pal[1:], duration=int(1000 / fps), loop=0, optimize=True)


if __name__ == "__main__":
    draw_scene(480, 0.80, True).save(OUT / "bretoira_logo.png")
    draw_scene(256, 0.80, False).save(OUT / "bretoira_icon.png")
    draw_scene(64, 0.80, False).save(OUT / "favicon.png")
    if "--still" in sys.argv:
        sys.exit(0)
    build(480, True, 68, 15, OUT / "bretoira_logo.gif", 96)
    build(128, False, 45, 15, OUT / "bretoira_icon.gif", 64)
    print("Logo generado en", OUT)
