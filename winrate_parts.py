"""
Bausteine der Winrate-Ansicht und des Rückblicks: die große Zahl (WinHead auf dem Deckbild, Hero im Rückblick), die
letzten Ergebnisse als Bildstreifen (ResultStrip), vier Balken (RateBars), der Verlauf (TrendChart) und Tabellen (Table,
OpponentTable mit Bildern). Alles auf Zeichenflächen.
"""

import tkinter as tk
from typing import Callable, Dict, Iterator, List, NamedTuple, Optional, Sequence, Tuple

from PIL import Image, ImageTk

import artwork
import glow
import motion
from card_list import clip_lines
from card_stats import MatchEntry, WinStats
from history_panel import FEW_MATCHES, when
from match_history import DRAW, WIN
from ui_parts import EDGE_PAD, Meter, card_tip
from window_style import (BAD, BG, GOOD, INK, LINE, MUTED, PANEL, SIZE_HUGE, SIZE_NUM, SIZE_SMALL, SIZE_TEXT, SIZE_TITLE,
                          TEXT, WARN, font, shared_font)

RESULTS = 18        # so viele Streifen in der Reihe der letzten Ergebnisse


def rate_text(wins: int, matches: int) -> str:
    return f"{wins / matches * 100:.0f} %" if matches else "–"


def matches_text(count: int) -> str:
    return f"{count} Match" if count == 1 else f"{count} Matches"


def sum_text(stats) -> str:
    """'2 Siege, 1 Niederlage'"""
    parts = [f"{stats.wins} {'Sieg' if stats.wins == 1 else 'Siege'}",
             f"{stats.losses} {'Niederlage' if stats.losses == 1 else 'Niederlagen'}"]
    if stats.draws:
        parts.append(f"{stats.draws} Remis")
    return ", ".join(parts)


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


def slanted(canvas: tk.Canvas, x: float, y: float, width: float, height: float, color: str, tags="") -> int:
    """Kleine schräge Farbmarke (Legende)."""
    lean = height * .45
    return canvas.create_polygon(x + lean, y, x + width, y, x + width - lean, y + height, x, y + height, fill=color,
                                 width=0, tags=tags)


