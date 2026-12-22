"""
Ansicht "Optionen" im Deck-Fenster, nach Themen in Abschnitte gegliedert:
  - Auswahl (add_choice): eine von mehreren Möglichkeiten als Umschalter
  - Schalter (add_toggles): je Zeile einer, Klick auf die ganze Zeile, darunter optional ein erklärender Satz
  - Aktionen (add_buttons): Knöpfe nebeneinander
Die Zeilen werden einmal beschrieben, open() baut daraus die Ansicht. invoke(Beschriftung) wirkt wie ein Klick.
visible=Funktion: Zeile nur anzeigen, wenn sie True liefert (z.B. Tempo nur bei Texterkennung); rebuild()
baut eine offene Ansicht danach neu auf.
"""

import tkinter as tk
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from rounded_button import RoundedButton
from ui_parts import ScrollFrame, Segment, Toggle, divider
from window_style import BG, MUTED, SIZE_SMALL, SIZE_TEXT, SIZE_TITLE, TEXT, font


class OptionsView:
    def __init__(self, scale: float = 1.0):
        self.s = scale
        self.rows: List[dict] = []
        self.note: Optional[tk.StringVar] = None
        self.win: Optional[tk.Frame] = None
        self.buttons: Dict[str, RoundedButton] = {}  # Beschriftung → Knopf (solange offen)
        self.toggles: Dict[str, Toggle] = {}         # Beschriftung → Schalter
        self.choices: Dict[str, Segment] = {}        # Beschriftung → Umschalter, zu dem sie gehört

    # ── Inhalt ──
    def add_section(self, title: str, hint: str = "", visible: Optional[Callable[[], bool]] = None) -> None:
        self.rows.append({"kind": "section", "title": title, "hint": hint, "visible": visible})

    def add_choice(self, options: Sequence[Tuple[str, object]], variable: tk.Variable,
                   command: Optional[Callable] = None, visible: Optional[Callable[[], bool]] = None,
                   caption: str = "") -> None:
        """Eine von mehreren Möglichkeiten: [(Beschriftung, Wert)]."""
        self.rows.append({"kind": "choice", "items": list(options), "variable": variable, "command": command,
                          "visible": visible, "caption": caption})

    def add_toggles(self, toggles: Sequence[tuple], command: Optional[Callable] = None,
                    visible: Optional[Callable[[], bool]] = None) -> None:
        """An/Aus-Schalter untereinander: [(Beschriftung, Variable[, Erklärung])]."""
        self.rows.append({"kind": "toggles", "items": list(toggles), "command": command, "visible": visible})

    def add_buttons(self, actions: Sequence[Tuple[str, Callable]]) -> None:
        """Aktionen nebeneinander: [(Beschriftung, Funktion)]."""
        self.rows.append({"kind": "buttons", "items": list(actions)})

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
        self.win, self.buttons, self.toggles, self.choices = None, {}, {}, {}

    def _build(self) -> None:
        self.buttons, self.toggles, self.choices = {}, {}, {}
        self.scroll = ScrollFrame(self.win, self.s)
        self.scroll.pack(fill=tk.BOTH, expand=True)
        for row in self.visible_rows():
            getattr(self, "_build_" + row["kind"])(self.scroll.inner, row)

    def _build_section(self, body: tk.Frame, row: dict) -> None:
        s = self.s
        line = tk.Frame(body, bg=BG)
        line.pack(fill=tk.X, pady=(int(18 * s), int(5 * s)))
        tk.Label(line, text=row["title"], fg=TEXT, bg=BG, font=font(SIZE_TITLE, s, bold=True), padx=0, bd=0).pack(
            side=tk.LEFT)
        if row["hint"]:
            tk.Label(line, text=row["hint"], fg=MUTED, bg=BG, font=font(SIZE_SMALL, s)).pack(
                side=tk.LEFT, padx=(int(8 * s), 0), pady=(int(3 * s), 0))

    def _build_buttons(self, body: tk.Frame, row: dict) -> None:
        s = self.s
        line = tk.Frame(body, bg=BG)
        line.pack(fill=tk.X, pady=(int(9 * s), 0))
        for label, _ in row["items"]:
            button = RoundedButton(line, text=label, command=lambda l=label: self.invoke(l), role="neutral",
                                   font=font(SIZE_TEXT, s, bold=True), padx=int(12 * s), pady=int(4 * s))
            button.pack(side=tk.LEFT, padx=(0, int(8 * s)))
            self.buttons[label] = button

    def _build_choice(self, body: tk.Frame, row: dict) -> None:
        s = self.s
        line = tk.Frame(body, bg=BG)
        line.pack(fill=tk.X, pady=(int(5 * s), int(2 * s)))
        if row["caption"]:
            tk.Label(line, text=row["caption"], fg=MUTED, bg=BG, font=font(SIZE_TEXT, s), padx=0, bd=0).pack(
                side=tk.LEFT, padx=(0, int(12 * s)))
        labels = {value: label for label, value in row["items"]}
        segment = Segment(line, [(value, label) for label, value in row["items"]], row["variable"].get(),
                          lambda value: self.invoke(labels[value]), s, size=SIZE_TEXT)
        segment.pack(side=tk.LEFT)
        for label, _ in row["items"]:
            self.choices[label] = segment

    def _build_toggles(self, body: tk.Frame, row: dict) -> None:
        s = self.s
        for index, (label, variable, *hint) in enumerate(row["items"]):
            if index:
                divider(body).pack(fill=tk.X)
            line = tk.Frame(body, bg=BG, cursor="hand2")
            line.pack(fill=tk.X)
            toggle = Toggle(line, variable.get(), s)
            toggle.pack(side=tk.RIGHT, pady=int(8 * s))
            texts = tk.Frame(line, bg=BG)
            texts.pack(side=tk.LEFT, pady=int(5 * s))
            parts = [tk.Label(texts, text=label, fg=TEXT, bg=BG, font=font(SIZE_TEXT, s, bold=True), padx=0,
                              pady=0, bd=0)]
            parts += [tk.Label(texts, text=text, fg=MUTED, bg=BG, font=font(SIZE_SMALL, s), padx=0, pady=0, bd=0)
                      for text in hint]
            for part in parts:
                part.pack(anchor="w")
            for widget in (line, toggle, texts, *parts):
                widget.bind("<Button-1>", lambda e, l=label: self.invoke(l))
            self.toggles[label] = toggle

    def refresh(self) -> None:
        """Schalter und Umschalter nach dem aktuellen Stand der Variablen."""
        for row in self.visible_rows():
            for item in row.get("items", []):
                if row["kind"] == "choice" and item[0] in self.choices:
                    self.choices[item[0]].set(row["variable"].get())
                elif row["kind"] == "toggles" and item[0] in self.toggles:
                    self.toggles[item[0]].set(bool(item[1].get()))
