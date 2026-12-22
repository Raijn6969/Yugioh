"""
Info-Fenster neben einer Karte im Deck-Editor (Mouseover): Kartenbild, Name, Starter/Handtrap und die Ziehchancen.

Die Balken laufen kurz hoch (Option „Animation“). Das Fenster nimmt Master Duel nie den Fokus und lässt Mausklicks
durch. Es wird nur einmal erzeugt und durch Verschieben ein-/ausgeblendet, weil das Neu-Anzeigen eines Fensters unter
Windows den Fokus stehlen kann.
"""

import time
import tkinter as tk
from typing import Callable, List, NamedTuple, Optional, Tuple

import card_images
import motion
import win_api
from rounded_button import shared_body
from window_style import (BG, INK, MUTED, PANEL, RADIUS, SIZE_SMALL, SIZE_TEXT, SIZE_TITLE, TEXT, TRACK, WARN,
                          apply_frame, font)

ALPHA = 0.99  # < 1: Fenster bleibt 'layered' – nur dann gehen Mausklicks hindurch (WS_EX_TRANSPARENT)
WIDTH = 304
PICTURE = (58, 85)


class HoverRow(NamedTuple):
    label: str
    value: str
    bar: Optional[float] = None  # 0–1: Balken für Wahrscheinlichkeiten


class HoverContent(NamedTuple):
    title: str
    subtitle: str
    rows: List[HoverRow]
    badges: Tuple[Tuple[str, str], ...] = ()   # Schilder: (Text, Farbe), z. B. ("Starter", GOOD)
    note: str = ""                             # Begründung zu den Schildern
    warning: str = ""
    picture: Optional[str] = None              # Passcode des Kartenbilds


