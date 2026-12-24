"""
Leuchten der Farbpaletten (window_style.COLORS): heller Kern → kräftige Farbe → tiefer Ton → Hintergrund. „Glut“ nimmt
die Farbe des Decks, die übrigen haben eine eigene (OWN). In der Palette „Standard“ (ON = False) zeichnen alle Stellen
wie bisher. Gerechnet wird mit numpy; ein leichtes Rauschen verhindert sichtbare Stufen.
"""

import colorsys
from functools import lru_cache
from typing import List, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from window_style import COLORS

ON = COLORS != "standard"
OWN = {"plasma": ("#ff6fa8", "#4a0222"), "olymp": ("#ffd84a", "#3a2350"), "aether": ("#5ce1e6", "#06325c"),
       "blutmond": ("#ff6a7f", "#5a0a22")}.get(COLORS)  # (hell, dunkel) statt der Deckfarbe
OWN_STEPS = {"plasma": ((56, 4, 28), (138, 1, 58), (255, 0, 104), (255, 138, 184)),
             "olymp": ((44, 16, 74), (112, 52, 78), (240, 166, 10), (255, 232, 130)),
             "aether": ((4, 30, 66), (0, 80, 157), (0, 168, 255), (140, 236, 242)),
             "blutmond": ((62, 6, 24), (150, 10, 46), (255, 62, 70), (255, 178, 84))}.get(COLORS)
AT = (0, .22, .48, .8, 1)                # Stärke des Leuchtens, zu der die fünf Farben gehören
SMOOTH = 3                               # Vergrößerung für glatte Rundungen
Spot = Tuple[float, float, float, float, float]  # Mitte x/y, Ausdehnung x/y, Stärke


def _rgb(color: str) -> tuple:
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def steps(hot: str, ground: str) -> List[tuple]:
    """Die fünf Farben vom Hintergrund bis zum Kern; außen rückt der Farbton ein wenig weiter."""
    if OWN:
        return [_rgb(ground), *OWN_STEPS]
    hue, _, strength = colorsys.rgb_to_hls(*(v / 255 for v in _rgb(hot)))
    share = 1 if strength > .2 else .15  # graue Decks glimmen grau
    return [_rgb(ground)] + [tuple(v * 255 for v in colorsys.hls_to_rgb((hue + shift) % 1, light, full * share))
                             for shift, light, full in ((-.035, .13, .8), (-.02, .25, .88), (0, .47, .92), (.02, .70, 1))]


def _tone(field: np.ndarray, hot: str, ground: str) -> Image.Image:
    """Stärke 0…1 je Pixel → Farbe."""
    colors, noise = steps(hot, ground), np.random.default_rng(1).uniform(-.9, .9, field.shape)
    channels = [np.interp(field, AT, [c[i] for c in colors]) + noise for i in range(3)]
    return Image.fromarray(np.clip(np.stack(channels, -1), 0, 255).astype("uint8"), "RGB")


def _rounded(size: Tuple[int, int], radius: float, inset: int = 0) -> Image.Image:
    k, (w, h) = SMOOTH, size
    mask = Image.new("L", (w * k, h * k))
    ImageDraw.Draw(mask).rounded_rectangle([inset * k, inset * k, (w - inset) * k - 1, (h - inset) * k - 1],
                                           (radius - inset) * k, fill=255)
    return mask.resize(size, Image.LANCZOS)


@lru_cache(maxsize=48)
def spots(size: Tuple[int, int], hot: str, ground: str, places: Tuple[Spot, ...]) -> Image.Image:
    """Fläche mit weichen Lichtern. Das Ergebnis ist geteilt: vor dem Bemalen kopieren."""
    y, x = np.mgrid[0:size[1], 0:size[0]].astype(float)
    field = sum(power * np.exp(-(((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2) ** .62)
                for cx, cy, rx, ry, power in places)
    return _tone(field, hot, ground)


@lru_cache(maxsize=16)
def ramp(size: Tuple[int, int], hot: str, ground: str) -> Image.Image:
    """Balken, der nach rechts heller wird."""
    return _tone(np.tile(np.linspace(.42, .92, size[0]), (size[1], 1)), hot, ground)


@lru_cache(maxsize=64)
def tile(size: Tuple[int, int], radius: int, hot: str, ground: str) -> Image.Image:
    """Feld der Symbolleiste: Licht von links."""
    w, h = size
    face = spots(size, hot, ground, ((0, h / 2, w * .55, h * .7, .62), (w * .3, h / 2, w * .9, h * .9, .22)))
    image = Image.new("RGB", size, ground)
    image.paste(face, (0, 0), _rounded(size, radius))
    return image


@lru_cache(maxsize=16)
def card(size: Tuple[int, int], radius: int, fill: str, border: str, ground: str, hot: str) -> Image.Image:
    """Umrandete Fläche, deren linke Seite samt Rand glimmt."""
    w, h = size
    x = np.tile(np.arange(w) / w, (h, 1))
    image = Image.new("RGB", size, ground)
    edge = Image.new("RGB", size, border)
    edge.paste(_tone(.30 + .62 * np.exp(-(x / .22) ** 1.2), hot, border), (0, 0),
               Image.fromarray((255 * np.exp(-(x / .40) ** 1.6)).astype("uint8")))
    image.paste(edge, (0, 0), _rounded(size, radius))
    image.paste(_tone(.36 * np.exp(-(x / .13) ** 1.1), hot, fill), (0, 0), _rounded(size, radius, 1))
    return image


def chart(size: Tuple[int, int], line: Sequence[float], bottom: float, hot: str, ground: str) -> Image.Image:
    """Leuchtende Linie (x, y, x, y, …); die Fläche darunter läuft bis `bottom` aus."""
    k, (w, h) = SMOOTH, size
    points = [(line[i] * k, line[i + 1] * k) for i in range(0, len(line), 2)]
    top = min(line[1::2])
    fade = np.clip(1 - (np.arange(h) - top) / max(1, bottom - top), 0, 1)[:, None]
    area, stroke = Image.new("L", (w * k, h * k)), Image.new("L", (w * k, h * k))
    ImageDraw.Draw(area).polygon([(points[0][0], bottom * k), *points, (points[-1][0], bottom * k)], fill=255)
    ImageDraw.Draw(stroke).line(points, fill=255, width=2 * k, joint="curve")
    stroke = stroke.resize(size, Image.LANCZOS)
    image = Image.new("RGB", size, ground)
    image.paste(_tone(np.tile((.62 * fade) ** 1.25, (1, w)), hot, ground), (0, 0), area.resize(size, Image.LANCZOS))
    strong, light = (tuple(int(v) for v in color) for color in steps(hot, ground)[3:])
    image.paste(strong, (0, 0, w, h), stroke.filter(ImageFilter.GaussianBlur(5)).point(lambda v: min(255, v * 2)))
    image.paste(light, (0, 0, w, h), stroke)
    return image
