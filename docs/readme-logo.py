# /// script
# requires-python = ">=3.12"
# dependencies = ["fonttools==4.60.1", "brotli==1.1.0", "uharfbuzz==0.51.1"]
# ///
"""Draws the moving logo and the download button at the top of README.md: uv run docs/readme-logo.py

It is the logo of the download page (site/style.css) as pictures that GitHub can show: no script, and the
words as shapes, because a picture on GitHub can't load a font. GitHub picks the light or the dark one by the
reader's theme. Somebody who asked their system for less movement sees the last frame, standing still.
"""

from io import BytesIO
from pathlib import Path

import uharfbuzz as hb
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "images"

font = instantiateVariableFont(TTFont(ROOT / "site/fonts/instrument-sans.woff2"), {"wght": 600})
font.flavor = None
buffer = BytesIO()
font.save(buffer)
shaper = hb.Font(hb.Face(buffer.getvalue()))
glyphs = font.getGlyphSet()
EM = font["head"].unitsPerEm


def words(text: str, x: float, y: float, size: float, tracking: float = -0.025) -> tuple[str, float]:
    """The text as one path with its baseline at y, and where it ends."""
    run = hb.Buffer()
    run.add_str(text)
    run.guess_segment_properties()
    hb.shape(shaper, run)
    scale = size / EM
    pen = SVGPathPen(glyphs, ntos=lambda n: f"{n:.1f}".removesuffix(".0"))
    for info, position in zip(run.glyph_infos, run.glyph_positions, strict=True):
        glyphs[font.getGlyphName(info.codepoint)].draw(TransformPen(pen, (scale, 0, 0, -scale, x, y)))
        x += position.x_advance * scale + tracking * size
    return pen.getCommands(), x


U = 20  # One unit of the logo's own drawing.
WIDTH, HEIGHT = 1000, 380
LEFT = (WIDTH - 41 * U) / 2
LINES = LEFT + 16 * U
# How tall each of the 24 thin bars is while it talks, at three moments. The same as on the download page.
TALK = [
    (3, 2, 6), (5, 2, 7), (11, 3, 10), (10, 4, 7), (10, 5, 6), (15, 13, 7),
    (11, 12, 6), (7, 17.5, 10), (7, 11, 12), (8, 11, 10), (11, 5, 14), (17.5, 5, 8),
    (17.5, 5, 8), (17.5, 6, 6), (12, 8, 6), (7, 13, 8), (4, 13, 13), (6, 11, 15),
    (10, 8, 14), (8, 8, 10), (10, 8, 6), (10, 9, 3), (6, 7, 3), (5, 6, 2),
]  # fmt: skip
LOGO = (6, 12, 18, 10)
NOTES = [
    ("The launch isn’t ready.", "Decision:", "move the launch", 26, 1),
    ("Then let’s move it.", "To do:", "update the plan", 26, 0.75),
    ("Makes sense.", "Open:", "which date?", 18.7, 0.5),
]

