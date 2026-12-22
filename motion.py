"""
Kleine Bewegungen der Oberfläche (Knöpfe, Marken, Balken, Karten): tween() ruft step(0…1) alle paar Millisekunden auf.

Bewegt wird nur als Antwort auf eine Bedienung oder solange wirklich etwas lädt – nie dauerhaft im Hintergrund, damit
das Spiel seine Rechenzeit behält. Option "Animation" aus (set_enabled(False)) → sofort der Endzustand.
"""

import time
import tkinter as tk
from typing import Callable, Optional

FRAME_MS = 15
QUICK, STANDARD, SLOW = 120, 200, 320  # ms: Knopf/Hover, Marken und Ansichten, Balken und Karten

_enabled = True


def set_enabled(on: bool) -> None:
    global _enabled
    _enabled = bool(on)


def enabled() -> bool:
    return _enabled


def ease_out(q: float) -> float:
    return 1 - (1 - q) ** 3


def mix(start: str, end: str, q: float) -> str:
    """Farbe zwischen zwei '#rrggbb' (q = 0…1)."""
    a, b = (tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) for c in (start, end))
    return "#" + "".join(f"{round(x + (y - x) * q):02x}" for x, y in zip(a, b))


def _running(root: tk.Misc) -> set:
    """Laufende Bewegungen dieses Hauptfensters; schließt es, werden sie abgebrochen (sonst meldet Tk Fehler)."""
    if "_tweens" not in root.__dict__:
        root._tweens = set()

        def stop(event) -> None:
            if event.widget is root:
                for tween in list(root._tweens):
                    tween.cancel()
        root.bind("<Destroy>", stop, add="+")
    return root._tweens


class Tween:
    """Läuft über das Hauptfenster (nicht über das Widget): Wird das Widget währenddessen zerstört, endet sie still."""

    def __init__(self, widget: tk.Misc, ms: int, step: Callable[[float], None],
                 done: Optional[Callable[[], None]] = None, delay: int = 0):
        self.widget, self.ms, self.step, self.done = widget, ms, step, done
        self.root = widget._root()
        self.start = time.monotonic() + delay / 1000
        self.job = None
        self.active = True
        if _enabled and ms > 0:
            _running(self.root).add(self)
            self.job = self.root.after(max(1, delay), self._frame)
        else:
            self._finish()

    def _stop(self) -> None:
        self.active = False
        _running(self.root).discard(self)

    def _frame(self) -> None:
        self.job = None
        if not self.active:
            return
        q = (time.monotonic() - self.start) * 1000 / self.ms
        if q >= 1 or not _enabled:
            self._finish()
            return
        try:
            if not self.widget.winfo_exists():
                self._stop()
                return
            self.step(ease_out(max(0.0, q)))
        except tk.TclError:  # Widget oder Canvas-Element ist weg
            self._stop()
            return
        self.job = self.root.after(FRAME_MS, self._frame)

    def _finish(self) -> None:
        self._stop()
        try:
            self.step(1.0)
            if self.done is not None:
                self.done()
        except tk.TclError:
            pass

    def cancel(self) -> None:
        """Anhalten, ohne den Endzustand zu setzen (die nächste Bewegung übernimmt)."""
        self._stop()
        if self.job is not None:
            try:
                self.root.after_cancel(self.job)
            except tk.TclError:
                pass
            self.job = None


def tween(widget: tk.Misc, ms: int, step: Callable[[float], None], done: Optional[Callable[[], None]] = None,
          delay: int = 0) -> Tween:
    return Tween(widget, ms, step, done, delay)


def count_to(label: tk.Label, start: float, end: float, text: Callable[[float], str], ms: int = SLOW) -> Tween:
    """Zahl in einem Label von start nach end zählen lassen; eine noch laufende Zählung im selben Label endet."""
    running = label.__dict__.get("_count")
    if running is not None:
        running.cancel()
    label._count = tween(label, ms, lambda q: label.config(text=text(start + (end - start) * q)))
    return label._count