class WinHead(artwork.Banner):
    """Kopf der Winrate auf dem Deckbild: Platz für die Filter, die große Zahl, Siege und Niederlagen, darunter das
    Verhältnis als Balken. Ohne Match im Zeitraum stehen dort Titel und Erklärung (line, note)."""

    TOP, HEIGHT, BAR = 43, 184, 124  # Bild beginnt über der Ansicht; Balken ab hier (1080p)

    def __init__(self, master: tk.Misc, scale: float, width: int, folder: str):
        super().__init__(master, scale, self.HEIGHT - self.TOP, top=self.TOP, width=width, folder=folder)
        self.value = self.text(EDGE_PAD, 83, SIZE_HUGE + 4, bold=True, anchor="w")
        self.wins, self.losses = (self.text(0, 0, SIZE_NUM, bold=True, anchor="e") for _ in range(2))
        self.names = [self.text(0, 0, SIZE_TEXT, anchor="w") for _ in range(2)]
        self.line = self.text(0, 0, SIZE_TITLE, bold=True)
        self.note = self.text(0, 0, SIZE_SMALL, fg=artwork.SOFT)
        self.summary = ""                      # "13 Siege, 8 Niederlagen", auch als Tooltip der großen Zahl
        self.value.tip(lambda: self.summary)
        self._shown = self._share = 0.0
        self._bar = None
        self.bind("<Configure>", lambda e: self._draw_bar(), add="+")

    def picture_look(self, codes: Sequence[str]) -> None:
        self.show(artwork.Look(tuple(codes), 176, strip=101, fade=(.42, .66), shade=62, foil=True))

    def set(self, stats: WinStats, summary: str, line: str = "", note: str = "") -> None:
        """line/note: statt Siegen und Niederlagen (kein Match im gewählten Zeitraum)."""
        self.summary = summary
        self.line.config(text=line)
        self.note.config(text=note, wraplength=int(250 * self.s))
        target = stats.wins / stats.matches * 100 if stats.matches else 0.0
        self.value.config(fg=TEXT if stats.matches >= FEW_MATCHES else MUTED)
        motion.count_to(self.value, self._shown, target, lambda v: f"{v:.0f} %" if stats.matches else "–")
        self._shown = target
        numbers = bool(stats.matches) and not line
        self.wins.config(text=str(stats.wins) if numbers else "")
        self.losses.config(text=str(stats.losses) if numbers else "")
        for label, one, many, count in zip(self.names, ("Sieg", "Niederlage"), ("Siege", "Niederlagen"),
                                           (stats.wins, stats.losses)):
            label.config(text=(one if count == 1 else many) if numbers else "")
        self._arrange(f"{target:.0f} %" if stats.matches else "–")
        decided = stats.wins + stats.losses
        self._grow(stats.wins / decided if numbers and decided else None)

    def _arrange(self, value: str) -> None:
        """Zahlen rechts neben die große (deren endgültige Breite zählt, nicht die beim Hochzählen)."""
        s = self.s
        x = int((EDGE_PAD + 16) * s) + shared_font(self, self.value.cget("font")).measure(value)
        measure = shared_font(self, self.wins.cget("font")).measure
        right = x + max(measure(self.wins.cget("text")), measure(self.losses.cget("text")))
        self.delete("legend")
        for number, name, y, color in ((self.wins, self.names[0], 68, GOOD),
                                       (self.losses, self.names[1], 98, artwork.LOSS)):
            number.move(right, int(y * s))
            name.move(right + int(33 * s), int(y * s))
            if number.cget("text"):
                slanted(self, right + int(13 * s), int((y - 4) * s), 14 * s, 9 * s, color, "legend")
        self.line.move(x, int(58 * s))
        self.note.move(x, int(80 * s))

    def _grow(self, share: Optional[float]) -> None:
        start = self._share
        if self._bar is not None:
            self._bar.cancel()

        def step(q: float) -> None:
            self._share = start + ((share or 0.0) - start) * q
            self._draw_bar(share is not None)
        self._bar = motion.tween(self, 2 * motion.SLOW, step)

    def _draw_bar(self, on: Optional[bool] = None) -> None:
        """Verhältnis Siege zu Niederlagen mit schrägem Schnitt."""
        self._bar_on = getattr(self, "_bar_on", False) if on is None else on
        self.delete("ratio")
        if not self._bar_on:
            return
        s, width = self.s, self.winfo_width() if self.winfo_width() > 1 else self._width
        left, right, top, bottom = int(EDGE_PAD * s), width - int(EDGE_PAD * s), int(self.BAR * s), int(
            (self.BAR + 8) * s)
        cut, lean, gap = left + (right - left) * self._share, 3 * s, 1.5 * s
        if self._share > 0:
            self.create_polygon(left, top, min(right, cut + lean - gap), top, max(left, cut - lean - gap), bottom, left,
                                bottom, fill=GOOD, width=0, tags="ratio")
        if self._share < 1:
            self.create_polygon(max(left, cut + lean + gap), top, right, top, right, bottom,
                                max(left, cut - lean + gap), bottom, fill=artwork.LOSS, width=0, tags="ratio")


