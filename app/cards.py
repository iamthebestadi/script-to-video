"""Explainer cards for scenes without a picture: titles, checklists, code, a chip and a parameter grid."""
import math
import re

import skia

from .text import fit, shape

KEYWORDS = {"module", "input", "output", "logic", "always_ff", "always_comb", "assign", "begin", "end", "endmodule", "if", "else",
            "posedge", "def", "return", "for", "in", "import", "class", "function", "const", "let"}


def _paint(color, **kw):
    return skia.Paint(Color=color, AntiAlias=True, **kw)


def _center(c, line, y, paint):
    line.draw(c, -line.width / 2, y, paint)


def title(c, value, age, side, pal, anim):
    """"1|Claude Opus 5.6|& Sonnet 5.6" -> numbered section title."""
    num, *lines = value.split("|")
    b = side * 0.25 * anim(age / 0.4)
    top = -side * 0.36
    c.drawRoundRect(skia.Rect.MakeXYWH(-b / 2, top + side * 0.125 - b / 2, b, b), b * 0.24, b * 0.24, _paint(pal["accent"]))
    if b > 1:
        n = fit(num, round(b * 0.62, 1), b * 0.8)
        _center(c, n, top + side * 0.125 + n.cap / 2, _paint(pal["on_accent"]))
    for i, text in enumerate(lines):
        k = anim((age - 0.15 - i * 0.12) / 0.4)
        line = fit(text, side * (0.115 if i == 0 else 0.085), side * 0.88)
        c.save()
        c.translate(0, side * (0.06 + 0.135 * i) + side * 0.06 * (1 - k))
        _center(c, line, 0, _paint(pal["ink"] if i == 0 else pal["accent"], Alphaf=max(0, min(1, k))))
        c.restore()


def checklist(c, value, seen, slots, age, side, pal, anim):
    """"Coding|Analysis" -> rows; the first `seen` rows were already on screen and stay still."""
    items, row, w = value.split("|"), side * 0.135, side * 0.80
    y0 = -slots * row / 2
    for i, text in enumerate(items):
        k = 1 if i < seen else anim((age - 0.12 * (i - seen)) / 0.35)
        if k <= 0:
            continue
        c.save()
        c.translate(-side * 0.25 * (1 - k), y0 + i * row)
        fade = max(0, min(1, k))
        c.drawRoundRect(skia.Rect.MakeXYWH(-w / 2, 0, w, row * 0.84), row * 0.2, row * 0.2, _paint(pal["card"], Alphaf=pal["card_a"] * fade))
        cx, cy, r = -w / 2 + row * 0.48, row * 0.42, row * 0.24
        c.drawCircle(cx, cy, r, _paint(pal["accent"], Alphaf=fade))
        tick = skia.Path()
        tick.moveTo(cx - r * 0.45, cy + r * 0.02)
        tick.lineTo(cx - r * 0.1, cy + r * 0.38)
        tick.lineTo(cx + r * 0.5, cy - r * 0.35)
        c.drawPath(tick, _paint(pal["on_accent"], Style=skia.Paint.kStroke_Style, StrokeWidth=r * 0.26,
                                StrokeCap=skia.Paint.kRound_Cap, Alphaf=fade))
        line = fit(text, side * 0.056, w - row * 1.25)
        line.draw(c, -w / 2 + row * 0.98, cy + line.cap / 2, _paint(pal["ink"], Alphaf=fade))
        c.restore()


def code(c, value, age, side, pal, anim):
    """"file.sv|line|line" -> an editor window that types itself."""
    name, *lines = value.split("|")
    w, lh = side * 0.88, side * 0.062
    h = lh * (len(lines) + 1.1) + side * 0.09
    c.save()
    c.translate(-w / 2, -h / 2)
    c.drawRoundRect(skia.Rect.MakeWH(w, h), side * 0.025, side * 0.025, _paint(skia.Color(11, 15, 27)))
    c.drawRoundRect(skia.Rect.MakeWH(w, h), side * 0.025, side * 0.025, _paint(skia.Color(255, 255, 255, 50),
                    Style=skia.Paint.kStroke_Style, StrokeWidth=2))
    for i, col in enumerate(((255, 95, 87), (254, 188, 46), (40, 200, 64))):
        c.drawCircle(side * (0.04 + 0.032 * i), side * 0.045, side * 0.010, _paint(skia.Color(*col)))
    shape(name, side * 0.027, True).draw(c, side * 0.15, side * 0.054, _paint(skia.Color(150, 160, 185)))
    longest = max(shape(t, side * 0.038, True).width for t in lines)
    size = side * 0.038 * min(1, (w - side * 0.08) / longest)
    left = int(age * 42)
    for i, text in enumerate(lines):
        shown, left = text[: max(left, 0)], left - len(text)
        x, y = side * 0.04, side * 0.09 + lh * (i + 0.8)
        for tok in re.findall(r"\s+|\w+|[^\w\s]+", shown):
            col = (255, 121, 198) if tok in KEYWORDS else (255, 203, 107) if tok[0].isdigit() else (214, 222, 240) if tok[0].isalpha() else (120, 214, 255)
            seg = shape(tok, size, True)
            if tok.strip():
                seg.draw(c, x, y, _paint(skia.Color(*col)))
            x += seg.width
        if left <= 0:
            if int(age * 2.5) % 2 == 0 or left < 0:
                c.drawRect(skia.Rect.MakeXYWH(x + 3, y - size * 0.75, size * 0.5, size * 0.95), _paint(pal["accent"]))
            break
    c.restore()


