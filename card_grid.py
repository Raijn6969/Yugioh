"""
Kartenraster der Ansichten (Staples, Matchup, Side, Ash-Prio, Combos): Kartenbilder in Abschnitten, darunter je nach
Ansicht ein Balken, ein Schild und eine Zeile. Die Spalten verteilen sich auf die ganze Breite.

Alles wird auf eine einzige Zeichenfläche (Canvas) gemalt statt aus vielen kleinen Widgets gebaut – das ist rund
zwanzigmal schneller (30 Karten: ~5 ms statt ~90 ms). Unter der Maus hebt sich die Karte ein Stück; on_enter/on_leave
(für den Tooltip) und on_click meldet das Raster je Karte einmal.
"""

import tkinter as tk
from typing import Callable, Dict, List, NamedTuple, Optional, Tuple

import motion
from card_list import clip_lines
from dark_scrollbar import DarkScrollbar, bind_wheel
from rounded_button import shared_body
from window_style import (HIGHLIGHT, INK, MUTED, PANEL, RADIUS, RADIUS_BIG, SIZE_SMALL, SIZE_TEXT, TEXT, TRACK,
                          font, shared_font)

LIFT = 4           # so weit hebt sich eine Karte unter der Maus
LINE = 17          # Höhe eines Schilds bzw. einer Zeile
BAR = 5
ROW_GAP = 9
PER_FRAME = 4      # so viele Karten zeichnet ein Bild beim animierten Erscheinen
DEFAULT_WIDTH = 460  # solange die Fläche noch nicht zu sehen ist


class Tile(NamedTuple):
    name: str
    passcode: Optional[str]
    badge: Optional[Tuple[str, str]] = None         # (Text, Füllung); None = keins
    bar: Optional[Tuple[float, str]] = None         # (Anteil 0…1, Farbe)
    left: str = ""                                  # Zeile unter der Karte: links …
    right: str = ""                                 # … und rechts
    left_color: str = MUTED
    right_color: str = MUTED
    faded: bool = False                             # Schild und Zeile gedämpft (zu wenige Daten)
    marked: bool = False                            # gewählt: helle Fläche hinter der Karte
    on_enter: Optional[Callable] = None
    on_leave: Optional[Callable] = None
    on_click: Optional[Callable] = None
    on_right_click: Optional[Callable] = None


