"""
Dunkles Auswahlmenü mit abgerundetem Rahmen (statt des nativen Windows-Menüs, dessen Rahmen Tk nicht färben kann).
Gleiche Schnittstelle wie tk.Menu für das, was das Overlay braucht: add_command, add_radiobutton,
add_checkbutton, invoke(index). RoundedButton(menu=…) klappt es über dem Button auf, popup_at(x, y) mit der
unteren rechten Ecke an einem Punkt (Tray-Menü). Zusätzlich: add_label (Kopfzeile, optional mit Version rechts),
add_separator/add_gap, Symbole (Segoe MDL2 Assets) und Mini-Schalter rechts für Checkbuttons. Einträge mit tint oder
primary sind einzelne umrandete Knöpfe mit farbigem Symbolfeld.
"""

import tkinter as tk
import tkinter.font as tkfont
from typing import Callable, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageTk

import motion
import win_api
from rounded_button import SUPERSAMPLE, render_body
from window_style import (BG, EDGE, GOOD, HIGHLIGHT, INK, LINE, MUTED, PANEL, SIZE_HEAD, SIZE_SMALL, SIZE_TEXT,
                          SIZE_TITLE, TEXT, ClickOutside, apply_frame, font as window_font, icon_font, no_activate,
                          set_alpha)

RADIUS = 6
HOVER_BG = motion.mix(PANEL, HIGHLIGHT, 0.35)
IDLE, HOVER, PRESSED = range(3)


def _button_colors(item: dict, state: int) -> Tuple[str, str, str, str, str]:
    """(Symbolfeld, Symbol, Fläche, Rand, Schrift) eines Knopfes: in Ruhe gedämpft, erst unter der Maus kräftiger."""
    if item.get("primary"):
        fill = TEXT if state == IDLE else "#ffffff"
        return fill, INK, fill, fill, INK
    tint = item["tint"]
    if state == IDLE:
        return motion.mix(BG, tint, 0.38), motion.mix(tint, "#ffffff", 0.45), PANEL, EDGE, TEXT
    return (motion.mix(BG, tint, 0.62), "#ffffff", motion.mix(PANEL, tint, 0.22 if state == HOVER else 0.36),
            motion.mix(tint, "#ffffff", 0.2), "#ffffff")


def _render_button(width: int, height: int, field_w: int, field: str, fill: str, border: str,
                   inset: int) -> Image.Image:
    """Knopf mit Symbolfeld links; inset: ringsum so viele Pixel kleiner (gedrückt)."""
    image = render_body(width, height, RADIUS, fill, border, BG, inset)
    image.paste(render_body(width, height, RADIUS, field, border, BG, inset).crop((0, 0, field_w, height)))
    ImageDraw.Draw(image).line([field_w, inset, field_w, height - 1 - inset], fill=border)
    return image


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


