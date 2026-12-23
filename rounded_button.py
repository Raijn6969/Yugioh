"""
Abgerundete Knöpfe mit dünnem, gut sichtbarem Rand (Nachbarn bleiben klar getrennt).

Tk-Buttons können keine runden Ecken. Deshalb zeichnet Pillow den Button-Körper geglättet
(4-fach vergrößert, dann verkleinert) als Bild, und Tk legt den Text scharf darüber.
Verhält sich nach außen wie ein tk.Button: config(text=, bg=, fg=, state=, command=),
cget(...), invoke(). Mit menu=… öffnet ein Klick stattdessen ein Auswahlmenü (nach oben).
Unter der Maus blendet die Füllung weich über, beim Drücken wird der Knopf einen Pixel kleiner.
"""

import tkinter as tk

from PIL import Image, ImageDraw, ImageTk

import motion
from window_style import (EDGE, MUTED, PANEL, PRIMARY_END, RADIUS, ROLES, SIZE_SMALL, SIZE_TEXT, TEXT, font as window_font,
                          icon_font, shared_font)

SUPERSAMPLE = 4  # Zeichen-Vergrößerung für glatte Rundungen
SHARED_MAX = 1200  # so viele verschiedene Körper (Größe/Farbe) hält der gemeinsame Zwischenspeicher je Fenster-Wurzel
FADE_STEPS = 18  # Zwischenfarben beim Überblenden: je Bild bei 144 Hz eine (jede ist ein Bild im gemeinsamen Speicher)


def _shade(hex_color: str, factor: float) -> str:
    """factor > 1 heller (Richtung Weiß), < 1 dunkler."""
    channels = [int(hex_color[i:i + 2], 16) for i in (1, 3, 5)]
    if factor >= 1:
        channels = [c + (255 - c) * (factor - 1) for c in channels]
    else:
        channels = [c * factor for c in channels]
    return "#" + "".join(f"{max(0, min(255, round(c))):02x}" for c in channels)


def render_body(width: int, height: int, radius: int, fill: str, border: str, background: str,
                inset: int = 0, end: str = "") -> Image.Image:
    """Abgerundetes Rechteck mit 1-px-Rand, geglättet, auf dem Hintergrund des Fensters. inset: ringsum so viele
    Pixel kleiner (gedrückter Knopf). end: Farbe, in die die Füllung nach rechts ausläuft."""
    s = SUPERSAMPLE
    image = Image.new("RGB", (width * s, height * s), background)
    draw = ImageDraw.Draw(image)
    o = inset * s
    draw.rounded_rectangle([o, o, width * s - 1 - o, height * s - 1 - o], radius=radius * s, fill=border)
    if fill != border:
        o += s
        draw.rounded_rectangle([o, o, width * s - 1 - o, height * s - 1 - o], radius=max(0, (radius - 1) * s),
                               fill=fill)
    image = image.resize((width, height), Image.LANCZOS)
    if end:
        fade = Image.linear_gradient("L").rotate(90).resize((width, height))
        inner = Image.new("L", (width, height))
        ImageDraw.Draw(inner).rounded_rectangle([inset + 1, inset + 1, width - 2 - inset, height - 2 - inset],
                                                max(0, radius - 1), fill=255)
        image.paste(Image.composite(Image.new("RGB", image.size, end), Image.new("RGB", image.size, fill), fade),
                    (0, 0), inner)
    return image


def shared_body(widget: tk.Misc, width: int, height: int, radius: int, fill: str, border: str, background: str,
                inset: int = 0, end: str = "") -> ImageTk.PhotoImage:
    """render_body als Tk-Bild; gleich aussehende Flächen teilen sich eines. Der Aufrufer hält den Verweis."""
    shared = widget._root().__dict__.setdefault("_rounded_bodies", {})
    key = (width, height, radius, fill, border, background, inset, end)
    if key not in shared:
        if len(shared) >= SHARED_MAX:
            shared.clear()
        shared[key] = ImageTk.PhotoImage(render_body(*key), master=widget)
    return shared[key]


