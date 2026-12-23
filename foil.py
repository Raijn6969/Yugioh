"""
Folienglanz wie auf einer Secret Rare für das gewählte Deck: Frames rechnet alle Lichtstände im Hintergrund, Shine zeigt
sie, sobald der erste fertig ist. Das Licht läuft einmal über das Bild, folgt dann der Maus und ruht sonst außerhalb.
"""

import colorsys
import threading
import tkinter as tk
from typing import Callable, List, Optional

import numpy as np
from PIL import Image

import motion

COUNT = 73                    # Lichtstände; der erste und der letzte sehen gleich aus (Licht außerhalb = Ruhe)
WORKERS = 2                   # Threads: so sind die Bilder auch in 4K schneller fertig, als das Licht läuft
START, SPAN = -.4, 1.8        # Weg des Lichts; 0…1 liegt im Bild (links oben … rechts unten)
LEAN = .6                     # so schräg liegt das Lichtband
REST = .34                    # Schimmer ohne Licht
POWER = .6                    # Anteil des Glanzes am Bild; 1 war dem Nutzer zu grell
TURNS = 3                     # so oft wechseln die Farben auf dem Weg des Lichts durch (ganze Zahl: Ende = Anfang)
SWEEP_MS, FOLLOW_MS, REST_MS = 240, 35, 110
_STEPS = np.linspace(0, 1, 1024, dtype=np.float32)
_RAINBOW = np.array([colorsys.hls_to_rgb(i / 256, .54, 1) for i in range(256)], np.float32)


