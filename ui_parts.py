"""
Gemeinsame Bausteine der Fenster: Umschalter (Segment), Schalter (Toggle), Balken (Meter), Symbolleiste (Rail),
Leiste unten (Strip), Ladeansicht (Skeleton) und Tooltip (add_tip). Alles auf Zeichenflächen, damit sich Marken und
Balken weich bewegen lassen; ohne Animation (motion) steht sofort der Endzustand da.
"""

import tkinter as tk
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageTk

import glow
import motion
from dark_scrollbar import DarkScrollbar, bind_wheel
from rounded_button import SUPERSAMPLE, shared_body
from window_style import (BG, EDGE, GOOD, HIGHLIGHT, INK, LINE, MUTED, PANEL, RADIUS, RADIUS_BIG, RAIL,
                          SIZE_SMALL, SIZE_TEXT, SIZE_TITLE, TEXT, TRACK, allow_typing, font, icon_font, no_activate,
                          place_in_work_area, shared_font, show_tip)

TIP_DELAY_MS = 250
IDLE, HOVER, PRESSED = range(3)  # Zustände einer anklickbaren Zeile
EDGE_PAD = 15  # Rand der Ansichten rechts (links gibt ihn das Deck-Fenster vor)


# ── Variablen beobachten ──
def watch(widget: tk.Misc, variable: tk.Variable, command: Callable[[], None]) -> None:
    """command() bei jeder Änderung, solange es das Fenster gibt. Ohne Lösen hielte Tcl es samt Ansicht für immer."""
    name = variable.trace_add("write", lambda *_: command())
    widget.bind("<Destroy>", lambda e: e.widget is widget and variable.trace_remove("write", name), add="+")


# ── Tooltip ──
def add_tip(widget: tk.Misc, text, scale: float = 1.0) -> None:
    """Tooltip nach kurzem Verweilen; text ist ein Text oder eine Funktion (leer = keiner)."""
    state = {"job": None, "tip": None}

    def hide(_event=None) -> None:
        if state["job"] is not None:
            widget.after_cancel(state["job"])
            state["job"] = None
        if state["tip"] is not None:
            state["tip"].destroy()
            state["tip"] = None

    def show() -> None:
        state["job"] = None
        content = text() if callable(text) else text
        if content and widget.winfo_viewable():
            state["tip"] = show_tip(widget, content, widget.winfo_rootx(),
                                    widget.winfo_rooty() + widget.winfo_height() + int(5 * scale), scale)

    def enter(_event) -> None:
        hide()
        state["job"] = widget.after(TIP_DELAY_MS, show)

    widget.bind("<Enter>", enter, add="+")
    for event in ("<Leave>", "<ButtonPress>", "<Unmap>", "<Destroy>"):
        widget.bind(event, hide, add="+")


def card_tip(master: tk.Misc, event, title: str, detail: str = "", scale: float = 1.0) -> tk.Toplevel:
    """Tooltip neben der Maus: Name kräftig, darunter die Einzelheiten. Der Aufrufer zerstört ihn beim Verlassen."""
    tip = tk.Toplevel(master, bg=TEXT)
    tip.overrideredirect(True)
    tip.attributes("-topmost", True)
    box = tk.Frame(tip, bg=TEXT, padx=int(9 * scale), pady=int(5 * scale))
    box.pack()
    for text, bold in ((title, True), (detail, False)):
        if text:
            tk.Label(box, text=text, fg=INK, bg=TEXT, font=font(SIZE_SMALL, scale, bold=bold), anchor="w", bd=0,
                     justify=tk.LEFT, wraplength=int(340 * scale)).pack(fill=tk.X)
    tip.update_idletasks()
    x, y = place_in_work_area(event.x_root + int(14 * scale), event.y_root + int(16 * scale), tip.winfo_reqwidth(),
                              tip.winfo_reqheight(), master)
    tip.geometry(f"+{x}+{y}")
    return tip