class RoundedButton(tk.Label):
    def __init__(self, master, text: str = "", command=None, bg: str = PANEL, fg: str = TEXT,
                 font=None, border: str = EDGE, padx: int = 12, pady: int = 4, radius: int = RADIUS,
                 menu=None, min_width: int = 0, role: str = "", **_ignored):
        hover = _shade(bg, 1.1)
        if role:
            bg, fg, border, hover = ROLES[role]
        self._background = master.cget("bg")
        super().__init__(master, text=text, compound="center", bd=0, highlightthickness=0, padx=0, pady=0,
                         bg=self._background, cursor="hand2", font=font or window_font(SIZE_TEXT, bold=True))
        self._opts = {"text": text, "fill": bg, "fg": fg, "border": border, "hover": hover, "command": command,
                      "menu": menu, "state": "normal"}
        self._quiet = role == "quiet"  # ohne Rand; Füllung in Ruhe = Hintergrund des Elternfensters
        self._end = PRIMARY_END if role == "primary" else ""
        self._padx, self._pady, self._radius, self._min_width = padx, pady, radius, min_width
        self._hover = self._pressed = False
        self._glow = 0.0       # 0 = Ruhefarbe, 1 = Farbe unter der Maus
        self._fade = None
        self._image = None     # Referenz halten, sonst räumt Python das Bild weg

        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._redraw()

    # ── tk.Button-kompatible Schnittstelle ──
    def configure(self, cnf=None, **kw):
        if cnf:
            kw.update(cnf)
        if not kw:
            return super().configure()
        redraw = False
        for key in list(kw):
            if key == "role":
                role = kw.pop(key)
                self._quiet = role == "quiet"
                self._end = PRIMARY_END if role == "primary" else ""
                (self._opts["fill"], self._opts["fg"], self._opts["border"], self._opts["hover"]) = ROLES[role]
            elif key in ("bg", "background"):
                self._opts["fill"] = kw.pop(key)
                self._opts["hover"] = _shade(self._opts["fill"], 1.1)
            elif key in ("fg", "foreground"):
                self._opts["fg"] = kw.pop(key)
            elif key in ("text", "border"):
                self._opts[key] = kw.pop(key)
            elif key == "state":
                self._opts["state"] = str(kw.pop(key))
            elif key in ("command", "menu"):
                self._opts[key] = kw.pop(key)
                continue
            elif key in ("activebackground", "activeforeground", "relief", "direction", "bd"):
                kw.pop(key)  # beim gezeichneten Button ohne Bedeutung
                continue
            else:
                continue
            redraw = True
        if kw:
            super().configure(**kw)
        if redraw:
            self._redraw()

    config = configure

    def cget(self, key):
        if key in ("bg", "background"):
            return self._opts["fill"]
        if key in ("fg", "foreground"):
            return self._opts["fg"]
        if key in ("text", "state", "command", "border"):
            return self._opts[key]
        if key == "menu":
            return str(self._opts["menu"]) if self._opts["menu"] is not None else ""
        return super().cget(key)

    def invoke(self):
        if self._opts["state"] == "disabled":
            return None
        if self._opts["menu"] is not None:
            return self._post_menu()
        if self._opts["command"]:
            return self._opts["command"]()
        return None

    # ── Zeichnen und Maus ──
    def _redraw(self):
        fill, border, fg, hover = (self._opts[k] for k in ("fill", "border", "fg", "hover"))
        if self._quiet:
            fill = border = self._background
        if self._opts["state"] == "disabled":
            fg = motion.mix(fill, MUTED if fg == TEXT else fg, 0.55)
            border = motion.mix(fill, border, 0.35)
        elif self._glow:
            glow = round(self._glow * FADE_STEPS) / FADE_STEPS
            danger = self._opts["hover"] == ROLES["danger"][3]
            border = motion.mix(border, self._opts["hover"] if danger or self._quiet else TEXT, glow)
            fill = motion.mix(fill, hover, glow)
            if danger:
                fg = motion.mix(fg, "#ffffff", glow)

        key = (str(super().cget("font")), self._opts["text"])
        if getattr(self, "_size_key", None) != key:
            font = shared_font(self, key[0])
            self._size = (max(self._min_width, font.measure(key[1]) + 2 * self._padx),
                          font.linespace + 2 * self._pady)
            self._size_key = key
        width, height = self._size
        self._image = shared_body(self, width, height, self._radius, fill, border, self._background,
                                  int(self._pressed), self._end)
        super().configure(image=self._image, text=self._opts["text"], fg=fg,
                          width=width, height=height, cursor="arrow" if self._opts["state"] == "disabled" else "hand2")

    def set_background(self, color: str) -> None:
        """Farbe hinter den runden Ecken (wenn die Fläche darunter ihre Farbe wechselt)."""
        self._background = color
        super().configure(bg=color)
        self._redraw()

    def _set_glow(self, value: float):
        changed = round(self._glow * FADE_STEPS) != round(value * FADE_STEPS)
        self._glow = value
        if changed:
            self._redraw()

    def _set_hover(self, hover: bool):
        self._hover = hover
        if not hover and self._pressed:
            self._pressed = False
            self._redraw()
        if self._fade is not None:
            self._fade.cancel()
        start, end = self._glow, float(hover and self._opts["state"] != "disabled")
        self._fade = motion.tween(self, motion.QUICK, lambda q: self._set_glow(start + (end - start) * q))

    def _on_press(self, _event):
        if self._opts["state"] != "disabled":
            self._pressed = True
            self._redraw()

    def _on_release(self, event):
        was_pressed, self._pressed = self._pressed, False
        self._redraw()
        inside = 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()
        if was_pressed and inside:
            self.invoke()

    def _post_menu(self):
        menu = self._opts["menu"]
        if hasattr(menu, "popup_above"):  # DarkMenu
            return menu.popup_above(self)
        menu.update_idletasks()
        x, y = self.winfo_rootx(), self.winfo_rooty() - menu.winfo_reqheight()  # nach oben aufklappen
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()


def close_button(parent, command, scale: float = 1.0) -> RoundedButton:
    """Das ✕ (schließen/beenden) aller Fenster: ohne Rand, unter der Maus rot; packen/platzieren macht der Aufrufer."""
    return icon_button(parent, "\uE8BB", command, scale, role="quiet", size=SIZE_SMALL - 1)


def icon_button(parent, glyph: str, command, scale: float = 1.0, role: str = "neutral",
                size: int = SIZE_TEXT) -> RoundedButton:
    """Knopf nur mit Symbol (Segoe MDL2 Assets); der Aufrufer gibt ihm einen Tooltip."""
    return RoundedButton(parent, text=glyph, command=command, role=role, font=icon_font(size, scale),
                         padx=int(8 * scale), pady=int(7 * scale))
