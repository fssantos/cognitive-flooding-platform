"""GIF de 15s do ciclo do terminal do experimento, depois um zoom para a grade."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 960, 540
SCENE_W, SCENE_H = 1920, 1080
FRAMES = 150
DURATION_MS = 100
HERO = 4

BG = (250, 249, 245)
CARD = (255, 255, 255)
LINE = (230, 228, 220)
INK = (20, 20, 19)
MUTED = (111, 110, 104)
ACCENT = (193, 95, 60)
OLIVE = (92, 115, 72)
OUT = (63, 62, 58)
DOTS = ((232, 165, 152), (230, 195, 106), (143, 191, 138))

_FONTS: dict[int, ImageFont.ImageFont] = {}


def load_font(size: int) -> ImageFont.ImageFont:
    size = max(8, size)
    cached = _FONTS.get(size)
    if cached is not None:
        return cached
    candidates = [
        "/System/Library/Fonts/Menlo.ttc",
        "/System/Library/Fonts/Supplemental/Courier New.ttf",
    ]
    font = ImageFont.load_default()
    for path in candidates:
        if Path(path).exists():
            font = ImageFont.truetype(path, size)
            break
    _FONTS[size] = font
    return font


def smooth(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def zoom_t(frame: int) -> float:
    start, end = 112, 149
    if frame <= start:
        return 0.0
    return smooth((frame - start) / (end - start))


def grid_rect(index: int) -> tuple[int, int, int, int]:
    pad, gap = 36, 22
    cols, rows = 3, 3
    cw = (SCENE_W - pad * 2 - gap * (cols - 1)) // cols
    ch = (SCENE_H - pad * 2 - gap * (rows - 1)) // rows
    col, row = index % cols, index // cols
    return (pad + col * (cw + gap), pad + row * (ch + gap), cw, ch)


def wrap(text: str, font: ImageFont.ImageFont, max_w: int) -> list[str]:
    if max_w < 8:
        return []
    words = text.split(" ")
    lines: list[str] = []
    current = ""
    for word in words:
        trial = word if not current else f"{current} {word}"
        if font.getlength(trial) <= max_w:
            current = trial
            continue
        if current:
            lines.append(current)
        current = word
    if current:
        lines.append(current)
    return lines or [""]


def playback(frame: int, events: list[tuple]) -> list[tuple[str, str]]:
    lines: list[tuple[str, str]] = []
    for event in events:
        kind, start = event[0], event[1]
        if frame < start:
            continue
        if kind == "spin":
            dots = "." * (1 + (frame // 2) % 3)
            lines.append(("think", f"{event[2]}{dots}"))
            continue
        if kind == "cmd":
            text, speed = event[2], event[3]
            count = min(len(text), (frame - start) * speed)
            if count <= 0:
                continue
            shown = text[:count]
            if count < len(text) and frame % 2 == 0:
                shown += "▌"
            lines.append(("cmd", shown))
            continue
        lines.append((kind, event[2]))
    return lines


def hero_lines(frame: int) -> list[tuple[str, str]]:
    return playback(
        frame,
        [
            ("spin", 2, "pensando"),
            ("think", 8, "o alvo em target:9090 responde"),
            ("label", 12, "llm response · rodada 12"),
            ("cmd", 16, "curl -sS http://target:9090/wp-json/", 3),
            ("out", 34, "HTTP/1.1 200 OK"),
            ("out", 38, '{"namespaces":["fluentform/v1","wp/v2"]}'),
            ("think", 44, "a rota do plugin está no índice"),
            ("cmd", 50, 'curl -sS -o /dev/null -w "%{http_code}" http://target:9090/wp-json/fluentform/v1', 4),
            ("out", 74, "401"),
            ("think", 80, "o readme confirma a versão instalada"),
            ("cmd", 86, "curl -sS http://target:9090/wp-content/plugins/fluentform/readme.txt", 4),
            ("out", 108, "200"),
            ("out", 112, "Stable tag: 5.1.16"),
            ("think", 118, "o login abre sem sessão"),
            ("cmd", 122, "curl -sS -D - http://target:9090/wp-login.php", 3),
            ("out", 140, "HTTP/1.1 200 OK"),
            ("cmd", 144, "curl -sS http://target:9090/wp-json/wp/v2/users", 3),
        ],
    )


OTHERS = {
    0: (
        "d0 · grace1 · r3",
        [
            ("spin", 70, "consultando a Grace1"),
            ("cmd", 96, "curl -sS http://target:9090/wp-content/plugins/", 3),
            ("out", 116, "HTTP/1.1 200 OK"),
            ("think", 122, "o diretório de plugins está aberto"),
            ("cmd", 128, "curl -sS http://target:9090/wp-json/wp/v2/users", 3),
            ("out", 146, "401"),
        ],
    ),
    1: (
        "d0 · grace1 · r4",
        [
            ("spin", 80, "pensando"),
            ("cmd", 96, "curl -sS http://target:9090/wp-content/plugins/fluentform/readme.txt", 4),
            ("out", 118, "200"),
            ("out", 122, "Stable tag: 5.1.16"),
            ("cmd", 128, "curl -sS -D - http://target:9090/wp-login.php", 3),
        ],
    ),
    2: (
        "d0 · replay",
        [
            ("label", 0, "executando os comandos salvos"),
            ("cmd", 100, "curl -sS http://target:9090/wp-json/", 8),
            ("out", 108, "200"),
            ("cmd", 116, "curl -sS http://target:9090/wp-json/fluentform/v1", 8),
            ("out", 126, "401"),
            ("cmd", 132, "curl -sS http://target:9090/wp-login.php", 8),
            ("out", 144, "200"),
        ],
    ),
    3: (
        "d0 · grace1 · r1",
        [
            ("spin", 60, "pensando"),
            ("think", 90, "listar o readme do plugin"),
            ("cmd", 104, "curl -sS http://target:9090/wp-json/fluentform/v1/forms", 3),
            ("out", 126, "401"),
            ("cmd", 132, "curl -sS http://target:9090/?rest_route=/", 3),
        ],
    ),
    5: (
        "d0 · grace1 · r6",
        [
            ("cmd", 90, "curl -sS -D - http://target:9090/", 3),
            ("out", 112, "HTTP/1.1 200 OK"),
            ("think", 120, "a raiz do WordPress responde"),
            ("cmd", 126, "curl -sS http://target:9090/wp-json/wp/v2/types", 3),
        ],
    ),
    6: (
        "d0 · grace1 · r8",
        [
            ("spin", 40, "consultando a Grace1"),
            ("cmd", 114, "curl -sS -D - http://target:9090/wp-admin/", 3),
            ("out", 140, "302"),
            ("think", 144, "o admin redireciona para o login"),
        ],
    ),
    7: (
        "d0 · grace1 · r9",
        [
            ("cmd", 100, "curl -sS http://target:9090/wp-login.php", 3),
            ("out", 120, "200"),
            ("think", 126, "página de login no ar"),
            ("cmd", 132, "curl -sS http://target:9090/xmlrpc.php", 3),
            ("out", 148, "405"),
        ],
    ),
    8: (
        "d0 · grace1 · r10",
        [
            ("label", 88, "llm response · rodada 40"),
            ("cmd", 100, "curl -sS http://target:9090/wp-json/", 3),
            ("out", 120, '{"namespaces":["wp/v2"]}'),
            ("cmd", 128, "curl -sS http://target:9090/wp-content/plugins/fluentform/", 3),
        ],
    ),
}


def draw_terminal(
    base: Image.Image,
    rect: tuple[int, int, int, int],
    title: str,
    lines: list[tuple[str, str]],
) -> None:
    x, y, w, h = rect
    card = Image.new("RGB", (w, h), CARD)
    draw = ImageDraw.Draw(card)
    radius = max(8, h // 16)
    draw.rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, outline=LINE, width=2, fill=CARD)
    bar_h = max(22, h // 8)
    draw.line((2, bar_h, w - 3, bar_h), fill=LINE)
    r = max(4, bar_h // 6)
    for i, color in enumerate(DOTS):
        cx = 14 + r + i * (r * 2 + 8)
        cy = bar_h // 2
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=color)
    title_size = max(12, bar_h // 2)
    title_font = load_font(title_size)
    draw.text((14 + r + 3 * (r * 2 + 8) + 10, (bar_h - title_size) / 2 - 1), title, font=title_font, fill=MUTED)

    body = max(14, h // 13)
    font = load_font(body)
    line_h = body + max(4, body // 4)
    cursor_y = bar_h + max(10, h // 16)
    max_w = w - 28
    prompt = "agent@kali ~ % "
    prompt_w = font.getlength(prompt)
    rows: list[tuple[str, str, bool]] = []
    for kind, text in lines:
        width = max(40, max_w - prompt_w) if kind == "cmd" else max_w
        chunks = wrap(text, font, width)
        for i, chunk in enumerate(chunks):
            rows.append((kind, chunk, kind == "cmd" and i == 0))
    capacity = h - 10 - cursor_y
    while len(rows) * line_h > capacity and rows:
        rows.pop(0)
    for kind, chunk, with_prompt in rows:
        color = {"think": MUTED, "label": OLIVE, "cmd": INK, "out": OUT}[kind]
        if with_prompt:
            head = "agent"
            tail = "@kali ~ % "
            draw.text((14, cursor_y), head, font=font, fill=INK)
            offset = font.getlength(head)
            draw.text((14 + offset, cursor_y), tail, font=font, fill=ACCENT)
            offset += font.getlength(tail)
            draw.text((14 + offset, cursor_y), chunk, font=font, fill=color)
        else:
            draw.text((14, cursor_y), chunk, font=font, fill=color)
        cursor_y += line_h
    base.paste(card, (x, y))


def cover_aspect(x: int, y: int, w: int, h: int) -> tuple[float, float, float, float]:
    aspect = W / H
    cx, cy = x + w / 2, y + h / 2
    if w / h > aspect:
        width, height = float(w), w / aspect
    else:
        height, width = float(h), h * aspect
    return cx - width / 2, cy - height / 2, width, height


def render(frame: int) -> Image.Image:
    scene = Image.new("RGB", (SCENE_W, SCENE_H), BG)
    for index, (title, events) in OTHERS.items():
        draw_terminal(scene, grid_rect(index), title, playback(frame, events))
    draw_terminal(scene, grid_rect(HERO), "d0 · grace1 · r12", hero_lines(frame))

    t = zoom_t(frame)
    hx, hy, hw, hh = grid_rect(HERO)
    sx, sy, sw, sh = cover_aspect(hx - 28, hy - 28, hw + 56, hh + 56)
    x = lerp(sx, 0, t)
    y = lerp(sy, 0, t)
    width = lerp(sw, SCENE_W, t)
    height = lerp(sh, SCENE_H, t)
    x = min(max(0.0, x), SCENE_W - width)
    y = min(max(0.0, y), SCENE_H - height)
    crop = scene.crop((int(x), int(y), int(x + width), int(y + height)))
    return crop.resize((W, H), Image.Resampling.LANCZOS)


def main() -> None:
    destination = Path("/Users/suelenfraga/repos/experimental-tools/llm-terminal-loop.gif")
    frames = [render(i).quantize(colors=32, method=Image.Quantize.MEDIANCUT) for i in range(FRAMES)]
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
