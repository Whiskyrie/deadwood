"""Generates every deadwood logo variant from the geometry below.

Usage: build_logo.py <output dir> [--check]   (--check also writes the review sheet _check.svg)
"""

import sys
from pathlib import Path

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
YEW, INK, PARCH = "#3A7451", "#1A1714", "#F4EFE6"

# Rounded-square seal container (sibling of cister's tile: 256x256, rx=56)
TILE = (
    "M56 0H200A56 56 0 0 1 256 56V200A56 56 0 0 1 200 256"
    "H56A56 56 0 0 1 0 200V56A56 56 0 0 1 56 0Z"
)

# Pruned Algiz: Elder Futhark branching stave with its right dead branch cleanly severed at 45 deg.
# Main seal: 28-unit stave (x=114..142, y=36..220), 45-deg branches (perp width 28.3), 20-unit kerf.
GLYPH = (
    "M114 36H142V220H114V154L34 74L54 54L114 114Z"
    "M162 94L202 54L222 74L182 114Z"
)

# Small cut for sizes under 48 px: 32-unit stave, 24-unit kerf, every coordinate on an 8-unit grid.
GLYPH_SMALL = (
    "M112 32H144V224H112V160L24 72L48 48L112 112Z"
    "M168 88L208 48L232 72L192 112Z"
)

# Custom geometric letters: x-height 100, ascender 40, stroke 20; origin at the top of the x-height.
LETTERS = {
    "d": (80, "M60 -40H80V100H0V0H60ZM20 20H60V80H20Z"),
    "e": (80, "M0 0H80V60H20V80H80V100H0ZM20 20H60V40H20Z"),
    "a": (80, "M0 0H80V100H0V40H60V20H0ZM20 60H60V80H20Z"),
    "w": (104, "M0 0H20V80H42V20H62V80H84V0H104V100H0Z"),
    "o": (80, "M0 0H80V100H0ZM20 20H60V80H20Z"),
}
GAP = 20


def shift(d: str, dx: int, dy: int) -> str:
    """Shifts a path made only of absolute M/H/V/Z commands."""
    out, i = [], 0
    toks = (
        d.replace("M", " M ")
        .replace("H", " H ")
        .replace("V", " V ")
        .replace("Z", " Z ")
        .split()
    )
    while i < len(toks):
        t = toks[i]
        if t == "M":
            out.append(f"M{int(toks[i + 1]) + dx} {int(toks[i + 2]) + dy}")
            i += 3
        elif t == "H":
            out.append(f"H{int(toks[i + 1]) + dx}")
            i += 2
        elif t == "V":
            out.append(f"V{int(toks[i + 1]) + dy}")
            i += 2
        else:
            out.append("Z")
            i += 1
    return "".join(out)


def wordmark(x0: int, ytop: int) -> tuple[str, int]:
    """Single path for 'deadwood'; returns (d, width)."""
    x, parts = x0, []
    for ch in "deadwood":
        w, d = LETTERS[ch]
        parts.append(shift(d, x, ytop))
        x += w + GAP
    return "".join(parts), x - GAP - x0


WM_W = wordmark(0, 0)[1]


def svg(w: int, h: int, title: str, body: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" '
        f'width="{w}" height="{h}" role="img" aria-labelledby="title">\n'
        f'  <title id="title">{title}</title>\n'
        f"{body}</svg>\n"
    )


def symbol(fill: str, glyph: str = GLYPH, dx: int = 0, dy: int = 0) -> str:
    t = f' transform="translate({dx} {dy})"' if dx or dy else ""
    return f'  <g id="symbol"{t}><path fill="{fill}" fill-rule="evenodd" d="{TILE}{glyph}"/></g>\n'


def word(fill: str, x0: int, ytop: int) -> str:
    return f'  <g id="wordmark"><path fill="{fill}" fill-rule="evenodd" d="{wordmark(x0, ytop)[0]}"/></g>\n'


H_W = 256 + 56 + WM_W          # horizontal: seal (256), 56 gap, wordmark (804) = 1116 x 256
S_W, S_H = WM_W, 256 + 48 + 140  # stacked: 804 x 444
S_DX = (S_W - 256) // 2