class ResultStrip(tk.Canvas):
    """Die letzten Ergebnisse als schräge Bildstreifen des eigenen Decks, links das älteste: Siege oben und farbig,
    Niederlagen tiefer, grau und mit roter Kante. Klick meldet das Match."""

    HEIGHT, TOP, SIZE, LEAN, DROP = 107, 24, 52, 10, 14

    def __init__(self, master: tk.Misc, scale: float, command: Callable[[MatchEntry], None],
                 covers: Callable[[MatchEntry], Sequence[str]], folder: str):
        self.s, self.command, self.covers, self.folder = scale, command, covers, folder
        super().__init__(master, bg=BG, highlightthickness=0, bd=0, height=int(self.HEIGHT * scale), cursor="hand2")
        self.matches: List[MatchEntry] = []
        self.streak = ""
        self.painter = artwork.Painter(self, folder)
        self._photos: List[tuple] = []         # je Match (Ruhe, unter der Maus)
        self._width = 0
        self._tip = None
        self._hover: Optional[int] = None
        self.bind("<Configure>", self._on_configure)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda e: self._leave())
        self.bind("<Destroy>", lambda e: (self._close_tip(), self.painter.close()))
        self.bind("<Button-1>", self._on_click)

    def show(self, matches: Sequence[MatchEntry]) -> None:
        """matches: das letzte zuerst (wie aus der Datenbank)."""
        self._leave()
        self.matches = list(reversed(matches[:RESULTS]))
        run = 0
        while run < len(matches) and matches[run].result == matches[0].result:
            run += 1
        word = {WIN: "Siege", DRAW: "Remis"}.get(matches[0].result, "Niederlagen") if matches else ""
        self.streak = f"{run} {word} in Folge" if run > 1 else ""
        self._draw()

    def _on_configure(self, event) -> None:
        if event.width != self._width:
            self._draw()

    def _step(self) -> float:
        return (self._width - (self.LEAN - .5) * self.s) / RESULTS

    def _y(self, match: MatchEntry) -> int:
        drop = 0 if match.result == WIN else self.DROP / 2 if match.result == DRAW else self.DROP
        return int((self.TOP + drop) * self.s)

    def _groups(self) -> List[tuple]:
        """[(Deckname, erstes Match, Anzahl, Titelkarten)] – aufeinanderfolgende Matches mit demselben Deck teilen
        sich ein Bild."""
        groups: List[list] = []
        for i, match in enumerate(self.matches):
            if groups and groups[-1][0] == match.deck_name:
                groups[-1][2] += 1
            else:
                groups.append([match.deck_name, i, 1, tuple(self.covers(match))])
        return [tuple(g) for g in groups]

    def _draw(self) -> None:
        self.delete("all")
        self._photos = []
        self._width = self.winfo_width() if self.winfo_width() > 1 else int(468 * self.s)
        if not self.matches or self._width < 100:
            return
        s, small, middle = self.s, font(SIZE_SMALL, self.s), int(8 * self.s)
        x = 0
        for count, one, many, color in (
                (sum(m.result == WIN for m in self.matches), "Sieg", "Siege", GOOD),
                (sum(m.result not in (WIN, DRAW) for m in self.matches), "Niederlage", "Niederlagen", artwork.LOSS)):
            slanted(self, x, middle - 4 * s, 14 * s, 9 * s, color)
            text = self.create_text(x + int(20 * s), middle, text=f"{count} {one if count == 1 else many}", fill=TEXT,
                                    font=small, anchor="w")
            x = self.bbox(text)[2] + int(14 * s)
        self.create_text(x, middle, text=f"letzte {len(self.matches)}", fill=MUTED, font=small, anchor="w")
        self.create_text(self._width, middle, text=self.streak, fill=TEXT, font=font(SIZE_TEXT + 1, s, bold=True),
                         anchor="e")
        step, size, lean = self._step(), int(self.SIZE * s), self.LEAN * s
        groups = self._groups()
        for i, match in enumerate(self.matches):  # solange die Bilder fehlen: nur die Form
            top, left = self._y(match), i * step
            self.create_polygon(left + lean, top, left + step + lean, top, left + step, top + size, left, top + size,
                                fill=PANEL, width=0, tags=f"plain{i}")
        measure = shared_font(self, small).measure
        for name, first, count, _ in groups:
            if name and measure(name) + int(8 * s) < count * step:
                left, top = round(first * step), int(90 * s)
                self.create_line(left, top, left, top + int(12 * s), fill="#5b5f67")
                self.create_text(left + int(6 * s), top + int(6 * s), text=name, fill=MUTED, font=small, anchor="w")
        codes = tuple(c for g in groups for c in g[3])
        plan = tuple((count, cards) for _, _, count, cards in groups)
        results, wanted = tuple(m.result for m in self.matches), self.matches
        self.painter.want(("results", plan, results, self._width, s), codes,
                          lambda: _result_pieces(plan, results, step, size, lean, s, self.folder),
                          lambda pieces: self._show_pieces(pieces) if self.matches is wanted else None)

    def _show_pieces(self, pieces: List[tuple]) -> Iterator[None]:
        self.delete("piece")
        self._photos = photos = []
        for i, (match, pair) in enumerate(zip(list(self.matches), pieces)):
            if photos is not self._photos or not self.winfo_exists():
                return  # inzwischen neu gezeichnet
            photos.append(tuple(ImageTk.PhotoImage(p, master=self) for p in pair))
            self.delete(f"plain{i}")
            self.create_image(round(i * self._step()), self._y(match), image=photos[i][0], anchor="nw",
                              tags=("piece", f"piece{i}"))
            yield

    def _at(self, x: int, y: int) -> Optional[int]:
        index = int((x - (self.LEAN / 2) * self.s) / self._step()) if self._width > 1 else -1
        inside = self.TOP * self.s - 4 <= y <= (self.TOP + self.SIZE + self.DROP) * self.s + 4
        return index if inside and 0 <= index < len(self.matches) else None

    def _lift(self, index: int, on: bool) -> None:
        """Unter der Maus rückt der Streifen ein Stück heraus und zeigt sein Bild in Farbe."""
        if not self.find_withtag(f"piece{index}"):
            return
        match, tag = self.matches[index], f"piece{index}"
        self.itemconfigure(tag, image=self._photos[index][int(on)])
        x, y = round(index * self._step()), self._y(match)
        far = int(4 * self.s) * (-1 if match.result == WIN else 1)
        start, end = self.coords(tag)[1], y + (far if on else 0)
        motion.tween(self, motion.QUICK, lambda q: self.coords(tag, x, round(start + (end - start) * q)))

    def _on_motion(self, event) -> None:
        index = self._at(event.x, event.y)
        if index != self._hover:
            self._leave()
            self._hover = index
            if index is not None:
                self._lift(index, True)
                match = self.matches[index]
                self._tip = card_tip(self, event, result_name(match.result)
                                     + (f" gegen {match.opp_name}" if match.opp_name else ""),
                                     f"{match.deck_name}, {when(match.played_at)}" if match.deck_name
                                     else when(match.played_at), self.s)

    def _leave(self) -> None:
        if self._hover is not None:
            self._lift(self._hover, False)
        self._hover = None
        self._close_tip()

    def _close_tip(self) -> None:
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None

    def _on_click(self, event) -> None:
        index = self._at(event.x, event.y)
        if index is not None:
            self._leave()
            self.command(self.matches[index])


