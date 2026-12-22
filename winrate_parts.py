"""
Bausteine der Winrate-Ansicht und des Rückblicks: die große Zahl (Hero), die letzten Ergebnisse als Kästchen
(ResultRow), vier Balken (RateBars), der Verlauf (TrendChart) und eine Tabelle (Table). Alles auf Zeichenflächen.
"""

import tkinter as tk
from typing import Callable, List, NamedTuple, Optional, Sequence, Tuple

import motion
from card_list import clip_lines
from card_stats import MatchEntry, WinStats
from history_panel import FEW_MATCHES, when
from match_history import DRAW, WIN
from rounded_button import shared_body
from ui_parts import Meter, card_tip
from window_style import (BAD, BG, GOOD, INK, LINE, MUTED, PANEL, RADIUS, SIZE_HUGE, SIZE_SMALL, SIZE_TEXT, SIZE_TITLE,
                          TEXT, WARN, font, shared_font)

RESULTS = 18        # so viele Kästchen in der Reihe der letzten Ergebnisse


def rate_text(wins: int, matches: int) -> str:
    return f"{wins / matches * 100:.0f} %" if matches else "–"


def matches_text(count: int) -> str:
    return f"{count} Match" if count == 1 else f"{count} Matches"


def few_text(matches: int) -> str:
    """Tooltip zu einer gedämpften Winrate ("" = genug Matches)."""
    return f"Erst {matches} von {FEW_MATCHES} Matches: nur eine grobe Richtung" if 0 < matches < FEW_MATCHES else ""


def result_name(result: int) -> str:
    return "Sieg" if result == WIN else "Remis" if result == DRAW else "Niederlage"


def result_mark(result: int) -> Tuple[str, str]:
    """Kästchen zum Ergebnis: Buchstabe und Farbe."""
    return ("S", GOOD) if result == WIN else ("R", WARN) if result == DRAW else ("N", BAD)


class Hero(tk.Frame):
    """Die eine große Zahl mit zwei Zeilen daneben."""

    def __init__(self, master: tk.Misc, scale: float):
        super().__init__(master, bg=BG)
        self.value = tk.Label(self, text="–", fg=TEXT, bg=BG, font=font(SIZE_HUGE, scale, bold=True), padx=0, pady=0,
                              bd=0)
        self.value.pack(side=tk.LEFT, padx=(0, int(14 * scale)))
        text = tk.Frame(self, bg=BG)
        text.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.line = tk.Label(text, text="", fg=TEXT, bg=BG, font=font(SIZE_TITLE, scale, bold=True), anchor="w",
                             padx=0, bd=0)
        self.line.pack(fill=tk.X)
        self.note = tk.Label(text, text="", fg=MUTED, bg=BG, font=font(SIZE_SMALL, scale), anchor="w", padx=0, bd=0)
        self.note.pack(fill=tk.X)
        self._shown = 0.0

    def show(self, wins: int, matches: int, line: str, note: str) -> None:
        self.line.config(text=line)
        self.note.config(text=note)
        if not matches:
            self.value.config(fg=MUTED)
            motion.count_to(self.value, 0, 0, lambda v: "–", 0)
            self._shown = 0.0
            return
        self.value.config(fg=TEXT if matches >= FEW_MATCHES else MUTED)
        target = wins / matches * 100
        motion.count_to(self.value, self._shown, target, lambda v: f"{v:.0f} %")
        self._shown = target