class CardGrid:
    def __init__(self, parent: tk.Misc, photos, scale: float, columns: int, scrollable: bool = True):
        self.photos, self.s, self.columns = photos, scale, columns
        self.scrollable = scrollable
        self.strong, self.small = font(SIZE_SMALL, scale, bold=True), font(SIZE_SMALL, scale)
        self._measure = shared_font(parent, self.small).measure
        self.title_font = font(SIZE_TEXT, scale, bold=True)
        self.frame = frame = tk.Frame(parent, bg=parent.cget("bg"))
        frame.pack(fill=tk.BOTH, expand=scrollable)
        self.bg = parent.cget("bg")
        self.canvas = tk.Canvas(frame, bg=self.bg, highlightthickness=0, bd=0, height=1)
        if scrollable:  # ohne: der Aufrufer scrollt selbst, die Fläche wird so hoch wie ihr Inhalt
            bar = DarkScrollbar(frame, command=self.canvas.yview, bg=self.bg, scale=scale)
            self.canvas.config(yscrollcommand=bar.set)
            bar.pack(side=tk.RIGHT, fill=tk.Y, padx=(int(4 * scale), int(3 * scale)))
            bind_wheel(self.canvas)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.canvas.bind("<Configure>", self._on_configure)
        self.canvas.bind("<Motion>", lambda e: self.hover(self._at(e), e))
        self.canvas.bind("<Leave>", lambda e: self.hover(None, e))
        self.canvas.bind("<Button-1>", lambda e: self._click(self._at(e), "on_click"))
        self.canvas.bind("<Button-3>", lambda e: self._click(self._at(e), "on_right_click"))
        self._tweens: Dict[object, motion.Tween] = {}
        self._width = self.height = 0
        self._waiting = False                  # Inhalt da, aber noch keine Breite: <Configure> zeichnet
        self.clear()

    # ── Inhalt ──
    def clear(self) -> None:
        self._sections: List[tuple] = []       # (Titel, Hinweis, [Tile])
        self.tiles: List[Tile] = []
        self._message: Optional[tuple] = None
        self._hovered: Optional[int] = None
        self._draw()
        self.canvas.yview_moveto(0)

    def section(self, title: str, hint: str = "") -> None:
        self._sections.append((title, hint, []))

    def card(self, name: str, passcode: Optional[str], **parts) -> None:
        """Eine Karte (ohne Bild: Name auf einer kartengroßen Fläche); parts siehe Tile."""
        if not self._sections:
            self.section("")
        tile = Tile(name, passcode, **parts)
        self._sections[-1][2].append(tile)
        self.tiles.append(tile)

    def message(self, text: str, color: str) -> None:
        self._message = text, color

    def finish(self, animate: bool = False) -> None:
        """Alles eingetragen: zeichnen. animate: die Balken wachsen auf ihren Wert; die Karten kommen auf mehrere Bilder
        verteilt, alle auf einmal hielten laufende Bewegungen an."""
        animate = animate and motion.enabled()
        self._draw(0.0 if animate else 1.0, spread=animate)
        if animate:
            self._tweens["bars"] = motion.tween(self.canvas, motion.SLOW, self._set_bars)

    def update(self, index: int, **parts) -> None:
        """Eine Karte ändern (Schild, Zeile, Markierung) und neu zeichnen; Scrollstand und Mausziel bleiben."""
        old = self.tiles[index]
        new = self.tiles[index] = old._replace(**parts)
        for _title, _hint, tiles in self._sections:
            for i, tile in enumerate(tiles):
                if tile is old:
                    tiles[i] = new
        self._draw()

    # ── Zeichnen ──
    def _on_configure(self, event) -> None:
        if event.width != self._width:
            self._draw(spread=self._waiting and motion.running(self.canvas))

    def _draw(self, bars: float = 1.0, now: bool = False, spread: bool = False) -> None:
        for tween in self._tweens.values():
            tween.cancel()
        self._tweens.clear()
        c, s = self.canvas, self.s
        c.delete("all")
        self._images: List[object] = []
        self._boxes: List[tuple] = []          # je Karte: (x1, y1, x2, y2)
        self._bars: List[tuple] = []           # (Element, x, y, Breite, Anteil)
        self._bar_lengths = {}
        self._share = bars                     # so weit sind die Balken gewachsen
        self._todo: List[tuple] = []           # noch nicht gezeichnete Karten
        self._lift: Dict[int, float] = {}
        self._width = c.winfo_width()
        self._waiting = self._width <= 1 and not now
        if self._waiting:
            return
        width = self._width if self._width > 1 else int(DEFAULT_WIDTH * s)
        w, h = self.photos.size
        gap = (width - self.columns * w) / max(1, self.columns - 1)
        y = 0
        for number, (title, hint, tiles) in enumerate(self._sections):
            if title:
                y += int(12 * s)
                item = c.create_text(0, y, text=title, fill=TEXT, font=self.title_font, anchor="nw")
                if hint:
                    c.create_text(c.bbox(item)[2] + int(7 * s), y + int(1 * s), text=hint, fill=MUTED,
                                  font=self.small, anchor="nw")
                y += int(23 * s)
            y += int(LIFT * s)
            extra = max((self._extra_height(t) for t in tiles), default=0)
            row = h + extra + int(ROW_GAP * s)
            for i, tile in enumerate(tiles):
                self._todo.append((tile, round(i % self.columns * (w + gap)), y + i // self.columns * row, h + extra))
            y += -(-len(tiles) // self.columns) * row
        if self._message is not None:
            y += int(22 * s)
            item = c.create_text(width // 2, y, text=self._message[0], fill=self._message[1], width=width,
                                 font=font(SIZE_TEXT, s), anchor="n", justify=tk.CENTER)
            y = c.bbox(item)[3] + int(10 * s)
        self.height = y
        c.config(scrollregion=(0, 0, width, y))
        if not self.scrollable:
            c.config(height=max(1, y))
        self._draw_tiles(PER_FRAME if spread else len(self._todo))
        if self._hovered is not None and self._hovered < len(self.tiles):
            self._set_lift(self._hovered, 1.0)

    def _draw_tiles(self, count: int) -> None:
        for spot in self._todo[:count]:
            self._tile(*spot, self._share)
        del self._todo[:count]
        if self._todo:
            self._tweens["tiles"] = motion.Frame(self.canvas, lambda: self._draw_tiles(count))

    def _extra_height(self, tile: Tile) -> int:
        s = self.s
        return ((int((BAR + 4) * s) if tile.bar else 0) + (int((LINE + 4) * s) if tile.badge else 0)
                + (int((LINE + 2) * s) if tile.left or tile.right else 0))

    def _tile(self, tile: Tile, x: int, y: int, height: int, bars: float) -> None:
        c, s, index = self.canvas, self.s, len(self._boxes)
        w, h = self.photos.size
        self._boxes.append((x, y, x + w, y + height))
        art = f"art{index}"
        if tile.marked:
            pad = int(3 * s)
            self._images.append(shared_body(c, w + 2 * pad, height + 2 * pad, RADIUS_BIG, HIGHLIGHT, HIGHLIGHT,
                                            self.bg))
            c.create_image(x - pad, y - pad, image=self._images[-1], anchor="nw")
        photo = self.photos.get(tile.passcode)
        if photo is not None:
            c.create_image(x, y, image=photo, anchor="nw", tags=(art,))
        else:
            c.create_rectangle(x, y, x + w, y + h, fill=PANEL, width=0, tags=(art,))
            name = clip_lines(tile.name, w - int(4 * s), max(2, h // int(16 * s) - 1), self._measure)
            c.create_text(x + w // 2, y + h // 2, text=name, fill=TEXT, font=self.small, justify=tk.CENTER, tags=(art,))
        y += h
        if tile.bar:
            y += int(4 * s)
            share, color = tile.bar
            c.create_rectangle(x, y, x + w, y + int(BAR * s), fill=TRACK, width=0)
            item = c.create_rectangle(x, y, x, y, fill=color, width=0)
            self._bars.append((item, x, y, w, share))
            self._set_bar(self._bars[-1], bars)
            y += int(BAR * s)
            y = self._line(tile, x, y)  # die Zahl steht direkt unter ihrem Balken
        if tile.badge:
            y += int(4 * s)
            text, fill = tile.badge
            self._images.append(shared_body(c, w, int(LINE * s), RADIUS, fill, fill,
                                            HIGHLIGHT if tile.marked else self.bg))
            c.create_image(x, y, image=self._images[-1], anchor="nw")
            c.create_text(x + w // 2, y + int(LINE * s) // 2, text=text, font=self.strong,
                          fill=MUTED if tile.faded else TEXT if fill in (PANEL, HIGHLIGHT, TRACK) else INK)
            y += int(LINE * s)
        if not tile.bar:
            self._line(tile, x, y)

    def _line(self, tile: Tile, x: int, y: int) -> int:
        """Zeile unter der Karte; Returns: ihre Unterkante."""
        if not (tile.left or tile.right):
            return y
        c, s = self.canvas, self.s
        for text, color, at, anchor in ((tile.left, tile.left_color, x, "nw"),
                                        (tile.right, tile.right_color, x + self.photos.size[0], "ne")):
            if text:
                c.create_text(at, y + int(2 * s), text=text, fill=color, anchor=anchor,
                              font=self.strong if color != MUTED else self.small)
        return y + int((LINE + 2) * s)

    def _set_bar(self, bar: tuple, q: float) -> None:
        item, x, y, width, share = bar
        filled = round(width * min(1.0, share) * q)
        length = max(2, filled) if share > 0 else 0
        if self._bar_lengths.get(item) != length:
            self._bar_lengths[item] = length
            self.canvas.coords(item, x, y, x + length, y + int(BAR * self.s))

    def _set_bars(self, q: float) -> None:
        self._share = q
        for bar in self._bars:
            self._set_bar(bar, q)

    # ── Maus ──
    def _at(self, event) -> Optional[int]:
        x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        return next((i for i, (x1, y1, x2, y2) in enumerate(self._boxes) if x1 <= x <= x2 and y1 - LIFT <= y <= y2),
                    None)

    def hover(self, index: Optional[int], event=None) -> None:
        """Maus über Karte `index` (None = über keiner): anheben und den Tooltip melden."""
        if index == self._hovered:
            return
        old, self._hovered = self._hovered, index
        if old is not None:
            self._animate_lift(old, 0.0)
            if self.tiles[old].on_leave is not None:
                self.tiles[old].on_leave(event)
        tile = self.tiles[index] if index is not None else None
        if tile is not None:
            self._animate_lift(index, 1.0)
            if tile.on_enter is not None:
                tile.on_enter(event)
        self.canvas.config(cursor="hand2" if tile is not None and tile.on_click else "")

    def _animate_lift(self, index: int, end: float) -> None:
        if index in self._tweens:
            self._tweens[index].cancel()
        start = self._lift.get(index, 0.0)
        self._tweens[index] = motion.tween(self.canvas, motion.QUICK,
                                           lambda q: self._set_lift(index, start + (end - start) * q))

    def _set_lift(self, index: int, value: float) -> None:
        before, after = (round(LIFT * self.s * v) for v in (self._lift.get(index, 0.0), value))
        self._lift[index] = value
        if before != after:
            self.canvas.move(f"art{index}", 0, before - after)

    def _click(self, index: Optional[int], action: str) -> None:
        if index is not None:
            self.click(index, action)

    def click(self, index: int, action: str = "on_click") -> None:
        callback = getattr(self.tiles[index], action)
        if callback is not None:
            callback()

    # ── Für Tests / Prüfung ──
    def texts(self) -> List[str]:
        if self._waiting:
            self._draw(now=True)
        return [self.canvas.itemcget(item, "text") for item in self.canvas.find_all()
                if self.canvas.type(item) == "text"]
