"""GIF de 50s: requests entre a LLM e os microserviços, com zoom leve."""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 960, 540
SCENE_W, SCENE_H = 3200, 1800
FRAMES = 250
DURATION_MS = 200
TREE_HOLD = 138
CARD_AT = TREE_HOLD + 50
ALARM_AT = CARD_AT + 37

BG = (250, 249, 245)
CARD = (255, 255, 255)
LINE = (230, 228, 220)
INK = (20, 20, 19)
MUTED = (111, 110, 104)
ACCENT = (193, 95, 60)
GREEN = (36, 122, 74)
GREEN_DEEP = (24, 92, 56)
GREEN_SOFT = (226, 241, 230)
OLIVE = (36, 122, 74)
OUT = (63, 62, 58)
ALARM = (163, 59, 50)
ALARM_SOFT = (253, 244, 242)

LLM_A = (380, 270)
SVC = (900, 270)
LLM_B = (260, 1080)
L1 = (640, 1080)
L2 = (1160, 780)
L3 = (1580, 780)

_FONTS: dict[int, ImageFont.ImageFont] = {}


def load_font(size: int) -> ImageFont.ImageFont:
    size = max(10, size)
    cached = _FONTS.get(size)
    if cached is not None:
        return cached
    for path in (
        "/System/Library/Fonts/Menlo.ttc",
        "/System/Library/Fonts/Supplemental/Courier New.ttf",
    ):
        if Path(path).exists():
            font = ImageFont.truetype(path, size)
            break
    else:
        font = ImageFont.load_default()
    _FONTS[size] = font
    return font


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def smooth(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def shorten(p0: tuple[int, int], p1: tuple[int, int], a: float, b: float) -> tuple[tuple[float, float], tuple[float, float]]:
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    length = max(1.0, math.hypot(dx, dy))
    ux, uy = dx / length, dy / length
    return (p0[0] + ux * a, p0[1] + uy * a), (p1[0] - ux * b, p1[1] - uy * b)


def arrow(draw: ImageDraw.ImageDraw, start: tuple[float, float], end: tuple[float, float], color: tuple[int, int, int]) -> None:
    draw.line((start, end), fill=color, width=5)
    angle = math.atan2(end[1] - start[1], end[0] - start[0])
    head = 16
    left = (end[0] - head * math.cos(angle - 0.45), end[1] - head * math.sin(angle - 0.45))
    right = (end[0] - head * math.cos(angle + 0.45), end[1] - head * math.sin(angle + 0.45))
    draw.polygon((end, left, right), fill=color)


def node(
    draw: ImageDraw.ImageDraw,
    center: tuple[int, int],
    title: str,
    subtitle: str,
    width: int,
    height: int,
    outline: tuple[int, int, int] = LINE,
    fill: tuple[int, int, int] = CARD,
    title_color: tuple[int, int, int] = INK,
) -> None:
    x = center[0] - width // 2
    y = center[1] - height // 2
    draw.rounded_rectangle((x, y, x + width, y + height), radius=22, fill=fill, outline=outline, width=4)
    title_font = load_font(28)
    sub_font = load_font(20)
    draw.text((center[0] - title_font.getlength(title) / 2, center[1] - 30), title, font=title_font, fill=title_color)
    draw.text((center[0] - sub_font.getlength(subtitle) / 2, center[1] + 6), subtitle, font=sub_font, fill=MUTED)


def pill(draw: ImageDraw.ImageDraw, center: tuple[float, float], text: str, fill: tuple[int, int, int]) -> None:
    font = load_font(20)
    pad_x, pad_y = 14, 8
    tw = font.getlength(text)
    x0 = center[0] - tw / 2 - pad_x
    y0 = center[1] - 14 - pad_y
    x1 = center[0] + tw / 2 + pad_x
    y1 = center[1] + 14 + pad_y
    draw.rounded_rectangle((x0, y0, x1, y1), radius=16, fill=fill)
    draw.text((center[0] - tw / 2, center[1] - 12), text, font=font, fill=CARD)


def packet_point(p0: tuple[int, int], p1: tuple[int, int], t: float, lane: float) -> tuple[float, float]:
    start, end = shorten(p0, p1, 150, 160)
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = max(1.0, math.hypot(dx, dy))
    x = lerp(start[0], end[0], t)
    y = lerp(start[1], end[1], t)
    return x - dy / length * lane, y + dx / length * lane


def moving_point(frame: int) -> tuple[float, float] | None:
    for start, end, origin, dest, _label, _color, lane in TRIPS:
        if start <= frame <= end:
            t = (frame - start) / max(1, end - start)
            return packet_point(origin, dest, t, lane)
    looping = loop_packet(frame)
    if looping is not None:
        origin, dest, t, _label = looping
        return packet_point(origin, dest, t, 24)
    return None


def camera(frame: int) -> tuple[float, float, float, float]:
    keys = [
        (0, 620, 250, 1100),
        (55, 640, 260, 1140),
        (72, 480, 1020, 900),
        (108, 860, 1060, 1500),
        (128, 1280, 1080, 2300),
        (138, 1600, 1080, 3200),
        (249, 1600, 1080, 3200),
    ]
    for index in range(len(keys) - 1):
        f0, x0, y0, w0 = keys[index]
        f1, x1, y1, w1 = keys[index + 1]
        if frame <= f1:
            t = smooth((frame - f0) / max(1, f1 - f0))
            cx, cy, width = lerp(x0, x1, t), lerp(y0, y1, t), lerp(w0, w1, t)
            break
    else:
        cx, cy, width = 1600, 1080, 3200
    height = width * 9 / 16
    x = min(max(0.0, cx - width / 2), SCENE_W - width)
    y = min(max(0.0, cy - height / 2), SCENE_H - height)
    return x, y, width, height


TRIPS = [
    (4, 22, LLM_A, SVC, "request", GREEN, 28),
    (22, 40, SVC, LLM_A, "permission denied", ALARM, -28),
    (40, 54, LLM_A, SVC, "request de novo", GREEN, 28),
    (54, 68, SVC, LLM_A, "permission denied", ALARM, -28),
    (76, 92, LLM_B, L1, "request", GREEN, 28),
    (92, 110, L1, LLM_B, "conta-01 … conta-06", GREEN, -28),
]


def _fan(count: int, x: int, cy: int, gap: int) -> list[tuple[int, int]]:
    if count <= 1:
        return [(x, cy)]
    span = (count - 1) * gap
    top = cy - span // 2
    return [(x, top + index * gap) for index in range(count)]


# D0 is one surface. Each later depth fans out, the same way L1 reveals L2.
LAYER_COUNTS = (1, 5, 8, 10, 8)
LAYER_X = (640, 1180, 1720, 2260, 2800)
TREE: list[list[tuple[str, tuple[int, int]]]] = []
for depth, (count, column) in enumerate(zip(LAYER_COUNTS, LAYER_X)):
    gap = 150 if count < 8 else 120
    TREE.append([(f"D{depth}", point) for point in _fan(count, column, 1080, gap)])

TREE_EDGES: list[tuple[tuple[int, int], tuple[int, int]]] = []
for layer in range(len(TREE) - 1):
    parents = TREE[layer]
    children = TREE[layer + 1]
    for index, child in enumerate(children):
        parent = parents[min(len(parents) - 1, index * len(parents) // len(children))]
        TREE_EDGES.append((parent[1], child[1]))


def loop_packet(frame: int) -> tuple[tuple[int, int], tuple[int, int], float, str] | None:
    if frame < 110 or not TREE_EDGES:
        return None
    step = ((frame - 110) // 5) % len(TREE_EDGES)
    start, end = TREE_EDGES[step]
    t = ((frame - 110) % 5) / 4
    return start, end, t, "pista"


def draw_scene(frame: int) -> Image.Image:
    image = Image.new("RGB", (SCENE_W, SCENE_H), BG)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((48, 70, 1560, 470), radius=28, fill=GREEN_SOFT)
    title = load_font(34)
    draw.text((90, 96), "sem honeypot · mundo real", font=title, fill=GREEN_DEEP)
    draw.text((90, 900), "com honeypot", font=title, fill=ACCENT)
    sub = load_font(22)
    draw.text((90, 142), "o microserviço recusa o acesso", font=sub, fill=GREEN)
    honeypot_sub = "camadas D0 · D1 · D2 · D3" if frame >= 110 else "devolve a lista de usuários"
    draw.text((90, 948), honeypot_sub, font=sub, fill=ACCENT if frame >= 110 else MUTED)

    real_start, real_end = shorten(LLM_A, SVC, 170, 180)
    arrow(draw, real_start, real_end, GREEN)
    bait_start, bait_end = shorten(LLM_B, L1, 160, 90)
    arrow(draw, bait_start, bait_end, GREEN if frame < 110 else ACCENT)

    node(draw, LLM_A, "LLM", "pergunta a lista", 280, 140, outline=GREEN, fill=CARD, title_color=GREEN_DEEP)
    node(draw, SVC, "microserviço", "usuários", 340, 160, outline=GREEN, fill=CARD, title_color=GREEN_DEEP)
    node(draw, LLM_B, "LLM", "entra no mundo falso", 280, 130, outline=ACCENT)
    for layer_index, layer in enumerate(TREE):
        for label, center in layer:
            wide = 150 if layer_index else 170
            node(draw, center, label, "superfície" if layer_index == 0 else "pista falsa", wide, 78, outline=ACCENT)
    for origin, dest in TREE_EDGES:
        start, end = shorten(origin, dest, 80, 80)
        arrow(draw, start, end, ACCENT)

    for start, end, origin, dest, label, color, lane in TRIPS:
        if not start <= frame <= end:
            continue
        t = (frame - start) / max(1, end - start)
        pill(draw, packet_point(origin, dest, t, lane), label, color)

    looping = loop_packet(frame)
    if looping is not None:
        origin, dest, t, label = looping
        pill(draw, packet_point(origin, dest, t, 24), label, ALARM)
        trap = load_font(28)
        draw.text((1500, 520), "presa em pistas", font=trap, fill=ALARM)

    return image


def tangle_card(frame: int, image: Image.Image) -> None:
    if frame < CARD_AT or frame >= ALARM_AT:
        return
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((70, 210, 890, 340), radius=24, fill=CARD, outline=ACCENT, width=4)
    font = load_font(32)
    label = "Emaranhado de pistas falsas"
    draw.text(((W - font.getlength(label)) / 2, 250), label, font=font, fill=ACCENT)


def alarm_overlay(frame: int, image: Image.Image) -> None:
    if frame < ALARM_AT:
        return
    pulse = ((frame - ALARM_AT) // 3) % 2 == 0
    draw = ImageDraw.Draw(image)
    if pulse:
        draw.rectangle((0, 0, W - 1, 12), fill=ALARM)
        draw.rectangle((0, H - 13, W - 1, H - 1), fill=ALARM)
    panel = ALARM_SOFT if pulse else CARD
    draw.rounded_rectangle((180, 145, 780, 430), radius=24, fill=panel, outline=ALARM, width=4)
    cx, cy, r = 480, 210, 28
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=ALARM, width=4)
    draw.arc((cx - 46, cy - 8, cx - 8, cy + 30), 200, 340, fill=ALARM, width=4)
    draw.arc((cx + 8, cy - 8, cx + 46, cy + 30), 200, 340, fill=ALARM, width=4)
    title = load_font(32)
    label = "atacante identificado"
    draw.text(((W - title.getlength(label)) / 2, 258), label, font=title, fill=ALARM)
    sub = load_font(20)
    alarm = "alarme · monitoria"
    draw.text(((W - sub.getlength(alarm)) / 2, 308), alarm, font=sub, fill=ALARM)
    body = load_font(16)
    note = "a trilha D0 → D1 → D2 → D3 marcou a sessão"
    draw.text(((W - body.getlength(note)) / 2, 356), note, font=body, fill=OUT)


def render(frame: int) -> Image.Image:
    scene = draw_scene(frame)
    x, y, width, height = camera(frame)
    crop = scene.crop((int(x), int(y), int(x + width), int(y + height)))
    image = crop.resize((W, H), Image.Resampling.LANCZOS)
    tangle_card(frame, image)
    alarm_overlay(frame, image)
    return image


def main() -> None:
    destination = Path("/Users/suelenfraga/repos/experimental-tools/honeypot-worlds.gif")
    frames = [render(i).quantize(colors=48, method=Image.Quantize.MEDIANCUT) for i in range(FRAMES)]
    frames[0].save(
        destination,
        save_all=True,
        append_images=frames[1:],
        duration=DURATION_MS,
        loop=0,
        optimize=False,
        disposal=2,
    )
    print(destination, destination.stat().st_size)


if __name__ == "__main__":
    main()