class ResultRow(tk.Canvas):
    """Die letzten Ergebnisse als S/N-Kästchen, links das älteste. Klick meldet das Match."""

    def __init__(self, master: tk.Misc, scale: float, command: Callable[[MatchEntry], None]):
        self.s, self.command = scale, command
        super().__init__(master, bg=BG, highlightthickness=0, bd=0, height=int(24 * scale), cursor="hand2")
        self.matches: List[MatchEntry] = []
        self._tip = None
        self._hover: Optional[int] = None
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda e: self._leave())
        self.bind("<Destroy>", lambda e: self._leave())
        self.bind("<Button-1>", self._on_click)

    def show(self, matches: Sequence[MatchEntry]) -> None:
        """matches: das letzte zuerst (wie aus der Datenbank)."""
        self.matches = list(reversed(matches[:RESULTS]))
        self._draw()

    def _step(self) -> float:
        return (self.winfo_width() + int(4 * self.s)) / RESULTS

    def _draw(self) -> None:
        self.delete("all")
        step, height = self._step(), int(24 * self.s)
        width = int(step - 4 * self.s)
        if width < 4:
            return
        self._images = []
        for i, match in enumerate(self.matches):
            text, color = result_mark(match.result)
            x = round(i * step)
            self._images.append(shared_body(self, width, height, RADIUS, color, color, BG))
            self.create_image(x, 0, image=self._images[-1], anchor="nw")
            self.create_text(x + width // 2, height // 2, text=text, fill=INK, font=font(SIZE_SMALL, self.s, bold=True))

    def _at(self, x: int) -> Optional[int]:
        index = int(x / self._step())
        return index if 0 <= index < len(self.matches) else None

    def _on_motion(self, event) -> None:
        index = self._at(event.x)
        if index != self._hover:
            self._leave()
            self._hover = index
            if index is not None:
                match = self.matches[index]
                self._tip = card_tip(self, event, result_name(match.result)
                                     + (f" gegen {match.opp_name}" if match.opp_name else ""),
                                     when(match.played_at), self.s)

    def _leave(self) -> None:
        self._hover = None
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None

    def _on_click(self, event) -> None:
        index = self._at(event.x)
        if index is not None:
            self._leave()
            self.command(self.matches[index])


class RateBars(tk.Frame):
    """Vier Winraten als Balken: als Erster/Zweiter, nach gewonnenem/verlorenem Münzwurf."""

    ROWS = (("first", "Als Erster"), ("coin_won", "Münze gewonnen"), ("second", "Als Zweiter"),
            ("coin_lost", "Münze verloren"))

    def __init__(self, master: tk.Misc, scale: float):
        super().__init__(master, bg=BG)
        s = scale
        self.values = {}
        for i, (key, caption) in enumerate(self.ROWS):
            self.columnconfigure(i % 2, weight=1, uniform="bar")
            cell = tk.Frame(self, bg=BG)
            cell.grid(row=i // 2, column=i % 2, sticky="ew", pady=(0, int(8 * s)),
                      padx=(0, int(12 * s)) if i % 2 == 0 else (int(12 * s), 0))
            line = tk.Frame(cell, bg=BG)
            line.pack(fill=tk.X)
            tk.Label(line, text=caption, fg=TEXT, bg=BG, font=font(SIZE_SMALL, s), padx=0, bd=0).pack(side=tk.LEFT)
            record = tk.Label(line, text="", fg=MUTED, bg=BG, font=font(SIZE_SMALL, s), padx=0, bd=0)
            record.pack(side=tk.RIGHT)
            value = tk.Label(line, text="–", fg=TEXT, bg=BG, font=font(SIZE_TEXT, s, bold=True), padx=0, bd=0)
            value.pack(side=tk.RIGHT, padx=(0, int(6 * s)))
            meter = Meter(cell, height=int(7 * s))
            meter.pack(fill=tk.X, pady=(int(3 * s), 0))
            self.values[key] = (value, record, meter)

    def show(self, stats: WinStats) -> None:
        for key, wins, matches in (("first", stats.first_wins, stats.first),
                                   ("second", stats.second_wins, stats.second),
                                   ("coin_won", stats.coin_won_wins, stats.coin_won),
                                   ("coin_lost", stats.coin_lost_wins, stats.coin_lost)):
            value, record, meter = self.values[key]
            color = TEXT if matches >= FEW_MATCHES else MUTED
            value.config(text=rate_text(wins, matches), fg=color)
            record.config(text=f"{wins}–{matches - wins}" if matches else "keine Matches")
            meter.set(wins / matches if matches else 0.0, color)


def chart_range(rates: Sequence[float]) -> Tuple[float, float]:
    """Bereich der senkrechten Achse in ganzen 10 %, mindestens 40 Punkte hoch. Die ersten Matches springen zwischen
    0 und 100 %; sie bestimmen den Bereich nicht, wenn es genug weitere gibt."""
    settled = rates[5:] if len(rates) > 12 else rates
    low, high = int(min(settled) * 10) / 10, -(-int(max(settled) * 100) // 10) / 10
    while high - low < 0.395:
        low, high = max(0.0, low - 0.1), min(1.0, high + 0.1)
    return round(low, 1), round(high, 1)


class TrendChart(tk.Canvas):
    """Linie: Winrate über alle Matches des Zeitraums, links das älteste. Unter der Maus steht das Match."""

    def __init__(self, master: tk.Misc, scale: float):
        self.s = scale
        super().__init__(master, bg=BG, highlightthickness=0, bd=0, height=int(100 * scale))
        self.points: List[tuple] = []
        self._tween = None
        self._part = 1.0
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda e: self.delete("hover"))

    def show(self, points: List[tuple], animate: bool = True) -> None:
        """points: [(Match, Winrate bis hierhin)]; animate: die Linie zeichnet sich von links nach rechts."""
        self.points = points
        self.low, self.high = chart_range([rate for _, rate in points])
        if self._tween is not None:
            self._tween.cancel()

        def step(q: float) -> None:
            self._part = q
            self._draw()
        self._tween = motion.tween(self, 2 * motion.SLOW if animate else 0, step)

    def _geometry(self) -> tuple:
        s = self.s
        width = self.winfo_width() if self.winfo_width() > 1 else int(460 * s)
        left, right, top, bottom = int(34 * s), int(46 * s), int(8 * s), int(22 * s)
        return left, top, width - left - right, int(self.cget("height")) - top - bottom

    def _xy(self, index: int, geometry: tuple) -> Tuple[float, float]:
        left, top, w, h = geometry
        rate = min(self.high, max(self.low, self.points[index][1]))
        return left + w * index / max(1, len(self.points) - 1), top + h * (self.high - rate) / (self.high - self.low)

    def _draw(self) -> None:
        self.delete("all")
        if not self.points:
            return
        s, small = self.s, font(SIZE_SMALL, self.s)
        left, top, w, h = self._geometry()
        for i in range(3):  # zurückhaltendes Raster: oben, Mitte, unten
            y = top + h * i / 2
            value = self.high - (self.high - self.low) * i / 2
            self.create_line(left, y, left + w, y, fill=LINE)
            self.create_text(left - int(8 * s), y, text=f"{value * 100:.0f}", anchor="e", fill=MUTED, font=small)
        self.create_text(left, top + h + int(5 * s), text="Winrate im Verlauf, links das älteste Match", anchor="nw",
                         fill=MUTED, font=small)
        count = max(2, round(len(self.points) * self._part))
        coords = [v for i in range(min(count, len(self.points))) for v in self._xy(i, (left, top, w, h))]
        if len(coords) >= 4:
            self.create_line(*coords, fill=TEXT, width=2, capstyle=tk.ROUND, joinstyle=tk.ROUND)
        x, y = coords[-2:]
        r = int(3 * s)
        self.create_oval(x - r, y - r, x + r, y + r, fill=TEXT, outline=BG, width=1)
        if self._part >= 1:
            self.create_text(x + int(9 * s), y, text=f"{self.points[-1][1] * 100:.0f} %", anchor="w", fill=TEXT,
                             font=font(SIZE_SMALL, s, bold=True))

    def _on_motion(self, event) -> None:
        self.delete("hover")
        if not self.points:
            return
        s = self.s
        left, top, w, h = self._geometry()
        i = min(len(self.points) - 1, max(0, round((event.x - left) / max(1, w) * (len(self.points) - 1))))
        match, rate = self.points[i]
        x, y = self._xy(i, (left, top, w, h))
        r = int(4 * s)
        self.create_line(x, top, x, top + h, fill=MUTED, tags="hover")
        self.create_oval(x - r, y - r, x + r, y + r, fill=TEXT, outline=BG, width=2, tags="hover")
        text = (f"{result_name(match.result)}{f' gegen {match.opp_name}' if match.opp_name else ''}, "
                f"{when(match.played_at)}\nWinrate nach {i + 1}: {rate * 100:.0f} %")
        on_left = x < left + w / 2
        label = self.create_text(x + int(12 * s) if on_left else x - int(12 * s), top + int(6 * s), text=text,
                                 anchor="nw" if on_left else "ne", fill=INK, font=font(SIZE_SMALL, s), tags="hover")
        x0, y0, x1, y1 = self.bbox(label)
        pad = int(6 * s)
        self.tag_lower(self.create_rectangle(x0 - pad, y0 - pad // 2, x1 + pad, y1 + pad // 2, fill=TEXT, width=0,
                                             tags="hover"), label)


class Line(NamedTuple):
    """Eine Zeile der Tabelle: Name und Zahlen von rechts nach links wie die Spalten."""
    name: str
    cells: Tuple[str, ...]
    faded: str = ""          # Tooltip, wenn die Zahlen auf zu wenigen Matches beruhen (dann gedämpft)
    color: str = TEXT        # Farbe der ersten Zahl


class Table(tk.Canvas):
    """Namen links, Zahlenspalten rechts; die erste Zahlenspalte ist die wichtige (kräftig)."""

    ROW = 30

    def __init__(self, master: tk.Misc, columns: Sequence[str], scale: float, column: int = 62):
        self.columns, self.s, self.column = columns, scale, int(column * scale)
        super().__init__(master, bg=BG, highlightthickness=0, bd=0)
        self.lines: List[Line] = []
        self._hover: Optional[int] = None
        self._tip = None
        self._width = 0          # so breit wurde zuletzt gezeichnet
        self.bind("<Configure>", lambda e: self._draw() if e.width != self._width else None)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda e: self._leave())
        self.bind("<Destroy>", lambda e: self._close_tip())

    def show(self, lines: Sequence[Line]) -> None:
        self.lines = list(lines)
        self.config(height=(len(self.lines) + bool(self._head())) * int(self.ROW * self.s))
        if self.winfo_width() > 1:  # sonst zeichnet <Configure>, sobald die Breite feststeht
            self._draw()

    def _head(self) -> int:
        return int(self.ROW * self.s) if any(self.columns) else 0

    def _draw(self) -> None:
        self.delete("all")
        s, row = self.s, int(self.ROW * self.s)
        self._width = self.winfo_width()
        width = self._width if self._width > 1 else int(460 * s)
        strong, small = font(SIZE_TEXT, s, bold=True), font(SIZE_SMALL, s)
        pad, count = int(6 * s), len(self.columns)
        right = [width - pad - (count - 1 - i) * self.column for i in range(count)]
        for x, title in zip(right, self.columns):
            self.create_text(x, row // 2, text=title, fill=MUTED, font=small, anchor="e")
        measure = shared_font(self, strong).measure
        self._marks = []
        for i, line in enumerate(self.lines):
            y = self._head() + i * row
            self._marks.append(self.create_rectangle(0, y, width, y + row, fill=BG, width=0))
            numbers = []
            for j, (x, cell) in enumerate(zip(right, line.cells)):
                color = MUTED if j or line.faded else line.color
                numbers.append(self.create_text(x, y + row // 2, text=cell, fill=color,
                                                font=strong if j == 0 else small, anchor="e"))
            room = (self.bbox(numbers[0])[0] if numbers else width) - int(12 * s) - pad
            self.create_text(pad, y + row // 2, text=clip_lines(line.name, room, 1, measure), fill=TEXT, font=strong,
                             anchor="w")
            self.create_line(0, y + row - 1, width, y + row - 1, fill=LINE)

    def _on_motion(self, event) -> None:
        index = (event.y - self._head()) // int(self.ROW * self.s)
        index = index if event.y >= self._head() and index < len(self.lines) else None
        if index == self._hover:
            return
        self._leave()
        self._hover = index
        if index is not None:
            self.itemconfigure(self._marks[index], fill=PANEL)
            line = self.lines[index]
            if line.faded:
                self._tip = card_tip(self, event, line.name, line.faded, self.s)

    def _leave(self) -> None:
        if self._hover is not None and self._hover < len(self._marks):
            self.itemconfigure(self._marks[self._hover], fill=BG)
        self._hover = None
        self._close_tip()

    def _close_tip(self) -> None:
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None

    def texts(self) -> List[str]:
        """Alle Texte (für Tests)."""
        if not self.find_all():  # noch nicht angezeigt
            self._draw()
        return [self.itemcget(i, "text") for i in self.find_all() if self.type(i) == "text"]