def _result_pieces(plan: tuple, results: tuple, step: float, size: int, lean: float, scale: float,
                   folder: str) -> List[tuple]:
    """Je Match (Bild in Ruhe, Bild unter der Maus), geschnitten aus dem gemeinsamen Bild seiner Deckgruppe."""
    wide = round(step + lean)
    mask = artwork._slanted((wide, size), [(lean, 0), (wide, 0), (wide - lean, size), (0, size)])
    pieces: List[tuple] = []
    for count, cards in plan:
        width = round(count * step + lean)
        cards = [c for c in cards if artwork.art(c, folder) is not None]
        cards = cards[:max(1, min(len(cards), round(width / (88 * scale))))]
        group = Image.new("RGB", (width, size), PANEL)
        for i, card in enumerate(cards):
            left, right = round(width * i / len(cards)), round(width * (i + 1) / len(cards))
            group.paste(artwork.fitted(card, (right - left, size), folder), (left, 0))
        for i in range(count):
            result, x = results[len(pieces)], round(i * step)
            part = group.crop((x, 0, x + wide, size))
            pair = []
            for picture in (part, part) if result == WIN else (artwork.gray(part, .58, .2), part):
                picture = picture.copy()
                edge, color = max(2, round(4 * scale)), GOOD if result == WIN else WARN if result == DRAW else artwork.LOSS
                top = 0 if result == WIN else size - edge
                picture.paste(color, (0, top, wide, top + edge))
                picture.putalpha(mask)
                pair.append(picture)
            pieces.append(tuple(pair))
    return pieces


class RateBars(tk.Frame):
    """Vier Winraten als Balken: als Erster/Zweiter, nach gewonnenem/verlorenem Münzwurf."""

    ROWS = (("first", "Als Erster"), ("coin_won", "Münze gewonnen"), ("second", "Als Zweiter"),
            ("coin_lost", "Münze verloren"))

    def __init__(self, master: tk.Misc, scale: float):
        super().__init__(master, bg=BG)
        s = scale
        self.values = {}
        self.color = TEXT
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
            meter.tint = self.color if color == TEXT else ""
            meter.set(wins / matches if matches else 0.0, color)

    def set_color(self, color: str) -> None:
        """Deckfarbe für leuchtende Paletten; Werte aus wenigen Matches bleiben grau."""
        self.color = color
        for _, _, meter in self.values.values():
            if meter.tint:
                meter.tint = color
                meter.set(meter.value)


