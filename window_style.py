"""
Einheitlicher Fensterrahmen für Overlay, Meldungen und Kalibrierung: runde Ecken und ein
dünner heller Rand. Unter Windows 11 zeichnet Windows selbst
(DWM) – gestochen scharf und auch bei halbtransparenten Fenstern. Unter Windows 10 gibt
es keine runden Ecken; dann zeichnet Tk einen gleichfarbigen 1-px-Rand.
"""

import json
import os
import tkinter as tk
import tkinter.font as tkfont
from typing import Dict, Optional, Tuple

import motion
import win_api
from app_paths import CONFIG_FILE

# Gemeinsame Palette, Stil "Kartenwand": neutrales Anthrazit, damit die Kartenbilder die Farbe bringen.
# Jede Farbe hat genau eine Bedeutung: Grün = Starter/Sieg, Blau = Handtrap, Rot = Niederlage/schlecht/Gegner,
# Gelb = Hinweis. Grün und Blau bleiben auch bei Rot-Grün-Schwäche unterscheidbar.
BG = "#1f2023"          # Hintergrund
RAIL = "#17181a"        # Symbolleiste, Leiste unten, Eingabefelder, Laufbahn der Umschalter
PANEL = "#2c2e33"       # Fläche (Knopf, Kachel, Menü)
HIGHLIGHT = "#3a3d43"   # aktiv/ausgewählt, Fläche unter der Maus
TRACK = "#4a4e56"       # leerer Teil eines Balkens (auf BG, RAIL und PANEL sichtbar)
EDGE = "#7b8089"        # Rand von Knöpfen und Umschaltern (≥ 3:1 auf BG, RAIL und PANEL)
LINE = "#33353a"        # Trennlinie zwischen Zeilen
TEXT = "#f3f2ee"
MUTED = "#a6a9b0"       # Text gedämpft
INK = "#17181a"         # Schrift auf hellen Flächen (Hauptknopf, Schilder)
GOOD = "#7fd08a"        # Starter, Sieg, geklappt
HAND = "#6fb1f0"        # Handtrap
BAD = "#ff8d80"         # Niederlage, schlecht, Gegner
WARN = "#e9bd62"        # Hinweis, Favorit
INFO = TEXT             # laufender Vorgang
DANGER = "#c93a35"      # Schließen/Löschen unter der Maus (weiß darauf ≥ 4,5:1)
# Wählbare Farbpaletten (Optionen → Farben): andere Hintergründe, dazu das Leuchten aus glow.py. Alle Module übernehmen
# die Farben beim Laden, eine andere Palette gilt deshalb erst nach einem Neustart.
COLORS_KEY = "COLORS"
COLOR_NAMES = {"standard": "Standard", "plasma": "Plasma-Pink", "glut": "Glut", "olymp": "Goldener Olymp",
               "aether": "Äther", "blutmond": "Blutmond"}
_GROUNDS = {"plasma": dict(BG="#14040d", RAIL="#0c0207", PANEL="#270b1b", HIGHLIGHT="#3d142b", TRACK="#50263b",
                           EDGE="#96627c", LINE="#30101f", MUTED="#bba5b0", INK="#14040d"),
            "glut": dict(BG="#151117", RAIL="#0d0a0f", PANEL="#251e29", HIGHLIGHT="#372e3c", TRACK="#483e4e",
                         EDGE="#83778c", LINE="#2a222f", MUTED="#aca4b1", INK="#0d0a0f"),
            "olymp": dict(BG="#0c0a13", RAIL="#07060b", PANEL="#1c1729", HIGHLIGHT="#2c2440", TRACK="#41375a",
                          EDGE="#80749b", LINE="#201a2f", MUTED="#aea6c2", INK="#120c02"),
            "aether": dict(BG="#060c17", RAIL="#03070e", PANEL="#0f1c30", HIGHLIGHT="#182b48", TRACK="#27405f",
                           EDGE="#5f7ea3", LINE="#11203a", MUTED="#9db0c8", INK="#04101c"),
            "blutmond": dict(BG="#12060b", RAIL="#0a0306", PANEL="#281019", HIGHLIGHT="#3e1926", TRACK="#532839",
                             EDGE="#9a6375", LINE="#2d111b", MUTED="#bfa5ac", INK="#16040a")}