STYLE = """
.b{fill:%(wave)s;x:-20px;width:40px;rx:20px;ry:20px;height:var(--h);y:calc(var(--h)/-2)}
.l{fill:%(text)s;opacity:0}.s{fill:%(text)s;opacity:0}.w{fill:%(text)s}.k{fill:%(link)s}
@media (prefers-reduced-motion:no-preference){
.b,.l,.s,.w{animation:15s cubic-bezier(.6,0,.2,1) infinite backwards}
.b{animation-name:talk;animation-timing-function:ease-in-out}
.l{animation-name:line}.s{animation-name:said}.w{animation-name:written}
.n1{animation-delay:.13s}.n2{animation-delay:.26s}
}
@keyframes talk{
0%%,98%%,100%%{height:28px;y:-14px;width:16px;rx:8px;ry:8px;x:calc(var(--x) - 8px)}
2.5%%,10%%,17.5%%{height:var(--a);y:calc(var(--a)/-2)}
5%%,12.5%%{height:var(--b);y:calc(var(--b)/-2)}
7.5%%,15%%{height:var(--c);y:calc(var(--c)/-2)}
20%%{height:var(--b);y:calc(var(--b)/-2);width:16px;rx:8px;ry:8px;x:calc(var(--x) - 8px)}
24%%,94.5%%{height:var(--h);y:calc(var(--h)/-2);width:16px;rx:8px;ry:8px;x:-8px}
25.5%%,93.5%%{height:var(--h);y:calc(var(--h)/-2);width:40px;rx:20px;ry:20px;x:-20px}
}
@keyframes line{
0%%,25%%{opacity:var(--o);clip-path:inset(0 100%% 0 0 round 20px)}
30%%,33%%{opacity:var(--o);clip-path:inset(0 0 0 0 round 20px)}
39%%,52%%{opacity:var(--o);clip-path:inset(0 0 0 100%% round 20px)}
52.01%%{opacity:var(--o);clip-path:inset(0 100%% 0 0 round 20px)}
56%%,59%%{opacity:var(--o);clip-path:inset(0 0 0 0 round 20px)}
65%%,100%%{opacity:var(--o);clip-path:inset(0 0 0 100%% round 20px)}
}
@keyframes said{
0%%,33%%{opacity:1;clip-path:inset(-20%% 101%% -20%% 0)}
39%%,52%%{opacity:1;clip-path:inset(-20%% -1%% -20%% -1%%)}
56%%,100%%{opacity:1;clip-path:inset(-20%% -1%% -20%% 101%%)}
}
@keyframes written{
0%%,59%%{clip-path:inset(-20%% 101%% -20%% 0)}
65%%,88.5%%{clip-path:inset(-20%% -1%% -20%% -1%%)}
92.5%%,100%%{clip-path:inset(-20%% -1%% -20%% 101%%)}
}
"""


def logo(colors: dict[str, str]) -> str:
    parts = []
    for i, talk in enumerate(TALK):
        group = i // 6
        center = LEFT + (4 * group + 1) * U
        spread = 8 + (WIDTH - 16) * i / 23 - center
        a, b, c = (f"{n * U:g}px" for n in talk)
        parts.append(
            f'<g transform="translate({center:g} {HEIGHT / 2:g})"><rect class="b" '
            f'style="--h:{LOGO[group] * U}px;--x:{spread:.1f}px;--a:{a};--b:{b};--c:{c}"/></g>'
        )
    for i, (said, kind, note, length, strength) in enumerate(NOTES):
        top = HEIGHT / 2 - 5 * U + 4 * U * i
        base = top + 1.7 * U
        bold, end = words(kind + " ", LINES, base, 1.95 * U)
        parts.append(f'<rect class="l n{i}" style="--o:{strength}" x="{LINES:g}" y="{top:g}" width="{length * U:g}" height="{2 * U}" rx="{U}"/>')
        parts.append(f'<path class="s n{i}" d="{words(said, LINES, base, 1.95 * U)[0]}"/>')
        parts.append(f'<g class="w n{i}"><path class="k" d="{bold}"/><path d="{words(note, end, base, 1.95 * U)[0]}"/></g>')
    return (
        "<!-- Made by docs/readme-logo.py -->\n"
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" width="{WIDTH}" height="{HEIGHT}">'
        f"<style>{STYLE % colors}</style>\n" + "\n".join(parts) + "\n</svg>\n"
    )


def button() -> str:
    label, end = words("Download for Windows", 60, 37, 20, -0.005)
    width = round(end + 28)
    return (
        "<!-- Made by docs/readme-logo.py -->\n"
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} 60" width="{width}" height="60">'
        f'<rect width="{width}" height="60" rx="12" fill="#1f47ff"/><g fill="#fff">'
        '<path transform="translate(28 21) scale(1.125)" d="M1 1h6.5v6.5H1zM8.5 1H15v6.5H8.5zM1 8.5h6.5V15H1zM8.5 8.5H15V15H8.5z"/>'
        f'<path d="{label}"/></g></svg>\n'
    )


# The colours are the app's own (ui/src/styles/tokens.css).
(OUT / "logo-light.svg").write_text(logo({"wave": "#1f47ff", "text": "#0b0c0f", "link": "#1a3ff0"}), "utf-8", newline="\n")
(OUT / "logo-dark.svg").write_text(logo({"wave": "#5f7bff", "text": "#f4f4f6", "link": "#a9b8ff"}), "utf-8", newline="\n")
(OUT / "download.svg").write_text(button(), "utf-8", newline="\n")