def chart_range(rates: Sequence[float]) -> Tuple[float, float]:
    """Bereich der senkrechten Achse in ganzen 10 %, mindestens 40 Punkte hoch. Die ersten Matches springen zwischen
    0 und 100 %; sie bestimmen den Bereich nicht, wenn es genug weitere gibt."""
    settled = rates[5:] if len(rates) > 12 else rates
    low, high = int(min(settled) * 10) / 10, -(-int(max(settled) * 100) // 10) / 10
    while high - low < 0.395:
        low, high = max(0.0, low - 0.1), min(1.0, high + 0.1)
    return round(low, 1), round(high, 1)


class TrendChart(tk.Canvas):
    """Linie in der Deckfarbe: Winrate über alle Matches des Zeitraums, links das älteste. Unter der Maus steht das
    Match."""

    def __init__(self, master: tk.Misc, scale: float):
        self.s = scale
        super().__init__(master, bg=BG, highlightthickness=0, bd=0, height=int(78 * scale))
        self.color = TEXT
        self._glow = None
        self.points: List[tuple] = []
        self._tween = None
        self._part = 1.0
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda e: self.delete("hover"))

    def set_color(self, color: str) -> None:
        if color != self.color:
            self.color = color
            self._draw()

    def show(self, points: List[tuple], animate: bool = True) -> None:
        """points: [(Match, Winrate bis hierhin)]; animate: die Linie zeichnet sich von links nach rechts."""
        self.points, self._glow = points, None
        self.low, self.high = chart_range([rate for _, rate in points])
        if self._tween is not None:
            self._tween.cancel()

        def step(q: float) -> None:
            self._part = q
            self._trace()
        self._part = 0.0 if animate else 1.0
        self._draw()
        self._tween = motion.tween(self, 2 * motion.SLOW if animate else 0, step)

    def _geometry(self) -> tuple:
        s = self.s
        width = self.winfo_width() if self.winfo_width() > 1 else int(460 * s)
        left, right, top, bottom = int(26 * s), int(46 * s), int(7 * s), int(7 * s)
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
        curve = len(self.points) > 1
        if curve and glow.ON:
            self._draw_glow((left, top, w, h))
        elif curve:
            self.create_polygon(0, 0, 0, 0, 0, 0, fill=motion.mix(BG, self.color, .2), width=0, tags="area")
        for i in range(3):  # zurückhaltendes Raster: oben, Mitte, unten
            y = top + h * i / 2
            value = self.high - (self.high - self.low) * i / 2
            self.create_line(left, y, left + w, y, fill=LINE)
            self.create_text(left - int(6 * s), y, text=f"{value * 100:.0f}", anchor="e", fill=MUTED, font=small)
        if curve and not glow.ON:
            self.create_line(0, 0, 0, 0, fill=self.color, width=2, capstyle=tk.ROUND, joinstyle=tk.ROUND, tags="line")
        self.create_oval(0, 0, 0, 0, fill=TEXT, outline=BG, width=1, tags="dot")
        self.create_text(0, 0, text=f"{self.points[-1][1] * 100:.0f} %", anchor="w", fill=TEXT,
                         font=font(SIZE_SMALL, s, bold=True), tags="end")
        self._trace()

    def _trace(self) -> None:
        """Kurve bis `_part` zeigen; beim Hereinzeichnen bewegt sich nur sie, Raster und Zahlen stehen."""
        if not self.points:
            return
        s, geometry = self.s, self._geometry()
        left, top, w, h = geometry
        count = min(max(2, round(len(self.points) * self._part)), len(self.points))
        coords = [v for i in range(count) for v in self._xy(i, geometry)]
        x, y = coords[-2:]
        if len(coords) >= 4:
            self.coords("area", coords[0], top + h, *coords, x, top + h)
            self.coords("line", *coords)
        self.coords("cover", x, 0, self.winfo_width(), int(self.cget("height")))
        r = int(3 * s)
        self.coords("dot", x - r, y - r, x + r, y + r)
        self.coords("end", x + int(9 * s), y)
        for tag in ("cover", "end"):
            self.itemconfigure(tag, state=tk.HIDDEN if (self._part >= 1) == (tag == "cover") else tk.NORMAL)

    def _draw_glow(self, geometry: tuple) -> None:
        """Die ganze Kurve als ein Bild (nur einmal gerechnet); beim Hereinzeichnen verdeckt, was noch fehlt."""
        size, key = (self.winfo_width(), int(self.cget("height"))), (self.color, geometry)
        if self._glow is None or self._glow[0] != key:
            line = [v for i in range(len(self.points)) for v in self._xy(i, geometry)]
            picture = glow.chart(size, line, geometry[1] + geometry[3], self.color, BG)
            self._glow = key, ImageTk.PhotoImage(picture, master=self)
        self.create_image(0, 0, image=self._glow[1], anchor="nw")
        self.create_rectangle(0, 0, 0, 0, fill=BG, width=0, tags="cover")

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