def _saved_colors() -> str:
    """Gewählte Palette aus den Einstellungen; MD_COLORS hat Vorrang (Tests, Bilder)."""
    name = os.environ.get("MD_COLORS")
    if not name:
        try:
            with open(CONFIG_FILE, encoding="utf-8") as f:
                name = json.load(f).get(COLORS_KEY)
        except (OSError, ValueError, AttributeError):  # noch keine oder beschädigte Einstellungen
            pass
    return name if isinstance(name, str) and name in COLOR_NAMES else "standard"


COLORS = _saved_colors()
globals().update(_GROUNDS.get(COLORS, {}))
# Symbolfelder im Tray-Menü: nur zum Unterscheiden, ohne Bedeutung, immer mit BG gedämpft
PINK, TEAL, ORANGE = "#c2608f", "#35a58a", "#d98a4e"
# Rahmenfarben der Karten (Bildrand): Schlüssel = CardInfo.frame klein, Präfix genügt; sonst Monster
FRAME_COLORS = {"monster": "#c4733a", "spell": "#18897b", "trap": "#9c3f78", "fusion": "#8a63c9",
                "synchro": "#d8d8d8", "xyz": "#5a5a5a", "link": "#2a5d9c", "ritual": "#4f7fc4"}
# Knopfrollen für RoundedButton(role=…): (Füllung, Schrift, Rand, Füllung unter der Maus). Höchstens ein "primary" je
# Ansicht. Jeder Knopf hat einen sichtbaren Rand, damit Nachbarn klar getrennt sind; nur "quiet" (✕) hat keinen.
ROLES = {"primary": (TEXT, INK, TEXT, "#ffffff"), "neutral": (PANEL, TEXT, EDGE, HIGHLIGHT),
         "active": (HIGHLIGHT, TEXT, TEXT, TRACK), "danger": (PANEL, TEXT, EDGE, DANGER),
         "quiet": (BG, MUTED, BG, DANGER)}
PRIMARY_END = ""       # Hauptknopf läuft nach rechts in diese Farbe aus
_PRIMARY = {"plasma": (("#e0005c", "#ffffff", "#ff5c9a", "#e6065f"), "#7d0039"),
            "olymp": (("#ffd700", INK, "#ffe766", "#ffe14d"), "#ffa500"),
            "aether": (("#5ce1e6", INK, "#a4f1f4", "#83ebef"), "#00a8ff"),
            "blutmond": (("#ff4d6d", INK, "#ff8ba0", "#ff6b86"), "#ff9e00")}
if COLORS in _PRIMARY:
    ROLES["primary"], PRIMARY_END = _PRIMARY[COLORS]

# Schrift: Franklin Gothic Medium für Namen, Zahlen und Knöpfe, Segoe UI für Erklärungen – beide in jedem Windows.
# Größen in pt bei 1080p (× Maßstab s); nur diese Stufen verwenden
FONT = "Segoe UI"
FONT_STRONG = "Franklin Gothic Medium"
FONT_ICON = "Segoe MDL2 Assets"
SIZE_SMALL = 9         # nie kleiner
SIZE_TEXT = 10
SIZE_TITLE = 12
SIZE_HEAD = 14         # Titel der Ansicht
SIZE_NUM = 20          # Kennzahl
SIZE_HUGE = 44         # die eine große Zahl (Winrate)
RADIUS, RADIUS_BIG = 4, 6   # Knöpfe/Zeilen, Flächen


def font(size: int, scale: float = 1.0, bold: bool = False) -> tuple:
    """Tk-Schrift (Familie, Größe). bold = Name, Zahl oder Knopf (kräftige Schrift), sonst ruhiger Lesetext."""
    return FONT_STRONG if bold else FONT, int(size * scale)


class MeasureFont:
    """Schrift zum Messen, merkt sich jede Breite: Eine Frage an Tk kostet rund 0,1 ms, eine Liste stellt Hunderte."""

    def __init__(self, widget: tk.Misc, spec):
        self._font = tkfont.Font(root=widget._root(), font=spec)
        self._widths: Dict[str, int] = {}
        self.linespace = self._font.metrics("linespace")

    def measure(self, text: str) -> int:
        width = self._widths.get(text)
        if width is None:
            if len(self._widths) > 20000:  # shortcut: alles vergessen statt nur das Älteste, reicht für Tage
                self._widths.clear()
            width = self._widths[text] = self._font.measure(text)
        return width


