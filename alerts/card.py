"""Picture and colour cards (Stage 16): one alert message as a portrait SVG, 1080 x 1350.

Made to be read at a glance and shared as an image: a band in the level's colour with the
level in words and a hazard picture, the headline, two or three action pictures with short
captions, the instruction, the time it is valid until, and the emergency numbers. The level is
always written as well as coloured. A TEST message carries a large watermark.

SVG, not PNG: browsers shape Devanagari correctly with the reader's own fonts, while Pillow on
this setup cannot (no libraqm). Text is wrapped here by an estimate of its width.
"""

import unicodedata
from xml.sax.saxutils import escape

from api.schemas import Alert, AlertText

W, H = 1080, 1350
MARGIN = 60
INK = "#14213d"
PAPER = "#fbfaf7"
MUTED = "#4a5568"
FOOT = "#e9e5dc"
NO = "#c62828"
DARK_TEXT_ON = {"#f9a825", "#ef6c00"}  # yellow and orange bands take dark text
FONT = "'Noto Sans Devanagari','Nirmala UI','Mangal','Noto Sans','Segoe UI',Roboto,Arial,sans-serif"

# Pictures drawn in a 100 x 100 box, stroked.
_NO = (
    f'<circle cx="50" cy="50" r="44" stroke="{NO}" stroke-width="7"/>'
    f'<path d="M19 19 L81 81" stroke="{NO}" stroke-width="7"/>'
)
_SUN = '<circle cx="50" cy="50" r="16"/>' + "".join(
    f'<path d="M{50 + 24 * c:.1f} {50 + 24 * s:.1f} L{50 + 36 * c:.1f} {50 + 36 * s:.1f}"/>'
    for c, s in [
        (1, 0),
        (0.707, 0.707),
        (0, 1),
        (-0.707, 0.707),
        (-1, 0),
        (-0.707, -0.707),
        (0, -1),
        (0.707, -0.707),
    ]
)
_WAVE = "q10.5 -8 21 0 t21 0 t21 0 t21 0"
ICONS = {
    "flood": f'<path d="M22 46 L50 22 L78 46"/><path d="M30 41 V60 H70 V41"/>'
    f'<path d="M8 72 {_WAVE}"/><path d="M8 88 {_WAVE}"/>',
    "heat": _SUN,
    "landslide": '<path d="M8 88 L40 30 L58 52 L70 40 L92 88 Z"/>'
    '<circle cx="66" cy="74" r="6"/><circle cx="80" cy="80" r="5"/>',
    "no_underpass": '<path d="M14 84 V52 A36 30 0 0 1 86 52 V84"/>'
    '<path d="M14 72 q9 -6 18 0 t18 0 t18 0 t18 0"/>' + _NO,
    "ready_bag": '<path d="M18 12 H50 L62 24 V82 H18 Z"/>'
    '<path d="M28 38 H52 M28 50 H52 M28 62 H44"/>'
    '<rect x="62" y="44" width="24" height="42" rx="4"/><path d="M71 79 H77"/>',
    "move_up": '<path d="M10 88 H30 V70 H50 V52 H70 V34 H90"/>'
    '<path d="M28 54 V16 M17 27 L28 16 L39 27"/>',
    "no_wading": '<circle cx="50" cy="22" r="8"/>'
    '<path d="M50 30 V58 M50 40 L36 50 M50 40 L64 50 M50 58 L41 72 M50 58 L59 72"/>'
    '<path d="M8 70 q10.5 -7 21 0 t21 0 t21 0 t21 0"/>' + _NO,
    "avoid_noon": '<g transform="translate(50 50) scale(0.8) translate(-50 -50)">'
    + _SUN
    + "</g>"
    + _NO,
    "water": '<path d="M28 14 H72 L66 88 H34 Z"/><path d="M31 44 H69"/>'
    '<path d="M50 54 C44 63 44 71 50 73 C56 71 56 63 50 54 Z"/>',
    "shade": '<circle cx="38" cy="34" r="24"/><path d="M38 58 V90"/>'
    '<circle cx="74" cy="56" r="6"/>'
    '<path d="M74 62 V78 M74 78 L68 90 M74 78 L80 90 M74 68 L66 74 M74 68 L82 74"/>'
    '<path d="M6 90 H94"/>',
    "doctor": '<circle cx="50" cy="50" r="38"/><path d="M50 30 V70 M30 50 H70" stroke-width="10"/>',
    "all_clear": '<circle cx="50" cy="50" r="38"/>'
    '<path d="M32 52 L45 65 L70 38" stroke-width="8"/>',
}


def icon(name: str, x: float, y: float, size: float, colour: str = INK) -> str:
    s = size / 100
    return (
        f'<g transform="translate({x:.1f} {y:.1f}) scale({s:.3f})" fill="none" stroke="{colour}" '
        f'stroke-width="5" stroke-linecap="round" stroke-linejoin="round">{ICONS[name]}</g>'
    )


