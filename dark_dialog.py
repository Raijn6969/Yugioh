"""
Dunkle Hinweis- und Auswahlfenster im Stil des Overlays (statt der hellen Windows-Messagebox).
Oben eine Kante in der Farbe der Meldung, links ihr Zeichen, unten abgesetzt die Knöpfe. Ohne Windows-Titelleiste wie
das Overlay; verschiebbar an allem über der Fußzeile. show_message schließt mit OK,
Enter oder Escape; ask_choice wartet auf einen der Buttons (Escape = abbrechen). show_toast ist ein kurzer Hinweis
ohne Button über der Taskleiste, der von selbst verschwindet.
"""

import tkinter as tk
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from PIL import ImageTk

import artwork
import card_images
import motion
from dark_scrollbar import DarkScrollbar
from rounded_button import RoundedButton
from window_style import (SIZE_SMALL, SIZE_TEXT, SIZE_TITLE, font as window_font, BAD, BG, GOOD, LINE, MUTED, PANEL, RAIL,
                          TEXT, WARN, apply_frame, no_activate, set_alpha, slide_in)
import win_api


# Art → (Farbe der Kante, Zeichen neben dem Titel)
KINDS = {
    "info": (GOOD, "good"),
    "warning": (WARN, "warning"),
    "error": (BAD, "error"),
    "question": (TEXT, "question"),
}
MAX_LIST_LINES = 10  # Längere Listen bekommen eine Scrollleiste
CARD = (42, 61)      # Kartenbild neben einer betroffenen Karte
MAX_CARDS = 6        # bis hierhin mit Bild, sonst als Liste
TOAST_MS = 5000      # so lange bleibt show_toast stehen
TOAST_ALPHA = 0.95


def show_message(master: tk.Misc, title: str, message: str, kind: str = "info",
                 items: Optional[List[str]] = None, notes: Optional[List[str]] = None,
                 wait: bool = True,
                 actions: Sequence[Tuple[str, Callable[[], Optional[str]]]] = (),
                 pictures: Optional[Dict[str, str]] = None) -> tk.Toplevel:
    """
    Zeigt ein dunkles Hinweisfenster. `items` (z.B. fehlende Karten) erscheinen als Liste,
    `notes` als "Hinweise" darunter. Mit wait=True blockiert der Aufruf bis zum Schließen
    (wie messagebox), der Rest des Programms bleibt dabei bedienbar.
    `actions`: zusätzliche Buttons [(Text, Funktion)] links neben OK/Schließen. Die Funktion darf
    einen Text zurückgeben (z.B. "Gespeichert: …"), der über den Buttons erscheint.
    `pictures`: Kartenname → Passcode; wenige Karten (Einträge wie "Name (1x fehlend)") stehen dann mit Bild da.
    """
    accent = KINDS.get(kind, KINDS["info"])[0]
    win, body, scale, font, font_bold, wrap = _window(master, title, message, kind)

    if items and pictures and len(items) <= MAX_CARDS:
        _card_list(body, items, pictures, scale)
    elif items:
        _bullet_list(body, items, fg=TEXT, font=font, scale=scale)
    if notes:
        tk.Label(body, text="Hinweise", fg=accent, bg=BG, font=font_bold,
                 anchor="w").pack(fill=tk.X, pady=(int(10 * scale), 2))
        for note in notes:
            tk.Label(body, text=f"• {note}", fg=MUTED, bg=BG, font=font, wraplength=wrap,
                     justify=tk.LEFT, anchor="w").pack(fill=tk.X, pady=1)

    buttons = _footer(win, scale, "Enter oder Esc schließt")
    button_size = dict(font=window_font(SIZE_TEXT, scale, bold=True), padx=int((14 if actions else 28) * scale),
                       pady=int(5 * scale))
    feedback = tk.Label(body, text="", fg=MUTED, bg=BG, font=font, wraplength=wrap, justify=tk.LEFT)
    win.action_buttons = []
    for label, func in actions:
        def run(func=func):
            text = func()
            if text:
                feedback.config(text=text)
                feedback.pack(anchor="w", pady=(int(10 * scale), 0))
        button = RoundedButton(buttons, text=label, command=run, role="primary", **button_size)
        button.pack(side=tk.LEFT, padx=int(5 * scale))
        win.action_buttons.append(button)
    ok = RoundedButton(buttons, text="Schließen" if actions else "OK", command=win.destroy,
                       role="neutral" if actions else "primary", **button_size)
    ok.pack(side=tk.LEFT, padx=int(5 * scale))
    win.ok_button = ok  # für Tests
    win.feedback_label = feedback
    win.bind("<Return>", lambda e: win.destroy())
    win.bind("<Escape>", lambda e: win.destroy())

    _show(master, win, wait)
    return win


