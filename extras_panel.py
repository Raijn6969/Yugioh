"""
Deck-Fenster (Button "Deck" im Overlay): öffnet sich über der Kartenliste von Master Duel.

Draw-Chance-Rechner: Das Deck wird einmal gescannt (wie beim Export). Danach zeigt die Liste
für jede Karte (mit Kartenbild) die Chance, sie auf der Starthand zu haben, und ob sie ein Starter bzw. eine
Handtrap ist (dazu die Chance auf mind. 1 Starter und mind. 1 Handtrap auf der Starthand). Fährt man
im Deck mit der Maus über eine Karte, erscheint daneben ein kleines Analyse-Fenster mit den Stats.
Ändert sich das Deck (Kartenzahl oder Karten), meldet das Menü "bitte neu scannen".
Optionen → "Starter aus Guides nachladen": holt die Starter-Einstufungen für das Deck aus den Guides von
Master Duel Meta (falls die Textregeln danebenliegen) und speichert sie offline.
Optionen → "Karten lesen": Speicher oder Texterkennung – gilt für Import, Deck-Scan und Export. Bei "Speicher lesen"
steht hier auch das Tempo (nur noch Reserve für langsame PCs); bei Texterkennung sitzt es im Overlay.
"Verlauf" (links neben Optionen): importierte Decks mit Suche; Klick auf ein Deck zeigt seine Analyse hier an
(aus dem Deck-Code, ohne das Spiel zu lesen), "Neu scannen" liest wieder das Deck im Spiel.
"Winrate" (links neben Verlauf): Siege/Niederlagen der eigenen Duelle in Master Duel (winrate_panel); unter den
Zusammenfassung steht die Winrate des angezeigten Decks (Decks mit denselben Archetypen zählen zusammen).
"Staples" (links neben Winrate): das angezeigte Deck mit den Top-Listen in Master Duel vergleichen (staple_panel).
"Matchup" (links neben Staples): die Störkarten deiner Gegner und deine Winrate gegen sie (matchup_panel).
"Combos" (Fußzeile, links neben Side): die Community-Combos von Master Duel Meta zum Deck (combo_panel).
"""

import os
import queue
import threading
import time
import tkinter as tk
import traceback
from collections import Counter
from types import SimpleNamespace
import tkinter.font as tkfont
from typing import Callable, Dict, List, Optional

from PIL import Image, ImageDraw, ImageTk

import autostart
import card_images
import md_layout
import win_api
import starter_guides
from card_stats import CardInfo, CardStatsDB
from dark_scrollbar import DarkScrollbar, bind_wheel
from options_popup import OptionsPopup
from deck_analysis import DeckAnalysis, DeckEntry, DeckWatcher, current_changes, slot_at, slot_rect
from debug_log import clear_changed, dlog, dlog_changed
from deck_export import DeckScan
from draw_odds import HAND_FIRST, HAND_SECOND, p_at_least
from hover_card import ANALYSIS_TIME, HoverCard, HoverContent, HoverRow
from rounded_button import RoundedButton, close_button
from window_style import (SIZE_SMALL, SIZE_TEXT, SIZE_TITLE, font, BG, PANEL, TEXT, MUTED, GOLD, INFO, GOOD, WARN, BAD,
                          ROW_ALT, HIGHLIGHT, NEUTRAL, AMBER, DIM, HAND, GOLD_HOVER, allow_typing, apply_frame,
                          frame_color, no_activate, set_alpha, show_tip)

SHOW_SECOND_KEY = "DECK_SHOW_SECOND_TURN"  # Einstellung: Spalte "2. Zug" anzeigen
ANIMATION_KEY = "DECK_HOVER_ANIMATION"     # Einstellung: "Analyse…"-Animation (aus = Stats sofort)
HOVER_SCAN_KEY = "DECK_HOVER_SCAN_ENABLED" # Einstellung: Hover-Karten-Scan an/aus
# Einstellung: Wie Karten gelesen werden (Import, Deck-Scan, Export); fehlt sie, fragt das Overlay beim Start
READ_METHOD_KEY = "READ_METHOD"
READ_METHODS = {"memory": "Speicher lesen", "ocr": "Texterkennung"}
SPEED_KEY = "SPEED_PROFILE"
CALC_OPEN_KEY = "DECK_CALC_OPEN"  # Einstellung: Rechner-Kasten aufgeklappt (Standard: zu)
CLOSE_TO_TRAY_KEY = "CLOSE_TO_TRAY"  # Einstellung: ✕ der Hauptleiste versteckt das Overlay im Tray
UPDATE_AFTER_DUEL_KEY = "UPDATE_AFTER_DUEL"  # Einstellung: auch nach Duellen nach Updates sehen (sonst nur beim Start)
SPEEDS = {"fast": "Schnell", "normal": "Normal", "slow": "Langsam"}
WATCH_AFTER_HOVER = 1.5  # So lange nach dem Hover-Fenster keine Deck-Prüfung (liegt evtl. über dem Deck; schont FPS)
GUIDE_ARCHETYPES = 3   # Guides für die häufigsten Archetypen im Deck
GUIDE_MIN_COPIES = 3   # … mit mindestens so vielen Karten
ART_PER_TICK = 8      # Zeilenbilder, die der Takt je Durchlauf zu PhotoImage macht
POLL_MS = 50          # Wie oft die Maus geprüft wird
SHOW_DELAY = 0.12     # So lange muss die Maus auf einer Karte liegen, bevor das Info-Fenster kommt/wechselt
HIDE_DELAY = 0.3      # Lücken zwischen Karten überbrücken: erst nach so langer Zeit ohne Karte ausblenden
MIN_WIDTH = 550       # Mindestbreite des Fensters bei 1080p (der Inhalt braucht sie)
FRAME_REFRESH = 0.5   # Sekunden, bis die Fensterposition von Master Duel neu abgefragt wird

ART_CROP = (0.12, 0.185, 0.88, 0.705)  # Kartenmotiv im Bild von YGOPRODeck (Anteile: links, oben, rechts, unten)

SPELL_KINDS = {"Normal": "Normal", "Quick-Play": "Schnell", "Field": "Feld", "Continuous": "Permanent",
               "Equip": "Ausrüstung", "Ritual": "Ritual", "Counter": "Konter"}


def pct(p: float) -> str:
    return f"{p * 100:.1f} %".replace(".", ",")


def _download_images(passcodes: List[str], folder: str, done: threading.Event) -> None:
    """Hintergrund-Thread ohne Verweis aufs Fenster: Hielte er es, könnte sein Ende das (inzwischen geschlossene)
    Fenster in diesem Thread aufräumen – Tk stürzt dann ab."""
    try:
        card_images.download(passcodes, folder=folder)
    except Exception:  # offline: die Platzhalter bleiben
        pass
    done.set()


def _prepare_art(jobs: list, size: int, out: "queue.Queue", stop: threading.Event) -> None:
    """Hintergrund-Thread (nur PIL, kein Tk, kein Verweis aufs Fenster): skaliert die Zeilenbilder nacheinander."""
    for key, path, color in jobs:
        if stop.is_set():
            return
        try:
            out.put((key, color, art_image(path, size, color)))
        except Exception as e:  # ein kaputtes Bild darf die übrigen nicht aufhalten
            dlog(f"[DECK-FENSTER] Kartenbild {key} nicht vorbereitet: {e}")


def art_image(path: Optional[str], size: int, color: str) -> Image.Image:
    """Quadratischer Ausschnitt des Kartenmotivs mit 1 px Rand in `color`; ohne lesbares Bild eine PANEL-Fläche."""
    image = Image.new("RGB", (size, size), PANEL)
    if path:
        try:
            with Image.open(path) as card:
                width, height = card.size
                box = tuple(int(part * total) for part, total in zip(ART_CROP, (width, height, width, height)))
                image = card.convert("RGB").crop(box).resize((size, size), Image.LANCZOS)
        except (OSError, ValueError):
            pass  # halb geladene Datei: Platzhalter
    ImageDraw.Draw(image).rectangle((0, 0, size - 1, size - 1), outline=color)
    return image


def type_line(info: Optional[CardInfo]) -> str:
    """'Monster · Stufe 4 · Dracotail' aus den gespeicherten Kartendaten."""
    if info is None:
        return ""
    parts = []
    card_type = info.card_type.lower()
    if "spell" in card_type:
        parts.append(f"Zauber · {SPELL_KINDS.get(info.race, info.race)}")
    elif "trap" in card_type:
        parts.append(f"Falle · {SPELL_KINDS.get(info.race, info.race)}")
    else:
        kind = next((k.capitalize() for k in ("fusion", "synchro", "xyz", "link") if k in card_type), "Monster")
        parts.append(kind)
        if info.level and kind != "Link":
            parts.append(f"{'Rang' if kind == 'Xyz' else 'Stufe'} {info.level}")
    if info.archetype:
        parts.append(info.archetype)
    return " · ".join(parts)


