"""
Dunkles Auswahlmenü mit abgerundetem Rahmen (statt des nativen Windows-Menüs, dessen Rahmen Tk nicht färben kann).
Gleiche Schnittstelle wie tk.Menu für das, was das Overlay braucht: add_command, add_radiobutton,
add_checkbutton, invoke(index). RoundedButton(menu=…) klappt es über dem Button auf, popup_at(x, y) mit der
unteren rechten Ecke an einem Punkt (Tray-Menü). Zusätzlich: add_label (Kopfzeile, optional mit Versions-Badge),
add_separator und optionale Symbole (Segoe MDL2 Assets) sowie Mini-Schalter rechts für Checkbuttons.
"""

import tkinter as tk
import tkinter.font as tkfont
from typing import Callable, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageTk

import motion
import win_api
from rounded_button import SUPERSAMPLE, render_body
from window_style import (BG, GOOD, HIGHLIGHT, INK, LINE, MUTED, PANEL, RADIUS_SMALL, RAIL, SIZE_SMALL, SIZE_TEXT, TEXT,
                          TRACK, ClickOutside, apply_frame, font as window_font, icon_font, no_activate)

RADIUS = 6
HOVER_BG = motion.mix(PANEL, HIGHLIGHT, 0.35)


def _render_toggle(width: int, height: int, pos: float, background: str) -> Image.Image:
    """Kleiner abgerundeter Schalter (0 = aus, grau … 1 = an, grün), 4-fach geglättet auf `background`."""
    s = SUPERSAMPLE
    image = Image.new("RGB", (width * s, height * s), background)
    draw = ImageDraw.Draw(image)
    track, border = motion.mix(HIGHLIGHT, GOOD, pos), motion.mix(TRACK, GOOD, pos)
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
        self._images: Dict[tuple, ImageTk.PhotoImage] = {}  # Hover-/Badge-/Schalter-Bilder (Referenz halten)
        self.items: List[dict] = []
        self.window: Optional[tk.Toplevel] = None

    # ── tk.Menu-kompatibel ──
    def add_command(self, label: str, command: Callable, hover: str = HOVER_BG, icon: str = "",
                    fg: Optional[str] = None, hover_fg: Optional[str] = None,
                    fill: Optional[str] = None, border: Optional[str] = None):
        self.items.append({"label": label, "command": command, "hover": hover, "icon": icon,
                           "fg": fg, "hover_fg": hover_fg, "fill": fill, "border": border})

    def add_label(self, label: str, badge: str = ""):
        """Nicht klickbare Kopf- oder Hinweiszeile (optional mit Badge rechts, z. B. Versionsnummer)."""
        self.items.append({"label": label, "command": None, "disabled": True, "badge": badge})

    def add_separator(self):
        self.items.append({"separator": True})

    def add_radiobutton(self, label: str, value, variable: tk.Variable, command: Optional[Callable] = None,
                        icon: str = ""):
        self.items.append({"label": label, "command": command, "value": value, "variable": variable, "icon": icon})

    def add_checkbutton(self, label: str, variable: tk.BooleanVar, command: Optional[Callable] = None,
                        icon: str = ""):
        """Ein/Aus-Eintrag: Klick schaltet `variable` um, rechts sitzt ein kleiner Schalter."""
        self.items.append({"label": label, "command": command, "variable": variable, "toggle": True, "icon": icon})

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
        Bleibt im Arbeitsbereich (ohne Taskleiste). Ein offenes Menü wird ersetzt."""
        self.close()

        def place(win: tk.Toplevel) -> Tuple[int, int]:
            width, height = win.winfo_reqwidth(), win.winfo_reqheight()
            left, top, right, bottom = win_api.work_area() or (0, 0, win.winfo_screenwidth(), win.winfo_screenheight())
            return max(left, min(x - width, right - width)), max(top, min(y - height, bottom - height))
        self._open(place, None)

    def _open(self, place: Callable[[tk.Toplevel], Tuple[int, int]], anchor: Optional[tk.Widget]) -> None:
        s = self.scale
        win = tk.Toplevel(self.master, bg=BG)
        win.withdraw()  # erst zeigen, wenn es platziert ist (sonst kurz oben links → Taskleiste im Vollbild)
        win.overrideredirect(True)
        win.wm_attributes("-topmost", True)
        body = tk.Frame(win, bg=BG, padx=int(6 * s), pady=int(5 * s))
        body.pack()
        text_font = tkfont.Font(root=self.master, font=self.font or "TkDefaultFont")
        head_font = tkfont.Font(root=self.master, font=window_font(SIZE_SMALL, s, bold=True))
        badge_font = tkfont.Font(root=self.master, font=window_font(SIZE_SMALL, s))
        glyph_font = icon_font(SIZE_TEXT, s)
        has_icons = any(item.get("icon") for item in self.items)
        marks = any("variable" in item and not item.get("toggle") for item in self.items)
        pad_x = int(9 * s)
        icon_w = int(22 * s) if has_icons else 0
        mark_w = 2 * text_font.measure("0") if marks else 0
        left_w = max(icon_w, mark_w)
        toggle_w, toggle_h = int(28 * s), int(16 * s)
        widths = []
        for item in self.items:
            if item.get("separator"):
                continue
            label = item.get("label", "")
            if item.get("disabled"):
                badge = item.get("badge", "")
                if badge:
                    widths.append(pad_x + head_font.measure(label) + int(16 * s)
                                  + badge_font.measure(badge) + int(12 * s) + pad_x)
                else:
                    widths.append(pad_x + text_font.measure(label) + pad_x)
            else:
                right_extra = (toggle_w + int(16 * s)) if item.get("toggle") else int(10 * s)
                widths.append(pad_x + left_w + text_font.measure(label) + right_extra + pad_x)
        width = max(widths, default=int(120 * s))
        for index, item in enumerate(self.items):
            if item.get("separator"):
                tk.Frame(body, height=1, bg=LINE).pack(fill=tk.X, padx=int(5 * s), pady=int(5 * s))
            else:
                self._add_row(body, index, item, text_font, head_font, badge_font, glyph_font,
                              width, pad_x, left_w, marks, toggle_w, toggle_h)
        win.update_idletasks()
        x, y = place(win)
        win.geometry(f"+{x}+{max(0, y)}")
        win.deiconify()
        apply_frame(win)
        no_activate(win)  # Master Duel bleibt aktiv (sonst Taskleiste über dem Spiel)
        self.window = win
        ClickOutside(win, anchor or win, self.close, lambda: self.is_open)

    def close(self) -> None:
        if self.is_open:
            self.window.destroy()
        self.window = None

    def _photo(self, key: tuple, make: Callable[[], Image.Image]) -> ImageTk.PhotoImage:
        if key not in self._images:
            self._images[key] = ImageTk.PhotoImage(make(), master=self.master)
        return self._images[key]

    def _add_row(self, parent: tk.Frame, index: int, item: dict, text_font: tkfont.Font, head_font: tkfont.Font,
                 badge_font: tkfont.Font, glyph_font: tuple, width: int, pad_x: int, left_w: int, marks: bool,
                 toggle_w: int, toggle_h: int) -> None:
        """Eine Zeile als Canvas: Text/Icon/Schalter darüber, darunter bei Hover die abgerundete Fläche."""
        s = self.scale
        disabled = item.get("disabled", False)
        badge = item.get("badge", "") if disabled else ""
        if disabled and badge:
            height = max(head_font.metrics("linespace"), badge_font.metrics("linespace")) + int(10 * s)
        else:
            height = text_font.metrics("linespace") + 2 * self.row_pady
        row = tk.Canvas(parent, width=width, height=height, bg=BG, highlightthickness=0, bd=0,
                        cursor="arrow" if disabled else "hand2")
        row.pack()
        if disabled:
            if badge:
                row.create_text(pad_x, height // 2, text=item["label"], anchor="w", font=head_font, fill=TEXT)
                bw = badge_font.measure(badge) + int(10 * s)
                bh = badge_font.metrics("linespace") + int(4 * s)
                bx, by = width - pad_x - bw, (height - bh) // 2
                img = self._photo(("badge", bw, bh), lambda: render_body(bw, bh, RADIUS_SMALL + 1, RAIL, LINE, BG))
                row.create_image(bx, by, image=img, anchor="nw")
                row.create_text(bx + bw // 2, height // 2, text=badge, font=badge_font, fill=MUTED)
            else:
                row.create_text(pad_x, height // 2, text=item["label"], anchor="w", font=text_font, fill=MUTED)
            return

        is_toggle = bool(item.get("toggle"))
        checked = not is_toggle and "variable" in item and item["variable"].get() == item["value"]
        idle_fill = item.get("fill")
        idle_border = item.get("border") or idle_fill
        hover_color = item.get("hover", HOVER_BG)
        fg = item.get("fg") or TEXT
        hover_fg = item.get("hover_fg") or (TEXT if fg != GOOD else GOOD)
        icon_fg = item.get("fg") or MUTED
        hover_icon_fg = item.get("hover_fg") or (TEXT if fg != GOOD else GOOD)

        if idle_fill:
            idle_img = self._photo(("body", idle_fill, idle_border, width, height),
                                   lambda: render_body(width, height, RADIUS, idle_fill, idle_border, BG))
            row.create_image(0, 0, image=idle_img, anchor="nw")
        hover_border = idle_border if idle_fill else hover_color
        hover_img = self._photo(("body", hover_color, hover_border, width, height),
                                lambda: render_body(width, height, RADIUS, hover_color, hover_border, BG))
        hover_bg = row.create_image(0, 0, image=hover_img, anchor="nw", state="hidden")

        icon_id = None
        glyph = item.get("icon", "")
        if glyph:
            icon_id = row.create_text(pad_x + int(7 * s), height // 2, text=glyph, fill=icon_fg, font=glyph_font)
        elif marks:
            row.create_text(pad_x + left_w // 2 - int(2 * s), height // 2, text="✓" if checked else "",
                            fill=GOOD, font=text_font)

        text_id = row.create_text(pad_x + left_w, height // 2, text=item["label"], anchor="w", font=text_font, fill=fg)

        pos, ground, tween = float(item["variable"].get()) if is_toggle else 0.0, idle_fill or BG, None

        def toggle_image() -> ImageTk.PhotoImage:
            step = round(pos * 16) / 16  # wenige Stufen, jede ist ein Bild
            return self._photo(("toggle", toggle_w, toggle_h, step, ground),
                               lambda: _render_toggle(toggle_w, toggle_h, step, ground))

        toggle_id = None
        if is_toggle:
            tx, ty = width - pad_x - toggle_w, (height - toggle_h) // 2
            toggle_id = row.create_image(tx, ty, image=toggle_image(), anchor="nw")

        def on_enter(_event):
            nonlocal ground
            row.itemconfigure(hover_bg, state="normal")
            row.itemconfigure(text_id, fill=hover_fg)
            if icon_id is not None:
                row.itemconfigure(icon_id, fill=hover_icon_fg)
            if toggle_id is not None:
                ground = hover_color
                row.itemconfigure(toggle_id, image=toggle_image())

        def on_leave(_event):
            nonlocal ground
            row.itemconfigure(hover_bg, state="hidden")
            row.itemconfigure(text_id, fill=fg)
            if icon_id is not None:
                row.itemconfigure(icon_id, fill=icon_fg)
            if toggle_id is not None:
                ground = idle_fill or BG
                row.itemconfigure(toggle_id, image=toggle_image())

        def on_click(_event):
            nonlocal tween
            self.invoke(index)
            if toggle_id is None or not self.is_open:
                return
            start, end = pos, float(item["variable"].get())

            def step(q: float) -> None:
                nonlocal pos
                pos = start + (end - start) * q
                row.itemconfigure(toggle_id, image=toggle_image())
            if tween is not None:
                tween.cancel()
            tween = motion.tween(row, motion.STANDARD, step)

        row.bind("<Enter>", on_enter)
        row.bind("<Leave>", on_leave)
        row.bind("<ButtonRelease-1>", on_click)