class HoverCard:
    def __init__(self, master: tk.Misc, scale: float = 1.0, image_folder: str = card_images.FOLDER):
        self.s = scale
        self.width = int(WIDTH * scale)
        self.font_small = font(SIZE_SMALL, scale)
        self.font_strong = font(SIZE_TEXT, scale, bold=True)
        self.font_title = font(SIZE_TITLE, scale, bold=True)
        self.photos = card_images.PhotoCache(master, (int(PICTURE[0] * scale), int(PICTURE[1] * scale)), image_folder)

        self.win = tk.Toplevel(master, bg=BG)
        self.win.overrideredirect(True)
        self.win.wm_attributes("-topmost", True)
        # Transparenz nur einmal setzen: Ein-/Ausblenden über die Transparenz lässt Windows im Vollbild jedes Mal
        # umschalten, wie das Spielbild ausgegeben wird (ruckelt). Ausgeblendet wird durch Wegschieben.
        self.win.wm_attributes("-alpha", ALPHA)
        self.canvas = tk.Canvas(self.win, width=self.width, height=int(120 * scale), bg=BG,
                                highlightthickness=0, bd=0)
        self.canvas.pack()
        self.win.geometry("+-10000+-10000")
        self.win.update_idletasks()
        apply_frame(self.win)
        self._hwnd = None
        try:
            hwnd = self._hwnd = int(self.win.wm_frame(), 16)
            win_api.set_ex_style(hwnd, win_api.WS_EX_NOACTIVATE | win_api.WS_EX_TRANSPARENT | win_api.WS_EX_TOOLWINDOW)
        except (tk.TclError, ValueError, OSError):
            pass  # ohne die Stile funktioniert es trotzdem, nur evtl. mit Fokuswechsel

        self.visible = False
        self.hidden_at = 0.0                 # Zeitpunkt des letzten Ausblendens
        self.content: Optional[HoverContent] = None
        self._tween: Optional[motion.Tween] = None
        self._bars: List[tuple] = []         # (Canvas-Element, x, oben, Breite, unten, Anteil)
        self._anchor = (0, 0, 0, 0)
        self._geometry = ""                  # zuletzt gesetzte Position/Größe (nur bei Änderung neu setzen)

    # ── Steuerung ──
    def show(self, anchor: Tuple[int, int, int, int], name: str, compute: Callable[[], HoverContent]) -> None:
        """anchor: Bildschirm-Rechteck der Karte. compute() liefert die Werte."""
        self._cancel()
        self._anchor = anchor
        try:
            self.content = compute()
        except Exception as e:  # Werte kaputt → trotzdem etwas Sinnvolles zeigen
            self.content = HoverContent(name, "", [], warning=f"Werte nicht berechnet: {e}")
        self._draw(self.content)
        self.visible = True
        self._raise()
        self._tween = motion.tween(self.canvas, motion.SLOW, self._grow)

    def _raise(self) -> None:
        """Vor das Deck-Fenster/Overlay holen: Unter "immer oben"-Fenstern liegt vorne, was zuletzt aktiv war."""
        if self._hwnd:
            try:
                win_api.raise_topmost(self._hwnd)
            except OSError:
                pass

    def hide(self) -> None:
        self._cancel()
        if self.visible:
            self.win.geometry("+-10000+-10000")
            self._geometry = ""
            self.visible = False
            self.hidden_at = time.monotonic()

    def idle_for(self, seconds: float) -> bool:
        """Seit mindestens `seconds` unsichtbar? (dann liegt es sicher nicht mehr über dem Deck)"""
        return not self.visible and time.monotonic() - self.hidden_at >= seconds

    def destroy(self) -> None:
        self._cancel()
        try:
            self.win.destroy()
        except tk.TclError:
            pass

    def _cancel(self) -> None:
        if self._tween is not None:
            self._tween.cancel()
            self._tween = None

    def _grow(self, q: float) -> None:
        """Balken bis zum Anteil q (0–1) ihrer Länge zeigen."""
        for item, x, top, width, bottom, share in self._bars:
            self.canvas.coords(item, x, top, x + width * share * q, bottom)

    def _place(self, height: int) -> None:
        left, top, right, _ = self._anchor
        gap = int(10 * self.s)
        vx, vy, vw, vh = win_api.virtual_screen_rect()
        x = right + gap
        if x + self.width > vx + vw:
            x = left - gap - self.width  # rechts kein Platz → links neben die Karte
        y = max(vy, min(top - int(4 * self.s), vy + vh - height))
        geometry = f"{self.width}x{height}+{x}+{y}"
        if geometry != self._geometry:  # Fenster verschieben kostet über einem laufenden Spiel FPS
            self.canvas.config(height=height)
            self.win.geometry(geometry)
            self._geometry = geometry

    # ── Zeichnen ──
    def _text(self, x: int, y: int, text: str, color: str, font_: tuple, width: int) -> int:
        """Text zeichnen; liefert seine Unterkante."""
        return self.canvas.bbox(self.canvas.create_text(x, y, text=text, fill=color, font=font_, anchor="nw",
                                                        width=width))[3]

    def _draw(self, content: HoverContent) -> None:
        c, s, pad = self.canvas, self.s, int(13 * self.s)
        c.delete("all")
        self._images, self._bars = [], []
        x, y, bottom = pad, pad, pad
        self.photos.forget_missing()  # beim letzten Mal vielleicht noch nicht geladen
        photo = self.photos.get(content.picture) if content.picture else None
        if photo is not None:
            c.create_image(pad, pad, image=photo, anchor="nw")
            x, bottom = pad + self.photos.size[0] + int(12 * s), pad + self.photos.size[1]
        room = self.width - x - pad
        y = self._text(x, y - int(2 * s), content.title, TEXT, self.font_title, room)
        if content.subtitle:
            y = self._text(x, y + int(1 * s), content.subtitle, MUTED, self.font_small, room)
        y += int(8 * s)
        for text, color in content.badges:  # nebeneinander, sonst darunter
            label = c.create_text(0, 0, text=text, fill=TEXT if color == PANEL else INK, font=self.font_strong,
                                  anchor="center")
            x0, y0, x1, y1 = c.bbox(label)
            w, h = x1 - x0 + int(16 * s), y1 - y0 + int(4 * s)
            self._images.append(shared_body(c, w, h, RADIUS, color, color, BG))
            c.tag_lower(c.create_image(x, y, image=self._images[-1], anchor="nw"), label)
            c.coords(label, x + w // 2, y + h // 2)
            x += w + int(6 * s)
            bottom = max(bottom, y + h)
        y = max(y, bottom) + int(10 * s)

        inner = self.width - 2 * pad
        bar_x, bar_w, line = pad + int(82 * s), inner - int(82 * s) - int(54 * s), int(21 * s)
        for row in content.rows:
            mid = y + line // 2
            c.create_text(pad, mid, text=row.label, fill=MUTED, font=self.font_small, anchor="w")
            c.create_text(self.width - pad, mid, text=row.value, fill=TEXT, font=self.font_strong, anchor="e")
            if row.bar is not None:
                top, base = mid - int(3 * s), mid + int(4 * s)
                c.create_rectangle(bar_x, top, bar_x + bar_w, base, fill=TRACK, width=0)
                self._bars.append((c.create_rectangle(bar_x, top, bar_x, base, fill=TEXT, width=0),
                                   bar_x, top, bar_w, base, max(0.0, min(1.0, row.bar))))
            y += line
        for text, color in ((content.note, MUTED), (content.warning, WARN)):
            if text:
                y = self._text(pad, y + int(6 * s), text, color, self.font_small, inner)
        self._place(y + pad)