def shared_font(widget: tk.Misc, spec) -> MeasureFont:
    """MeasureFont zu einer Tk-Schrift; je Hauptfenster und Schrift nur einmal angelegt (kostet sonst rund 2 ms)."""
    fonts = widget._root().__dict__.setdefault("_measure_fonts", {})
    key = str(spec)
    if key not in fonts:
        fonts[key] = MeasureFont(widget, spec)
    return fonts[key]


def icon_font(size: int, scale: float = 1.0) -> tuple:
    return FONT_ICON, int(size * scale)


def _colorref(hex_color: str) -> int:
    """'#RRGGBB' → Windows-COLORREF (0x00BBGGRR)."""
    r, g, b = int(hex_color[1:3], 16), int(hex_color[3:5], 16), int(hex_color[5:7], 16)
    return (b << 16) | (g << 8) | r


def apply_frame(window: tk.Misc, color: str = EDGE) -> bool:
    """
    Gibt einem rahmenlosen Fenster (overrideredirect) runde Ecken und einen farbigen Rand.
    Aufrufen, nachdem das Fenster angezeigt wurde. Returns: True, wenn Windows den Rahmen
    zeichnet; False, wenn der Tk-Ersatzrand verwendet wird.
    """
    window.update_idletasks()
    try:
        hwnd = int(window.wm_frame(), 16)
        native = (win_api.set_dwm_attribute(hwnd, win_api.DWMWA_WINDOW_CORNER_PREFERENCE, win_api.DWMWCP_ROUND)
                  and win_api.set_dwm_attribute(hwnd, win_api.DWMWA_BORDER_COLOR, _colorref(color)))
    except (tk.TclError, ValueError, OSError):
        native = False
    if not native:
        window.configure(highlightthickness=1, highlightbackground=color, highlightcolor=color)
    return native


def place_in_work_area(x: int, y: int, width: int, height: int, anchor: Optional[tk.Misc] = None) -> Tuple[int, int]:
    """
    Fensterposition so klemmen, dass das Fenster im Arbeitsbereich (ohne Taskleiste) des Monitors liegt, auf dem der
    Anker (Mitte seines Fensters, sonst x/y) liegt – nicht nur auf dem Hauptmonitor, auch bei Monitoren links davon.
    """
    if anchor is not None:
        top = anchor.winfo_toplevel()
        point = top.winfo_rootx() + top.winfo_width() // 2, top.winfo_rooty() + top.winfo_height() // 2
    else:
        point = x, y
    area = win_api.monitor_work_area(*point)
    if area is None:
        return x, y
    left, top_edge, right, bottom = area
    return min(max(left, x), right - width), min(max(top_edge, y), bottom - height)


def no_activate(window: tk.Misc) -> None:
    """
    Klicks in dieses Fenster nehmen dem Spiel nicht den Fokus (WS_EX_NOACTIVATE). Sonst wird beim Klick das Fenster
    des Importers aktiv, Master Duel ist nicht mehr das aktive Vollbild-Programm – und Windows blendet die Taskleiste
    über dem Spiel ein. Buttons funktionieren weiter; tippen lässt sich nur in Feldern mit allow_typing().
    """
    window.update_idletasks()
    try:
        # Kein Eintrag in Taskleiste/Alt+Tab: über Tk setzen, nicht nur am Fenster – Tk merkt es sich und verliert es
        # beim Ändern der Deckkraft nicht (sonst taucht z. B. das Deck-Fenster in der Taskleiste auf)
        window.wm_attributes("-toolwindow", True)
        win_api.set_ex_style(int(window.wm_frame(), 16), win_api.WS_EX_NOACTIVATE)
        window._no_activate = True  # für set_alpha
    except (tk.TclError, ValueError, OSError):
        pass  # ohne den Stil funktioniert alles, nur evtl. mit Taskleiste