files: dict[str, str] = {}
for name, tile, text in (
    ("color", YEW, INK),
    ("color-on-dark", YEW, PARCH),
    ("black", "#000000", "#000000"),
    ("white", "#FFFFFF", "#FFFFFF"),
):
    if name != "color-on-dark":
        files[f"deadwood-symbol-{name}.svg"] = svg(256, 256, "deadwood", symbol(tile))
        files[f"deadwood-symbol-small-{name}.svg"] = svg(
            256, 256, "deadwood", symbol(tile, GLYPH_SMALL)
        )
    files[f"deadwood-horizontal-{name}.svg"] = svg(
        H_W, 256, "deadwood", symbol(tile) + word(text, 312, 88)
    )
    files[f"deadwood-stacked-{name}.svg"] = svg(
        S_W, S_H, "deadwood", symbol(tile, dx=S_DX) + word(text, 0, 344)
    )

for name, text in (("black", "#000000"), ("white", "#FFFFFF")):
    files[f"deadwood-wordmark-{name}.svg"] = svg(WM_W, 140, "deadwood", word(text, 0, 40))

files["favicon.svg"] = files["deadwood-symbol-small-color.svg"]

OUT.mkdir(parents=True, exist_ok=True)
for name, text in files.items():
    (OUT / name).write_text(text, encoding="utf-8")

print(f"{len(files)} files; wordmark {WM_W} wide; horizontal {H_W}x256; stacked {S_W}x{S_H}")
if "--check" not in sys.argv:
    sys.exit(0)


# Review sheet (not a deliverable; contains live text labels)
def at(x: float, y: float, s: float, inner: str) -> str:
    return f'<g transform="translate({x} {y}) scale({s})">{inner}</g>'


def sym(fill: str, glyph: str = GLYPH) -> str:
    return f'<path fill="{fill}" fill-rule="evenodd" d="{TILE}{glyph}"/>'


def lock(tile: str, text: str) -> str:
    return sym(tile) + f'<path fill="{text}" fill-rule="evenodd" d="{wordmark(312, 88)[0]}"/>'


def stack(tile: str, text: str) -> str:
    return (
        f'<g transform="translate({S_DX} 0)">{sym(tile)}</g>'
        f'<path fill="{text}" fill-rule="evenodd" d="{wordmark(0, 344)[0]}"/>'
    )


def label(x: int, y: int, t: str, fill: str = "#666") -> str:
    return f'<text x="{x}" y="{y}" font-family="sans-serif" font-size="13" fill="{fill}">{t}</text>'


b = [
    f'<rect width="1200" height="760" fill="{PARCH}"/>',
    f'<rect x="600" width="600" height="760" fill="{INK}"/>',
]
b += [
    at(40, 40, 0.72, sym(YEW)),
    at(260, 40, 0.72, sym("#000000")),
    at(640, 40, 0.72, sym(YEW)),
    at(860, 40, 0.72, sym("#FFFFFF")),
]
b += [
    at(40, 260, 0.46, lock(YEW, INK)),
    at(640, 260, 0.46, lock(YEW, PARCH)),
    at(40, 420, 0.34, stack(YEW, INK)),
    at(640, 420, 0.34, stack("#FFFFFF", "#FFFFFF")),
]
x = 340
for px in (64, 48, 32, 16):
    b.append(at(x, 470 - px, px / 256, sym(YEW)))
    b.append(at(x, 580 - px, px / 256, sym(YEW, GLYPH_SMALL)))
    x += px + 24
b += [
    label(340, 490, "main: 64, 48, 32, 16 px"),
    label(340, 600, "small cut: 64, 48, 32, 16 px"),
]
b.append('<clipPath id="c"><circle cx="128" cy="128" r="128"/></clipPath>')
b.append(at(940, 430, 0.6, f'<g clip-path="url(#c)">{sym(YEW)}</g>'))
b.append(label(940, 610, "circular crop", "#bbb"))
b.append(at(340, 640, 0.35, f'<g transform="translate(256 0) scale(-1 1)">{sym("#000000")}</g>'))
b.append(at(450, 640, 0.35, f'<g transform="rotate(180 128 128)">{sym("#000000")}</g>'))
b.append(label(340, 748, "mirrored · rotated 180°"))
(OUT / "_check.svg").write_text(
    f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 760" width="1200" height="760">{"".join(b)}</svg>\n',
    encoding="utf-8",
)