def chip(c, value, age, side, pal, anim):
    """"64-bit|RISC-V CPU" -> a processor with signals running along its pins."""
    r, pins, t = side * 0.205, 7, age
    for q in range(4):
        c.save()
        c.rotate(90 * q)
        for i in range(pins):
            x = (i - (pins - 1) / 2) * r * 0.25
            length = side * (0.075 + 0.02 * ((i + q) % 3))
            c.drawLine(x, -r, x, -r - length, _paint(pal["ink"], Alphaf=0.35, StrokeWidth=side * 0.011, StrokeCap=skia.Paint.kRound_Cap))
            p = (t * 1.1 + i * 0.37 + q * 0.21) % 1
            c.drawCircle(x, -r - length * p, side * 0.0095, _paint(pal["accent"], Alphaf=math.sin(p * math.pi)))
        c.restore()
    c.drawRoundRect(skia.Rect.MakeLTRB(-r, -r, r, r), r * 0.16, r * 0.16, _paint(skia.Color(20, 26, 46)))
    c.drawRoundRect(skia.Rect.MakeLTRB(-r, -r, r, r), r * 0.16, r * 0.16,
                    _paint(pal["accent"], Style=skia.Paint.kStroke_Style, StrokeWidth=side * 0.009))
    c.drawRoundRect(skia.Rect.MakeLTRB(-r * 0.80, -r * 0.80, r * 0.80, r * 0.80), r * 0.1, r * 0.1,
                    _paint(skia.Color(255, 255, 255, 28), Style=skia.Paint.kStroke_Style, StrokeWidth=2))
    lines = [fit(s, side * (0.085 if i == 0 else 0.046), r * 1.5) for i, s in enumerate(value.split("|"))]
    y = -sum(ln.cap + side * 0.03 for ln in lines) / 2 + side * 0.015
    for i, ln in enumerate(lines):
        y += ln.cap
        _center(c, ln, y, _paint(pal["accent"] if i == 0 else skia.ColorWHITE))
        y += side * 0.03


def grid(c, value, age, side, pal, anim):
    """"3|30|3B active|30B total" -> dots; a different few light up for every token."""
    on, total, a, b = value.split("|")
    on, total, cols = int(on), int(total), 6
    rows, gap = math.ceil(total / cols), side * 0.095
    step = int(age / 0.55)
    lit = {(step * 7 + k * 11) % total for k in range(on)}
    y0 = -side * 0.05 - (rows - 1) * gap / 2 - side * 0.03
    for i in range(total):
        k = anim((age - i * 0.012) / 0.3)
        x, y = (i % cols - (cols - 1) / 2) * gap, y0 + (i // cols) * gap
        hot = i in lit
        if hot:
            c.drawCircle(x, y, gap * 0.52 * k, _paint(pal["accent"], Alphaf=0.25))
        c.drawCircle(x, y, gap * (0.36 if hot else 0.27) * k, _paint(pal["accent"] if hot else pal["ink"], Alphaf=1 if hot else 0.28))
    y = y0 + rows * gap + side * 0.035
    la, lb = shape(a, side * 0.052), shape(" / " + b, side * 0.052)
    x = -(la.width + lb.width) / 2
    la.draw(c, x, y, _paint(pal["accent"]))
    lb.draw(c, x + la.width, y, _paint(pal["ink"]))


KINDS = ("title", "list", "code", "chip", "grid")
SAFE = {"title": r"[^|]+(\|[^|]+){1,3}", "list": r"[^|]+(\|[^|]+){0,3}", "code": r"[^|]+(\|[^|]+){1,8}", "chip": r"[^|]+(\|[^|]+)?",
        "grid": r"\d{1,2}\|[1-9]\d?\|[^|]+\|[^|]+"}


def valid(kind, value):
    return bool(re.fullmatch(SAFE[kind], value))
