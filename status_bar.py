"""
Fläche der Hauptleiste im Artwork-Stil: rechts die Karten des Decks, darauf Zustand (Zeichen, Text, Zusatz), ✕ und die
Knöpfe. Läuft ein Vorgang, zieht ein Lichtstreifen darüber; bei einem Import wird das Deckbild von links nach rechts
farbig. Danach steht alles wieder still.
"""

import tkinter as tk
from typing import Callable, Optional, Sequence

from PIL import Image

import artwork
import motion
from rounded_button import icon_button
from ui_parts import Meter, add_tip
from window_style import BG, GOOD, SIZE_SMALL, SIZE_TEXT, TEXT, WARN

BUTTONS_Y, GAP, PAD = 34, 7, 12  # Oberkante der Knöpfe, Abstand dazwischen, Rand (1080p)
TEXT_Y, TEXT_X, EMBLEM = 18, 44, 24
FLASH_MS = 1100


class StatusBar(artwork.Banner):
    def __init__(self, master: tk.Misc, scale: float, on_close: Callable[[], None]):
        super().__init__(master, scale, 1)
        self.on_colors = self._color_meter
        self.codes: tuple = ()
        self.share: Optional[float] = None    # Import: so viel vom Deckbild ist schon farbig (None = alles)
        self._alarm = self._finished = False
        self._full: Optional[Image.Image] = None
        self._gray: Optional[Image.Image] = None
        self._grow = None
        self.light = None                     # laufender Lichtstreifen, None = Ruhe
        self._edge_mark = self.create_rectangle(0, 0, 0, 0, fill=WARN, width=0, state=tk.HIDDEN)
        self.status = self.text(PAD, TEXT_Y, SIZE_TEXT, bold=True, fg=GOOD, anchor="w")
        self.detail = self.text(PAD, TEXT_Y, SIZE_SMALL, fg=artwork.SOFT, anchor="w")
        self.emblem = artwork.Emblem(self, int(PAD * scale), int((TEXT_Y - EMBLEM / 2) * scale), int(EMBLEM * scale))
        self.meter = Meter(self, TEXT, max(2, int(3 * scale)))
        self.meter.config(bg=BG)
        self.close_btn = icon_button(self, "\uE8BB", on_close, scale, role="danger", size=SIZE_SMALL - 2)
        add_tip(self.close_btn, "Schließen", scale)
        self.put(self.close_btn, 6, 5, right=True)

    def _color_meter(self, colors: tuple) -> None:
        self.meter.tint = colors[0]
        self.meter.set(self.meter.value, colors[0])

    # ── Knöpfe ──
    def row_width(self, buttons: Sequence[tk.Widget]) -> int:
        return sum(b.winfo_reqwidth() for b in buttons) + int(GAP * self.s) * (len(buttons) - 1) + int(2 * PAD * self.s)

    def show_row(self, buttons: Sequence[tk.Widget], others: Sequence[tk.Widget]) -> None:
        """Diese Knöpfe von links nach rechts zeigen, die anderen nicht."""
        for button in others:
            button.place_forget()
        self._widgets = [w for w in self._widgets if w[0] not in others]
        x = PAD * self.s
        for button in buttons:
            self.put(button, x / self.s, BUTTONS_Y)
            x += button.winfo_reqwidth() + int(GAP * self.s)

    def fit(self, buttons: Sequence[tk.Widget]) -> None:
        """Höhe nach den Knöpfen: so flach wie möglich, damit die Leiste nicht in die Kartenliste ragt."""
        self.config(height=int(BUTTONS_Y * self.s) + max(b.winfo_reqheight() for b in buttons) + int(8 * self.s))
        self._look()

    # ── Bild ──
    def show_deck(self, codes: Sequence[str]) -> None:
        self.codes = tuple(codes)
        self._look()

    def _look(self) -> None:
        height = (int(self.cget("height")) + .5) / self.s  # genau so viele Pixel
        if self._alarm:
            self.show(artwork.Look((), height, ground=("#3a3222", BG), vertical=False))
        else:
            self.show(artwork.Look(self.codes, height, band=230, strip=92))

    def _change(self, new: Image.Image, animate: bool) -> None:
        self._full, self._gray = new, artwork.gray(new, .42)
        super()._change(self._mixed(), animate)
        self.coords(self._edge_mark, 0, 0, max(3, int(4 * self.s)), new.height)

    def _mixed(self) -> Image.Image:
        """Deckbild, bis zum Fortschritt farbig (die Grenze ist so schräg wie die Streifen)."""
        if self.share is None:
            return self._full
        width, height = self._full.size
        start, lean = width - int(230 * self.s), 24 * self.s
        x = start + (width + lean - start) * self.share
        mask = artwork._slanted(self._full.size, [(0, 0), (x, 0), (x - lean, height), (0, height)])
        return Image.composite(self._full, self._gray, mask)

    def _set_share(self, share: Optional[float]) -> None:
        self.share = share
        if self._full is not None and self._photo is not None:
            if self._wipe is not None:
                self._wipe.cancel()
            self.picture = self._mixed()
            self._photo.paste(self.picture)

    # ── Zustand ──
    def state(self, text: str, color: str, kind: Optional[str], detail: str = "") -> None:
        """kind: Zeichen vor dem Text (artwork.EMBLEMS), None = keins."""
        alarm = kind == "bell"
        if alarm != self._alarm:
            self._alarm = alarm
            self.itemconfigure(self._edge_mark, state=tk.NORMAL if alarm else tk.HIDDEN)
            self._look()
        self.emblem.show(kind)
        self.status.config(text=text, fg=color)
        self.status.move(int((TEXT_X if kind else PAD) * self.s), int(TEXT_Y * self.s))
        self.detail.config(text=detail)
        self.detail.move(self.status.right() + int(8 * self.s), int(TEXT_Y * self.s))
        if self._finished and kind == "good":
            artwork.sweep(self, FLASH_MS, above=self._item)  # einmal, dann Ruhe
        self._finished = False

    def appear(self) -> None:
        """Die Leiste wird gerade sichtbar: Erst jetzt kann jemand die Glocke läuten sehen."""
        if self.emblem.kind == "bell":
            self.emblem.show(None)
            self.emblem.show("bell")

    def progress(self, share: float, again: Callable[[], bool]) -> None:
        """Balken unten und Licht, solange again() gilt; mit begin_import wird auch das Bild farbig."""
        if not self.meter.winfo_manager():
            self.meter.place(x=0, rely=1, relwidth=1, anchor="sw")
        if share != self.meter.value:
            self.meter.set(share)
        if self.share is not None and share > self._target:
            start, self._target = self.share, share
            if self._grow is not None:
                self._grow.cancel()
            self._grow = motion.tween(self, motion.SLOW, lambda q: self._set_share(start + (share - start) * q))
        if self.light is None:
            self.light = artwork.sweep(self, again=again, above=self._item)

    def begin_import(self) -> None:
        self._target = 0.0
        self._set_share(0.0)

    def end(self) -> None:
        artwork.stop_sweep(self)
        if self._grow is not None:
            self._grow.cancel()
        self.light = self._grow = None
        self._set_share(None)
        self._finished = True
        self.meter.set(0.0)
        self.meter.config(bg=BG)
        self.meter.place_forget()
