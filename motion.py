"""
Kleine Bewegungen der Oberfläche (Knöpfe, Marken, Balken, Karten): tween() ruft step(0…1) alle paar Millisekunden auf.

Bewegt wird nur als Antwort auf eine Bedienung oder solange wirklich etwas lädt – nie dauerhaft im Hintergrund, damit
das Spiel seine Rechenzeit behält. Option "Animation" aus (set_enabled(False)) → sofort der Endzustand.
"""

import sys
import time
import tkinter as tk
from functools import lru_cache
from typing import Callable, Optional
from weakref import WeakSet

RATE_KEY = "ANIMATION_HZ"
RATES = ("auto", "60", "90", "120", "144")
_rate = "auto"

if sys.platform == "win32":
    import ctypes
    import win32api
    _timer = ctypes.WinDLL("winmm")
else:
    _timer = None


def set_rate(value) -> str:
    """Zielwert für alle Fenster. Auto folgt dem Bildschirm bis höchstens 120 Hz."""
    global _rate
    _rate = str(value) if str(value) in RATES else "auto"
    return _rate


def _auto_hz(widget):
    if sys.platform == "win32":
        try:
            monitor = win32api.MonitorFromWindow(widget.winfo_id(), 2)
            device = win32api.GetMonitorInfo(monitor)["Device"]
            hz = win32api.EnumDisplaySettings(device, -1).DisplayFrequency
            if hz > 1:
                return min(120, hz)
        except (win32api.error, tk.TclError):
            pass
    return 120


QUICK, STANDARD, SLOW = 120, 200, 320  # ms: Knopf/Hover, Marken und Ansichten, Balken und Karten

_enabled = True
_clocks = WeakSet()


def set_enabled(on: bool) -> None:
    global _enabled
    was_enabled = _enabled
    _enabled = bool(on)
    if was_enabled and not _enabled:
        # Auch verzögerte Bewegungen abschließen. Replays behalten ihren eigenen Ablauf.
        for clock in list(_clocks):
            for move in list(clock.running):
                if move.active and isinstance(move, Tween):
                    clock.advance(move, time.perf_counter())


def enabled() -> bool:
    return _enabled


def ease_out(q: float) -> float:
    return 1 - (1 - q) ** 3


@lru_cache(maxsize=256)
def _rgb(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def mix(start: str, end: str, q: float) -> str:
    """Farbe zwischen zwei '#rrggbb' (q = 0…1)."""
    a, b = _rgb(start), _rgb(end)
    return "#" + "".join(f"{round(x + (y - x) * q):02x}" for x, y in zip(a, b))


class _Clock:
    """Ein Timer pro Tk-Instanz. Alle Bewegungen eines Bildes sehen dieselbe Zeit."""

    def __init__(self, root):
        self.root = root
        self.running = {}
        self.job = None
        self.ticking = self.precise = False
        self.auto = 120
        self.refresh_at = 0
        root.bind("<Destroy>", self._destroy, add="+")
        _clocks.add(self)

    def _destroy(self, event):
        if event.widget is self.root:
            _clocks.discard(self)
            for tween in list(self.running):
                tween.cancel()
            self.stop()

    def add(self, tween):
        self.running[tween] = None
        if self.job is None and not self.ticking:
            now = time.perf_counter()
            if _timer and not self.precise:
                self.precise = _timer.timeBeginPeriod(1) == 0
            self.due = now + .001
            self.job = self.root.after(1, self.tick)

    def stop(self):
        if self.precise:
            _timer.timeEndPeriod(1)
            self.precise = False
        if self.job is not None:
            self.root.after_cancel(self.job)
            self.job = None

    def advance(self, tween, now):
        try:
            if tween.widget.winfo_exists():
                tween._frame(now)
            else:
                tween.cancel()
        except tk.TclError:
            tween.cancel()
        except Exception:
            tween.cancel()
            self.root.report_callback_exception(*sys.exc_info())

    def tick(self):
        self.job = None
        self.ticking = True
        now = time.perf_counter()
        try:
            for tween in list(self.running):
                if tween.active and now >= tween.start:
                    self.advance(tween, now)
        finally:
            self.ticking = False
            if self.running:
                if _rate == "auto" and now >= self.refresh_at:
                    self.auto = _auto_hz(next(iter(self.running)).widget)
                    self.refresh_at = now + 1
                hz = self.auto if _rate == "auto" else int(_rate)
                period = 1 / hz
                # Kleine Timerabweichungen ausgleichen. Nach einer längeren Pause
                # ab dem tatsächlichen Bildbeginn takten, sonst folgt ein 1-ms-Bild.
                base = now if now - self.due > period / 4 else self.due
                finished = time.perf_counter()
                # Tk zeichnet die Canvas erst nach den Schritten im Leerlauf.
                self.due = max(base + period, finished + period / 5)
                self.job = self.root.after(max(1, round((self.due - finished) * 1000)), self.tick)
            else:
                self.stop()


class Frame:
    """Einmaliger Aufruf im nächsten Bild, auch für die eigenständige Replay-Wiedergabe."""

    def __init__(self, widget, callback, delay=0):
        self.widget, self.callback = widget, callback
        self.active = True
        root = widget._root()
        if "_motion_clock" not in root.__dict__:
            root._motion_clock = _Clock(root)
        self.clock = root._motion_clock
        self.start = time.perf_counter() + delay / 1000
        self.clock.add(self)

    def _frame(self, now):
        self.cancel()
        self.callback()

    def cancel(self):
        if self.active:
            self.active = False
            del self.clock.running[self]
            if not self.clock.running and not self.clock.ticking:
                self.clock.stop()


class Tween(Frame):
    def __init__(self, widget: tk.Misc, ms: int, step: Callable[[float], None],
                 done: Optional[Callable[[], None]] = None, delay: int = 0):
        self.ms, self.step, self.done = ms, step, done
        if _enabled and ms > 0:
            super().__init__(widget, None, delay)
        else:
            self.active = False
            self._finish()

    def _frame(self, now):
        q = (now - self.start) * 1000 / self.ms
        if q >= 1 or not _enabled:
            self._finish()
        else:
            self.step(ease_out(q))

    def _finish(self):
        self.cancel()
        try:
            self.step(1.0)
            if self.done is not None:
                self.done()
        except tk.TclError:
            pass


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
