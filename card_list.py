"""
Listenzeile mit Kartenbildern (Combos, Ash-Prio, Verlauf): links die Bilder, daneben Name und Text, rechts die Zahl.
Jede Zeile ist eine Zeichenfläche; unter der Maus hellt sie weich auf, gewählt bleibt sie hell.
"""

import tkinter as tk
import tkinter.font as tkfont
from typing import Callable, List, NamedTuple, Optional, Sequence, Tuple

import motion
from rounded_button import RoundedButton, shared_body
from window_style import (BG, HIGHLIGHT, INK, LINE, MUTED, PANEL, RADIUS, SIZE_SMALL, SIZE_TEXT, SIZE_TITLE, TEXT, WARN,
                          font)

ROW_CARD = (38, 55)     # Kartenbild in einer Zeile
FAN_STEP = 12           # Versatz aufgefächerter Bilder
PAD_X, PAD_Y = 6, 8


class Row(NamedTuple):
    title: str
    text: str = ""                                # Erklärung unter dem Namen
    warn: str = ""                                # Hinweis darunter (z. B. fehlende Karten)
    pictures: Sequence[Optional[str]] = ()        # Passcodes; None = Platzhalter
    placeholder: Optional[Callable] = None        # (canvas, Nummer, x, y, Breite, Höhe) zeichnet auf den Platzhalter
    fan: bool = False                             # Bilder aufgefächert statt nebeneinander
    star: bool = False
    right: str = ""                               # große Angabe rechts
    right_note: str = ""                          # kleine darunter
    right_color: str = TEXT
    draw_right: Optional[Callable] = None         # (canvas, rechte Kante, y): z. B. Kästchen statt right_note
    text_lines: int = 1
    mark: Optional[Tuple[str, str]] = None        # Kästchen links statt Bildern: (Buchstabe, Farbe)
    action: Optional[Tuple[str, Callable]] = None  # Knopf ganz rechts: (Beschriftung, Funktion)


def clip_lines(text: str, width: int, lines: int, measure: Callable[[str], int]) -> str:
    """Text in höchstens `lines` Zeilen umbrechen; was nicht passt, endet mit „…“."""
    result, current = [], ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if current and measure(candidate) > width:
            result.append(current)
            current = word
        else:
            current = candidate
    result.append(current)
    if len(result) > lines:
        result = result[:lines - 1] + [" ".join(result[lines - 1:])]
    for i, line in enumerate(result):
        if measure(line) > width:
            while line and measure(line + "…") > width:
                line = line[:-1]
            result[i] = line.rstrip() + "…"
    return "\n".join(result)


def shared_font(widget: tk.Misc, spec: tuple) -> tkfont.Font:
    """Tk-Schrift zum Messen; je Schrift nur einmal angelegt (kostet sonst bei jeder Zeile Zeit)."""
    fonts = widget._root().__dict__.setdefault("_measure_fonts", {})
    if spec not in fonts:
        fonts[spec] = tkfont.Font(root=widget, font=spec)
    return fonts[spec]