def ask_choice(master: tk.Misc, title: str, message: str,
               choices: Sequence[Tuple[str, Any, str]], kind: str = "question") -> Any:
    """
    Dunkles Auswahlfenster (statt messagebox.askyesnocancel). `choices`: [(Button-Text, Rückgabewert, Knopfrolle)],
    der erste ist der Standard (Enter). Returns: Wert des gedrückten Buttons, None bei Escape/Abbrechen.
    """
    win, _, scale, _, _, _ = _window(master, title, message, kind)
    result = {"value": None}

    def choose(value):
        result["value"] = value
        win.destroy()

    buttons = _footer(win, scale, "Esc schließt")
    win.choice_buttons = []
    for label, value, role in choices:
        button = RoundedButton(buttons, text=label, command=lambda v=value: choose(v), role=role,
                               font=window_font(SIZE_TEXT, scale, bold=True), padx=int(14 * scale),
                               pady=int(5 * scale))
        button.pack(side=tk.LEFT, padx=int(5 * scale))
        win.choice_buttons.append(button)  # für Tests
    if choices:
        win.bind("<Return>", lambda e: choose(choices[0][1]))
    win.bind("<Escape>", lambda e: choose(None))
    _show(master, win, wait=True)
    return result["value"]


def show_toast(master: tk.Misc, text: str, duration_ms: int = TOAST_MS) -> tk.Toplevel:
    """
    Dezenter Hinweis ohne Button, mittig direkt über der Taskleiste (bzw. am unteren Rand, wenn keine da ist).
    Verschwindet nach duration_ms, ein Klick schließt ihn sofort. Nimmt dem Spiel nicht den Fokus.
    """
    scale = max(1.0, master.winfo_screenheight() / 1080.0)
    win = tk.Toplevel(master, bg=BG)
    win.overrideredirect(True)
    win.wm_attributes("-topmost", True)
    set_alpha(win, 0.0)  # erst zeigen, wenn es platziert ist
    label = tk.Label(win, text=text, fg=TEXT, bg=BG, font=window_font(SIZE_TEXT, scale, bold=True),
                     padx=int(16 * scale), pady=int(6 * scale))
    label.pack()
    win.update_idletasks()
    width, height = win.winfo_reqwidth(), win.winfo_reqheight()
    left, _top, right, bottom = win_api.work_area() or (0, 0, win.winfo_screenwidth(), win.winfo_screenheight())
    gap = int(8 * scale)  # etwas Luft zur Taskleiste
    x, y = (left + right - width) // 2, bottom - height - gap
    win.geometry(f"+{x}+{y}")
    apply_frame(win)
    no_activate(win)
    slide_in(win, x, y, gap, TOAST_ALPHA)
    for widget in (win, label):
        widget.bind("<Button-1>", lambda _event: win.destroy())
    win.after(max(motion.STANDARD, duration_ms - motion.STANDARD), lambda: motion.tween(
        win, motion.STANDARD, lambda q: set_alpha(win, TOAST_ALPHA * (1 - q)), win.destroy))
    return win


def _window(master: tk.Misc, title: str, message: str, kind: str):
    """Fenster mit Farbkante, Zeichen, Titel und Text. Returns: win, body, scale, Schriften, Umbruch."""
    scale = max(1.0, master.winfo_screenheight() / 1080.0)
    text_font = window_font(SIZE_TEXT, scale)
    font_bold = window_font(SIZE_TITLE, scale, bold=True)
    wrap = int(400 * scale)
    color, sign = KINDS.get(kind, KINDS["info"])

    win = tk.Toplevel(master, bg=BG)
    win.overrideredirect(True)
    win.wm_attributes("-topmost", True)
    win.title(title)

    win.edge = tk.Canvas(win, height=int(4 * scale), width=1, bg=color, highlightthickness=0, bd=0)
    win.edge.pack(fill=tk.X)
    main = tk.Frame(win, bg=BG)
    main.pack(fill=tk.BOTH, expand=True, padx=int(18 * scale), pady=(int(14 * scale), int(16 * scale)))
    size = int(32 * scale)
    mark = tk.Canvas(main, width=size, height=size, bg=BG, highlightthickness=0, bd=0)
    mark.pack(side=tk.LEFT, anchor="n")
    win.emblem = artwork.Emblem(mark, 0, 0, size)
    win.emblem.show(sign)
    win.body = body = tk.Frame(main, bg=BG)
    body.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(int(16 * scale), 0))
    heading = tk.Label(body, text=title, fg=TEXT, bg=BG, font=font_bold, padx=0, wraplength=wrap, justify=tk.LEFT,
                       anchor="w")
    heading.pack(fill=tk.X)
    handles = [win.edge, main, mark, body, heading]
    if message:
        handles.append(tk.Label(body, text=message, fg=artwork.SOFT, bg=BG, font=text_font, wraplength=wrap, padx=0,
                                justify=tk.LEFT, anchor="w"))
        handles[-1].pack(fill=tk.X, pady=(int(4 * scale), 0))
    _make_draggable(win, handles)
    return win, body, scale, text_font, font_bold, wrap