class Frames:
    """Alle Lichtstände von `picture`; finish(Bild) setzt jedes an seinen Platz (Maske). Fertig ist beim Anlegen nur der
    erste, der Rest kommt nebenher: erst jeder zweite (so viele zeigt der Durchlauf bei 144 Hz), dann die dazwischen.
    Ohne Animation bleibt es beim ersten."""

    def __init__(self, picture: Image.Image, scale: float, finish: Callable[[Image.Image], Image.Image]):
        p = np.asarray(picture.convert("RGB"), np.float32) / 255
        height, width = p.shape[:2]
        y, x = np.ogrid[:height, :width]
        along = ((x + y * LEAN) / (width + height * LEAN)).astype(np.float32)
        light = p @ np.array([.3, .59, .11], np.float32)
        grid = max(2, round(2 * scale))                                # feines Prägemuster
        self._p, self._light, self._finish, self.size = p, light, finish, picture.size
        self._texture = (.22 + light) * np.where((x // grid + y // grid) % 2, .78, 1).astype(np.float32)
        self._hue = ((along * 3.1 + light * .3) * 256).astype(np.int32) % 256
        self._place = (along * 1023).astype(np.int32)
        self._stars = _stars(light, along, scale)
        self._ready: List[Optional[Image.Image]] = [None] * COUNT
        self._ready[0] = self._ready[-1] = self._make(0)
        self._todo = iter([*range(2, COUNT - 1, 2), *range(1, COUNT - 1, 2)])
        self._lock, self._stopped = threading.Lock(), False
        self.workers: List[threading.Thread] = []
        self.start()

    def start(self) -> None:
        """Die übrigen Lichtstände rechnen lassen, falls sie jemand sehen kann."""
        if motion.enabled() and not self.workers:
            self.workers = [threading.Thread(target=self._work, daemon=True, name="foil") for _ in range(WORKERS)]
            for worker in self.workers:
                worker.start()

    def _work(self) -> None:
        while not self._stopped:
            with self._lock:
                i = next(self._todo, None)
            if i is None:
                return
            self._ready[i] = self._make(i)

    def stop(self) -> None:
        self._stopped = True

    def nearest(self, index: int) -> int:
        """Der fertige Lichtstand, der `index` am nächsten kommt."""
        return min((i for i, done in enumerate(self._ready) if done is not None), key=lambda i: abs(i - index))

    def __getitem__(self, index: int) -> Image.Image:
        return self._ready[index]

    def _make(self, i: int) -> Image.Image:
        at, p, light = START + SPAN * i / (COUNT - 1), self._p, self._light
        beam = np.exp(-((_STEPS - at) / .20) ** 2)[self._place]
        color = np.roll(_RAINBOW, round(TURNS * 256 * i / (COUNT - 1)), axis=0)[self._hue]
        shine = color * ((REST + .62 * beam) * self._texture)[..., None]
        ground = p * (.96 - .26 * beam)[..., None]                     # dunkler, damit die Farben tragen
        out = np.minimum(1, ground / (1 - np.minimum(.8, shine * .72))) * .62 + (1 - (1 - ground) * (1 - shine)) * .38
        out += (np.exp(-((_STEPS - at) / .022) ** 2)[self._place] * (.147 + .273 * light))[..., None]
        for rows, columns, star, where in self._stars:
            out[rows, columns] += star * float(np.exp(-((where - at) / .10) ** 2))
        out = p + (np.clip(out, 0, 1) - p) * POWER
        return self._finish(Image.fromarray((out * 255).astype(np.uint8)))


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

    def __init__(self, widget: tk.Misc, plain: Image.Image, pictures: Frames,
                 show: Callable[[Image.Image], None], delay: int = 0):
        self.widget, self.plain, self.pictures, self.show = widget, plain, pictures, show
        self.at = 0.0                 # 0…1 auf dem Weg des Lichts; beide Enden = Ruhe
        self.image = plain
        self._resting = True
        self._target = 0.0            # Maus, auf dem Weg des Lichts
        self._goal: Optional[float] = None  # dorthin, sobald der Durchlauf fertig ist
        self._sweeping = True
        self._last = None
        self._move = motion.tween(widget, SWEEP_MS, self._sweep, self._after_sweep, delay)

    def _sweep(self, q: float) -> None:
        even = 1 - (1 - q) ** (1 / 3)  # tween bremst ab, das Licht nicht
        self._set(even, min(1.0, even * 4))

    def _after_sweep(self) -> None:
        self._sweeping = False
        if self._goal is not None:
            self._follow(self._goal)

    def _set(self, at: float, strength: float = 1.0) -> None:
        self.at = at
        place = at * (COUNT - 1)
        low, high = self.pictures.nearest(int(place)), self.pictures.nearest(min(int(place) + 1, COUNT - 1))
        between = round(min(1.0, max(0.0, (place - low) / (high - low))), 1) if high > low else 0.0
        if (low, high, between, strength) != self._last:  # Zwischenstand mischen: Das Licht folgt jedem Pixel der Maus
            self._last = low, high, between, strength
            picture = Image.blend(self.pictures[low], self.pictures[high], between) if between else self.pictures[low]
            self.image = picture if strength == 1 else Image.blend(self.plain, picture, strength)
            self.show(self.image)

    def follow(self, x: int, y: int) -> None:
        """Maus im Bild (Pixel ab der linken oberen Ecke); links daneben ruht das Licht."""
        if x < 0:
            self.rest()
        elif motion.enabled():
            self.pictures.start()  # war die Animation beim Rechnen aus
            width, height = self.pictures.size
            target = ((x + y * LEAN) / (width + height * LEAN) - START) / SPAN
            if self._sweeping:
                self._goal = target
            else:
                self._follow(target)

    def _follow(self, target: float) -> None:
        self._target = target
        if self._resting:
            if not self._move.active:
                self.at = round(target)  # vom näheren Ende hereinkommen
            self._resting = False
            self._go(lambda: self._target, FOLLOW_MS)
        elif not self._move.active:      # sonst läuft das Licht noch herein und nimmt das neue Ziel mit
            self._set(target)

    def rest(self) -> None:
        self._goal = None
        if not self._resting:
            self._resting = True
            end = float(round(self.at))
            self._go(lambda: end, REST_MS)

    def _go(self, target: Callable[[], float], ms: int) -> None:
        self._move.cancel()
        start = self.at
        self._move = motion.tween(self.widget, ms, lambda q: self._set(start + (target() - start) * q))

    def stop(self) -> None:
        self._move.cancel()
        self.pictures.stop()
