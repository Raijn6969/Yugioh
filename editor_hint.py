"""
Hinweis im Duell-Menü von Master Duel, direkt über dem gewählten Deck: Solange die Speicher-Verbindung auf den
Deck-Editor wartet (Overlay._duel_ruled_out), werden Duelle nicht erfasst. Klicks gehen durch ihn hindurch.
"""

import tkinter as tk
from typing import Optional, Tuple

from PIL import Image, ImageTk

import win_api
from app_icon import create_icon_image
from window_style import BG, SIZE_TEXT, TEXT, apply_frame, font, no_activate, slide_in

HINT = "Öffne einmal den Deck-Editor, dann zählen deine Duelle"
OPACITY = 0.95


class EditorHint:
    def __init__(self, master: tk.Misc):
        self.master = master
        self.win: Optional[tk.Toplevel] = None
        self._box: Optional[Tuple[int, int, int, int]] = None

    def show(self, box: Optional[Tuple[int, int, int, int]]) -> None:
        """Über der Fläche `box` (Bildschirm: x1, y1, x2, y2) zeigen; None = ausblenden."""
        if box == self._box or (box and self._box and max(abs(a - b) for a, b in zip(box, self._box)) <= 4):
            return  # auch bei kleinen Schwankungen der Erkennung ruhig stehen bleiben
        self._box = box
        if self.win is not None:
            self.win.destroy()
            self.win = None
        if box is not None:
            self._build(*box)

    def _build(self, x1: int, y1: int, x2: int, _y2: int) -> None:
        scale = max(1.0, self.master.winfo_screenheight() / 1080.0)
        self.win = win = tk.Toplevel(self.master, bg=BG)
        win.overrideredirect(True)
        win.wm_attributes("-topmost", True, "-alpha", 0.0)  # erst zeigen, wenn es platziert ist
        size = int(20 * scale)
        win.icon = ImageTk.PhotoImage(create_icon_image().resize((size, size), Image.LANCZOS), master=win)
        tk.Label(win, text=HINT, image=win.icon, compound=tk.LEFT, fg=TEXT, bg=BG, padx=int(10 * scale),
                 pady=int(7 * scale), font=font(SIZE_TEXT, scale, bold=True)).pack(expand=True)
        win.update_idletasks()
        width, height = max(x2 - x1, win.winfo_reqwidth()), win.winfo_reqheight()
        x, y = (x1 + x2 - width) // 2, y1 - height - int(8 * scale)
        win.geometry(f"{width}x{height}+{x}+{y}")
        apply_frame(win)
        no_activate(win)
        win_api.set_ex_style(int(win.wm_frame(), 16), win_api.WS_EX_TRANSPARENT)
        slide_in(win, x, y, int(8 * scale), OPACITY)