def _footer(win: tk.Toplevel, scale: float, hint: str) -> tk.Frame:
    """Abgesetzte Fußzeile: links die Tasten, rechts Platz für die Knöpfe. Returns: Rahmen für die Knöpfe."""
    tk.Frame(win, bg=LINE, height=1).pack(fill=tk.X)
    foot = tk.Frame(win, bg=RAIL)
    foot.pack(fill=tk.X)
    tk.Label(foot, text=hint, fg=MUTED, bg=RAIL, font=window_font(SIZE_SMALL, scale), padx=0).pack(
        side=tk.LEFT, padx=(int(18 * scale), int(24 * scale)))
    buttons = tk.Frame(foot, bg=RAIL)
    buttons.pack(side=tk.RIGHT, padx=int(8 * scale), pady=int(9 * scale))
    return buttons


def _show(master: tk.Misc, win: tk.Toplevel, wait: bool) -> None:
    set_alpha(win, 0.0)  # erst zeigen, wenn es platziert ist
    x, y = _center_on_screen(win)
    apply_frame(win)  # runde Ecken und Rand wie das Overlay
    win.focus_force()
    if hasattr(win, "edge"):
        artwork.sweep(win.edge, 1100)  # einmal Licht über die Kante
    slide_in(win, x, y, int(14 * max(1.0, win.winfo_screenheight() / 1080.0)))
    if wait:
        win.grab_set()
        master.wait_window(win)


def _bullet_list(parent: tk.Misc, items: List[str], fg: str, font, scale: float) -> None:
    frame = tk.Frame(parent, bg=RAIL)
    frame.pack(fill=tk.BOTH, expand=True, pady=(int(8 * scale), 0))
    lines = min(len(items), MAX_LIST_LINES)
    text = tk.Text(frame, height=lines, width=48, bg=RAIL, fg=fg, font=font, bd=0,
                   highlightthickness=0, padx=int(8 * scale), pady=int(6 * scale), wrap=tk.WORD)
    text.insert("1.0", "\n".join(f"• {item}" for item in items))
    text.config(state=tk.DISABLED)
    text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    if len(items) > MAX_LIST_LINES:
        bar = DarkScrollbar(frame, command=text.yview, bg=RAIL, scale=scale)
        bar.pack(side=tk.RIGHT, fill=tk.Y)
        text.config(yscrollcommand=bar.set)


def _card_list(parent: tk.Misc, items: List[str], pictures: Dict[str, str], scale: float) -> None:
    """Betroffene Karten zu zweit nebeneinander: Bild, Name und was nicht stimmt."""
    grid = tk.Frame(parent, bg=BG)
    grid.pack(fill=tk.X, pady=(int(12 * scale), 0))
    size, painter = tuple(int(v * scale) for v in CARD), artwork.Painter(grid)
    grid.bind("<Destroy>", lambda e: painter.close() if e.widget is grid else None)
    for i, item in enumerate(items):
        name, _, problem = item.rpartition(" (") if " (" in item else (item, "", "")
        cell = tk.Frame(grid, bg=BG)
        cell.grid(row=i // 2, column=i % 2, sticky="w", padx=(0, int(16 * scale)), pady=(0, int(8 * scale)))
        picture = tk.Canvas(cell, width=size[0], height=size[1], bg=PANEL, highlightthickness=0, bd=0)
        picture.pack(side=tk.LEFT, anchor="n")
        words = tk.Frame(cell, bg=BG)
        words.pack(side=tk.LEFT, padx=(int(9 * scale), 0))
        for text, color, text_font in ((name, TEXT, window_font(SIZE_TEXT, scale, bold=True)),
                                       (problem.rstrip(")"), WARN, window_font(SIZE_SMALL, scale))):
            tk.Label(words, text=text, fg=color, bg=BG, font=text_font, wraplength=int(140 * scale), justify=tk.LEFT,
                     anchor="w", padx=0, pady=0).pack(fill=tk.X)
        code = pictures.get(name)
        if code:
            def show(image, picture=picture) -> None:
                if image is not None:
                    picture.photo = ImageTk.PhotoImage(image, master=picture)
                    picture.create_image(0, 0, image=picture.photo, anchor="nw")
            painter.want(("card", code, size), [code], lambda code=code: card_images.load_resized(code, size), show)


def _make_draggable(win: tk.Toplevel, handles: Sequence[tk.Widget]) -> None:
    offset = {}

    def start(event):
        offset["x"], offset["y"] = event.x_root - win.winfo_x(), event.y_root - win.winfo_y()

    def move(event):
        win.geometry(f"+{event.x_root - offset['x']}+{event.y_root - offset['y']}")

    for widget in handles:
        widget.bind("<ButtonPress-1>", start)
        widget.bind("<B1-Motion>", move)


def _center_on_screen(win: tk.Toplevel) -> Tuple[int, int]:
    win.update_idletasks()
    width, height = win.winfo_reqwidth(), win.winfo_reqheight()
    x = (win.winfo_screenwidth() - width) // 2
    y = (win.winfo_screenheight() - height) // 3
    win.geometry(f"+{x}+{y}")
    return x, y
