"""
Ansicht "Optionen" im Deck-Fenster, nach Themen in Abschnitte gegliedert:
  - Auswahl (add_choice): eine von mehreren Möglichkeiten als Umschalter
  - Schalter (add_toggles): je Zeile einer, Klick auf die ganze Zeile, darunter optional ein erklärender Satz
  - Aktionen (add_buttons): je Zeile eine, mit Pfeil rechts
Jeder Abschnitt ist eine gemeinsame Fläche, jede Zeile hat links ihr Symbol auf einer kleinen Karte in der Farbe einer Kartenart.
Die Zeilen werden einmal beschrieben, open() baut daraus die Ansicht. invoke(Beschriftung) wirkt wie ein Klick.
visible=Funktion: Zeile nur anzeigen, wenn sie True liefert (z.B. Tempo nur bei Texterkennung); rebuild()
baut eine offene Ansicht danach neu auf.
"""

import tkinter as tk
from functools import lru_cache
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageTk

import glow
import motion
from rounded_button import SUPERSAMPLE, shared_body
from ui_parts import HOVER, IDLE, ScrollFrame, Segment, Toggle, clickable
from window_style import (BG, HIGHLIGHT, MUTED, PANEL, PRIMARY_END, ROLES, SIZE_SMALL, SIZE_TEXT, SIZE_TITLE, TEXT,
                          TRACK, font, icon_font, shared_font)

ROW, ROW_HINT, HEAD_PAD = 37, 46, (8, 5)        # Zeile ohne/mit Erklärung, Luft um die Abschnitts-Überschrift
TIGHT = 33, 42, (4, 3)                          # dasselbe, wenn es sonst nicht passt (Master Duel im Fenster 1600x900)
TEXT_X, PAD = 48, 12                            # Text links, Rand rechts
FILL = motion.mix(BG, PANEL, .75)               # Fläche eines Abschnitts
BORDER = motion.mix(HIGHLIGHT, TRACK, .3)
ARROW = "\uE76C"
CARD, PICTURE_Y = (21, 29), 10.5                # kleine Karte links: Größe, Mitte ihres Bildfelds
CARD_X = 13


@lru_cache(maxsize=32)
def _render_card(scale: float, color: str, strong: bool) -> Image.Image:
    """Kleine Karte in der Farbe ihrer Kartenart: Rahmen, dunkles Bildfeld (dort steht das Symbol), Textkasten."""
    k = scale * SUPERSAMPLE
    size = tuple(int(v * scale) for v in CARD)
    w, h = (v * SUPERSAMPLE for v in size)
    frame = motion.mix(BG, color, .95 if strong else .78)
    image = Image.new("RGBA", (w, h))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle([0, 0, w - 1, h - 1], 2.2 * k, fill=motion.mix(frame, "#ffffff", .28))
    draw.rounded_rectangle([.9 * k, .9 * k, w - 1 - .9 * k, h - 1 - .9 * k], 1.5 * k, fill=frame)
    draw.rectangle([2.5 * k, 2.5 * k, w - 1 - 2.5 * k, 18.5 * k], fill=motion.mix(BG, color, .28))
    draw.rectangle([2.5 * k, 20.5 * k, w - 1 - 2.5 * k, h - 1 - 2.5 * k], fill=motion.mix(frame, "#ffffff", .55))
    for y, end in ((22, 4), (24, 9)):  # Zeilen im Textkasten
        draw.rectangle([4 * k, y * k, w - 1 - end * k, (y + .8) * k], fill=motion.mix(frame, BG, .35))
    return image.resize(size, Image.LANCZOS)