class ExtrasPanel:
    def __init__(self, master: tk.Misc, stats_db: Optional[CardStatsDB], tesseract_cmd: str,
                 on_rescan: Callable[[], None], on_close: Callable[[], None],
                 is_active: Callable[[], bool] = lambda: True, settings: Optional[dict] = None,
                 save_settings: Callable[[], None] = lambda: None,
                 on_import_code: Optional[Callable[[str], None]] = None,
                 on_copy_code: Optional[Callable[[str], None]] = None,
                 on_side_swap: Optional[Callable[[List[str], str], None]] = None,
                 on_auto_calibrate: Optional[Callable[[], None]] = None,
                 on_calibrate_manual: Optional[Callable[[], None]] = None, has_tray: bool = False,
                 on_check_update: Optional[Callable[[], None]] = None, image_folder: str = card_images.FOLDER):
        self.master = master
        self.image_folder = image_folder
        self.has_tray = has_tray  # ohne Tray-Icon beendet das ✕ immer (Option nicht anbieten)
        self.settings = settings if settings is not None else {}  # Config des Overlays (Optionen)
        self.save_settings = save_settings
        self.stats_db = stats_db
        self.tesseract_cmd = tesseract_cmd
        self.on_rescan = on_rescan
        self.on_close = on_close
        self.is_active = is_active
        self.on_import_code = on_import_code  # Verlauf: Deck erneut importieren
        self.on_copy_code = on_copy_code      # Verlauf: Deck-Code kopieren
        self.on_side_swap = on_side_swap      # Side-Profil: (Ziel-Deck, Name) im Deck-Editor tauschen
        self.on_auto_calibrate = on_auto_calibrate      # Optionen: Kalibrierung automatisch
        self.on_calibrate_manual = on_calibrate_manual  # Optionen: Kalibrierungs-Assistent
        self.on_check_update = on_check_update          # Optionen: jetzt nach einem Update suchen
        self.s = scale = max(1.0, master.winfo_screenheight() / 1080.0)
        self.font = font(SIZE_TEXT, scale)
        self.font_bold = font(SIZE_TEXT, scale, bold=True)
        self.font_small = font(SIZE_SMALL, scale)
        self.font_title = font(SIZE_TITLE + 3, scale, bold=True, serif=True)
        self.font_name = font(SIZE_TEXT + 1, scale, serif=True)
        self.font_num = font(SIZE_TEXT, scale, bold=True, mono=True)
        self.art_size = int(32 * scale)

        self.analysis: Optional[DeckAnalysis] = None
        self.watcher: Optional[DeckWatcher] = None
        self.scanning = False
        self.closed = False
        self.offline = False                   # True = Deck aus dem Verlauf (nicht das Deck im Spiel)
        self.history = None                    # Verlauf-Fenster, None = zu
        self._history_state: Optional[dict] = None  # Auswahl/Suche/Scrollstand des zuletzt geschlossenen Verlaufs
        self._from_history = False             # Deck wurde über "Laden" im Verlauf geöffnet ("← Übersicht")
        self.winrate = None                    # Winrate-Fenster, None = zu
        self.staples = None                    # Staples-Fenster, None = zu
        self.combos = None                     # Combos-Fenster, None = zu
        self.matchup = None                    # Matchup-Fenster, None = zu
        self.side = None                       # Side-Profile, None = zu
        self.ash_prio = None                   # Ash-Prio-Spickzettel, None = zu
        self._deck_name: Optional[str] = None  # Name des angezeigten Decks (für dessen Winrate)
        self._history_result = None            # (Scan, Eintrag, fehlende Stats) bzw. Fehlertext vom Laden
        self._visible = True
        self._hover_slot = None
        self._candidate = None                 # Karte unter der Maus (noch nicht angezeigt)
        self._candidate_since = 0.0
        self._cursor_slot = None
        self._frame_cache = (0.0, None)
        self._rows: Dict[str, tk.Frame] = {}
        self._row_bg: Dict[str, str] = {}
        self._role_labels: Dict[str, tuple] = {}  # Karte → (Starter-Label, Handtrap-Label)
        self._art: Dict[str, tuple] = {}          # Passcode → (Bild-Label, Rahmenfarbe) der Zeilen
        self._photos: Dict[tuple, object] = {}    # (Passcode oder "", Rahmenfarbe) → PhotoImage (Tk räumt sonst weg)
        self._download: Optional[threading.Thread] = None
        self._images_loaded = threading.Event()   # Download fertig: _poll tauscht die Platzhalter aus
        self._art_queue: "queue.Queue" = queue.Queue()  # fertige PIL-Bilder (Passcode, Farbe, Bild) vom Hintergrund
        self._art_stop = threading.Event()        # verwirft die laufende Vorbereitung (neuer Aufbau, Schließen)
        self._highlighted: Optional[str] = None
        self._shown_reason: Optional[str] = None
        self._poll_job = None
        self._nav_job = None
        self._rating_tip = None  # Tooltip am Tabellenkopf
        self._guide_thread: Optional[threading.Thread] = None
        self._guide_result = None              # (Text, Farbe) vom Guide-Abruf, wird im UI-Thread angezeigt

        self.win = tk.Toplevel(master, bg=BG)
        self.win.overrideredirect(True)
        self.win.wm_attributes("-topmost", True)
        self.win.wm_attributes("-toolwindow", True)  # vor dem ersten Anzeigen: sonst steht es in der Taskleiste
        self.win.wm_attributes("-alpha", 1.0)
        self.show_second = tk.BooleanVar(master=self.win, value=bool(self.settings.get(SHOW_SECOND_KEY, False)))
        self.animation = tk.BooleanVar(master=self.win, value=bool(self.settings.get(ANIMATION_KEY, True)))
        self.hover_scan_enabled = tk.BooleanVar(master=self.win, value=bool(self.settings.get(HOVER_SCAN_KEY, True)))
        self.read_method = tk.StringVar(master=self.win, value=self.settings.get(READ_METHOD_KEY, "ocr"))
        self.speed = tk.StringVar(master=self.win, value=self.settings.get(SPEED_KEY, "normal"))
        self.close_to_tray = tk.BooleanVar(master=self.win, value=bool(self.settings.get(CLOSE_TO_TRAY_KEY, False)))
        self.update_after_duel = tk.BooleanVar(master=self.win,
                                               value=bool(self.settings.get(UPDATE_AFTER_DUEL_KEY, False)))
        self.autostart = tk.BooleanVar(master=self.win, value=autostart.is_enabled())  # Registry ist die Wahrheit
        self._build()
        self._place_over_card_list()
        apply_frame(self.win)
        no_activate(self.win)  # Klicks lassen Master Duel aktiv (sonst Taskleiste über dem Spiel)
        self.win.bind("<Escape>", lambda e: self.close())
        self.hover = HoverCard(master, scale)
        self._poll()

    # ── Aufbau ──
    def _build(self) -> None:
        s = self.s
        header = tk.Frame(self.win, bg=PANEL)
        header.pack(fill=tk.X)
        self.title_label = tk.Label(header, text="Deck", fg=TEXT, bg=PANEL, font=self.font_title)
        self.title_label.pack(side=tk.LEFT, padx=(int(12 * s), int(6 * s)), pady=int(8 * s))
        # Rechts: ✕, Optionen, dann die Tabs Verlauf, Winrate, Staples, Matchup (Combos/Side/Ash-Prio im Fuß)
        close_button(header, self.close, s).pack(side=tk.RIGHT, padx=int(8 * s))
        # Optionen links neben ✕
        self.options_btn = RoundedButton(header, text="Optionen ▾", command=self._open_options, role="nav",
                                         font=self.font_small, padx=int(9 * s), pady=int(3 * s), radius=int(6 * s))
        self.options_btn.pack(side=tk.RIGHT)
        if self.stats_db is not None:  # Verlauf liegt in der Datenbank
            self.history_btn = RoundedButton(header, text="Verlauf", command=self.toggle_history, role="nav",
                                             font=self.font_small, padx=int(9 * s), pady=int(3 * s),
                                             radius=int(6 * s))
            self.history_btn.pack(side=tk.RIGHT, padx=(0, int(6 * s)))
            self.winrate_btn = RoundedButton(header, text="Winrate", command=self.toggle_winrate, role="nav",
                                             font=self.font_small, padx=int(9 * s), pady=int(3 * s),
                                             radius=int(6 * s))
            self.winrate_btn.pack(side=tk.RIGHT, padx=(0, int(6 * s)))
            self.staples_btn = RoundedButton(header, text="Staples", command=self.toggle_staples, role="nav",
                                             font=self.font_small, padx=int(9 * s), pady=int(3 * s),
                                             radius=int(6 * s))
            self.staples_btn.pack(side=tk.RIGHT, padx=(0, int(6 * s)))
            self.matchup_btn = RoundedButton(header, text="Matchup", command=self.toggle_matchup, role="nav",
                                             font=self.font_small, padx=int(9 * s), pady=int(3 * s),
                                             radius=int(6 * s))
            self.matchup_btn.pack(side=tk.RIGHT, padx=(0, int(6 * s)))
        self.options_menu = OptionsPopup(self.win, self.font, self.font_small,
                                         font(SIZE_TEXT + 2, s, bold=True, serif=True), scale=s)
        menu = self.options_menu
        ocr = lambda: self.read_method.get() == "ocr"  # noqa: E731
        menu.add_section("Lesen & Tempo", "für Import, Scan und Export · Tempo nur bei Texterkennung")
        menu.add_choice([(label, key) for key, label in READ_METHODS.items()], self.read_method,
                        command=self._on_read_method_changed)
        menu.add_choice([(label, key) for key, label in SPEEDS.items()], self.speed,
                        command=self._on_speed_changed, visible=ocr)
        menu.add_section("Deck-Fenster")
        menu.add_toggles([("Hover-Scan", self.hover_scan_enabled), ("Animation", self.animation),
                          ("Spalte „2. Zug“", self.show_second)], command=self._on_option_changed)
        menu.add_buttons([("Starter online laden", self.load_guides)])
        menu.add_section("Programm", "✕ beendet sonst das Programm", visible=lambda: self.has_tray)
        menu.add_toggles([("✕ versteckt im Tray", self.close_to_tray)], command=self._on_close_to_tray_changed,
                         visible=lambda: self.has_tray)
        menu.add_toggles([("Mit Windows starten", self.autostart)], command=self._on_autostart_changed)
        if self.on_check_update is not None:   # sonst wird nur beim Programmstart geprüft
            # ein laufendes Duell ist nur im Speicher-Modus erkennbar: mit Texterkennung nur beim Start prüfen
            menu.add_toggles([("Nach Duell auf Update prüfen", self.update_after_duel)],
                             command=self._on_update_after_duel_changed, visible=lambda: not ocr())
            menu.add_buttons([("Nach Update suchen", self.on_check_update)])
        menu.add_section("Kalibrierung", "nur nötig, wenn Klicks danebengehen")
        menu.add_buttons([("Automatisch", lambda: self._calibrate(self.on_auto_calibrate)),
                          ("Von Hand", lambda: self._calibrate(self.on_calibrate_manual))])

        # Fuß zuerst packen: er behält seinen Platz, die Deck-Ansicht bzw. die gewählte Ansicht füllt den Rest
        footer = tk.Frame(self.win, bg=BG)
        footer.pack(side=tk.BOTTOM, fill=tk.X, padx=int(12 * s), pady=(0, int(8 * s)))
        body = tk.Frame(self.win, bg=BG, padx=int(12 * s), pady=int(8 * s))
        body.pack(fill=tk.BOTH, expand=True)
        self.deck_body = body
        self.back_btn = RoundedButton(body, text="← Übersicht", command=self._back_to_history, role="active",
                                      font=self.font_bold, padx=int(12 * s), pady=int(4 * s), radius=int(7 * s))
        self.status_label = tk.Label(body, text="", fg=INFO, bg=BG, font=self.font_bold, anchor="w",
                                     justify=tk.LEFT, wraplength=int(520 * s))
        self.status_label.pack(fill=tk.X)

        # Zusammenfassung: Chance auf mind. 1 Starter bzw. Handtrap, darunter (optional) der 2. Zug und die Zahlen
        hand = tk.Frame(body, bg=BG)
        hand.pack(fill=tk.X, pady=(int(6 * s), 0))
        self.starter_odds = tk.Label(hand, text="–", fg=GOLD, bg=BG, font=self.font_title)
        self.handtrap_odds = tk.Label(hand, text="–", fg=GOLD, bg=BG, font=self.font_title)
        for widget, text in ((None, "Auf der Starthand: "), (self.starter_odds, ""), (None, " Starter, "),
                             (self.handtrap_odds, ""), (None, " Handtrap")):
            (widget or tk.Label(hand, text=text, fg=TEXT, bg=BG, font=self.font)).pack(side=tk.LEFT, anchor="s")
        self.second_odds = tk.Label(body, text="", fg=MUTED, bg=BG, font=self.font_small, anchor="w")
        self.counts_label = tk.Label(body, text="", fg=MUTED, bg=BG, font=self.font_small, anchor="w")
        self.counts_label.pack(fill=tk.X, pady=(0, int(6 * s)))
        # Winrate des angezeigten Decks (aus der Match History; leer, solange es keine Matches dazu gibt)
        self.winrate_label = tk.Label(body, text="", fg=MUTED, bg=BG, font=self.font_small, anchor="w")

        # Tabelle (Spalten je nach Option, siehe _rebuild_header)
        self.table_head = tk.Frame(body, bg=BG)
        self.table_head.pack(fill=tk.X)
        self._rebuild_header()
        list_frame = tk.Frame(body, bg=BG)
        list_frame.pack(fill=tk.BOTH, expand=True)
        self.list_canvas = tk.Canvas(list_frame, bg=BG, highlightthickness=0, bd=0)
        bar = DarkScrollbar(list_frame, command=self.list_canvas.yview, bg=BG, scale=self.s)
        self._bar_width = bar.winfo_reqwidth()
        self.list_canvas.config(yscrollcommand=bar.set)
        bar.pack(side=tk.RIGHT, fill=tk.Y)
        # Kopfzeile so breit wie die Zeilen darunter (ohne Scrollleiste), sonst stehen die Überschriften versetzt
        self.table_head.pack_configure(padx=(0, self._bar_width))
        self.list_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.list_inner = tk.Frame(self.list_canvas, bg=BG)
        self._inner_id = self.list_canvas.create_window(0, 0, window=self.list_inner, anchor="nw")
        self.list_inner.bind("<Configure>", lambda e: self.list_canvas.config(
            scrollregion=self.list_canvas.bbox("all")))
        self.list_canvas.bind("<Configure>", lambda e: self.list_canvas.itemconfigure(self._inner_id, width=e.width))
        bind_wheel(self.list_canvas)

        self._build_calculator(body)

        self.rescan_slot = tk.Frame(footer, bg=BG)  # bleibt beim Ausblenden des Knopfs an seinem Platz
        self.rescan_slot.pack(side=tk.RIGHT)
        self.rescan_btn = RoundedButton(self.rescan_slot, text="Neu scannen", command=self._rescan, role="accent",
                                        font=self.font_bold, padx=int(12 * s), pady=int(4 * s), radius=int(7 * s))
        self.rescan_btn.pack(side=tk.RIGHT)
        if self.stats_db is not None:
            small = dict(font=self.font_small, padx=int(9 * s), pady=int(4 * s), radius=int(6 * s))
            # Starthände aus der Factory (bzw. dem mitgelieferten Schnappschuss), sonst Einschätzung aus Kartentexten
            self.ash_btn = RoundedButton(footer, text="Ash-Prio", command=self.toggle_ash_prio, role="link", **small)
            self.ash_btn.pack(side=tk.RIGHT, padx=(0, int(6 * s)))
            self.side_btn = RoundedButton(footer, text="Side", command=self.toggle_side, role="link", **small)
            self.side_btn.pack(side=tk.RIGHT, padx=(0, int(6 * s)))
            self.combos_btn = RoundedButton(footer, text="Combos", command=self.toggle_combos, role="link", **small)
            self.combos_btn.pack(side=tk.RIGHT, padx=(0, int(6 * s)))

    def _build_calculator(self, parent: tk.Frame) -> None:
        s = self.s
        box = tk.Frame(parent, bg=PANEL, padx=int(10 * s), pady=int(6 * s))
        box.pack(fill=tk.X, pady=(int(8 * s), 0))
        self.calc_head = tk.Label(box, fg=GOLD, bg=PANEL, font=font(SIZE_SMALL, s, bold=True, serif=True),
                                  anchor="w", cursor="hand2")
        self.calc_head.pack(fill=tk.X)
        self.calc_head.bind("<Button-1>", lambda e: self.toggle_calculator())
        self.calc_body = tk.Frame(box, bg=PANEL)
        self.calc_vars = {}
        for col, (key, label, default, low, high) in enumerate((
                ("deck", "Deck", 40, 1, 90), ("copies", "Kopien", 3, 0, 60),
                ("hand", "Hand", HAND_FIRST, 1, 15), ("min", "mind.", 1, 1, 5))):
            var = tk.IntVar(value=default)
            tk.Label(self.calc_body, text=label, fg=MUTED, bg=PANEL, font=self.font_small).grid(row=0, column=col * 2,
                                                                                    padx=(0, int(3 * s)))
            spin = tk.Spinbox(self.calc_body, from_=low, to=high, textvariable=var, width=3, font=self.font_num, bg=BG,
                              fg=TEXT, buttonbackground=PANEL, insertbackground=TEXT, relief=tk.FLAT,
                              highlightthickness=1, highlightbackground=NEUTRAL, highlightcolor=INFO,
                              command=self._update_calculator)
            spin.grid(row=0, column=col * 2 + 1, padx=(0, int(8 * s)))
            spin.bind("<KeyRelease>", lambda e: self._update_calculator())
            allow_typing(spin)
            self.calc_vars[key] = var
        self.calc_result = tk.Label(self.calc_body, text="", fg=INFO, bg=PANEL, font=self.font_num)
        self.calc_result.grid(row=0, column=8, sticky="e")
        self.calc_body.grid_columnconfigure(8, weight=1)
        self._update_calculator()
        self._show_calculator()

    def toggle_calculator(self) -> None:
        self.settings[CALC_OPEN_KEY] = not self.settings.get(CALC_OPEN_KEY, False)
        self.save_settings()
        self._show_calculator()

    def _show_calculator(self) -> None:
        opened = bool(self.settings.get(CALC_OPEN_KEY, False))
        self.calc_head.config(text=("▼ Rechner" if opened else "▶ Rechner"))
        if opened:
            self.calc_body.pack(fill=tk.X)
        else:
            self.calc_body.pack_forget()

    def _rebuild_header(self) -> None:
        s = self.s
        # Feste Spaltenbreiten nach dem längsten möglichen Inhalt: keine Zeile darf eine Spalte verbreitern,
        # sonst stehen die Zahlen nicht mehr rechtsbündig untereinander. ✎ (selbst festgelegt) in eigener Spalte.
        percent = max(int(64 * s), self._label_width("100,0 %", self.font))
        columns = [("", max(int(36 * s), self._label_width("×3", self.font_bold))), ("Chance im 1. Zug", percent)]
        if self.show_second.get():
            columns.append(("2. Zug", percent))
        # Auch die Überschrift muss hineinpassen (sonst ist die Spalte in der Kopfzeile breiter als darunter)
        columns = [(title, max(width, self._label_width(title, self.font_small))) for title, width in columns]
        self.columns = [width for _, width in columns]
        for child in self.table_head.winfo_children():
            child.destroy()
        for col in range(len(columns) + 2):
            self.table_head.grid_columnconfigure(col, minsize=0)
        self._table_row(self.table_head, BG, ["Karte"] + [title for title, _ in columns],
                        [MUTED] * (len(columns) + 1), self.font_small)
        for label in self.table_head.winfo_children():
            label.bind("<Enter>", self._show_rating_tip)
            label.bind("<Leave>", self._hide_rating_tip)

    def _show_rating_tip(self, event) -> None:
        """Hinweis zur Einstufung als Tooltip am Tabellenkopf (statt einer dauernden Textzeile)."""
        self._hide_rating_tip()
        self._rating_tip = show_tip(
            self.win, "Klick auf Starter/Handtrap unter dem Namen ändert die Einstufung · Rechtsklick: automatisch\n"
                      "Maus über eine Karte im Deck zeigt ihre Werte",
            event.x_root - int(380 * self.s), event.y_root + int(18 * self.s), self.s)

    def _hide_rating_tip(self, event=None) -> None:
        tip, self._rating_tip = self._rating_tip, None
        if tip is not None:
            tip.destroy()

    def _label_width(self, text: str, font) -> int:
        """Breite einer Tabellenzelle mit diesem Text (am echten Label gemessen: ✎ kommt aus einer Ersatzschrift)."""
        label = tk.Label(self.win, text=text, font=font, padx=int(6 * self.s))
        width = label.winfo_reqwidth()
        label.destroy()
        return width

    @staticmethod
    def _calibrate(callback):
        if callback is not None:
            callback()

    def _open_options(self) -> None:
        self.speed.set(self.settings.get(SPEED_KEY, "normal"))  # Overlay-Knopf kann es inzwischen geändert haben
        self.autostart.set(autostart.is_enabled())  # das Tray-Menü kann es inzwischen geändert haben
        self.options_menu.popup_below(self.options_btn)

    def _on_option_changed(self) -> None:
        self.settings[HOVER_SCAN_KEY] = bool(self.hover_scan_enabled.get())
        self.settings[SHOW_SECOND_KEY] = bool(self.show_second.get())
        self.settings[ANIMATION_KEY] = bool(self.animation.get())
        self.save_settings()
        if not self.hover_scan_enabled.get():
            self._set_hover(None)
        self._rebuild_header()
        if self.analysis is not None:
            self._render()

    def _on_close_to_tray_changed(self) -> None:
        self.settings[CLOSE_TO_TRAY_KEY] = bool(self.close_to_tray.get())
        self.save_settings()

    def _on_update_after_duel_changed(self) -> None:
        self.settings[UPDATE_AFTER_DUEL_KEY] = bool(self.update_after_duel.get())
        self.save_settings()

    def _on_autostart_changed(self) -> None:
        error = autostart.set_enabled(bool(self.autostart.get()))
        self.autostart.set(autostart.is_enabled())  # der Haken zeigt den echten Zustand
        if error:
            self.set_status(error, BAD)

    def _on_read_method_changed(self) -> None:
        """Lesemethode für Import, Deck-Scan und Export (gilt ab dem nächsten Lesen)."""
        self.settings[READ_METHOD_KEY] = self.read_method.get()
        self.save_settings()
        self.options_menu.rebuild()  # Tempo nur bei Texterkennung
        self.set_status(f"Karten lesen: {READ_METHODS[self.read_method.get()]} – gilt ab dem nächsten Scan/Import",
                        INFO)

    def _on_speed_changed(self) -> None:
        self.settings[SPEED_KEY] = self.speed.get()
        self.save_settings()
        self.set_status(f"Tempo: {SPEEDS[self.speed.get()]}", INFO)

    # ── Starter aus Guides (Master Duel Meta) ──
    def load_guides(self) -> None:
        """Starter-Einstufungen für das gescannte Deck online nachladen (im Hintergrund)."""
        if self.analysis is None or self.scanning or self.stats_db is None:
            self.set_status("Erst das Deck scannen, dann Starter nachladen", WARN)
            return
        if self._guide_thread is not None and self._guide_thread.is_alive():
            return
        ids = [e.key for e in self.analysis.entries("Main") if not e.key.startswith("?")]
        copies = {e.key: e.copies for e in self.analysis.entries("Main")}
        self.set_status("Lade Starter aus den Deck-Guides (Master Duel Meta) …", INFO)
        self._guide_thread = threading.Thread(target=self._guide_worker, args=(self.stats_db, ids, copies),
                                              daemon=True)
        self._guide_thread.start()

    def _guide_worker(self, db: CardStatsDB, ids: List[str], copies: Dict[str, int]) -> None:
        try:
            db.refresh(ids)  # aktuelle Kartentexte (Errata, neue Karten)
            infos = {cid: db.info(cid) for cid in ids}
            infos = {cid: info for cid, info in infos.items() if info is not None}
            weight = Counter()
            for cid, info in infos.items():
                if info.archetype:
                    weight[info.archetype] += copies.get(cid, 1)
            archetypes = [name for name, count in weight.most_common(GUIDE_ARCHETYPES) if count >= GUIDE_MIN_COPIES]
            if not archetypes:
                self._guide_result = ("Keine Archetypen im Deck erkannt – keine Guides gefunden", WARN)
                return
            verdicts = starter_guides.lookup(archetypes, [info.name for info in infos.values()])
            stored = db.store_guide(verdicts)
            in_deck = {cid: value for cid, value in stored.items() if cid in infos}
            guides = sorted({v.guide.strip() for v in verdicts})
            if not guides:
                self._guide_result = (f"Kein Guide zu {', '.join(archetypes)} gefunden", WARN)
                return
            yes = sum(1 for v in in_deck.values() if v)
            self._guide_result = (f"Guides geladen ({', '.join(guides)}): {yes} Starter, "
                                  f"{len(in_deck) - yes} kein Starter in deinem Deck übernommen", GOOD)
        except Exception as e:  # offline, Seite geändert …
            self._guide_result = (f"Starter nachladen fehlgeschlagen: {e}", BAD)

    def _show_guide_result(self) -> None:
        if self._guide_result is None:
            return
        text, color = self._guide_result
        self._guide_result = None
        if self.analysis is not None:
            self.analysis.reload_starters()
            self._render()
        self.set_status(text, color)

    # ── Verlauf der importierten Decks ──
    def toggle_history(self, state: Optional[dict] = None) -> None:
        if self.history is not None:
            self._close_history()
            return
        from history_panel import HistoryPanel  # importiert die Farben von hier
        self._close_side_panels()  # lägen an derselben Stelle
        self.history = HistoryPanel(self.win, self.stats_db, on_import=self._import_code, on_copy=self._copy_code,
                                    on_close=self._on_history_closed, on_open=self._open_history_entry, state=state)
        self._refresh_nav()

    def _open_history_entry(self, entry) -> None:
        """"Laden" im Verlauf: Deck hier anzeigen, "← Übersicht" führt zurück (Auswahl und Scrollstand bleiben)."""
        self.load_history_deck(entry)
        self._from_history = True

    def _back_to_history(self) -> None:
        self.back_btn.pack_forget()
        self.toggle_history(self._history_state)

    def _close_history(self) -> None:
        if self.history is not None:
            self.history.close()  # ruft _on_history_closed

    def _on_history_closed(self) -> None:
        self._history_state, self.history = self.history.state, None
        self._refresh_nav()

    # ── Winrate (Match History von Master Duel) ──
    def toggle_winrate(self) -> None:
        if self.winrate is not None:
            self._close_winrate()
            return
        from winrate_panel import WinratePanel  # importiert die Farben von hier
        self._close_side_panels()  # lägen an derselben Stelle
        self.winrate = WinratePanel(self.win, self.stats_db, self.settings, self.save_settings,
                                    on_open=self._open_winrate_deck, on_close=self._on_winrate_closed,
                                    tracking=self.read_method.get() == "memory")
        self._refresh_nav()

    def _close_winrate(self) -> None:
        if self.winrate is not None:
            self.winrate.close()  # ruft _on_winrate_closed

    def _on_winrate_closed(self) -> None:
        self.winrate = None
        self._refresh_nav()

    def _close_side_panels(self) -> None:
        """Verlauf, Winrate, Staples, Combos, Matchup, Side und Ash-Prio liegen an derselben Stelle: höchstens eins."""
        self._close_history()
        self._close_winrate()
        self._close_staples()
        self._close_combos()
        self._close_matchup()
        self._close_side()
        self._close_ash_prio()
        if not self.closed:
            if self._nav_job is not None:
                self.win.after_cancel(self._nav_job)  # nur der letzte Aufruf zählt
            self._nav_job = self.win.after(1, self._refresh_nav)  # der Aufrufer öffnet danach das neue Fenster

    def _refresh_nav(self) -> None:
        """Tabs: der Tab der offenen Ansicht ist gold markiert, die Ansicht ersetzt die Deck-Ansicht (Titel, Fuß)."""
        if self.closed:
            return
        shown = None
        for button, panel, title, rest in (("history_btn", self.history, "Verlauf", "nav"),
                                           ("winrate_btn", self.winrate, "Winrate", "nav"),
                                           ("staples_btn", self.staples, "Staples", "nav"),
                                           ("matchup_btn", self.matchup, "Matchup", "nav"),
                                           ("ash_btn", self.ash_prio, "Ash-Prio", "link"),
                                           ("side_btn", self.side, "Side", "link"),
                                           ("combos_btn", self.combos, "Combos", "link")):
            if hasattr(self, button):
                getattr(self, button).config(role=rest if panel is None else "active")
            if panel is not None:
                shown = (panel, title)
        self.title_label.config(text=shown[1] if shown else "Deck")
        self.deck_body.pack_forget()
        if shown is None:
            self.deck_body.pack(fill=tk.BOTH, expand=True)
            self.rescan_btn.pack()
        else:
            shown[0].win.pack(fill=tk.BOTH, expand=True)
            self.rescan_btn.pack_forget()

    # ── Side-Profile (Karten für ein Match tauschen) ──
    def toggle_side(self) -> None:
        if self.side is not None:
            self._close_side()
            return
        if self.analysis is None or self.scanning or self.offline:
            self._close_side_panels()  # Status steht in der Deck-Ansicht
            self.set_status("Side-Profile gelten für das Deck im Spiel: erst das Deck scannen"
                            if not self.offline else "Side-Profile gelten für das Deck im Spiel, nicht für den "
                                                     "Verlauf – „Neu scannen“", WARN)
            return
        from side_panel import SidePanel  # importiert die Farben von hier
        self._close_side_panels()
        self._show_deck_winrate()  # bestimmt den Namen des angezeigten Decks
        deck, zones, names, unknown = self._deck_cards()
        self.side = SidePanel(self.win, self.stats_db, self._deck_name or "Deck", deck, zones, names,
                              on_swap=self._side_swap, on_close=self._on_side_closed,
                              unknown=unknown, memory=self.read_method.get() == "memory")
        self._refresh_nav()

    def _deck_cards(self):
        """
        ({Passcode: Kopien}, {Passcode: Zone}, {Passcode: Name}, Zahl nicht sicher erkannter Karten) des Decks.
        Unsicher erkannte Karten zählen mit: Ein Tausch auf Grundlage einer falsch gelesenen Karte würde die
        Kontrolle am Ende das Deck "korrigieren" lassen.
        """
        deck: Counter = Counter()
        zones: Dict[str, str] = {}
        names: Dict[str, str] = {}
        unknown = sum(1 for c in self.analysis.scan.cards if c.match.cid and not c.match.sure)
        for zone in ("Main", "Extra"):
            for entry in self.analysis.entries(zone):
                if entry.key.startswith("?"):
                    unknown += entry.copies
                    continue
                info = self.analysis.info(entry)
                deck[entry.key] += entry.copies
                zones[entry.key] = zone
                names[entry.key] = info.name if info else entry.name
        return dict(deck), zones, names, unknown

    def _side_swap(self, target: List[str], label: str) -> None:
        """Nur tauschen, wenn noch genau das gescannte Deck im Editor liegt: Das Ziel-Deck ist daraus berechnet, die
        Kontrolle am Ende würde sonst spätere Änderungen von Hand wieder rückgängig machen."""
        if self.on_side_swap is None:
            return
        reason = self.change_reason() or current_changes(self.analysis.scan)
        if reason:
            self.set_status(f"Deck hat sich seit dem Scan geändert ({reason}) – erst „Neu scannen“, dann tauschen",
                            WARN)
            return
        self.on_side_swap(target, label)

    def _close_side(self) -> None:
        if self.side is not None:
            self.side.close()  # ruft _on_side_closed

    def _on_side_closed(self) -> None:
        self.side = None
        self._refresh_nav()

    # ── Ash-Prio (Spickzettel aus der Factory) ──
    def toggle_ash_prio(self) -> None:
        if self.ash_prio is not None:
            self._close_ash_prio()
            return
        if self.analysis is None or self.scanning:
            self._close_side_panels()  # Status steht in der Deck-Ansicht
            self.set_status("Erst das Deck scannen, dann den Spickzettel öffnen", WARN)
            return
        from ash_panel import AshPrioPanel  # importiert die Farben von hier
        self._close_side_panels()
        self._show_deck_winrate()
        deck, _, names, _ = self._deck_cards()
        self.ash_prio = AshPrioPanel(self.win, self._deck_name or "Deck", deck, on_close=self._on_ash_prio_closed,
                                     names=names, db=self.stats_db)
        self._refresh_nav()

    def _close_ash_prio(self) -> None:
        if self.ash_prio is not None:
            self.ash_prio.close()  # ruft _on_ash_prio_closed

    def _on_ash_prio_closed(self) -> None:
        self.ash_prio = None
        self._refresh_nav()

    # ── Matchup (Störkarten der Gegner) ──
    def toggle_matchup(self) -> None:
        if self.matchup is not None:
            self._close_matchup()
            return
        from matchup_panel import MatchupPanel  # importiert die Farben von hier
        self._close_side_panels()
        self._show_deck_winrate()  # bestimmt den Namen des angezeigten Decks
        self.matchup = MatchupPanel(self.win, self.stats_db, self.settings, self.save_settings,
                                    on_close=self._on_matchup_closed, deck_name=self._deck_name)
        self._refresh_nav()

    def _close_matchup(self) -> None:
        if self.matchup is not None:
            self.matchup.close()  # ruft _on_matchup_closed

    def _on_matchup_closed(self) -> None:
        self.matchup = None
        self._refresh_nav()

    # ── Staples (Vergleich mit den Top-Listen) ──
    def toggle_staples(self) -> None:
        if self.staples is not None:
            self._close_staples()
            return
        if self.analysis is None or self.scanning:
            self._close_side_panels()  # Status steht in der Deck-Ansicht
            self.set_status("Erst das Deck scannen, dann mit den Top-Listen vergleichen", WARN)
            return
        from staple_panel import StaplePanel  # importiert die Farben von hier
        self._close_side_panels()
        deck, archetypes, passcodes = self._deck_for_staples()
        self.staples = StaplePanel(self.win, self.stats_db, deck, archetypes, on_close=self._on_staples_closed,
                                   passcodes=passcodes)
        self._refresh_nav()

    def _close_staples(self) -> None:
        if self.staples is not None:
            self.staples.close()  # ruft _on_staples_closed

    def _on_staples_closed(self) -> None:
        self.staples = None
        self._refresh_nav()

    # ── Combos (Community-Combos von Master Duel Meta) ──
    def toggle_combos(self) -> None:
        if self.combos is not None:
            self._close_combos()
            return
        if self.analysis is None or self.scanning:
            self._close_side_panels()  # Status steht in der Deck-Ansicht
            self.set_status("Erst das Deck scannen, dann die Combos dazu suchen", WARN)
            return
        from combo_panel import ComboPanel  # importiert die Farben von hier
        self._close_side_panels()
        main, extra, archetypes = self._deck_by_zone()
        self.combos = ComboPanel(self.win, self.stats_db, main, extra, archetypes, on_close=self._on_combos_closed)
        self._refresh_nav()

    def _close_combos(self) -> None:
        if self.combos is not None:
            self.combos.close()  # ruft _on_combos_closed

    def _on_combos_closed(self) -> None:
        self.combos = None
        self._refresh_nav()

    def _deck_by_zone(self):
        """({englischer Kartenname: Kopien} Main, dasselbe für das Extra Deck, häufigste Archetypen) des Decks."""
        zones: Dict[str, Counter] = {"Main": Counter(), "Extra": Counter()}
        weight: Counter = Counter()
        for zone, deck in zones.items():
            for entry in self.analysis.entries(zone):
                info = self.analysis.info(entry)
                if info is None and entry.key.startswith("?"):
                    continue  # nicht erkannt
                deck[info.name if info else entry.name] += entry.copies
                if info is not None and info.archetype:
                    weight[info.archetype] += entry.copies
        archetypes = [name for name, count in weight.most_common(GUIDE_ARCHETYPES) if count >= GUIDE_MIN_COPIES]
        return dict(zones["Main"]), dict(zones["Extra"]), archetypes

    def _deck_for_staples(self):
        """
        ({englischer Kartenname: Kopien}, häufigste Archetypen, {Kartenname: Passcode fürs Bild}) des angezeigten
        Decks (Main + Extra).
        """
        deck: Counter = Counter()
        passcodes: Dict[str, str] = {}
        weight: Counter = Counter()
        for zone in ("Main", "Extra"):
            for entry in self.analysis.entries(zone):
                info = self.analysis.info(entry)
                if info is None and entry.key.startswith("?"):
                    continue  # nicht erkannt
                name = info.name if info else entry.name
                deck[name] += entry.copies
                passcodes.setdefault(name, entry.key)
                if info is not None and info.archetype:
                    weight[info.archetype] += entry.copies
        archetypes = [name for name, count in weight.most_common(GUIDE_ARCHETYPES) if count >= GUIDE_MIN_COPIES]
        return dict(deck), archetypes, passcodes

    def _open_winrate_deck(self, name: str, code: str) -> None:
        """Deck aus der Winrate hier anzeigen (wie aus dem Verlauf)."""
        self._close_winrate()
        self.load_history_deck(SimpleNamespace(name=name, code=code))

    def refresh_winrate(self) -> None:
        """Neue Matches übernommen → Winrate-Fenster und die Zeile zum Deck aktualisieren."""
        if self.closed:
            return
        if self.winrate is not None:
            self.winrate.refresh()
        if self.matchup is not None:
            self.matchup.refresh()
        self._show_deck_winrate()

    def _show_deck_winrate(self) -> None:
        if self.stats_db is None or self.analysis is None:
            self._set_deck_winrate("")
            return
        from winrate_panel import summary
        from match_history import RANKED
        try:
            if self._deck_name is None:
                ids = [e.key for zone in ("Main", "Extra") for e in self.analysis.entries(zone)
                       for _ in range(e.copies) if not e.key.startswith("?")]
                self._deck_name = self.stats_db.deck_name(ids)
            stats = self.stats_db.win_stats(self._deck_name, RANKED)
            text = f"Winrate Ranked ({self._deck_name}): {summary(stats)}" if stats.matches else ""
        except Exception:  # Datenbank gesperrt o.Ä. – Winrate ist nur Zusatz
            text = ""
        self._set_deck_winrate(text)

    def _set_deck_winrate(self, text: str) -> None:
        """Die Zeile belegt nur dann Platz, wenn sie etwas zeigt."""
        self.winrate_label.config(text=text)
        if text:
            self.winrate_label.pack(fill=tk.X, pady=(0, int(4 * self.s)), before=self.table_head)
        else:
            self.winrate_label.pack_forget()

    def _import_code(self, code: str) -> None:
        if self.on_import_code is not None:
            self.on_import_code(code)

    def _copy_code(self, code: str) -> None:
        if self.on_copy_code is not None:
            self.on_copy_code(code)
            self.set_status("Deck-Code kopiert", GOOD)

    def load_history_deck(self, entry) -> None:
        """Deck aus dem Verlauf hier anzeigen (Analyse aus dem Deck-Code, im Hintergrund – evtl. Stats online)."""
        if self.scanning:
            return
        self._from_history = False
        self.set_status(f"Lade „{entry.name}“ aus dem Verlauf …", INFO)
        threading.Thread(target=self._history_worker, args=(entry,), daemon=True).start()

    def _history_worker(self, entry) -> None:
        from history_panel import deck_from_history
        try:
            scan = deck_from_history(entry.code, self.stats_db)
            missing = self.stats_db.ensure(c.match.cid for c in scan.cards if c.match.cid)
            if missing:  # erst jetzt bekannt (online nachgeladen): Namen und Main/Extra stimmen dann
                scan = deck_from_history(entry.code, self.stats_db)
            self._history_result = (scan, entry, missing)
        except Exception as e:  # beschädigter Code, Datenbank gesperrt …
            self._history_result = f"Deck aus dem Verlauf nicht lesbar: {e}"

    def _show_history_result(self) -> None:
        if self._history_result is None:
            return
        result, self._history_result = self._history_result, None
        if self.scanning:  # inzwischen läuft ein Scan des Decks im Spiel: der hat Vorrang
            return
        if isinstance(result, str):
            self.set_status(result, BAD)
            return
        scan, entry, missing = result
        self.set_scan(scan, missing, live=False)
        note = f" · {missing} Karte(n) ohne Stats (offline?)" if missing else ""
        self.set_status(f"Aus dem Verlauf: {entry.name}{note} – „Neu scannen“ liest wieder das Deck im Spiel",
                        WARN if missing else INFO)

    def _table_row(self, parent: tk.Frame, bg: str, texts: List[str], colors: List[str], font) -> List[tk.Label]:
        parent.grid_columnconfigure(0, weight=1)
        labels = []
        for col, (text, color) in enumerate(zip(texts, colors)):
            label = tk.Label(parent, text=text, fg=color, bg=bg, font=font, anchor="w" if col == 0 else "e",
                             padx=int(6 * self.s), pady=int(2 * self.s))
            label.grid(row=0, column=col, sticky="ew")
            if col:
                parent.grid_columnconfigure(col, minsize=self.columns[col - 1])
            labels.append(label)
        return labels

    def _place_over_card_list(self) -> None:
        """Genau über die Kartenliste rechts im Deck-Editor; ohne Spiel rechts am Bildschirm."""
        s = self.s
        frame = md_layout.md_frame()
        if frame is not None:
            # Box der Kartenliste von Master Duel (innen x 1316–1869, y 172–1000, gemessen), 2–3 px Rand
            area = frame.region(1318, 180, 1868, 998)
            x, y, w, h = area["left"], area["top"], area["width"], area["height"]
            bar = self.master  # Hauptleiste: bleibt frei, wenn sie unter dem Fenster liegt
            if (bar.winfo_viewable() and bar.winfo_rootx() < x + w and bar.winfo_rootx() + bar.winfo_width() > x
                    and y < bar.winfo_rooty() < y + h):
                h = bar.winfo_rooty() - int(6 * s) - y
            # Die Schrift wächst nicht mit dem Spiel-Fenster (kleines Fenster, z. B. 1600×900): Der Inhalt braucht
            # seine Breite, das Fenster ragt dann rechts über die Kartenliste hinaus (bleibt im Arbeitsbereich)
            if w < MIN_WIDTH * s:
                w = int(MIN_WIDTH * s)
                work = win_api.monitor_work_area(x, y)
                if work:
                    x = max(work[0], min(x, work[2] - w))
        else:
            w, h = int(MIN_WIDTH * s), int(890 * s)
            x, y = self.master.winfo_screenwidth() - w - int(60 * s), int(180 * s)
        self.win.geometry(f"{w}x{h}+{x}+{y}")
        self._width = w
        self.master.lift()  # die Hauptleiste liegt bei Überlappung immer oben
        self.status_label.config(wraplength=w - int(30 * s))
        self.counts_label.config(wraplength=w - int(30 * s), justify=tk.LEFT)

    # ── Zustand von außen ──
    def set_status(self, text: str, color: str = INFO) -> None:
        if not self.closed:
            self.status_label.config(text=text, fg=color)

    def set_scanning(self) -> None:
        self.scanning = True
        self._stop_watcher()
        self._set_hover(None)
        self.rescan_btn.config(state=tk.DISABLED)
        self.set_status("Deck wird gescannt …", INFO)

    def show_error(self, message: str) -> None:
        self.scanning = False
        self.rescan_btn.config(state=tk.NORMAL)
        self.set_status(f"Scan nicht möglich: {message}", BAD)

    def set_scan(self, scan: DeckScan, missing_stats: int = 0, live: bool = True) -> None:
        """live=False: Deck aus dem Verlauf – kein Mouseover über dem Spiel und keine Prüfung auf Änderungen."""
        self.scanning = False
        self.offline = not live
        if self.offline and self._from_history:
            self.back_btn.pack(side=tk.TOP, anchor="w", before=self.status_label, pady=(0, int(4 * self.s)))
        else:
            self._from_history = False
            self.back_btn.pack_forget()
        self._set_hover(None)
        self.rescan_btn.config(state=tk.NORMAL)
        self.analysis = DeckAnalysis(scan, self.stats_db)
        self._deck_name = None
        self._shown_reason = None
        note = f" · {missing_stats} Karte(n) ohne Stats (offline?)" if missing_stats else ""
        unsure = sum(1 for c in scan.cards if not (c.match.cid and c.match.sure))
        if unsure:
            note += f" · {unsure} Karte(n) unsicher erkannt"
        self.set_status(f"Deck gescannt{note}", GOOD if not note else WARN)
        self.calc_vars["deck"].set(self.analysis.main_size or 40)
        self._render()
        if live:
            self._start_watcher(scan)
        else:
            self._stop_watcher()

    def try_reuse(self, scan: DeckScan) -> bool:
        """Liegt noch dasselbe Deck da wie beim letzten Scan? Dann ohne neuen Scan übernehmen."""
        if current_changes(scan):
            return False
        self.set_scan(scan)
        self.set_status("Deck unverändert – letzter Scan übernommen", GOOD)
        return True

    def change_reason(self) -> Optional[str]:
        """Hat der Wächter seit dem Scan eine Änderung am Deck bemerkt? (Grund oder None)"""
        if self.analysis is None or self.scanning:
            return "noch nicht gescannt"
        if self.offline:
            return "Deck aus dem Verlauf angezeigt"
        return self.watcher.reason if self.watcher else None

    def set_visible(self, visible: bool) -> None:
        """Ausblenden, wenn Master Duel nicht vorne ist. Unsichtbar lässt das Menü Klicks durch."""
        if self.closed or visible == self._visible:
            return
        self._visible = visible
        set_alpha(self.win, 1.0 if visible else 0.0)
        for panel in (self.winrate, self.staples, self.combos):  # eigene Fenster (Replay, Kartentipp) darüber
            if panel is not None:
                panel.set_visible(visible)
        try:
            win_api.set_ex_style(int(self.win.wm_frame(), 16), win_api.WS_EX_TRANSPARENT, not visible)
        except (tk.TclError, ValueError, OSError):
            pass
        if not visible:
            self._set_hover(None)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self._art_stop.set()
        self._hide_rating_tip()
        self._stop_watcher()
        self._close_side_panels()
        for job in (self._poll_job, self._nav_job):
            if job is not None:
                try:
                    self.win.after_cancel(job)
                except tk.TclError:
                    pass
        self.hover.destroy()
        self.win.destroy()
        self.on_close()

    # ── Liste ──
    def _render(self) -> None:
        for child in self.list_inner.winfo_children():
            child.destroy()
        self._rows.clear()
        self._row_bg.clear()
        self._role_labels.clear()
        self._art.clear()
        self._highlighted = None
        analysis = self.analysis
        self._show_summary()
        self._show_deck_winrate()

        name_font = tkfont.Font(font=self.font_name)
        # Breite für den Namen: Fenster minus Ränder, Scrollleiste, Bild und die Zahlen-Spalten
        name_width = max(int(80 * self.s), self._width - sum(self.columns) - self._bar_width - self.art_size
                         - int(40 * self.s))
        for i, entry in enumerate(analysis.entries("Main")):
            self._add_row(entry, ROW_ALT if i % 2 else BG, name_font, name_width)
        extras = analysis.entries("Extra")
        if extras:
            tk.Label(self.list_inner, text="Extra Deck", fg=GOLD, bg=BG, font=font(SIZE_TEXT, self.s, bold=True,
                     serif=True), anchor="w").pack(fill=tk.X, pady=(int(8 * self.s), 2))
            for i, entry in enumerate(extras):
                self._add_row(entry, ROW_ALT if i % 2 else BG, name_font, name_width)
        self.list_canvas.yview_moveto(0)
        self._load_missing_images()
        self._start_art()

    def _show_summary(self) -> None:
        """Chancen auf Starter/Handtrap und die Kartenzahlen."""
        analysis = self.analysis
        starters, unknown = analysis.starter_copies()
        handtraps, _ = analysis.handtrap_copies()
        starter_first, starter_second = analysis.starter_odds()
        handtrap_first, handtrap_second = analysis.handtrap_odds()
        self.starter_odds.config(text=pct(starter_first))
        self.handtrap_odds.config(text=pct(handtrap_first))
        if self.show_second.get():
            self.second_odds.config(text=f"Als Zweiter ({HAND_SECOND} Karten): {pct(starter_second)} Starter, "
                                         f"{pct(handtrap_second)} Handtrap")
            self.second_odds.pack(fill=tk.X, before=self.counts_label)
        else:
            self.second_odds.pack_forget()
        text = (f"{analysis.main_size} Karten im Main Deck, {analysis.sizes.get('Extra', 0)} im Extra Deck, "
                f"{starters} Starter und {handtraps} Handtraps")
        if unknown:
            text += f" ({unknown} Karte(n) ohne Einstufung nicht mitgezählt)"
        self.counts_label.config(text=text)

    def _photo(self, key: str, color: str):
        """Bild der Zeile (Ausschnitt mit Rahmenfarbe); solange es nicht fertig vorbereitet ist der Platzhalter."""
        ident = (key, color) if (key, color) in self._photos else ("", color)
        if ident not in self._photos:
            self._photos[ident] = ImageTk.PhotoImage(art_image(None, self.art_size, color), master=self.win)
        return self._photos[ident]

    def _start_art(self) -> None:
        """Vorhandene, noch nicht fertige Zeilenbilder im Hintergrund laden und skalieren (ersetzt eine laufende)."""
        self._art_stop.set()
        self._art_stop, self._art_queue = threading.Event(), queue.Queue()
        jobs = [(key, path, color) for key, (_, color) in self._art.items() if (key, color) not in self._photos
                for path in [card_images.image_path(key, self.image_folder)] if os.path.exists(path)]
        if jobs:
            threading.Thread(target=_prepare_art, args=(jobs, self.art_size, self._art_queue, self._art_stop),
                             daemon=True).start()

    def _show_art(self) -> None:
        """Takt: je Aufruf nur wenige fertige Bilder zu PhotoImage machen (nur im Tk-Thread erlaubt)."""
        for _ in range(ART_PER_TICK):
            try:
                key, color, image = self._art_queue.get_nowait()
            except queue.Empty:
                return
            self._photos[(key, color)] = ImageTk.PhotoImage(image, master=self.win)
            if key in self._art and self._art[key][1] == color:
                self._art[key][0].config(image=self._photos[(key, color)])

    def _load_missing_images(self) -> None:
        """Fehlende Kartenbilder einmal im Hintergrund laden; _poll tauscht danach nur die Bilder der Zeilen aus."""
        missing = [key for key in self._art if not os.path.exists(card_images.image_path(key, self.image_folder))]
        if not missing or (self._download is not None and self._download.is_alive()):
            return
        self._images_loaded = threading.Event()
        self._download = threading.Thread(target=_download_images, args=(missing, self.image_folder,
                                                                        self._images_loaded), daemon=True)
        self._download.start()

    def _show_new_images(self) -> None:
        if not self._images_loaded.is_set():
            return
        self._images_loaded.clear()
        self._start_art()

    def _add_row(self, entry: DeckEntry, bg: str, name_font, name_width: int) -> None:
        s, analysis = self.s, self.analysis
        info = analysis.info(entry)
        row = tk.Frame(self.list_inner, bg=bg)
        row.pack(fill=tk.X)
        row.grid_columnconfigure(0, weight=1)
        for col, width in enumerate(self.columns, 1):
            row.grid_columnconfigure(col, minsize=width)
        left = tk.Frame(row, bg=bg)
        left.grid(row=0, column=0, sticky="w")
        color = frame_color(info.frame) if info else MUTED
        art = tk.Label(left, image=self._photo(entry.key, color), bg=bg, bd=0)
        art.pack(side=tk.LEFT, padx=(int(6 * s), int(8 * s)), pady=int(2 * s))
        if entry.key.isdigit():
            self._art[entry.key] = (art, color)
        names = tk.Frame(left, bg=bg)
        names.pack(side=tk.LEFT)
        tk.Label(names, text=self._fit(entry.name, name_font, name_width), fg=TEXT, bg=bg, font=self.font_name,
                 anchor="w", padx=0).pack(anchor="w")
        tk.Label(row, text=f"×{entry.copies}", fg=AMBER, bg=bg, font=self.font_bold, padx=int(6 * s)).grid(
            row=0, column=1, sticky="e")
        if entry.zone == "Main":
            stats = analysis.stats(entry)
            values = [(pct(stats.first), TEXT)] + ([(pct(stats.second), MUTED)] if self.show_second.get() else [])
            self._add_ratings(entry, names, bg)
        else:
            values = [("–", MUTED)] * (len(self.columns) - 1)
        for col, (text, value_color) in enumerate(values, 2):
            tk.Label(row, text=text, fg=value_color, bg=bg, font=self.font, padx=int(6 * s)).grid(
                row=0, column=col, sticky="e")
        self._rows[entry.key] = row
        self._row_bg[entry.key] = bg

    def _add_ratings(self, entry: DeckEntry, parent: tk.Frame, bg: str) -> None:
        """Zeile "Starter  Handtrap" unter dem Namen: Klick ändert die Einstufung, Rechtsklick → wieder automatisch."""
        line = tk.Frame(parent, bg=bg)
        line.pack(anchor="w")
        labels = []
        for (text, color), toggle, reset in zip(self._rating_cells(entry),
                                                (self._toggle_starter, self._toggle_handtrap),
                                                (self._reset_starter, self._reset_handtrap)):
            # Chip: 1 px Rand in der Schriftfarbe, damit er als Schaltfläche erkannt wird
            label = tk.Label(line, text=text, fg=color, bg=bg, font=self.font_small, bd=0, padx=int(5 * self.s), pady=0,
                             highlightthickness=1, highlightbackground=color, highlightcolor=color)
            label.pack(side=tk.LEFT, padx=(0, int(6 * self.s)), pady=(int(2 * self.s), 0))
            if not entry.key.startswith("?") and self.stats_db is not None:
                label.config(cursor="hand2")
                label.bind("<Enter>", lambda e, w=label: w.config(bg=GOLD_HOVER))
                label.bind("<Leave>", lambda e, w=label, k=entry.key: w.config(
                    bg=HIGHLIGHT if self._highlighted == k else self._row_bg[k]))
                label.bind("<Button-1>", lambda e, en=entry, f=toggle: f(en))
                label.bind("<Button-3>", lambda e, en=entry, f=reset: f(en))
            labels.append(label)
        self._role_labels[entry.key] = tuple(labels)

    def _rating_cells(self, entry: DeckEntry) -> List[tuple]:
        """[(Text, Farbe)] für Starter und Handtrap einer Zeile des Main Decks."""
        starter, handtrap = self.analysis.starter(entry), self.analysis.handtrap(entry)
        cells = []
        for caption, yes, value, manual in (("Starter", GOOD, starter.starter, starter.manual),
                                            ("Handtrap", HAND, handtrap.handtrap, handtrap.manual)):
            text = caption + ("?" if value is None else "") + (" ✎" if manual else "")
            cells.append((text, {True: yes, False: DIM, None: WARN}[value]))
        return cells

    def _rerate(self, entry: DeckEntry) -> None:
        """Nach einer geänderten Einstufung nur die zwei Labels und die Zusammenfassung neu setzen (die ganze Liste
        neu zu bauen dauert ~170 ms je Klick und springt nach oben)."""
        for label, (text, color) in zip(self._role_labels[entry.key], self._rating_cells(entry)):
            label.config(text=text, fg=color, highlightbackground=color, highlightcolor=color)
        self._show_summary()

    @staticmethod
    def _fit(text: str, font: tkfont.Font, width: int) -> str:
        if font.measure(text) <= width:
            return text
        while text and font.measure(text + "…") > width:
            text = text[:-1]
        return text + "…"

    def _toggle_starter(self, entry: DeckEntry) -> None:
        current = self.analysis.starter(entry).starter
        self.analysis.set_starter(entry, not current)
        self._rerate(entry)

    def _reset_starter(self, entry: DeckEntry) -> None:
        self.analysis.set_starter(entry, None)
        self._rerate(entry)

    def _toggle_handtrap(self, entry: DeckEntry) -> None:
        self.analysis.set_handtrap(entry, not self.analysis.handtrap(entry).handtrap)
        self._rerate(entry)

    def _reset_handtrap(self, entry: DeckEntry) -> None:
        self.analysis.set_handtrap(entry, None)
        self._rerate(entry)

    def _highlight(self, key: Optional[str]) -> None:
        if self._highlighted == key:
            return
        for k, color in ((self._highlighted, None), (key, HIGHLIGHT)):
            row = self._rows.get(k) if k else None
            if row is None:
                continue
            self._paint(row, color or self._row_bg[k])
        self._highlighted = key
        row = self._rows.get(key) if key else None
        if row is not None:
            self._scroll_into_view(row)

    @staticmethod
    def _paint(widget: tk.Misc, bg: str) -> None:
        """Hintergrund der Zeile samt allen verschachtelten Widgets (das Bild selbst bleibt)."""
        widget.config(bg=bg)
        for child in widget.winfo_children():
            ExtrasPanel._paint(child, bg)

    def _scroll_into_view(self, row: tk.Frame) -> None:
        total = max(1, self.list_inner.winfo_height())
        top, bottom = row.winfo_y() / total, (row.winfo_y() + row.winfo_height()) / total
        view_top, view_bottom = self.list_canvas.yview()
        if top < view_top:
            self.list_canvas.yview_moveto(top)
        elif bottom > view_bottom:
            self.list_canvas.yview_moveto(bottom - (view_bottom - view_top))

    def _update_calculator(self) -> None:
        try:
            deck, copies, hand, at_least = (int(self.calc_vars[k].get()) for k in ("deck", "copies", "hand", "min"))
        except (tk.TclError, ValueError):
            self.calc_result.config(text="–")
            return
        self.calc_result.config(text=f"→ {pct(p_at_least(deck, min(copies, deck), hand, at_least))}")

    def _rescan(self) -> None:
        if not self.scanning:
            self.on_rescan()

    # ── Maus über dem Deck ──
    def _poll(self) -> None:
        self._poll_job = None
        try:
            self._update_hover()
            self._update_change_warning()
            self._show_guide_result()
            self._show_history_result()
            self._show_new_images()
            self._show_art()
            clear_changed("extras-poll")
        except Exception:  # sonst schriebe ein Dauerfehler 20× je Sekunde einen Traceback ins Log
            dlog_changed("extras-poll", "[DECK-FENSTER] Fehler im Takt:\n" + traceback.format_exc())
        finally:
            if not self.closed:
                self._poll_job = self.win.after(POLL_MS, self._poll)

    def _frame(self):
        checked_at, frame = self._frame_cache
        if time.monotonic() - checked_at > FRAME_REFRESH:
            frame = md_layout.md_frame()
            self._frame_cache = (time.monotonic(), frame)
        return frame

    def _is_replay_open(self) -> bool:
        """Prüft, ob gerade ein Replay oder eine Duell-Ansicht geöffnet ist."""
        return bool(self.winrate and getattr(self.winrate, "duel", None) and not self.winrate.duel.closed)

    def _update_hover(self) -> None:
        if (not self.hover_scan_enabled.get() or self._is_replay_open() or self.analysis is None
                or self.scanning or self.offline or not self._visible or not self.is_active()):
            self._cursor_slot = None
            self._set_hover(None)
            return
        frame = self._frame()
        if frame is None:
            self._set_hover(None)
            return
        slot = slot_at(frame, self.analysis.scan.zones, *win_api.get_cursor_pos())
        self._cursor_slot = slot
        now = time.monotonic()
        if slot != self._candidate:
            self._candidate, self._candidate_since = slot, now
        # Erst reagieren, wenn die Maus kurz liegen bleibt: Beim schnellen Hin- und Herfahren springt das
        # Fenster sonst ständig auf/zu bzw. umher, und das kostet im Vollbild deutlich FPS
        settled = now - self._candidate_since >= (SHOW_DELAY if slot else HIDE_DELAY)
        if slot != self._hover_slot and settled:
            self._set_hover(slot, frame)

    def _set_hover(self, slot, frame=None) -> None:
        self._hover_slot = slot
        entry = self.analysis.entry_at(*slot) if (slot and self.analysis) else None
        if entry is None:
            self.hover.hide()
            self._highlight(None)
            return
        self._highlight(entry.key)
        rect = slot_rect(frame, self.analysis.scan.zones, *slot)
        # Ohne Animation: Stats sofort (schont die FPS des Spiels)
        self.hover.show(rect, entry.name, lambda: self._hover_content(entry),
                        duration=ANALYSIS_TIME if self.animation.get() else 0)

    def _hover_content(self, entry: DeckEntry) -> HoverContent:
        stats = self.analysis.stats(entry)
        warning = "Deck geändert – bitte neu scannen" if self.watcher and self.watcher.reason else ""
        if entry.key.startswith("?"):
            return HoverContent("Karte nicht erkannt", "", [], warning=warning or "Bitte neu scannen")
        if entry.zone == "Extra":
            rows = [HoverRow("IM EXTRA DECK", f"{entry.copies}×"), HoverRow("ZIEHCHANCE", "wird nicht gezogen", MUTED)]
            return HoverContent(entry.name, type_line(stats.info), rows, warning=warning)
        rows = [HoverRow("IM DECK", f"{entry.copies}× / {stats.deck_size}"),
                HoverRow(f"1. ZUG · {HAND_FIRST} KARTEN", pct(stats.first), INFO, stats.first)]
        if self.show_second.get():
            rows.append(HoverRow(f"2. ZUG · {HAND_SECOND} KARTEN", pct(stats.second), INFO, stats.second))
        if entry.copies >= 2:
            rows.append(HoverRow("2+ KOPIEN (1. ZUG)", pct(stats.two_first), MUTED))
        starter = stats.starter
        badge = {True: ("STARTER ✓", GOOD), False: ("KEIN STARTER", MUTED),
                 None: ("STARTER ?", WARN)}[starter.starter]
        # Bei "kein Starter" keine Begründung (nur bei Ja bzw. unbekannt interessant)
        note = "" if starter.starter is False else ("von dir festgelegt" if starter.manual else starter.reason)
        # Handtrap nur anzeigen, wenn sie eine ist (mit Begründung)
        handtrap = stats.handtrap
        badge2, note2 = None, ""
        if handtrap.handtrap:
            badge2 = ("HANDTRAP ✓", GOOD)
            note2 = "Handtrap: " + ("von dir festgelegt" if handtrap.manual else handtrap.reason)
        return HoverContent(entry.name, type_line(stats.info), rows, badge, note, warning, badge2, note2)

    # ── Deck-Änderungen ──
    def _start_watcher(self, scan: DeckScan) -> None:
        self._stop_watcher()
        self.watcher = DeckWatcher(scan, self.tesseract_cmd, lambda: self._cursor_slot,
                                   active=lambda: (self._visible and not self.scanning and self.is_active()
                                                   and self.hover.idle_for(WATCH_AFTER_HOVER)))
        self.watcher.start()

    def _stop_watcher(self) -> None:
        if self.watcher is not None:
            self.watcher.stop()
            self.watcher = None

    def _update_change_warning(self) -> None:
        reason = self.watcher.reason if self.watcher else None
        if reason == self._shown_reason or self.scanning:
            return
        self._shown_reason = reason
        if reason:
            self.set_status(f"⚠ Deck geändert ({reason}) – bitte neu scannen", WARN)
        else:
            self.set_status("Deck wieder wie beim Scan", GOOD)