# ── Umschalter ──
class Segment(tk.Canvas):
    """Eine Möglichkeit aus mehreren: Rahmen um alle, die helle Marke gleitet zur gewählten, Striche trennen die
    übrigen. command(key) nach einem Klick (auch auf die schon gewählte nicht)."""

    def __init__(self, master: tk.Misc, options: Sequence[Tuple[object, str]], value, command: Callable[[object], None],
                 scale: float = 1.0, size: int = SIZE_SMALL, padx: int = 11, height: int = 28):
        self.s, self.command, self.value = scale, command, value
        self.tk_font = font(size, scale, bold=True)
        self.padx = int(padx * scale)
        self.bar_height = int(height * scale)
        super().__init__(master, bg=master.cget("bg"), highlightthickness=0, bd=0, height=self.bar_height,
                         cursor="hand2")
        self.labels: Dict[object, str] = {}
        self._tween = None
        self._hover = None
        self._mark = [0.0, 0.0]  # linke und rechte Kante der Marke
        self.bind("<Button-1>", lambda e: self.invoke(self._at(e.x)))
        self.bind("<Motion>", lambda e: self._set_hover(self._at(e.x)))
        self.bind("<Leave>", lambda e: self._set_hover(None))
        self.set_options(options)

    def set_background(self, color: str) -> None:
        """Farbe hinter den runden Ecken."""
        self.config(bg=color)
        self._draw()

    def set_options(self, options: Sequence[Tuple[object, str]]) -> None:
        """Beschriftungen neu setzen (z. B. mit Anzahl); die Auswahl bleibt."""
        self.labels = dict(options)
        measure = shared_font(self, self.tk_font).measure
        x, self._cells = 1, {}
        for key, label in self.labels.items():
            width = measure(label) + 2 * self.padx
            self._cells[key] = (x, x + width)
            x += width
        self.total = x + 1
        self.config(width=self.total)
        self._mark = [float(v) for v in self._cells.get(self.value, (0, 0))]
        self._draw()

    def set(self, value) -> None:
        """Auswahl setzen, ohne command aufzurufen."""
        if value == self.value or value not in self._cells:
            return
        self.value = value
        start, end = list(self._mark), self._cells[value]
        if self._tween is not None:
            self._tween.cancel()

        def step(q: float) -> None:
            # die Kante in Laufrichtung eilt voraus, die andere zieht nach
            lead, trail = min(1.0, q * 1.25), q * q
            right = end[0] >= start[0]
            self._mark = [start[0] + (end[0] - start[0]) * (trail if right else lead),
                          start[1] + (end[1] - start[1]) * (lead if right else trail)]
            self._draw()

        self._tween = motion.tween(self, motion.STANDARD, step)

    def invoke(self, value) -> None:
        if value is None or value == self.value or value not in self._cells:
            return
        self.set(value)
        self.command(value)

    def _at(self, x: int):
        return next((key for key, (left, right) in self._cells.items() if left <= x < right), None)

    def _set_hover(self, key) -> None:
        if key != self._hover:
            self._hover = key
            self._draw()

    def _draw(self) -> None:
        self.delete("all")
        height, s = self.bar_height, self.s
        self._images = [shared_body(self, self.total, height, RADIUS, RAIL, EDGE, self.cget("bg"))]
        self.create_image(0, 0, image=self._images[0], anchor="nw")
        left, right = (round(v) for v in self._mark)
        keys = list(self._cells)
        for key in keys[1:]:  # Trennstrich – nicht direkt neben der Marke, die trennt selbst
            x = self._cells[key][0]
            if not left - 2 <= x <= right + 2:
                self.create_line(x, int(7 * s), x, height - int(7 * s), fill=TRACK)
        if right - left > 4:
            pad = int(2 * s) + 1
            self._images.append(shared_body(self, right - left - 2, height - 2 * pad, RADIUS - 1, HIGHLIGHT, TEXT,
                                            RAIL))
            self.create_image(left + 1, pad, image=self._images[1], anchor="nw")
        for key, (x1, x2) in self._cells.items():
            self.create_text((x1 + x2) // 2, height // 2, text=self.labels[key], font=self.tk_font,
                             fill=TEXT if key in (self.value, self._hover) else MUTED)


