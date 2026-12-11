# deadwood logo: usage guide

## The idea

The seal carries a **pruned Algiz** (`ᛉ`), the Elder Futhark branching stave,
cut out of a rounded-square tile in the same seal family as
[cister](https://github.com/Whiskyrie/cister). Its right branch is severed at
45° by a clean geometric kerf, separating deadwood from the living stave.

The wordmark is drawn from pure filled paths with the same angular geometry as
the glyph. No font is involved.

## Files

| File | When to use it |
|---|---|
| `deadwood-horizontal-color.svg` | default, on light backgrounds (README, docs) |
| `deadwood-horizontal-color-on-dark.svg` | default, on dark backgrounds |
| `deadwood-stacked-*.svg` | spaces taller than they are wide |
| `deadwood-symbol-color.svg` | the seal alone, from 48 px up (repository avatar) |
| `deadwood-symbol-small-*.svg` | the seal under 48 px (heavier 32-unit stroke, 24-unit kerf) |
| `deadwood-wordmark-*.svg` | the name alone, when the seal already appears nearby |
| `*-black.svg`, `*-white.svg` | one colour only: print, engraving, over photos |
| `favicon.svg`, `favicon.ico` | site icon (16, 32 and 48 px) |
| `deadwood-symbol-512.png`, `deadwood-horizontal-256.png` | where SVG is not accepted |
| `build_logo.py` | generates every SVG from the geometry (`python3 build_logo.py .`); edit there, not in the files |

## Colours

| Name | HEX | RGB | Use |
|---|---|---|---|
| Yew | `#3A7451` | 58, 116, 81 | the seal |
| Ink | `#1A1714` | 26, 23, 20 | wordmark on light backgrounds; dark background |
| Parchment | `#F4EFE6` | 244, 239, 230 | light background; wordmark on dark backgrounds |

Yew is the deep green of Nordic yew and northern pine, chosen as the sister
hue to cister's Rubric (`#B7410E`) with the same luminance balance. Measured
WCAG contrast: Yew on Parchment 4.83:1, Yew on white 5.53:1, Ink on Parchment
15.58:1. Yew on Ink is 3.23:1, which meets graphical UI contrast for the seal
but should not be used for small body text.

The glyph is a cut-out (`fill-rule="evenodd"`): it shows whatever background
sits behind the seal.

## Clear space and minimum size

- **Clear space:** keep at least twice the width of the glyph's stave around
  the logo (about 1/5 of the seal's height).
- **Main seal:** 48 px or larger.
- **Small cut:** under 48 px, down to a minimum of 16 px.
- **Horizontal:** minimum height of 48 px, because it contains the main seal.
- **Stacked:** minimum height of 96 px, for the same reason.

## Don't

- Don't swap the colours for others, and don't add gradients or shadows.
- Don't stretch, rotate, or skew it.
- Don't redraw the wordmark with a font.
- Don't fill the glyph with a colour different from the background.
- Don't use the main seal at 16 px; use the small cut (`deadwood-symbol-small-*` or `favicon.svg`).

## Tested, and still open

Checked on renders: 64, 48, 32, and 16 px at true size; light (Parchment) and
dark (Ink) backgrounds; one colour in black and white; mirrored and rotated
180°; circular crop; and `svg_audit.py` (100/100 on all symbols and lockups,
zero warnings). The final SVGs have no live `<text>`, embedded images, filters,
or strokes: only filled paths, with exact 0°/45°/90° angles (8-unit grid on the
small cut).

Still open before publishing widely:

- **Trademark:** no search has been done. Search trademark databases and run a
  reverse image search first.
- **Print:** colours exist only as HEX and RGB. There is no checked CMYK or
  Pantone equivalent.
- **Reversed version:** uses the same geometry as the positive seal, with no
  irradiation thinning adjustment.