def set_alpha(window: tk.Misc, alpha: float) -> None:
    """Deckkraft ändern, ohne no_activate() zu verlieren: Wird ein voll deckendes Fenster (1.0) durchsichtig, setzt Tk
    die erweiterten Fensterstile neu und verwirft WS_EX_NOACTIVATE."""
    window.wm_attributes("-alpha", alpha)
    if getattr(window, "_no_activate", False):
        try:
            win_api.set_ex_style(int(window.wm_frame(), 16), win_api.WS_EX_NOACTIVATE)
        except (tk.TclError, ValueError, OSError):
            pass


def slide_in(window: tk.Toplevel, x: int, y: int, way: int, opacity: float = 1.0) -> None:
    """Fenster gleitet aus `way` Pixeln Abstand (positiv = von unten) nach (x, y) und blendet dabei ein. Animation aus:
    sofort da."""
    def step(q: float) -> None:
        window.geometry(f"+{x}+{y + round(way * (1 - q))}")
        set_alpha(window, opacity * q)
    if motion.enabled():
        step(0.0)
    motion.tween(window, motion.STANDARD, step)


def show_tip(master: tk.Misc, text: str, x: int, y: int, scale: float = 1.0) -> tk.Toplevel:
    """Tooltip mit einer Zeile Text bei (x, y) in Bildschirmkoordinaten; der Aufrufer zerstört ihn beim Verlassen."""
    tip = tk.Toplevel(master)
    tip.overrideredirect(True)
    tip.attributes("-topmost", True)
    tk.Label(tip, text=text, fg=INK, bg=TEXT, font=font(SIZE_SMALL, scale, bold=True), padx=int(9 * scale),
             pady=int(3 * scale), bd=0, justify=tk.LEFT).pack()
    tip.geometry(f"+{x}+{y}")
    return tip


def allow_typing(field: tk.Widget) -> None:
    """
    Eingabefeld in einem Fenster mit no_activate(): Erst beim Hineinklicken darf das Fenster aktiv werden (sonst
    kommt keine Tastatur an). Verliert das Feld den Fokus wieder, nimmt das Fenster dem Spiel wieder nichts weg.
    """
    def frame() -> int:
        return int(field.winfo_toplevel().wm_frame(), 16)

    def on_click(_event) -> None:
        try:
            win_api.set_ex_style(frame(), win_api.WS_EX_NOACTIVATE, False)
            field.focus_force()
        except (tk.TclError, ValueError, OSError):
            pass

    def on_focus_out(_event) -> None:
        try:
            win_api.set_ex_style(frame(), win_api.WS_EX_NOACTIVATE)
        except (tk.TclError, ValueError, OSError):
            pass

    field.bind("<Button-1>", on_click, add="+")
    field.bind("<FocusOut>", on_focus_out, add="+")


class ClickOutside:
    """
    Schließt ein Menü (Fenster mit no_activate()), sobald irgendwo außerhalb geklickt oder Escape gedrückt wird.
    Ersetzt das Schließen bei Fokusverlust – ohne Fokus gibt es keinen. Klicks auf `anchor` (den Button, der das
    Menü öffnet) zählen nicht: der schließt es selbst.
    """

    POLL_MS = 40

    def __init__(self, window: tk.Misc, anchor: tk.Misc, on_outside, is_open):
        self.window, self.anchor, self.on_outside, self.is_open = window, anchor, on_outside, is_open
        self._was_down = win_api.mouse_button_down()  # Klick, der das Menü geöffnet hat, noch gedrückt
        self.window.after(self.POLL_MS, self._check)

    @staticmethod
    def _inside(widget: tk.Misc, x: int, y: int) -> bool:
        try:
            left, top = widget.winfo_rootx(), widget.winfo_rooty()
            return left <= x < left + widget.winfo_width() and top <= y < top + widget.winfo_height()
        except tk.TclError:
            return False

    def _check(self) -> None:
        if not self.is_open():
            return
        if win_api.escape_down():  # das Menü hat keinen Fokus → Escape lässt sich nur so abfangen
            self.on_outside()
            return
        down = win_api.mouse_button_down()
        if down and not self._was_down:  # neuer Klick
            x, y = win_api.get_cursor_pos()
            if not (self._inside(self.window, x, y) or self._inside(self.anchor, x, y)):
                self.on_outside()
                return
        self._was_down = down
        try:
            self.window.after(self.POLL_MS, self._check)
        except tk.TclError:
            pass