def text_width(text: str, size: float) -> float:
    """Rough width in px: combining marks take no room, Devanagari letters about 0.62 em."""
    em = 0.0
    for ch in text:
        cat = unicodedata.category(ch)
        if cat == "Mn" or ch in "‌‍":
            continue
        if cat == "Mc":
            em += 0.32
        elif "ऀ" <= ch <= "ॿ":
            em += 0.62
        elif ch == " ":
            em += 0.28
        elif ch.isupper() or ch.isdigit():
            em += 0.62
        else:
            em += 0.48
    return em * size


def wrap(text: str, size: float, width: float, max_lines: int | None = None) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if line and text_width(trial, size) > width:
            lines.append(line)
            line = word
        else:
            line = trial
    if line:
        lines.append(line)
    if max_lines and len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(" .,;:।") + " …"
    return lines


def _lines(
    lines: list[str],
    x: float,
    y: float,
    size: float,
    colour: str = INK,
    weight: int = 400,
    gap: float = 1.3,
    anchor: str = "start",
) -> tuple[str, float]:
    """SVG text for wrapped lines whose first baseline is at y; returns the next free y."""
    out = []
    for i, line in enumerate(lines):
        out.append(
            f'<text x="{x:.0f}" y="{y + i * size * gap:.0f}" font-size="{size}" '
            f'font-weight="{weight}" fill="{colour}" text-anchor="{anchor}">{escape(line)}</text>'
        )
    return "".join(out), y + max(len(lines) - 1, 0) * size * gap + size * (gap - 1) + size * 0.4


def svg(alert: Alert, text: AlertText) -> str:
    band_ink = INK if text.colour in DARK_TEXT_ON else PAPER
    body_w = W - 2 * MARGIN
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
        f'viewBox="0 0 {W} {H}" lang="{text.language}" font-family="{FONT}" role="img" '
        f'aria-label="{escape(text.headline, {chr(34): "&quot;"})}">',
        f"<title>{escape(text.headline)}</title>",
        f'<rect width="{W}" height="{H}" fill="{PAPER}"/>',
        f'<rect width="{W}" height="250" fill="{text.colour}"/>',
        f'<circle cx="150" cy="125" r="92" fill="{PAPER}"/>',
        icon(alert.hazard.value if alert.hazard.value in ICONS else "flood", 80, 55, 140),
    ]
    label, _ = _lines(wrap(text.level_label, 76, W - 300 - MARGIN, 1), 280, 120, 76, band_ink, 700)
    event, _ = _lines(wrap(text.event, 40, W - 300 - MARGIN, 1), 280, 185, 40, band_ink, 400)
    parts += [label, event]

    y = 320
    block, y = _lines(wrap(text.headline, 46, body_w, 3), MARGIN, y, 46, INK, 700, 1.25)
    parts.append(block)
    if text.until:
        block, y = _lines(wrap(text.until, 36, body_w, 2), MARGIN, y + 46, 36, INK, 700)
        parts.append(block)
    for note in text.notes:
        colour = NO if alert.is_test and note == text.notes[0] else MUTED
        block, y = _lines(wrap(note, 30, body_w, 2), MARGIN, y + 36, 30, colour, 600)
        parts.append(block)

    # Pictures with captions, in a row of tiles.
    if text.pictograms:
        n, gap = len(text.pictograms), 30
        tile = (body_w - gap * (n - 1)) / n
        top = y + 40
        for i, (pic, caption) in enumerate(zip(text.pictograms, text.captions, strict=True)):
            x = MARGIN + i * (tile + gap)
            parts.append(
                f'<rect x="{x:.0f}" y="{top:.0f}" width="{tile:.0f}" height="300" rx="24" '
                f'fill="{FOOT}"/>'
            )
            parts.append(icon(pic, x + tile / 2 - 80, top + 24, 160))
            block, _ = _lines(
                wrap(caption, 30, tile - 30, 2),
                x + tile / 2,
                top + 228,
                30,
                INK,
                600,
                1.2,
                "middle",
            )
            parts.append(block)
        y = top + 300

    # Instruction, as much as fits above the footer.
    foot_top = H - 170
    room = int((foot_top - (y + 50) - 20) // (34 * 1.3)) + 1
    if room > 0:
        block, y = _lines(wrap(text.instruction, 34, body_w, room), MARGIN, y + 56, 34, INK)
        parts.append(block)

    parts.append(f'<rect y="{foot_top}" width="{W}" height="170" fill="{FOOT}"/>')
    emergency, _ = _lines(wrap(text.footer[0], 32, body_w, 1), MARGIN, foot_top + 58, 32, INK, 700)
    official, _ = _lines(wrap(text.footer[1], 26, body_w, 2), MARGIN, foot_top + 104, 26, MUTED)
    parts += [emergency, official]

    if alert.is_test:
        parts.append(
            f'<text x="{W / 2:.0f}" y="{H / 2 + 120:.0f}" font-size="300" font-weight="800" '
            f'fill="{NO}" fill-opacity="0.09" text-anchor="middle" '
            f'transform="rotate(-30 {W / 2:.0f} {H / 2:.0f})">TEST</text>'
        )
    parts.append("</svg>")
    return "".join(parts)