class OpponentTable(Table):
    """Bilanz gegen die Gegner-Decks: Kartenbild, Name, Bilanz und die Winraten auf getönten Feldern (grün ab 60 %, rot
    unter 45 %). Mit zu wenigen Matches bleiben die Felder grau."""

    ROW, HEADER, ART = 40, 24, (50, 32)

    def __init__(self, master: tk.Misc, columns: Sequence[str], scale: float, folder: str):
        super().__init__(master, columns, scale, column=58)
        self.folder = folder
        self.rates: List[Tuple[Optional[float], ...]] = []
        self.covers: List[str] = []
        self.painter = artwork.Painter(self, folder)
        self._photos: Dict[int, ImageTk.PhotoImage] = {}
        self.bind("<Destroy>", lambda e: self.painter.close(), add="+")

    def show_rates(self, lines: Sequence[Line], rates: Sequence[tuple], covers: Sequence[str]) -> None:
        """rates: je Zeile die Winraten zu den Spalten nach der Bilanz; covers: Passcode des Bildes ("" = keins)."""
        self.rates, self.covers = list(rates), list(covers)
        self.show(lines)
        size, folder, codes = tuple(int(v * self.s) for v in self.ART), self.folder, tuple(covers)
        self.painter.want(("opponents", codes, size), [c for c in codes if c],
                          lambda: [artwork.fitted(c, size, folder) if c else None for c in codes], self._pictures)

    def _pictures(self, pictures: list) -> Iterator[None]:
        self._photos = photos = {}
        for i, picture in enumerate(pictures):
            if photos is not self._photos or not self.winfo_exists():
                return  # inzwischen andere Zeilen
            if picture is not None:
                photos[i] = ImageTk.PhotoImage(picture, master=self)
                self.itemconfigure(f"art{i}", image=photos[i])
                yield

    def _head(self) -> int:
        return int(self.HEADER * self.s)

    def show(self, lines: Sequence[Line]) -> None:
        super().show(lines)
        self.config(height=self._head() + len(self.lines) * int(self.ROW * self.s))

    def _draw(self) -> None:
        self.delete("all")
        s, row = self.s, int(self.ROW * self.s)
        self._width = self.winfo_width()
        width = self._width if self._width > 1 else int(468 * s)
        strong, small = font(SIZE_TEXT, s, bold=True), font(SIZE_SMALL, s)
        count, cell, (art_w, art_h) = len(self.columns), int(52 * s), (int(v * s) for v in self.ART)
        middle = [width - cell // 2 - (count - 1 - i) * self.column for i in range(count)]
        for x, title in zip(middle, self.columns):
            self.create_text(x, self._head() // 2, text=title, fill=MUTED, font=small)
        measure, x = shared_font(self, strong).measure, art_w + int(11 * s)
        room = middle[0] - int(26 * s) - x
        self._marks = []
        for i, line in enumerate(self.lines):
            y = self._head() + i * row
            self._marks.append(self.create_rectangle(0, y, width, y + row - 1, fill=BG, width=0))
            top = y + (row - art_h) // 2
            self.create_rectangle(0, top, art_w, top + art_h, fill=PANEL, width=0)
            self.create_image(0, top, anchor="nw", tags=f"art{i}", image=self._photos.get(i, ""))
            self.create_text(x, y + row // 2, text=artwork.shorten(line.name, room, measure), fill=TEXT, font=strong,
                             anchor="w")
            self.create_text(middle[0], y + row // 2, text=line.cells[0], fill=MUTED, font=small)
            for center, text, rate in zip(middle[1:], line.cells[1:], self.rates[i] if i < len(self.rates) else ()):
                if rate is not None:
                    self.create_rectangle(center - cell // 2, y + int(7 * s), center + cell // 2, y + row - int(8 * s),
                                          fill=self._tint(rate, bool(line.faded)), width=0)
                self.create_text(center, y + row // 2, text=text, font=strong,
                                 fill=MUTED if line.faded or rate is None else TEXT)
            self.create_line(0, y + row - 1, width, y + row - 1, fill=LINE)

    @staticmethod
    def _tint(rate: float, faded: bool) -> str:
        if faded or .45 <= rate < .6:
            return motion.mix(BG, "#ffffff", .03 if faded else .07)
        return motion.mix(BG, GOOD, .18) if rate >= .6 else motion.mix(BG, BAD, .2)
