"""
Folienglanz wie auf einer Secret Rare für das gewählte Deck: frames() rechnet alle Lichtstände im Voraus (Hintergrund),
Shine zeigt sie. Das Licht läuft einmal über das Bild, folgt dann der Maus und ruht sonst außerhalb.
"""

import colorsys
import tkinter as tk
from typing import Callable, List

import numpy as np
from PIL import Image

import motion

COUNT = 36                    # Lichtstände; der erste und der letzte sehen gleich aus (Licht außerhalb = Ruhe)
START, SPAN = -.4, 1.8        # Weg des Lichts; 0…1 liegt im Bild (links oben … rechts unten)
LEAN = .6                     # so schräg liegt das Lichtband
REST = .34                    # Schimmer ohne Licht
SWEEP_MS, FOLLOW_MS = 900, 140
_RAINBOW = np.array([colorsys.hls_to_rgb(i / 256, .54, 1) for i in range(256)], np.float32)


def frames(picture: Image.Image, scale: float, finish: Callable[[Image.Image], Image.Image]) -> List[Image.Image]:
    """Alle Lichtstände von `picture`; finish(Bild) setzt jedes an seinen Platz (Maske, Durchsichtigkeit)."""
    p = np.asarray(picture.convert("RGB"), np.float32) / 255
    height, width = p.shape[:2]
    y, x = np.ogrid[:height, :width]
    along = ((x + y * LEAN) / (width + height * LEAN)).astype(np.float32)
    light = p @ np.array([.3, .59, .11], np.float32)
    grid = max(2, round(2 * scale))                                    # feines Prägemuster
    texture = (.22 + light) * np.where((x // grid + y // grid) % 2, .78, 1).astype(np.float32)
    hue = ((along * 3.1 + light * .3) * 256).astype(np.int32) % 256
    place = (along * 1023).astype(np.int32)
    steps = np.linspace(0, 1, 1024, dtype=np.float32)
    stars = _stars(light, along, scale)
    result = []
    for i in range(COUNT - 1):
        at = START + SPAN * i / (COUNT - 1)
        beam = np.exp(-((steps - at) / .20) ** 2)[place]
        color = np.roll(_RAINBOW, round(2 * 256 * i / (COUNT - 1)), axis=0)[hue]  # zwei volle Umläufe: Ende = Anfang
        shine = color * ((REST + .62 * beam) * texture)[..., None]
        ground = p * (.96 - .26 * beam)[..., None]                     # dunkler, damit die Farben tragen
        out = np.minimum(1, ground / (1 - np.minimum(.8, shine * .72))) * .62 + (1 - (1 - ground) * (1 - shine)) * .38
        out += (np.exp(-((steps - at) / .022) ** 2)[place] * (.147 + .273 * light))[..., None]
        for rows, columns, star, where in stars:
            out[rows, columns] += star * float(np.exp(-((where - at) / .10) ** 2))
        result.append(finish(Image.fromarray((np.clip(out, 0, 1) * 255).astype(np.uint8))))
    return result + result[:1]


def _stars(light: np.ndarray, along: np.ndarray, scale: float) -> list:
    """Bis zu zwölf Funkelsterne auf den hellsten Stellen: (Zeilen, Spalten, Bild, Ort im Lichtweg)."""
    bright = np.argwhere(light > np.quantile(light, .95))
    picks = np.random.default_rng(5).choice(len(bright), min(12, len(bright)), False) if len(bright) else ()
    reach, stars = round(14 * scale), []
    for cy, cx in bright[picks] if len(picks) else ():
        rows = slice(max(0, cy - reach), min(light.shape[0], cy + reach + 1))
        columns = slice(max(0, cx - reach), min(light.shape[1], cx + reach + 1))
        dy = np.abs(np.arange(rows.start, rows.stop) - cy)[:, None] / scale
        dx = np.abs(np.arange(columns.start, columns.stop) - cx)[None, :] / scale
        star = 1.2 * (np.exp(-dx / 3.2 - dy / .5) + np.exp(-dy / 3.2 - dx / .5))
        stars.append((rows, columns, star[..., None].astype(np.float32), along[cy, cx]))
    return stars


class Shine:
    """Licht auf fertigen Bildern: show(Bild) läuft nur, wenn sich etwas ändert. Startet mit einem Durchlauf."""

    def __init__(self, widget: tk.Misc, plain: Image.Image, pictures: List[Image.Image],
                 show: Callable[[Image.Image], None]):
        self.widget, self.plain, self.pictures, self.show = widget, plain, pictures, show
        self.at = 0.0                 # 0…1 auf dem Weg des Lichts; beide Enden = Ruhe
        self.image = plain
        self._resting = True
        self._last = None
        self._move = motion.tween(widget, SWEEP_MS, self._sweep)

    def _sweep(self, q: float) -> None:
        even = 1 - (1 - q) ** (1 / 3)  # tween bremst ab, das Licht nicht
        self._set(even, min(1.0, even * 4))

    def _set(self, at: float, strength: float = 1.0) -> None:
        self.at = at
        state = round(at * (COUNT - 1)), round(strength * 8) / 8
        if state != self._last:
            self._last = state
            picture = self.pictures[state[0]]
            self.image = picture if state[1] == 1 else Image.blend(self.plain, picture, state[1])
            self.show(self.image)

    def follow(self, x: int, y: int) -> None:
        """Maus im Bild (Pixel ab der linken oberen Ecke); links daneben ruht das Licht."""
        if x < 0:
            self.rest()
        elif motion.enabled():
            width, height = self.pictures[0].size
            target = ((x + y * LEAN) / (width + height * LEAN) - START) / SPAN
            if self._resting and not self._move.active:
                self.at = round(target)  # vom näheren Ende hereinkommen
            self._resting = False
            self._go(target, FOLLOW_MS)

    def rest(self) -> None:
        if not self._resting:
            self._resting = True
            self._go(float(round(self.at)), motion.SLOW)

    def _go(self, target: float, ms: int) -> None:
        self._move.cancel()
        start = self.at
        self._move = motion.tween(self.widget, ms, lambda q: self._set(start + (target - start) * q))

    def stop(self) -> None:
        self._move.cancel()