class Line(tk.Canvas):
    """Eine Zeile eines Abschnitts. Zeigt ihren Ausschnitt der gemeinsamen Fläche: `top` = Abstand von deren Oberkante,
    `total` = deren Höhe. Mit command ist die ganze Zeile anklickbar. Rechts steht `control` (Element der
    Zeichenfläche), sonst ein Pfeil."""

    def __init__(self, master: tk.Misc, scale: float, height: int, top: int, total: int, tint: str, icon: str,
                 label: str, hint: str = "", command: Optional[Callable] = None, light: str = TEXT,
                 primary: bool = False):
        super().__init__(master, height=height, bg=BG, highlightthickness=0, bd=0, cursor="hand2" if command else "")
        self.s, self.h, self.top, self.total, self.invoke = scale, height, top, total, command
        self.state, self.toggle, self.primary = IDLE, None, primary
        text_color, hint_color = (ROLES["primary"][1],) * 2 if primary else (TEXT, MUTED)
        self.light, self._glow = light, None    # leuchtende Paletten: Farbe, (Schlüssel, Bild der Fläche)
        s, mid, text_x = scale, height // 2, int(TEXT_X * scale)
        self.ground = self.create_image(0, -top, anchor="nw")
        self.mark = self.create_image(int(3 * s), int(3 * s), anchor="nw")
        self.rule = self.create_line(0, 0, 0, 0, fill=TRACK) if top else None
        card_y = mid - int(CARD[1] * s) // 2
        self._cards = [ImageTk.PhotoImage(_render_card(s, tint, strong), master=self) for strong in (False, True)]
        self.card = self.create_image(int(CARD_X * s), card_y, anchor="nw")
        self.create_text(int(CARD_X * s) + int(CARD[0] * s) // 2, card_y + int(PICTURE_Y * s), text=icon,
                         fill="#ffffff", font=icon_font(SIZE_SMALL - 1, s))
        self.create_text(text_x, mid - int(8 * s) if hint else mid, text=label, anchor="w",
                         fill=text_color,
                         font=font(SIZE_TEXT, s, bold=True))
        if hint:
            self.create_text(text_x, mid + int(9 * s), text=hint, anchor="w", fill=hint_color,
                             font=font(SIZE_SMALL, s))
        self.control = self.arrow = None
        if command:
            clickable(self, command, self.show)
        self.bind("<Configure>", lambda e: self.show(self.state))

    def add_toggle(self, on: bool) -> Toggle:
        self.toggle = Toggle(self, on, self.s, FILL)
        self.control = self.toggle.item
        return self.toggle

    def add_arrow(self) -> None:
        self.control = self.arrow = self.create_text(0, 0, text=ARROW, anchor="e", font=icon_font(SIZE_SMALL - 1, self.s))

    def add_segment(self, segment: Segment) -> None:
        segment.set_background(FILL)
        self.control = self.create_window(0, 0, window=segment, anchor="e")

    def show(self, state: int) -> None:
        """Fläche, Karte und Pfeil für IDLE, HOVER oder PRESSED."""
        self.state = state
        s, width = self.s, self.winfo_width()
        if width <= 1:  # noch nicht platziert, <Configure> folgt
            return
        fill = FILL if state == IDLE else HIGHLIGHT if state == HOVER else TRACK
        inset, radius = int(3 * s), int(6 * s)
        body = self._glowing(width) if glow.ON else shared_body(self, width, self.total, int(8 * s), FILL, BORDER, BG)
        end = ""
        if self.primary:  # wie der Hauptknopf anderer Ansichten
            fill, end = ROLES["primary"][0 if state == IDLE else 3], PRIMARY_END
        mark = "" if fill == FILL else shared_body(self, width - 2 * inset, self.h - 2 * inset, radius, fill, fill,
                                                   FILL, end=end)
        self._images = body, mark
        for item, image in ((self.ground, body), (self.card, self._cards[state != IDLE]), (self.mark, mark)):
            self.itemconfigure(item, image=image)
        if self.rule is not None:
            self.coords(self.rule, int(TEXT_X * s), 0, width - 1, 0)
        self.coords(self.control, width - int(PAD * s), self.h // 2)
        if self.toggle is not None:
            self.toggle.set_background(fill)
        if self.arrow is not None:
            self.itemconfigure(self.arrow, fill=ROLES["primary"][1] if self.primary else MUTED if state == IDLE
                               else TEXT)

    def _glowing(self, width: int) -> ImageTk.PhotoImage:
        if self._glow is None or self._glow[0] != (width, self.light):
            picture = glow.card((width, self.total), int(8 * self.s), FILL, BORDER, BG, self.light)
            self._glow = (width, self.light), ImageTk.PhotoImage(picture, master=self)
        return self._glow[1]


class OptionsView:
    def __init__(self, scale: float = 1.0):
        self.s = scale
        self.rows: List[dict] = []
        self.note: Optional[tk.StringVar] = None
        self.win: Optional[tk.Frame] = None
        self.buttons: Dict[str, Line] = {}           # Beschriftung → Zeile einer Aktion (solange offen)
        self.toggles: Dict[str, Toggle] = {}         # Beschriftung → Schalter
        self.choices: Dict[str, Segment] = {}        # Beschriftung → Umschalter, zu dem sie gehört
        self.lines: List[Line] = []
        self.light = TEXT                            # Farbe des Leuchtens (set_light)

    # ── Inhalt ──
    def add_section(self, title: str, hint: str = "", tint: str = TRACK) -> None:
        """Alle folgenden Zeilen gehören zu diesem Abschnitt. tint: Farbe der kleinen Karten."""
        self.rows.append({"kind": "section", "title": title, "hint": hint, "tint": tint})

    def add_choice(self, options: Sequence[Tuple[str, object]], variable: tk.Variable,
                   command: Optional[Callable] = None, visible: Optional[Callable[[], bool]] = None,
                   caption: str = "", icon: str = "") -> None:
        """Eine von mehreren Möglichkeiten: [(Beschriftung, Wert)]."""
        self.rows.append({"kind": "choice", "items": list(options), "variable": variable, "command": command,
                          "visible": visible, "caption": caption, "icon": icon})

    def add_toggles(self, toggles: Sequence[tuple], command: Optional[Callable] = None,
                    visible: Optional[Callable[[], bool]] = None) -> None:
        """An/Aus-Schalter untereinander: [(Beschriftung, Variable, Symbol[, Erklärung])]."""
        self.rows.append({"kind": "toggles", "items": list(toggles), "command": command, "visible": visible})

    def add_buttons(self, actions: Sequence[tuple], visible: Optional[Callable[[], bool]] = None,
                    primary: bool = False) -> None:
        """Aktionen: [(Beschriftung, Funktion, Symbol[, Erklärung])]. primary: auffällig wie ein Hauptknopf."""
        self.rows.append({"kind": "buttons", "items": list(actions), "visible": visible, "primary": primary})

    def set_light(self, color: str) -> None:
        """Deckfarbe für leuchtende Paletten."""
        self.light = color
        for line in self.lines:
            line.light = color
            line.show(line.state)

    def invoke(self, label: str):
        """Wie ein Klick auf die Zeile oder den Knopf mit dieser Beschriftung."""
        for row in self.visible_rows():
            for item in row.get("items", []):
                if item[0] != label:
                    continue
                if row["kind"] == "choice":
                    row["variable"].set(item[1])
                elif row["kind"] == "toggles":
                    item[1].set(not item[1].get())
                else:
                    return item[1]()
                result = row["command"]() if row["command"] else None
                self.refresh()  # nach command: das kann den Wert zurücknehmen (Autostart gesperrt)
                return result
        raise KeyError(label)

    def visible_rows(self) -> List[dict]:
        return [row for row in self.rows if row.get("visible") is None or row["visible"]()]

    # ── Anzeige ──
    @property
    def is_open(self) -> bool:
        return self.win is not None

    def open(self, master: tk.Misc) -> None:
        self.win = tk.Frame(master, bg=BG)
        self._build()

    def rebuild(self) -> None:
        """Offene Ansicht neu aufbauen (z.B. weil eine Zeile jetzt sichtbar/unsichtbar ist)."""
        if not self.is_open:
            return
        position = self.scroll.canvas.yview()[0]
        for child in self.win.winfo_children():
            child.destroy()
        self._build()
        self.win.update_idletasks()
        self.scroll.canvas.yview_moveto(position)

    def close(self) -> None:
        if self.is_open:
            self.win.destroy()
        self.win, self.buttons, self.toggles, self.choices, self.lines = None, {}, {}, {}, []

    def _build(self) -> None:
        self.buttons, self.toggles, self.choices, self.lines = {}, {}, {}, []
        self.scroll = ScrollFrame(self.win, self.s)
        self.scroll.pack(fill=tk.BOTH, expand=True)
        sections: List[Tuple[dict, List[tuple]]] = []  # Abschnitt → [(Zeile, Beschriftung, Symbol, Erklärung)]
        for row in self.visible_rows():
            if row["kind"] == "section":
                sections.append((row, []))
            elif row["kind"] == "choice":
                sections[-1][1].append((row, row["caption"], row["icon"], ""))
            else:
                sections[-1][1].extend((row, item[0], item[2], item[3] if len(item) > 3 else "")
                                       for item in row["items"])
        sizes = self._sizes(sections)
        for section, entries in sections:
            self._build_section(self.scroll.inner, section, entries, sizes)

    def _sizes(self, sections: list) -> tuple:
        """Heutige Maße, außer die Ansicht wäre damit höher als der Platz."""
        s, room = self.s, self.win.master.winfo_height()
        title = shared_font(self.win, font(SIZE_TITLE, s, bold=True)).linespace
        need = sum(title + int(HEAD_PAD[0] * s) + int(HEAD_PAD[1] * s)
                   + sum(int((ROW_HINT if hint else ROW) * s) for *_, hint in entries) for _, entries in sections)
        return TIGHT if 1 < room < need else (ROW, ROW_HINT, HEAD_PAD)

    def _build_section(self, body: tk.Frame, section: dict, entries: List[tuple], sizes: tuple) -> None:
        s, (row_height, hint_height, head_pad) = self.s, sizes
        head = tk.Frame(body, bg=BG)
        head.pack(fill=tk.X, pady=(int(head_pad[0] * s), int(head_pad[1] * s)))
        tk.Label(head, text=section["title"], fg=TEXT, bg=BG, font=font(SIZE_TITLE, s, bold=True), padx=int(2 * s),
                 pady=0, bd=0).pack(side=tk.LEFT)
        if section["hint"]:
            tk.Label(head, text=section["hint"], fg=MUTED, bg=BG, font=font(SIZE_SMALL, s), pady=0, bd=0).pack(
                side=tk.LEFT, padx=(int(7 * s), 0), pady=(int(2 * s), 0))
        heights = [int((hint_height if hint else row_height) * s) for *_, hint in entries]
        top = 0
        for (row, label, icon, hint), height in zip(entries, heights):
            kind = row["kind"]
            line = Line(body, s, height, top, sum(heights), section["tint"], icon, label, hint,
                        None if kind == "choice" else lambda label=label: self.invoke(label), self.light,
                        row.get("primary", False))
            self.lines.append(line)
            top += height
            if kind == "choice":
                self._add_segment(line, row)
            elif kind == "toggles":
                variable = next(item[1] for item in row["items"] if item[0] == label)
                self.toggles[label] = line.add_toggle(variable.get())
            else:
                line.add_arrow()
                self.buttons[label] = line
            line.pack(fill=tk.X)

    def _add_segment(self, line: Line, row: dict) -> None:
        labels = {value: label for label, value in row["items"]}
        segment = Segment(line, [(value, label) for value, label in labels.items()], row["variable"].get(),
                          lambda value: self.invoke(labels[value]), self.s, size=SIZE_TEXT)
        line.add_segment(segment)
        for label in labels.values():
            self.choices[label] = segment

    def refresh(self) -> None:
        """Schalter und Umschalter nach dem aktuellen Stand der Variablen."""
        for row in self.visible_rows():
            for item in row.get("items", []):
                if row["kind"] == "choice" and item[0] in self.choices:
                    self.choices[item[0]].set(row["variable"].get())
                elif row["kind"] == "toggles" and item[0] in self.toggles:
                    self.toggles[item[0]].set(bool(item[1].get()))