class CardRow(tk.Canvas):
    def __init__(self, master: tk.Misc, row: Row, photos, scale: float = 1.0,
                 command: Optional[Callable[[], None]] = None, height: int = 0):
        """photos: PhotoCache der Bilder; ohne Bilder None und stattdessen die Höhe des Inhalts."""
        self.row, self.photos, self.s, self.selected = row, photos, scale, False
        self.strong, self.small = font(SIZE_TEXT, scale, bold=True), font(SIZE_SMALL, scale)
        self.big = font(SIZE_TITLE, scale, bold=True)
        super().__init__(master, bg=BG, highlightthickness=0, bd=0, cursor="hand2" if command else "",
                         height=(photos.size[1] if photos else int(height * scale)) + 2 * int(PAD_Y * scale) + 1)
        self.command = command
        self._shade = BG
        self._tween = None
        self._hover = False
        self.button: Optional[RoundedButton] = None
        if row.action is not None:
            self.button = RoundedButton(self, text=row.action[0], command=row.action[1], role="neutral",
                                        font=self.strong, padx=int(10 * scale), pady=int(4 * scale))
        self.bind("<Configure>", lambda e: self.draw())
        if command:
            self.bind("<Button-1>", lambda e: self.command())
            self.bind("<Enter>", lambda e: self._set_hover(True))
            self.bind("<Leave>", lambda e: self._set_hover(False))

    # ── Zustand ──
    def select(self, on: bool) -> None:
        self.selected = on
        self._fade()

    def _set_hover(self, on: bool) -> None:
        self._hover = on
        self._fade()

    def _fade(self) -> None:
        start, end = self._shade, HIGHLIGHT if self.selected else PANEL if self._hover else BG
        if self._tween is not None:
            self._tween.cancel()

        def step(q: float) -> None:
            self._shade = motion.mix(start, end, q)
            self.config(bg=self._shade)
            if self.button is not None and q >= 1:
                self.button.set_background(self._shade)

        self._tween = motion.tween(self, motion.QUICK, step)

    # ── Zeichnen ──
    def draw(self) -> None:
        self.delete("all")
        s, row = self.s, self.row
        width = self.winfo_width() if self.winfo_width() > 1 else int(460 * s)
        h = int(self.cget("height")) - 1 - 2 * int(PAD_Y * s)
        w = self.photos.size[0] if self.photos else 0
        x, pad = int(PAD_X * s), int(PAD_Y * s)
        count = len(row.pictures)
        step = int(FAN_STEP * s) if row.fan else w + int(3 * s)
        for i in reversed(range(count)) if row.fan else range(count):  # Fächer: die erste Karte liegt vorn
            left = x + i * step
            photo = self.photos.get(row.pictures[i]) if row.pictures[i] else None
            if photo is not None:
                self.create_image(left, pad, image=photo, anchor="nw")
            else:
                self.create_rectangle(left, pad, left + w, pad + h, fill=PANEL, width=0)
                if row.placeholder is not None and not row.pictures[i]:
                    row.placeholder(self, i, left, pad, w, h)
        if count:
            x += (count - 1) * step + w + int(11 * s)
        if row.mark is not None:
            size, (letter, color) = int(24 * s), row.mark
            self._mark = shared_body(self, size, size, RADIUS, color, color, BG)
            self.create_image(x, pad + (h - size) // 2, image=self._mark, anchor="nw")
            self.create_text(x + size // 2, pad + h // 2, text=letter, fill=INK, font=self.strong)
            x += size + int(11 * s)
        right = width - int(PAD_X * s)
        if self.button is not None:
            self.create_window(right, pad + h // 2, window=self.button, anchor="e")
            right -= self.button.winfo_reqwidth() + int(12 * s)

        # rechts zuerst: der Text daneben nimmt den Rest
        edge = right
        middle = pad + h // 2
        if row.right:
            item = self.create_text(right, middle + (0 if row.right_note or row.draw_right else int(9 * s)),
                                    text=row.right, fill=row.right_color, font=self.big, anchor="se")
            edge = min(edge, self.bbox(item)[0])
        if row.right_note:
            item = self.create_text(right, middle + (int(1 * s) if row.right else 0), text=row.right_note, fill=MUTED,
                                    font=self.small, anchor="ne" if row.right else "e")
            edge = min(edge, self.bbox(item)[0])
        if row.draw_right is not None:
            edge = min(edge, row.draw_right(self, right, middle + int(4 * s)))

        room = max(int(60 * s), edge - int(12 * s) - x)
        strong, small = (shared_font(self, f) for f in (self.strong, self.small))
        star = int(18 * s) if row.star else 0
        title = clip_lines(row.title, room - star, 1, strong.measure)
        body = clip_lines(row.text, room, row.text_lines, small.measure) if row.text else ""
        blocks: List[tuple] = [(title, TEXT, self.strong, strong.metrics("linespace"))]
        if body:
            blocks.append((body, MUTED, self.small, small.metrics("linespace") * (body.count("\n") + 1)))
        if row.warn:
            blocks.append((clip_lines(row.warn, room, 1, small.measure), WARN, self.small, small.metrics("linespace")))
        y = pad + (h - sum(b[3] for b in blocks)) // 2
        for i, (text, color, text_font, height) in enumerate(blocks):
            self.create_text(x, y, text=text, fill=color, font=text_font, anchor="nw")
            if i == 0 and row.star:
                self.create_text(x + strong.measure(text) + int(5 * s), y, text="★", fill=WARN, font=self.strong,
                                 anchor="nw")
            y += height
        bottom = int(self.cget("height")) - 1
        self.create_line(0, bottom, width, bottom, fill=LINE)

    def texts(self) -> List[str]:
        """Alle Texte der Zeile (für Tests)."""
        if not self.find_all():  # noch nicht angezeigt
            self.draw()
        return [self.itemcget(i, "text") for i in self.find_all() if self.type(i) == "text"]
