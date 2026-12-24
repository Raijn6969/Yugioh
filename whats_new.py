"""
„Das ist neu“: einmaliges Fenster nach einem Update. NEWS und VERSION gehören zur nächsten Veröffentlichung – vor jedem
Release beides anpassen (tests/test_whats_new.py achtet darauf, dass VERSION nicht hinterherhinkt).
"""

import tkinter as tk
from typing import Sequence

import artwork
from app_paths import APP_VERSION
from dark_dialog import _footer, _make_draggable, _show
from rounded_button import RoundedButton
from window_style import (BG, GOOD, HAND, SIZE_HEAD, SIZE_SMALL, SIZE_TEXT, SIZE_TITLE, TEXT, WARN, font)

SEEN_KEY = "SEEN_VERSION"  # Einstellung: zuletzt gestartete Version
VERSION = "9.8"
NEWS = (
    ("Neu", "Dein Deck prägt das Fenster",
     "Kopf, Verlauf und Leiste zeigen die Karten und die Farbe deines Decks. Das gewählte Deck glänzt wie eine "
     "Secret Rare."),
    ("Neu", "Winrate mit Bildern",
     "Letzte Ergebnisse als Bildstreifen, Gegner-Decks mit Bild und farbigen Feldern."),
    ("Neu", "Import zeigt den Fortschritt im Bild",
     "Das Deckbild wird farbig, während Karten eingefügt werden."),
    ("Neu", "Farben zum Aussuchen",
     "Fünf leuchtende Paletten, vom goldenen Olymp bis zum Blutmond: Optionen → Programm → Farben."),
    ("Besser", "Erinnerung an die Match History",
     "Die Leiste wird gelb und sagt, wie viele Gegner-Decks fehlen."),
    ("Besser", "Klarere Meldungen",
     "Karten, die du prüfen solltest, stehen mit Bild da."),
    ("Besser", "Startest du den Importer erst später",
     "Öffne einmal den Deck-Editor, dann zählen deine Duelle. Ein Hinweis über deinem Deck erinnert dich."),
)
KINDS = {"Neu": ("#263b2b", GOOD), "Besser": ("#223747", HAND), "Behoben": ("#3a3222", WARN)}
WIDTH, HEAD = 444, 84


def is_due(config: dict) -> bool:
    """Gibt es zu dieser Version etwas zu zeigen? Nur nach einem Update, nicht nach der ersten Installation."""
    return VERSION == APP_VERSION and config.get(SEEN_KEY) != APP_VERSION and "READ_METHOD" in config


def show(master: tk.Misc, codes: Sequence[str]) -> tk.Toplevel:
    """codes: Titelkarten des letzten Decks für den Kopf."""
    s = max(1.0, master.winfo_screenheight() / 1080.0)
    win = tk.Toplevel(master, bg=BG)
    win.overrideredirect(True)
    win.wm_attributes("-topmost", True)
    win.title("Das ist neu")
    win.head = head = artwork.Banner(win, s, HEAD, width=int(WIDTH * s))
    head.pack(fill=tk.X)
    head.text(16, 18, SIZE_HEAD, bold=True).config(text=f"Importer {APP_VERSION}")
    head.text(16, 46, SIZE_TEXT, fg=artwork.SOFT).config(text="Das ist neu")
    head.show(artwork.Look(tuple(codes), HEAD, shade=30))
    _make_draggable(win, [head])

    win.body = body = tk.Frame(win, bg=BG)
    body.pack(fill=tk.X, padx=int(16 * s), pady=(int(12 * s), int(6 * s)))
    body.columnconfigure(1, weight=1)
    for i, (kind, title, text) in enumerate(NEWS):
        fill, ink = KINDS[kind]
        sign = tk.Label(body, text=kind, fg=ink, bg=fill, font=font(SIZE_SMALL, s, bold=True), width=7, pady=int(2 * s))
        sign.grid(row=2 * i, column=0, sticky="n", padx=(0, int(12 * s)))
        for row, content, color, words in ((2 * i, title, TEXT, font(SIZE_TITLE, s, bold=True)),
                                           (2 * i + 1, text, artwork.SOFT, font(SIZE_TEXT, s))):
            tk.Label(body, text=content, fg=color, bg=BG, font=words, anchor="w", justify=tk.LEFT, padx=0, pady=0,
                     wraplength=int(330 * s)).grid(row=row, column=1, sticky="w",
                                                   pady=(0, int(10 * s) if color != TEXT else 0))
    buttons = _footer(win, s, "Enter oder Esc schließt")
    win.ok_button = RoundedButton(buttons, text="Alles klar", command=win.destroy, role="primary",
                                  font=font(SIZE_TEXT, s, bold=True), padx=int(24 * s), pady=int(5 * s))
    win.ok_button.pack(padx=int(5 * s))
    for key in ("<Return>", "<Escape>"):
        win.bind(key, lambda e: win.destroy())
    _show(master, win, wait=False)
    return win