# ── Schalter an/aus ──
def _render_toggle(width: int, height: int, pos: float, background: str) -> Image.Image:
    """Kleiner abgerundeter Schalter (0 = aus, grau … 1 = an, grün), 4-fach geglättet auf `background`."""
    s = SUPERSAMPLE
    image = Image.new("RGB", (width * s, height * s), background)
    draw = ImageDraw.Draw(image)
    track, border = motion.mix(HIGHLIGHT, GOOD, pos), motion.mix(EDGE, GOOD, pos)
    draw.rounded_rectangle([0, 0, width * s - 1, height * s - 1], radius=(height * s) // 2, fill=border)
    if track != border:
        draw.rounded_rectangle([s, s, width * s - 1 - s, height * s - 1 - s],
                               radius=max(0, (height * s) // 2 - s), fill=track)
    pad = max(2, round(height * 0.14))
    knob = height - 2 * pad
    x = round((pad + (width - 2 * pad - knob) * pos) * s)
    knob_color = motion.mix(MUTED, INK, pos)
    draw.rounded_rectangle([x, pad * s, x + knob * s - 1, (pad + knob) * s - 1],
                           radius=(knob * s) // 2, fill=knob_color)
    return image.resize((width, height), Image.LANCZOS)


class Toggle:
    """Schalter als Element einer Zeichenfläche (`item`, rechts mittig verankert): Knubbel gleitet, an = grün.
    set() ohne command, die Klicks gehören der Zeile darunter."""

    def __init__(self, canvas: tk.Canvas, on: bool, scale: float, background: str):
        self.canvas, self.on, self.background = canvas, bool(on), background
        self.w, self.h = toggle_size(scale)
        self.item = canvas.create_image(0, 0, anchor="e")
        self._images: Dict[tuple, ImageTk.PhotoImage] = {}
        self._pos = float(self.on)
        self._tween = None
        self._draw()

    def set(self, on: bool) -> None:
        if bool(on) == self.on:
            return
        self.on = bool(on)
        start, end = self._pos, float(self.on)
        if self._tween is not None:
            self._tween.cancel()

        def step(q: float) -> None:
            self._pos = start + (end - start) * q
            self._draw()

        self._tween = motion.tween(self.canvas, motion.STANDARD, step)

    def set_background(self, color: str) -> None:
        """Farbe hinter den runden Ecken."""
        self.background = color
        self._draw()

    def _draw(self) -> None:
        key = round(self._pos * 16) / 16, self.background  # wenige Stufen, jede ist ein Bild
        if key not in self._images:
            self._images[key] = ImageTk.PhotoImage(_render_toggle(self.w, self.h, *key), master=self.canvas)
        self.canvas.itemconfigure(self.item, image=self._images[key])


def toggle_size(scale: float) -> Tuple[int, int]:
    return int(28 * scale), int(16 * scale)


# ── Klick auf eine ganze Zeile ──
def clickable(widget: tk.Misc, command: Callable[[], None], show: Callable[[int], None]) -> None:
    """Reagiert schon beim Drücken – show(IDLE/HOVER/PRESSED) –, command() erst beim Loslassen über dem Element
    (daneben loslassen = abbrechen)."""
    down = False

    def press(_event) -> None:
        nonlocal down
        down = True
        show(PRESSED)

    def release(event) -> None:
        nonlocal down
        down = False
        inside = 0 <= event.x < widget.winfo_width() and 0 <= event.y < widget.winfo_height()
        show(HOVER if inside else IDLE)
        if inside:
            command()

    widget.bind("<Enter>", lambda _e: show(PRESSED if down else HOVER))
    widget.bind("<Leave>", lambda _e: show(IDLE))
    widget.bind("<ButtonPress-1>", press)
    widget.bind("<ButtonRelease-1>", release)


# ── Balken ──
class Meter(tk.Canvas):
    """Waagrechter Balken 0…1. Füllt seine Breite; set() lässt ihn von der bisherigen Länge aus wachsen."""

    def __init__(self, master: tk.Misc, color: str = TEXT, height: int = 7, width: int = 60, value: float = 0.0):
        super().__init__(master, width=width, height=height, bg=TRACK, highlightthickness=0, bd=0)
        self.value = self._shown = value
        self.tint = ""          # leuchtende Paletten: Balken mit Farbübergang in dieser Farbe
        self._light = None
        self._tween = None
        self._bar = self.create_rectangle(0, 0, 0, height, fill=color, width=0)
        self.bind("<Configure>", lambda e: self._draw())

    def set(self, value: float, color: Optional[str] = None, delay: int = 0) -> None:
        self.value = min(1.0, max(0.0, value))
        if color is not None:
            self.itemconfigure(self._bar, fill=color)
        start, end = self._shown, self.value
        if self._tween is not None:
            self._tween.cancel()

        def step(q: float) -> None:
            self._shown = start + (end - start) * q
            self._draw()

        self._tween = motion.tween(self, motion.SLOW, step, delay=delay)

    def _draw(self) -> None:
        width = max(self.winfo_width(), 1)
        # Alles über 0 bleibt als schmaler Strich sichtbar
        filled = max(2, round(width * self._shown)) if self._shown > 0.001 else 0
        self.coords(self._bar, 0, 0, filled, self.winfo_reqheight())
        self.delete("light")
        if glow.ON and self.tint:  # das helle Ende sitzt immer an der Spitze, links schneidet der Rand ab
            self._light = ImageTk.PhotoImage(glow.ramp((width, self.winfo_reqheight()), self.tint, TRACK), master=self)
            self.create_image(filled, 0, image=self._light, anchor="ne", tags="light")


# ── Symbolleiste links ──
class RailItem:
    def __init__(self, rail: "Rail", name: str, glyph: str, command: Callable[[], None]):
        self.rail, self.name, self.glyph, self.command = rail, name, glyph, command
        self.y = 0

    @property
    def active(self) -> bool:
        return self.rail.current == self.name

    def invoke(self) -> None:
        self.command()


class Rail(tk.Canvas):
    """Symbole untereinander; die Marke gleitet zum offenen Punkt. Verweilt die Maus, klappt die Leiste mit den Namen
    auf. Sie stehen in einem eigenen Fenster rechts daneben: Im selben müsste Windows die Ansicht darunter bei jedem
    Bild neu zeichnen, das ruckelt. None in `items` = Trennlinie zwischen zwei Gruppen; der letzte Punkt sitzt
    unten. Der Aufrufer platziert mit place(x=0, y=0, relheight=1)."""

    WIDTH, WIDE = 52, 158
    CELL, TILE = 41, 36
    OPEN_DELAY_MS = 40  # nur gegen Flackern, wenn die Maus bloß darüber hinwegzieht

    def __init__(self, master: tk.Misc, items: Sequence[Optional[Tuple[str, str, Callable[[], None]]]],
                 scale: float = 1.0):
        self.s = scale
        self.closed_width, self.open_width = int(self.WIDTH * scale), int(self.WIDE * scale)
        self._split = int(6 * scale) + int(self.TILE * scale)  # gleich hinter den Symbolen beginnt das Fenster der Namen
        super().__init__(master, width=self.closed_width, bg=RAIL, highlightthickness=0, bd=0, cursor="hand2")
        self.items: Dict[str, RailItem] = {}
        self._lines: List[int] = []
        self.current: Optional[str] = None
        self._mark: Optional[List[float]] = None  # Ober- und Unterkante der Marke
        self._hover: Optional[str] = None
        self._tween = self._width_tween = self._accent_tween = None
        self._open_job = None
        self._height = 0
        self._fly: Optional[tk.Toplevel] = None     # Fenster mit den Namen, entsteht beim ersten Aufklappen
        self._names: Optional[tk.Canvas] = None     # … und seine Zeichenfläche
        self._target = 0.0
        self._open = 0.0  # 0 = nur Symbole, 1 = ganz aufgeklappt
        self._images: Dict[str, object] = {}  # Tk-Bilder festhalten, sonst räumt Python sie weg
        self._active_fill, self._accent = motion.mix(PANEL, HIGHLIGHT, 0.55), TEXT
        self._hover_fill = motion.mix(RAIL, PANEL, 0.55)
        self._hover_fg = motion.mix(MUTED, TEXT, 0.65)
        self._idle_icon = motion.mix(RAIL, MUTED, 0.85)
        self._seam = motion.mix(RAIL, LINE, 0.5)
        self._bottom_line = motion.mix(RAIL, LINE, 0.7)
        y = int(14 * scale)
        for item in items:
            if item is None:
                self._lines.append(y + int(4 * scale))
                y += int(13 * scale)
                continue
            entry = RailItem(self, *item)
            entry.y = y
            self.items[entry.name] = entry
            y += int(self.CELL * scale)
        self._last = entry.name
        self.min_height = y
        self.bind("<Configure>", self._on_configure)
        self.bind("<Button-1>", self._on_click)
        self.bind("<Motion>", lambda e: self._set_hover(self._at(e.y)))
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)

    def set_accent(self, colors: Tuple[str, str]) -> None:
        """Marke in der Farbe des Decks: (hell für den Strich, dunkel für die Fläche); blendet über."""
        if colors == (self._accent, self._active_fill):
            return
        start = self._accent, self._active_fill
        if self._accent_tween is not None:
            self._accent_tween.cancel()

        def step(q: float) -> None:
            self._accent, self._active_fill = (motion.mix(a, b, q) for a, b in zip(start, colors))
            self._draw_mark()
            if self._open:  # zugeklappt sind die Namen nicht zu sehen
                self._place_names()
        self._accent_tween = motion.tween(self, motion.SLOW, step)

    def select(self, name: Optional[str]) -> None:
        if name == self.current:
            return
        self.current = name
        if self._tween is not None:
            self._tween.cancel()
        if name is None:
            self._mark = None
            self._draw()
            return
        top = self.items[name].y
        end = (top, top + int(self.TILE * self.s))
        start = self._mark or list(end)

        def step(q: float) -> None:
            lead, trail = min(1.0, q * 1.3), q * q
            down = end[0] >= start[0]
            self._mark = [start[0] + (end[0] - start[0]) * (trail if down else lead),
                          start[1] + (end[1] - start[1]) * (lead if down else trail)]
            self._draw_mark()

        self._mark = list(start)
        self._draw()  # Beschriftungen einmal, danach bewegt sich nur die Marke
        self._tween = motion.tween(self, motion.STANDARD + 60, step)

    def _on_configure(self, event) -> None:
        if event.height == self._height:
            return
        if self._open:
            self.fold()
        self._height = event.height
        last = self.items[self._last]
        bottom = max(self.min_height - int(self.CELL * self.s), event.height - int((self.TILE + 14) * self.s))
        if bottom != last.y:
            last.y = bottom
            if self.current == self._last:
                self._mark = [bottom, bottom + int(self.TILE * self.s)]
        self._draw()

    def _at(self, y: int) -> Optional[str]:
        return next((n for n, item in self.items.items() if item.y <= y < item.y + int(self.TILE * self.s)), None)

    def _on_click(self, event) -> None:
        name = self._at(event.y)
        if name is not None:
            self._collapse()
            self.items[name].invoke()

    def _set_hover(self, name: Optional[str]) -> None:
        if name != self._hover:
            self._hover = name
            self._draw_hover()
            self._style_items()
            self._place_names()
            if name is not None and self._target == 0.0:  # nach einem Klick zu, die Maus wandert weiter: wieder auf
                self._on_enter()

    def _on_enter(self, _event=None) -> None:
        self._cancel_open()
        self._open_job = self.after(self.OPEN_DELAY_MS, lambda: self._unfold(1.0))

    def _on_leave(self, event) -> None:
        if event is not None and self._open:  # nur zwischen Symbolen und Namen hin und her?
            x = event.x + (self._split if event.widget is self._names else 0)
            if 0 <= x < self._current_width() and 1 <= event.y < self._height - 1:  # Rahmen zählt als draußen
                return
        self._set_hover(None)
        self._collapse()

    def _cancel_open(self) -> None:
        if self._open_job is not None:
            self.after_cancel(self._open_job)
            self._open_job = None

    def _collapse(self) -> None:
        self._cancel_open()
        self._unfold(0.0)

    def fold(self) -> None:
        """Sofort zu, z. B. weil das Deck-Fenster verschwindet oder sich bewegt."""
        self._cancel_open()
        if self._width_tween is not None:
            self._width_tween.cancel()
        self._target = 0.0
        if self._open:
            self._set_open(0.0)

    def _build_fly(self) -> None:
        self._fly = win = tk.Toplevel(self, bg=RAIL, cursor="hand2")
        win.withdraw()
        win.overrideredirect(True)
        win.wm_attributes("-topmost", True)
        no_activate(win)
        self._names = names = tk.Canvas(win, bg=RAIL, highlightthickness=0, bd=0,
                                        width=self.open_width - self._split)
        names.place(x=0, y=-1, relheight=1, height=2)  # das Fenster lässt oben und unten den Rahmen frei
        names.bind("<Button-1>", self._on_click)
        names.bind("<Motion>", lambda e: self._set_hover(self._at(e.y)))
        names.bind("<Enter>", self._on_enter)
        names.bind("<Leave>", self._on_leave)
        self._draw()

    def _unfold(self, target: float) -> None:
        """Auf- (1) oder zuklappen (0): Das Fenster mit den Namen wird breiter, sonst bewegt sich nichts."""
        self._open_job = None
        if target == self._target:
            return
        if self._fly is None:
            self._build_fly()
        self._target, start = target, self._open
        if self._width_tween is not None:
            self._width_tween.cancel()
        self._width_tween = motion.tween(self, motion.QUICK + 60 if target else motion.QUICK,
                                         lambda q: self._set_open(start + (target - start) * q))

    def _set_open(self, value: float) -> None:
        was, self._open = self._open, value
        if bool(was) != bool(value):  # Flächen und Linien reichen aufgeklappt gleich über die volle Breite
            self._draw_hover()
            self._draw_mark()
            self._draw_lines()
            self._draw_edge()
        self._place_names()
        if not value:
            self._fly.withdraw()
            return
        width = self._current_width() - self._split
        self._names.coords("edge", width - 1, 0, width - 1, self._height)
        self._fly.geometry(f"{width}x{max(1, self._height - 2)}+{self.winfo_rootx() + self._split}"
                           f"+{self.winfo_rooty() + 1}")
        if self._fly.state() == "withdrawn":
            self._fly.deiconify()
            self._fly.lift()

    def _current_width(self) -> int:
        return round(self.closed_width + (self.open_width - self.closed_width) * self._open)

    def _full_width(self) -> int:
        return self.open_width if self._open else self.closed_width

    def _pill_width(self) -> int:
        return max(int(self.TILE * self.s), self._full_width() - 2 * int(6 * self.s))

    def _layers(self) -> List[Tuple[tk.Canvas, int]]:
        """Flächen und Linien laufen über beide Zeichenflächen: (Fläche, Verschiebung)."""
        return [(self, 0)] + ([(self._names, -self._split)] if self._names is not None else [])

    def _show_image(self, tag: str, image, x: int = 0, y: int = 0) -> None:
        for canvas, shift in self._layers():
            if image is None:
                canvas.itemconfigure(tag, state=tk.HIDDEN)
            else:
                canvas.itemconfigure(tag, image=image, state=tk.NORMAL)
                canvas.coords(tag, x + shift, y)

    def _style_items(self) -> None:
        for number, name in enumerate(self.items):
            if name == self.current:
                icon_color = TEXT
            elif name == self._hover:
                icon_color = self._hover_fg
            else:
                icon_color = self._idle_icon
            self.itemconfigure(f"icon{number}", fill=icon_color)

    def _place_names(self) -> None:
        if self._names is None:
            return
        s = self.s
        tile = int(self.TILE * s)
        for number, (name, item) in enumerate(self.items.items()):
            shown = min(1.0, max(0.0, self._open * 1.5 - number * 0.5 / len(self.items)))
            if name == self.current:
                color, ground = TEXT, self._active_fill
            elif name == self._hover:
                color, ground = self._hover_fg, self._hover_fill
            else:
                color, ground = MUTED, RAIL
            self._names.coords(f"name{number}", int(49 * s) - self._split - round(6 * s * (1 - shown)),
                               item.y + tile // 2)
            # zugeklappt ganz weg: In Hintergrundfarbe stünde der Name sonst dunkel auf der Marke
            self._names.itemconfigure(f"name{number}", fill=motion.mix(ground, color, shown),
                                      state=tk.NORMAL if shown else tk.HIDDEN)

    def _draw(self) -> None:
        s = self.s
        tile = int(self.TILE * s)
        icon_x = self.closed_width // 2
        for canvas, _shift in self._layers():
            canvas.delete("all")
            for tag in ("hover", "mark", "mark_bar"):
                canvas.create_image(0, 0, anchor="nw", state=tk.HIDDEN, tags=tag)
        for number, (name, item) in enumerate(self.items.items()):
            middle = item.y + tile // 2
            self.create_text(icon_x, middle, text=item.glyph, fill=self._idle_icon, font=icon_font(SIZE_TITLE, s),
                             tags=f"icon{number}")
            if self._names is not None:
                self._names.create_text(0, 0, text=name, anchor="w", tags=f"name{number}",
                                        font=font(SIZE_TEXT, s, bold=(name == self.current)))
        if self._names is not None:
            self._names.create_line(0, 0, 0, 0, fill=LINE, tags="edge")
        self._draw_hover()
        self._draw_mark()
        self._draw_lines()
        self._style_items()
        self._place_names()
        self._draw_edge()

    def _draw_hover(self) -> None:
        if not self.find_withtag("hover"):
            return
        if self._hover is None or self._hover == self.current:
            self._show_image("hover", None)
            return
        s = self.s
        side = int(6 * s)
        tile = int(self.TILE * s)
        self._images["hover"] = shared_body(self, self._pill_width(), tile, RADIUS_BIG, self._hover_fill,
                                            self._hover_fill, RAIL)
        self._show_image("hover", self._images["hover"], side, self.items[self._hover].y)

    def _draw_mark(self) -> None:
        if not self.find_withtag("mark"):
            return
        if self._mark is None:
            self._show_image("mark", None)
            self._show_image("mark_bar", None)
            return
        s = self.s
        side = int(6 * s)
        top, bottom = self._mark
        height = max(4, round(bottom - top))
        if glow.ON:
            self._images["mark"] = ImageTk.PhotoImage(
                glow.tile((self._pill_width(), height), RADIUS_BIG, self._accent, RAIL), master=self)
        else:
            self._images["mark"] = shared_body(self, self._pill_width(), height, RADIUS_BIG, self._active_fill,
                                               self._active_fill, RAIL)
        self._show_image("mark", self._images["mark"], side, round(top))
        bar_w = max(3, round(3 * s))
        bar_h = min(int(18 * s), max(4, height - int(12 * s)))
        self._images["mark_bar"] = shared_body(self, bar_w, bar_h, 2, self._accent, self._accent, self._active_fill)
        self._show_image("mark_bar", self._images["mark_bar"], side + 1, round((top + bottom - bar_h) / 2))

    def _draw_lines(self) -> None:
        s = self.s
        inset = int(12 * s)
        x2 = max(inset + 1, self._full_width() - inset)
        lines = [(y, LINE) for y in self._lines]
        if len(self.items) > 1:
            last_y = self.items[self._last].y
            tile = int(self.TILE * s)
            prev_end = max(item.y + tile for name, item in self.items.items() if name != self._last)
            if last_y - prev_end >= int(14 * s):
                lines.append((last_y - int(9 * s), self._bottom_line))
        for canvas, shift in self._layers():
            canvas.delete("divider")
            for y, color in lines:
                canvas.create_line(inset + shift, y, x2 + shift, y, fill=color, tags="divider")

    def _draw_edge(self) -> None:
        """Feiner Rand im Ruhezustand; aufgeklappt sitzt die Kante rechts am Fenster mit den Namen."""
        self.delete("edge")
        if not self._open:
            x = self.closed_width - 1
            self.create_line(x, 0, x, max(self._height, self.winfo_height()), fill=self._seam, tags="edge")


# ── Eingabefeld ──
class Field(tk.Frame):
    """Eingabefeld mit Rand, Innenabstand, Hinweistext (solange leer) und optional einem Symbol rechts."""

    def __init__(self, master: tk.Misc, variable: tk.StringVar, hint: str = "", scale: float = 1.0, glyph: str = "",
                 bg: str = RAIL):
        super().__init__(master, bg=bg, highlightthickness=1, highlightbackground=EDGE, highlightcolor=TEXT)
        self.variable = variable
        self.entry = tk.Entry(self, textvariable=variable, bg=bg, fg=TEXT, insertbackground=TEXT, relief=tk.FLAT,
                              font=font(SIZE_TEXT, scale), width=8, bd=0, highlightthickness=0)
        if glyph:
            tk.Label(self, text=glyph, fg=MUTED, bg=bg, font=icon_font(SIZE_TEXT, scale)).pack(
                side=tk.RIGHT, padx=int(8 * scale))
        self.entry.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=int(9 * scale), pady=int(5 * scale))
        self.hint = tk.Label(self.entry, text=hint, fg=MUTED, bg=bg, font=font(SIZE_TEXT, scale), padx=0, bd=0,
                             cursor="xterm")
        self.hint.bind("<Button-1>", lambda e: self.entry.event_generate("<Button-1>"))
        allow_typing(self.entry)
        self.entry.bind("<FocusIn>", lambda e: self.config(highlightbackground=TEXT), add="+")
        self.entry.bind("<FocusOut>", lambda e: self.config(highlightbackground=EDGE), add="+")
        watch(self, variable, self._show_hint)
        self._show_hint()

    def _show_hint(self) -> None:
        if not self.hint.winfo_exists():
            return
        if self.variable.get():
            self.hint.place_forget()
        else:
            self.hint.place(x=0, rely=0.5, anchor="w")


# ── Scrollbarer Bereich ──
class ScrollFrame(tk.Frame):
    """Scrollbarer Inhalt in `inner`. Der Inhalt endet 15 px vor dem rechten Fensterrand, in diesem Streifen liegt die
    Scrollleiste – so stehen die rechten Kanten aller Ansichten übereinander (siehe EDGE_PAD). inner=False: Der Aufrufer
    zeichnet selbst auf `canvas`."""

    def __init__(self, master: tk.Misc, scale: float = 1.0, inner: bool = True):
        super().__init__(master, bg=BG)
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0, bd=0)
        self.bar = DarkScrollbar(self, command=self.canvas.yview, bg=BG, scale=scale)
        self.canvas.config(yscrollcommand=self.bar.set)
        self.bar.pack(side=tk.RIGHT, fill=tk.Y, padx=(int(4 * scale), int(3 * scale)))
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.expected_width = self._expected_width(scale)
        bind_wheel(self.canvas)
        if not inner:
            return
        self.inner = tk.Frame(self.canvas, bg=BG)
        self.inner.bind("<Configure>", lambda e: self.canvas.config(scrollregion=(0, 0, e.width, e.height)))
        window = self.canvas.create_window(0, 0, window=self.inner, anchor="nw", width=self.expected_width)
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(window, width=e.width))

    def _expected_width(self, scale: float) -> int:
        """Breite, die der Inhalt gleich bekommt (0 = unbekannt): Sonst zeichnet jede Zeile zweimal, erst schmal."""
        parent = self.master
        while parent is not None and parent.winfo_width() <= 1:
            parent = parent.master
        bar = self.bar.winfo_reqwidth() + int(4 * scale) + int(3 * scale)
        return max(0, parent.winfo_width() - bar) if parent is not None else 0


# ── Leiste unten ──
class Strip(tk.Canvas):
    """Dunkle, abgerundete Fläche am Fuß der Ansicht. content() liefert einen leeren Rahmen für neuen Inhalt; der
    alte verschwindet und der neue gleitet ein Stück herein."""

    def __init__(self, master: tk.Misc, scale: float = 1.0, height: int = 122):
        self.s, self.pad = scale, int(12 * scale)
        super().__init__(master, bg=master.cget("bg"), height=int(height * scale), highlightthickness=0, bd=0)
        self.inner: Optional[tk.Frame] = None
        self._window = None
        self._slide = None
        self.bind("<Configure>", self._draw)

    def content(self, slide: bool = True) -> tk.Frame:
        if self._slide is not None:
            self._slide.cancel()
            self._slide = None
        if self.inner is not None:
            self.delete(self._window)
            self.inner.destroy()
        self.inner = tk.Frame(self, bg=RAIL)
        self._window = self.create_window(self.pad, self.pad, window=self.inner, anchor="nw")
        self._size()
        if slide:
            offset, window = int(12 * self.s), self._window
            self._slide = motion.tween(self, motion.STANDARD,
                                       lambda q: self.coords(window, self.pad + round(offset * (1 - q)), self.pad))
        return self.inner

    def _size(self) -> None:
        if self._window is not None and self.winfo_width() > 1:
            self.itemconfigure(self._window, width=self.winfo_width() - 2 * self.pad,
                               height=self.winfo_height() - 2 * self.pad)

    def _draw(self, event) -> None:
        self.delete("back")
        self._image = shared_body(self, event.width, event.height, RADIUS_BIG, RAIL, RAIL, self.cget("bg"))
        self.create_image(0, 0, image=self._image, anchor="nw", tags="back")
        self.tag_lower("back")
        self._size()


# ── Ladeansicht ──
class Skeleton(tk.Canvas):
    """Graue Platzhalter in der Form des kommenden Inhalts, solange er aus dem Internet lädt: kind "rows" (Listen mit
    Kartenbildern) oder "grid" (Kartenraster). Pulsiert langsam und nur, solange sie zu sehen ist; stop()
    entfernt sie."""

    PULSE_MS = 1100

    def __init__(self, master: tk.Misc, kind: str = "rows", scale: float = 1.0):
        super().__init__(master, bg=BG, highlightthickness=0, bd=0)
        self.kind, self.s = kind, scale
        self._up = False
        self._tween = None
        self.bind("<Configure>", self._draw)
        self._pulse()

    def _box(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self.create_rectangle(x1, y1, x2, y2, fill=PANEL, width=0, tags="part")

    def _draw(self, event) -> None:
        self.delete("all")
        s, width = self.s, event.width
        if self.kind == "grid":
            w, h, columns = int(61 * s), int(89 * s), 7
            gap = (width - columns * w) / (columns - 1)
            for i in range(columns * (event.height // int(133 * s) + 1)):
                x, y = (i % columns) * (w + gap), int(30 * s) + (i // columns) * int(133 * s)
                self._box(x, y, x + w, y + h)
            return
        for i in range(event.height // int(71 * s) + 1):
            y = i * int(71 * s) + int(8 * s)
            left = int(92 * s)
            room = width - left - int(60 * s)
            for x in (0, int(41 * s)):
                self._box(x, y, x + int(38 * s), y + int(55 * s))
            self._box(left, y + int(12 * s), left + room * (.62, .48, .70, .55)[i % 4], y + int(23 * s))
            self._box(left, y + int(32 * s), left + room * (.80, .66, .74, .88)[i % 4], y + int(42 * s))
            self._box(width - int(46 * s), y + int(20 * s), width, y + int(34 * s))

    def _pulse(self) -> None:
        if not motion.enabled():
            return
        self._up = not self._up
        start, end = (PANEL, HIGHLIGHT) if self._up else (HIGHLIGHT, PANEL)
        self._tween = motion.tween(self, self.PULSE_MS,
                                   lambda q: self.itemconfigure("part", fill=motion.mix(start, end, q)), self._pulse)

    def stop(self) -> None:
        if self._tween is not None:
            self._tween.cancel()
        if self.winfo_exists():
            self.destroy()


def divider(master: tk.Misc) -> tk.Frame:
    return tk.Frame(master, bg=LINE, height=1)