class DarkMenu:
    def __init__(self, master: tk.Misc, font=None, gap: int = 4, row_pady: int = 3, scale: float = 1.0):
        self.master = master
        self.font = font
        self.gap = gap  # Abstand zum Button
        self.row_pady = row_pady  # Luft über/unter dem Text je Eintrag (Tray-Menü: größer)
        self.scale = scale
        self._images: Dict[tuple, ImageTk.PhotoImage] = {}  # Flächen und Schalter (Referenz halten)
        self.items: List[dict] = []
        self.window: Optional[tk.Toplevel] = None

    # ── tk.Menu-kompatibel ──
    def add_command(self, label: str, command: Callable, icon: str = "", tint: str = "", primary: bool = False):
        """tint: Farbe des Symbolfelds, primary: heller Hauptknopf – beides macht aus der Zeile einen Knopf."""
        self.items.append({"label": label, "command": command, "icon": icon, "tint": tint, "primary": primary})

    def add_label(self, label: str, badge: str = ""):
        """Nicht klickbare Kopf- oder Hinweiszeile (optional mit Text rechts, z. B. Versionsnummer)."""
        self.items.append({"label": label, "command": None, "disabled": True, "badge": badge})

    def add_separator(self):
        self.items.append({"separator": True})

    def add_gap(self):
        """Abstand ohne Linie (zwischen Knöpfen)."""
        self.items.append({"separator": True, "gap": True})

    def add_radiobutton(self, label: str, value, variable: tk.Variable, command: Optional[Callable] = None,
                        icon: str = ""):
        self.items.append({"label": label, "command": command, "value": value, "variable": variable, "icon": icon})

    def add_checkbutton(self, label: str, variable: tk.BooleanVar, command: Optional[Callable] = None,
                        icon: str = "", tint: str = ""):
        """Ein/Aus-Eintrag: Klick schaltet `variable` um, rechts sitzt ein kleiner Schalter."""
        self.items.append({"label": label, "command": command, "variable": variable, "toggle": True, "icon": icon,
                           "tint": tint})

    def invoke(self, index: int):
        item = self.items[index]
        if not item.get("toggle"):  # ein Schalter springt nur um, das Menü bleibt offen
            self.close()
        if item.get("toggle"):
            item["variable"].set(not item["variable"].get())
        elif "variable" in item:
            item["variable"].set(item["value"])
        if item["command"]:
            return item["command"]()
        return None

    # ── Anzeige ──
    @property
    def is_open(self) -> bool:
        return self.window is not None and bool(self.window.winfo_exists())

    def popup_above(self, widget: tk.Widget) -> None:
        """Öffnet das Menü bündig über `widget` (das Overlay sitzt am unteren Bildschirmrand)."""
        if self.is_open:
            self.close()  # zweiter Klick auf den Button schließt
            return

        def place(win: tk.Toplevel) -> Tuple[int, int]:
            # Breiter als der Button → rechtsbündig, damit es nicht über den Bildschirmrand hinausragt
            x = min(widget.winfo_rootx(), widget.winfo_rootx() + widget.winfo_width() - win.winfo_reqwidth())
            return x, widget.winfo_rooty() - win.winfo_reqheight() - self.gap
        self._open(place, widget)

    def popup_at(self, x: int, y: int) -> None:
        """Öffnet das Menü mit der unteren rechten Ecke bei (x, y) – so gehen Tray-Menüs über der Taskleiste auf.
        Bleibt im Arbeitsbereich (ohne Taskleiste). Ein offenes Menü wird ersetzt. Gleitet aus Richtung des Punkts
        herein (Animation aus: sofort da)."""
        self.close()

        def place(win: tk.Toplevel) -> Tuple[int, int]:
            width, height = win.winfo_reqwidth(), win.winfo_reqheight()
            left, top, right, bottom = win_api.work_area() or (0, 0, win.winfo_screenwidth(), win.winfo_screenheight())
            return max(left, min(x - width, right - width)), max(top, min(y - height, bottom - height))
        self._open(place, None, slide_from=y)

    def _open(self, place: Callable[[tk.Toplevel], Tuple[int, int]], anchor: Optional[tk.Widget],
              slide_from: Optional[int] = None) -> None:
        s = self.scale
        win = tk.Toplevel(self.master, bg=BG)
        win.withdraw()  # erst zeigen, wenn es platziert ist (sonst kurz oben links → Taskleiste im Vollbild)
        win.overrideredirect(True)
        win.wm_attributes("-topmost", True)
        buttons = any(item.get("tint") or item.get("primary") for item in self.items)
        body = tk.Frame(win, bg=BG, padx=int((10 if buttons else 6) * s), pady=int(5 * s))
        body.pack()
        text_font = tkfont.Font(root=self.master, font=self.font or "TkDefaultFont")
        head_font = tkfont.Font(root=self.master, font=window_font(SIZE_TITLE, s, bold=True))
        badge_font = tkfont.Font(root=self.master, font=window_font(SIZE_SMALL, s))
        glyph_font = icon_font(SIZE_HEAD - 1 if buttons else SIZE_TEXT, s)
        marks = any("variable" in item and not item.get("toggle") for item in self.items)
        row_h = text_font.metrics("linespace") + 2 * self.row_pady
        pad_x = int((12 if buttons else 9) * s)
        if buttons:
            left_w = row_h + int(5 * s)  # Symbolfeld
        else:
            left_w = max(int(22 * s) if any(item.get("icon") for item in self.items) else 0,
                         2 * text_font.measure("0") if marks else 0)
        toggle_w, toggle_h = int(28 * s), int(16 * s)
        width = int(120 * s) if not self.items else 0
        for item in self.items:
            if item.get("separator"):
                continue
            label = item["label"]
            if item.get("badge"):
                need = head_font.measure(label) + int(16 * s) + badge_font.measure(item["badge"]) + 2 * pad_x
            elif item.get("disabled"):
                need = text_font.measure(label) + 2 * pad_x
            else:
                need = left_w + text_font.measure(label) + int(10 * s) + 2 * pad_x
                if item.get("toggle"):
                    need += toggle_w + int(10 * s)
            width = max(width, need)
        for index, item in enumerate(self.items):
            if item.get("gap"):
                tk.Frame(body, height=int(8 * s), bg=BG).pack()
            elif item.get("separator"):
                tk.Frame(body, height=1, bg=LINE).pack(fill=tk.X, padx=int(5 * s), pady=int(5 * s))
            elif item.get("disabled"):
                self._add_head(body, item, text_font, head_font, badge_font, width, pad_x // 2 if buttons else pad_x)
            else:
                self._add_row(body, index, item, text_font, glyph_font, width, row_h, pad_x, left_w, marks,
                              toggle_w, toggle_h)
        win.update_idletasks()
        x, y = place(win)
        y = max(0, y)
        slide = slide_from is not None and motion.enabled()
        if slide:
            win.wm_attributes("-alpha", 0.0)
        win.geometry(f"+{x}+{y}")
        win.deiconify()
        apply_frame(win)
        no_activate(win)  # Master Duel bleibt aktiv (sonst Taskleiste über dem Spiel)
        self.window = win
        if slide:
            way = int(14 * s) * (1 if slide_from > y + win.winfo_reqheight() // 2 else -1)

            def step(q: float) -> None:
                win.geometry(f"+{x}+{y + round(way * (1 - q))}")
                set_alpha(win, q)
            step(0.0)
            motion.tween(win, motion.STANDARD, step)
        ClickOutside(win, anchor or win, self.close, lambda: self.is_open)

    def close(self) -> None:
        if self.is_open:
            self.window.destroy()
        self.window = None

    def _photo(self, key: tuple, make: Callable[[], Image.Image]) -> ImageTk.PhotoImage:
        if key not in self._images:
            self._images[key] = ImageTk.PhotoImage(make(), master=self.master)
        return self._images[key]

    def _add_head(self, parent: tk.Frame, item: dict, text_font: tkfont.Font, head_font: tkfont.Font,
                  badge_font: tkfont.Font, width: int, pad_x: int) -> None:
        """Kopfzeile (Name links, Version rechts) oder einfache Hinweiszeile."""
        badge = item.get("badge", "")
        height = (head_font.metrics("linespace") + int(16 * self.scale) if badge
                  else text_font.metrics("linespace") + 2 * self.row_pady)
        row = tk.Canvas(parent, width=width, height=height, bg=BG, highlightthickness=0, bd=0)
        row.pack()
        row.create_text(pad_x, height // 2, text=item["label"], anchor="w", font=head_font if badge else text_font,
                        fill=TEXT if badge else MUTED)
        if badge:
            row.create_text(width - pad_x, height // 2, text=badge, anchor="e", font=badge_font, fill=MUTED)

    def _add_row(self, parent: tk.Frame, index: int, item: dict, text_font: tkfont.Font, glyph_font: tuple,
                 width: int, height: int, pad_x: int, left_w: int, marks: bool, toggle_w: int, toggle_h: int) -> None:
        """Ein klickbarer Eintrag als Canvas: Fläche, darüber Symbol, Text und Schalter. Reagiert schon beim Drücken,
        ausgelöst wird beim Loslassen über dem Eintrag (daneben loslassen = abbrechen)."""
        s = self.scale
        button = bool(item.get("tint") or item.get("primary"))
        row = tk.Canvas(parent, width=width, height=height, bg=BG, highlightthickness=0, bd=0, cursor="hand2")
        row.pack(pady=(0, int(5 * s)) if button else 0)
        is_toggle = bool(item.get("toggle"))
        checked = not is_toggle and "variable" in item and item["variable"].get() == item["value"]

        def look(state: int) -> Tuple[Optional[ImageTk.PhotoImage], str, str, str]:
            """(Bild der Fläche, Farbe der Fläche, Symbolfarbe, Schriftfarbe)"""
            if button:
                field, glyph, fill, border, fg = _button_colors(item, state)
                key = (width, height, left_w, field, fill, border, int(state == PRESSED))
                return self._photo(("button", *key), lambda: _render_button(*key)), fill, glyph, fg
            if state == IDLE:
                return None, BG, MUTED, TEXT
            fill = HOVER_BG if state == HOVER else HIGHLIGHT
            return (self._photo(("body", fill, width, height),
                                lambda: render_body(width, height, RADIUS, fill, fill, BG)), fill, TEXT, TEXT)

        body_id = row.create_image(0, 0, anchor="nw")
        icon_id = row.create_text(left_w // 2 if button else pad_x + int(7 * s), height // 2,
                                  text=item.get("icon", ""), font=glyph_font)
        if marks and checked:
            row.create_text(pad_x + left_w // 2 - int(2 * s), height // 2, text="✓", fill=GOOD, font=text_font)
        text_id = row.create_text(pad_x + left_w, height // 2, text=item["label"], anchor="w", font=text_font)
        toggle_id = row.create_image(width - pad_x - toggle_w, (height - toggle_h) // 2,
                                     anchor="nw") if is_toggle else None
        pos, ground, tween = float(item["variable"].get()) if is_toggle else 0.0, BG, None

        def draw_toggle() -> None:
            step = round(pos * 16) / 16  # wenige Stufen, jede ist ein Bild
            row.itemconfigure(toggle_id, image=self._photo(
                ("toggle", toggle_w, toggle_h, step, ground),
                lambda: _render_toggle(toggle_w, toggle_h, step, ground)))

        def show(state: int) -> None:
            nonlocal ground
            image, ground, glyph_fg, fg = look(state)
            row.itemconfigure(body_id, image=image or "")
            row.itemconfigure(icon_id, fill=glyph_fg)
            row.itemconfigure(text_id, fill=fg)
            if is_toggle:
                draw_toggle()

        def on_release(event):
            nonlocal tween
            if not (0 <= event.x < width and 0 <= event.y < height):
                return
            show(HOVER)
            self.invoke(index)
            if not is_toggle or not self.is_open:
                return
            start, end = pos, float(item["variable"].get())

            def step(q: float) -> None:
                nonlocal pos
                pos = start + (end - start) * q
                draw_toggle()
            if tween is not None:
                tween.cancel()
            tween = motion.tween(row, motion.STANDARD, step)

        show(IDLE)
        row.bind("<Enter>", lambda _e: show(HOVER))
        row.bind("<Leave>", lambda _e: show(IDLE))
        row.bind("<ButtonPress-1>", lambda _e: show(PRESSED))
        row.bind("<ButtonRelease-1>", on_release)
