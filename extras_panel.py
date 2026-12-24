"""
Deck-Fenster (Button "Deck" im Overlay): öffnet sich über der Kartenliste von Master Duel.

Links die Symbolleiste (ui_parts.Rail) mit allen Ansichten, rechts die gewählte Ansicht; es ist immer genau eine offen.
Deck-Ansicht: Das Deck wird einmal gescannt (wie beim Export) und liegt dann als Kartenwand da (deck_wall) – unter jeder
Karte ihre Rolle (Starter/Handtrap), Anzahl und Chance auf der Starthand. Oben die Chance auf mind. 1 Starter bzw.
Handtrap (Klick lässt nur diese Karten hell), unten eine Leiste: Verteilung auf der Starthand, nach Klick auf eine Karte
ihre Einstufung zum Ändern, oder der Rechner. Fährt man im Deck im Spiel mit der Maus über eine Karte, erscheint daneben
ein kleines Fenster mit den Stats. Ändert sich das Deck (Kartenzahl oder Karten), heißt es "bitte neu scannen".
Weitere Ansichten: Combos (combo_panel), Side (side_panel), Ash-Prio (ash_panel), Matchup (matchup_panel), Staples
(staple_panel), Winrate (winrate_panel), Verlauf (history_panel) und Optionen (options_view).
Optionen → "Starter online laden": holt die Starter-Einstufungen für das Deck aus den Guides von Master Duel Meta (falls
die Textregeln danebenliegen) und speichert sie offline. Optionen → "Karten lesen": Speicher oder Texterkennung – gilt
für Import, Deck-Scan und Export.

Eine Ansicht ist ein Objekt mit `win` (Frame, Elternfenster ist `stage`), `close()` und optional `note` (tk.StringVar,
Text neben dem Titel) und `header_buttons(parent)` (Knöpfe neben dem ✕).
"""

import threading
import time
import tkinter as tk
import traceback
from contextlib import nullcontext
from collections import Counter
from types import SimpleNamespace
import tkinter.font as tkfont
from typing import Callable, Dict, List, Optional

from PIL import Image, ImageTk

import artwork
import autostart
import card_images
import md_layout
import glow
import motion
import win_api
import starter_guides
from card_stats import CardInfo, CardStatsDB, deck_archetypes
from deck_analysis import DeckAnalysis, DeckEntry, DeckWatcher, current_changes, slot_at, slot_rect
from debug_log import clear_changed, dlog_changed
from deck_export import DeckScan
from deck_wall import CardWall, Kpi, WallCard, percent as pct
from draw_odds import HAND_FIRST, p_at_least, p_exactly
from hover_card import HoverCard, HoverContent, HoverRow
from options_view import OptionsView
from rounded_button import RoundedButton, icon_button
from ui_parts import EDGE_PAD, Meter, Rail, Segment, Skeleton, Strip, add_tip
from window_style import (BAD, BG, COLOR_NAMES, COLORS, COLORS_KEY, FRAME_COLORS, GOOD, HAND, INFO, MUTED, RAIL, SIZE_HEAD, SIZE_NUM, SIZE_SMALL,
                          SIZE_TEXT, SIZE_TITLE,
                          TEXT, WARN, allow_typing, apply_frame, font, no_activate, set_alpha)

SHOW_SECOND_KEY = "DECK_SHOW_SECOND_TURN"  # Einstellung: Spalte "2. Zug" anzeigen
ANIMATION_KEY = "DECK_HOVER_ANIMATION"     # Einstellung: "Analyse…"-Animation (aus = Stats sofort)
HOVER_SCAN_KEY = "DECK_HOVER_SCAN_ENABLED" # Einstellung: Hover-Karten-Scan an/aus
# Einstellung: Wie Karten gelesen werden (Import, Deck-Scan, Export); fehlt sie, fragt das Overlay beim Start
READ_METHOD_KEY = "READ_METHOD"
READ_METHODS = {"memory": "Speicher lesen", "ocr": "Texterkennung"}
SPEED_KEY = "SPEED_PROFILE"
CALC_OPEN_KEY = "DECK_CALC_OPEN"  # Einstellung: unten steht der Rechner statt der Übersicht
BY_ROLE_KEY = "DECK_SORT_BY_ROLE"  # Einstellung: Kartenwand nach Rolle sortiert (sonst wie im Deck)
CLOSE_TO_TRAY_KEY = "CLOSE_TO_TRAY"  # Einstellung: ✕ der Hauptleiste versteckt das Overlay im Tray
UPDATE_AFTER_DUEL_KEY = "UPDATE_AFTER_DUEL"  # Einstellung: auch nach Duellen nach Updates sehen (sonst nur beim Start)
SPEEDS = {"fast": "Schnell", "normal": "Normal", "slow": "Langsam"}
WATCH_AFTER_HOVER = 1.5  # So lange nach dem Hover-Fenster keine Deck-Prüfung (liegt evtl. über dem Deck; schont FPS)
POLL_MS = 50          # Wie oft die Maus geprüft wird
SHOW_DELAY = 0.12     # So lange muss die Maus auf einer Karte liegen, bevor das Info-Fenster kommt/wechselt
HIDE_DELAY = 0.3      # Lücken zwischen Karten überbrücken: erst nach so langer Zeit ohne Karte ausblenden
CALM_AFTER_MS = 4000  # Erfolgsmeldungen weichen danach der Kartenzahl
HEAD, DECK_HEAD = 43, 120  # Höhe des Kopfs und des ganzen Deckbildes in der Deck-Ansicht
MIN_WIDTH = 550       # Mindestbreite des Fensters bei 1080p (der Inhalt braucht sie)
FRAME_REFRESH = 0.5   # Sekunden, bis die Fensterposition von Master Duel neu abgefragt wird

SPELL_KINDS = {"Normal": "Normal", "Quick-Play": "Schnell", "Field": "Feld", "Continuous": "Permanent",
               "Equip": "Ausrüstung", "Ritual": "Ritual", "Counter": "Konter"}


def type_line(info: Optional[CardInfo]) -> str:
    """'Monster, Stufe 4, Dracotail' aus den gespeicherten Kartendaten."""
    if info is None:
        return ""
    parts = []
    card_type = info.card_type.lower()
    if "spell" in card_type:
        parts.append(f"Zauber, {SPELL_KINDS.get(info.race, info.race)}")
    elif "trap" in card_type:
        parts.append(f"Falle, {SPELL_KINDS.get(info.race, info.race)}")
    else:
        kind = next((k.capitalize() for k in ("fusion", "synchro", "xyz", "link") if k in card_type), "Monster")
        parts.append(kind)
        if info.level and kind != "Link":
            parts.append(f"{'Rang' if kind == 'Xyz' else 'Stufe'} {info.level}")
    if info.archetype:
        parts.append(info.archetype)
    return ", ".join(parts)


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
                 on_check_update: Optional[Callable[[], None]] = None,
                 on_restart: Optional[Callable[[], None]] = None, image_folder: str = card_images.FOLDER):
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
        self.on_restart = on_restart                    # Optionen: neue Farben übernehmen
        self.s = scale = max(1.0, master.winfo_screenheight() / 1080.0)
        self.font = font(SIZE_TEXT, scale)
        self.font_bold = font(SIZE_TEXT, scale, bold=True)
        self.font_small = font(SIZE_SMALL, scale)
        self.font_strong = font(SIZE_SMALL, scale, bold=True)

        self.analysis: Optional[DeckAnalysis] = None
        self.watcher: Optional[DeckWatcher] = None
        self.scanning = False
        self._after_scan: Optional[Callable[[], None]] = None  # während des Scans angeklickte Ansicht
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
        self._highlighted: Optional[str] = None
        self._shown_reason: Optional[str] = None
        self._poll_job = None
        self._nav_job = None
        self._calm_job = None
        self._switching = False                # Wechsel zwischen zwei Ansichten: die Deck-Ansicht blitzt nicht auf
        self._shown = None                     # Ansicht, die gerade zu sehen ist
        self._slide = None
        self._covers: tuple = ()               # Titelkarten des angezeigten Decks (Kopf, Farbe)
        self._width = int(MIN_WIDTH * scale)   # _place_over_card_list setzt die echte Breite
        self._picked: Optional[str] = None     # angeklickte Karte (unten in der Leiste)
        self._focus: Optional[str] = None      # "starter"/"handtrap": nur diese Karten sind hell
        self._skeleton: Optional[Skeleton] = None  # Platzhalter beim ersten Scan
        self._guide_thread: Optional[threading.Thread] = None
        self._guide_result = None              # (Text, Farbe) vom Guide-Abruf, wird im UI-Thread angezeigt

        self.win = tk.Toplevel(master, bg=BG)
        self.win.overrideredirect(True)
        self.win.wm_attributes("-topmost", True)
        self.win.wm_attributes("-toolwindow", True)  # vor dem ersten Anzeigen: sonst steht es in der Taskleiste
        self.win.wm_attributes("-alpha", 1.0)
        self.show_second = tk.BooleanVar(master=self.win, value=bool(self.settings.get(SHOW_SECOND_KEY, False)))
        rate = motion.set_rate(self.settings.get(motion.RATE_KEY, "auto"))
        self.animation_rate = tk.StringVar(master=self.win, value=rate)
        self.animation = tk.BooleanVar(master=self.win, value=bool(self.settings.get(ANIMATION_KEY, True)))
        motion.set_enabled(self.animation.get())
        self.hover_scan_enabled = tk.BooleanVar(master=self.win, value=bool(self.settings.get(HOVER_SCAN_KEY, True)))
        self.read_method = tk.StringVar(master=self.win, value=self.settings.get(READ_METHOD_KEY, "ocr"))
        self.speed = tk.StringVar(master=self.win, value=self.settings.get(SPEED_KEY, "normal"))
        colors = self.settings.get(COLORS_KEY)
        self.colors = tk.StringVar(master=self.win, value=colors if colors in list(COLOR_NAMES) else "standard")
        self.close_to_tray = tk.BooleanVar(master=self.win, value=bool(self.settings.get(CLOSE_TO_TRAY_KEY, False)))
        self.update_after_duel = tk.BooleanVar(master=self.win,
                                               value=bool(self.settings.get(UPDATE_AFTER_DUEL_KEY, False)))
        self.autostart = tk.BooleanVar(master=self.win, value=autostart.is_enabled())  # Registry ist die Wahrheit
        self._build()
        self._place_over_card_list()
        apply_frame(self.win)
        no_activate(self.win)  # Klicks lassen Master Duel aktiv (sonst Taskleiste über dem Spiel)
        self.win.bind("<Escape>", lambda e: self.close())
        self.hover = HoverCard(master, scale, image_folder)
        self._poll()

    # ── Aufbau ──
    def _build(self) -> None:
        s = self.s
        items = [("Deck", "\uE8A9", self._close_side_panels)]
        if self.stats_db is not None:  # alles andere liest aus der Datenbank
            items += [("Combos", "\uE71B", self.toggle_combos), ("Side", "\uE8AB", self.toggle_side),
                      ("Ash-Prio", "\uEA18", self.toggle_ash_prio), None,
                      ("Matchup", "\uE716", self.toggle_matchup), ("Staples", "\uE734", self.toggle_staples),
                      ("Winrate", "\uE9D2", self.toggle_winrate), ("Verlauf", "\uE81C", self.toggle_history)]
        items.append(("Optionen", "\uE713", self.toggle_options))
        # Klick auf die schon offene Ansicht ändert nichts, nur "Optionen" führt zurück
        self.rail = Rail(self.win, [item and (item[0], item[1], lambda n=item[0], f=item[2]: self._go(n, f))
                                    for item in items], s)
        self.rail.place(x=0, y=0, relheight=1)
        left, pad = self.rail.closed_width, int(EDGE_PAD * s)
        self._pad = pad
        # Kopf über die ganze Breite: Deckfarbe und Kartenbilder, darauf Titel und Knöpfe
        self.head = artwork.Banner(self.win, s, HEAD, width=int(MIN_WIDTH * s) - left, folder=self.image_folder,
                                   on_colors=self._on_head_colors, loads=False)
        self.head.place(x=left, y=0, relwidth=1, width=-left)
        self.close_btn = icon_button(self.head, "\uE8BB", self.close, s, role="danger", size=SIZE_SMALL - 1)
        add_tip(self.close_btn, "Schließen", s)
        self.head.put(self.close_btn, 10, 7, right=True)
        self.header_slot = tk.Frame(self.head, bg=BG)  # Knöpfe der offenen Ansicht
        self.back_btn = icon_button(self.head, "\uE72B", self._back_to_history, s)
        add_tip(self.back_btn, "Zurück zum Verlauf", s)
        self.title_label = self.head.text(EDGE_PAD, HEAD / 2, SIZE_HEAD, bold=True, anchor="w")
        self.deck_note = tk.StringVar(master=self.win)
        self.note_label = self.head.text(EDGE_PAD, HEAD / 2 + 1, SIZE_SMALL, fg=artwork.SOFT, anchor="w")
        self._winrate_text = ""
        self.stage = tk.Frame(self.win, bg=BG)          # hier liegt die offene Ansicht
        self.stage.place(x=left, y=int(HEAD * s), relwidth=1, width=-left, relheight=1, height=-int(HEAD * s))

        self._build_deck()
        self._build_options()
        self.rail.select("Deck")
        self._show_header(None)
        self._place_view(None)

    def _build_deck(self) -> None:
        s, pad = self.s, int(EDGE_PAD * self.s)
        body = self.deck_body = tk.Frame(self.stage, bg=BG)
        # Statuszeile und Kennzahlen auf dem unteren Teil des Deckbildes (der obere ist der Kopf)
        self.deck_banner = artwork.Banner(body, s, DECK_HEAD - HEAD, top=HEAD, width=int(MIN_WIDTH * s)
                                          - self.rail.closed_width, folder=self.image_folder, loads=False)
        self.deck_banner.pack(fill=tk.X)
        self.status_label = self.deck_banner.text(EDGE_PAD, 0, SIZE_SMALL, fg=INFO)
        self.status_label.tip(lambda: self._winrate_text)
        self.starter_kpi = Kpi(self.deck_banner, "Starter", GOOD, lambda: self._set_focus("starter"), s)
        self.handtrap_kpi = Kpi(self.deck_banner, "Handtrap", HAND, lambda: self._set_focus("handtrap"), s)
        self.deck_banner.put(self.starter_kpi, EDGE_PAD, 23)
        self.deck_banner.put(self.handtrap_kpi, EDGE_PAD + Kpi.WIDTH + 4, 23)
        add_tip(self.starter_kpi, "Chance auf mindestens einen Starter. Klick zeigt nur die Starter", s)
        add_tip(self.handtrap_kpi, "Chance auf mindestens eine Handtrap. Klick zeigt nur die Handtraps", s)
        self.sort_btn = RoundedButton(self.deck_banner, command=self._toggle_order, font=self.font_strong, padx=int(9 * s),
                                      pady=int(5 * s))
        self.strip = Strip(body, s)
        self.strip.pack(side=tk.BOTTOM, fill=tk.X, padx=pad, pady=(int(8 * s), pad))
        self.wall = CardWall(body, s, self._on_pick, self.image_folder)
        self.wall.by_role = bool(self.settings.get(BY_ROLE_KEY, True))
        self.wall.pack(fill=tk.BOTH, expand=True, padx=(pad, 0))
        self._show_order()
        self.deck_banner.put(self.sort_btn, EDGE_PAD, 33, right=True)
        self.calc_vars = {key: tk.IntVar(master=self.win, value=value) for key, value in (
            ("deck", 40), ("copies", 3), ("hand", HAND_FIRST), ("min", 1))}

    def _build_options(self) -> None:
        menu = self.options_view = OptionsView(self.s)
        self.options = None                    # die Ansicht, solange sie offen ist
        ocr = lambda: self.read_method.get() == "ocr"  # noqa: E731
        menu.add_section("Karten lesen", "für Import, Scan und Export", tint=FRAME_COLORS["link"])
        menu.add_choice([(label, key) for key, label in READ_METHODS.items()], self.read_method,
                        command=self._on_read_method_changed, caption="Methode", icon="\uE890")
        menu.add_choice([(label, key) for key, label in SPEEDS.items()], self.speed,
                        command=self._on_speed_changed, visible=ocr, caption="Tempo", icon="\uEC4A")
        menu.add_section("Deck-Fenster", tint=FRAME_COLORS["spell"])
        menu.add_toggles([("Hover-Scan", self.hover_scan_enabled, "\uE962", "zeigt die Karte unter der Maus im Spiel"),
                          ("Animation", self.animation, "\uE768", "kleine Bewegungen beim Bedienen"),
                          ("Chancen für den 2. Zug", self.show_second, "\uE9D2",
                           "zusätzlich zu den 5 Karten der Starthand")],
                         command=self._on_option_changed)
        menu.add_choice([("Auto", "auto")] + [(f"{hz} Hz", hz) for hz in motion.RATES[1:]],
                        self.animation_rate, command=self._on_rate_changed, caption="Bildrate", icon="\uE7F4")
        menu.add_buttons([("Starter online laden", self.load_guides, "\uEBD3")])
        menu.add_section("Programm", tint=FRAME_COLORS["monster"])
        palettes = [(label, key) for key, label in COLOR_NAMES.items()]
        for caption, part in (("Farben", palettes[:3]), ("Weitere Farben", palettes[3:])):  # eine Zeile wäre zu schmal
            menu.add_choice(part, self.colors, command=self._on_colors_changed, caption=caption, icon="\uE790")
        menu.add_buttons([("Neu starten und Farben übernehmen", lambda: self.on_restart(), "\uE72C",
                           "erst danach ist die neue Palette zu sehen")], primary=True,
                         visible=lambda: self.on_restart is not None and self.colors.get() != COLORS)
        menu.add_toggles([("✕ versteckt im Tray", self.close_to_tray, "\uED1A", "sonst beendet ✕ das Programm")],
                         command=self._on_close_to_tray_changed, visible=lambda: self.has_tray)
        menu.add_toggles([("Mit Windows starten", self.autostart, "\uE770")], command=self._on_autostart_changed)
        if self.on_check_update is not None:   # sonst wird nur beim Programmstart geprüft
            # ein laufendes Duell ist nur im Speicher-Modus erkennbar: mit Texterkennung nur beim Start prüfen
            menu.add_toggles([("Nach Duell auf Update prüfen", self.update_after_duel, "\uE895")],
                             command=self._on_update_after_duel_changed, visible=lambda: not ocr())
            menu.add_buttons([("Nach Update suchen", self.on_check_update, "\uE721")])
        menu.add_section("Kalibrierung", "nur nötig, wenn Klicks danebengehen", tint=FRAME_COLORS["trap"])
        menu.add_buttons([("Automatisch", lambda: self._calibrate(self.on_auto_calibrate), "\uE81D"),
                          ("Von Hand", lambda: self._calibrate(self.on_calibrate_manual), "\uE7C9")])

    # ── Leiste unten: Übersicht, Karte oder Rechner ──
    def _show_strip(self, slide: bool = True) -> None:
        entry = self._entry(self._picked)
        self._strip_values = {}                # Beschriftung → (Balken, Zahl) der Übersicht
        inner = self.strip.content(slide)
        if entry is not None:
            self._build_card(inner, entry)
        elif self.settings.get(CALC_OPEN_KEY, False):
            self._build_calculator(inner)
        else:
            self._build_overview(inner)

    def _build_overview(self, inner: tk.Frame) -> None:
        """Wie viele Starter/Handtraps liegen auf der Starthand, und wie oft ist beides dabei?"""
        s = self.s
        for column, (role, title, color) in enumerate((("starter", "Starter", GOOD), ("handtrap", "Handtraps", HAND))):
            box = tk.Frame(inner, bg=RAIL)
            box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, int(18 * s)))
            head = tk.Frame(box, bg=RAIL)
            head.pack(fill=tk.X, pady=(0, int(2 * s)))
            tk.Label(head, text=title, fg=TEXT, bg=RAIL, font=self.font_bold, padx=0, pady=0).pack(side=tk.LEFT)
            tk.Label(head, text="je Starthand", fg=MUTED, bg=RAIL, font=self.font_small, pady=0).pack(side=tk.LEFT)
            for count in range(4):
                line = tk.Frame(box, bg=RAIL)
                line.pack(fill=tk.X)
                tk.Label(line, text=f"{count}+" if count == 3 else str(count), fg=TEXT, bg=RAIL, font=self.font_strong,
                         width=2, anchor="w", padx=0, pady=0).pack(side=tk.LEFT)
                value = tk.Label(line, text="–", fg=TEXT, bg=RAIL, font=self.font_strong, width=5, anchor="e", padx=0,
                                 pady=0)
                value.pack(side=tk.RIGHT)
                meter = Meter(line, color, int(8 * s))
                meter.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(int(3 * s), 0))
                self._strip_values[(role, count)] = meter, value
        side = tk.Frame(inner, bg=RAIL)
        side.pack(side=tk.RIGHT, fill=tk.Y)
        tk.Label(side, text="Beides", fg=TEXT, bg=RAIL, font=self.font_bold, padx=0, pady=0).pack(anchor="w")
        self.both_label = tk.Label(side, text="–", fg=TEXT, bg=RAIL, font=font(SIZE_NUM - 3, s, bold=True), padx=0,
                                   pady=0)
        self.both_label.pack(anchor="w")
        tk.Label(side, text="je mindestens eins", fg=MUTED, bg=RAIL, font=self.font_small, padx=0, pady=0).pack(
            anchor="w")
        RoundedButton(side, text="Rechner", command=self.toggle_calculator, font=self.font_strong, padx=int(10 * s),
                      pady=int(3 * s)).pack(anchor="w", side=tk.BOTTOM)
        self._update_overview()

    def _update_overview(self) -> None:
        if not self._strip_values or self.analysis is None:
            return
        deck = self.analysis.main_size
        copies = self._role_copies()
        for role in ("starter", "handtrap"):
            shares = [p_exactly(deck, copies[role], HAND_FIRST, k) for k in range(3)]
            for count, share in enumerate([*shares, max(0.0, 1 - sum(shares))]):
                meter, label = self._strip_values[(role, count)]
                meter.set(share)
                label.config(text=f"{share * 100:.0f} %")
        none = {role: 1 - p_at_least(deck, count, HAND_FIRST) for role, count in copies.items()}
        both = 1 - none["starter"] - none["handtrap"] + none["any"] if deck else 0.0
        self.both_label.config(text=pct(max(0.0, both)))

    def _role_copies(self) -> Dict[str, int]:
        """Kopien im Main Deck, die Starter, Handtrap bzw. mindestens eins davon sind."""
        copies = Counter(starter=0, handtrap=0, any=0)
        for entry in self.analysis.entries("Main"):
            starter, handtrap = self.analysis.starter(entry).starter, self.analysis.handtrap(entry).handtrap
            copies["starter"] += entry.copies * bool(starter)
            copies["handtrap"] += entry.copies * bool(handtrap)
            copies["any"] += entry.copies * bool(starter or handtrap)
        return copies

    def _build_card(self, inner: tk.Frame, entry: DeckEntry) -> None:
        """Angeklickte Karte: Bild, Chancen und die Einstufung zum Ändern."""
        s = self.s
        size = int(67 * s), int(98 * s)
        try:
            with Image.open(self.wall.picture_path(entry.key)) as image:
                self._card_photo = ImageTk.PhotoImage(image.convert("RGB").resize(size, Image.LANCZOS), master=self.win)
            tk.Label(inner, image=self._card_photo, bg=RAIL, bd=0, padx=0, pady=0).pack(
                side=tk.LEFT, padx=(0, int(13 * s)))
        except (OSError, ValueError):
            pass  # Bild (noch) nicht geladen: nur Text
        stats = self.analysis.stats(entry)
        side = tk.Frame(inner, bg=RAIL)
        side.pack(side=tk.RIGHT, fill=tk.Y)
        small = dict(font=self.font_strong, padx=int(10 * s), pady=int(3 * s))
        RoundedButton(side, text="Übersicht", command=lambda: self._on_pick(None), **small).pack(anchor="e")
        if stats.starter.manual or stats.handtrap.manual:
            auto = RoundedButton(side, text="Automatisch", command=lambda: self._reset_ratings(entry), **small)
            auto.pack(anchor="e", side=tk.BOTTOM)
            add_tip(auto, "Eigene Einstufung zurücknehmen", s)
        box = tk.Frame(inner, bg=RAIL)
        box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        title_font = font(SIZE_TITLE, s, bold=True)
        room = self._width - self.rail.closed_width - int((2 * EDGE_PAD + 24 + 80 + 105) * s)
        tk.Label(box, text=self._fit(entry.name, tkfont.Font(root=self.win, font=title_font), room), fg=TEXT, bg=RAIL,
                 font=title_font, padx=0, pady=0).pack(anchor="w")
        text = f"{entry.copies} {'Kopie' if entry.copies == 1 else 'Kopien'}, {pct(stats.first)} im 1. Zug"
        if self.show_second.get():
            text += f", {pct(stats.second)} im 2."
        tk.Label(box, text=text, fg=MUTED, bg=RAIL, font=self.font_small, padx=0, pady=0).pack(anchor="w")
        self.role_switches = {}
        editable = not entry.key.startswith("?") and self.stats_db is not None
        for role, caption, value, change in (("starter", "Starter", stats.starter.starter, self._rate_starter),
                                             ("handtrap", "Handtrap", stats.handtrap.handtrap, self._rate_handtrap)):
            line = tk.Frame(box, bg=RAIL)
            line.pack(anchor="w", pady=(int(3 * s), 0))
            tk.Label(line, text=caption, fg=TEXT, bg=RAIL, font=self.font_strong, width=9, anchor="w", padx=0).pack(
                side=tk.LEFT)
            if not editable:
                tk.Label(line, text="nicht erkannt", fg=MUTED, bg=RAIL, font=self.font_small).pack(side=tk.LEFT)
                continue
            switch = Segment(line, [(True, "Ja"), (False, "Nein")], value,
                             lambda on, f=change: f(entry, on), s, padx=13, height=24)
            switch.pack(side=tk.LEFT)
            reason = stats.starter if role == "starter" else stats.handtrap
            add_tip(switch, "von dir festgelegt" if reason.manual else reason.reason, s)
            self.role_switches[role] = switch

    def _build_calculator(self, inner: tk.Frame) -> None:
        s = self.s
        head = tk.Frame(inner, bg=RAIL)
        head.pack(fill=tk.X, pady=(0, int(8 * s)))
        tk.Label(head, text="Rechner", fg=TEXT, bg=RAIL, font=font(SIZE_TITLE, s, bold=True), padx=0).pack(side=tk.LEFT)
        RoundedButton(head, text="Übersicht", command=self.toggle_calculator, font=self.font_strong, padx=int(10 * s),
                      pady=int(3 * s)).pack(side=tk.RIGHT)
        row = tk.Frame(inner, bg=RAIL)
        row.pack(fill=tk.X)
        for key, caption, low, high in (("deck", "Deck", 1, 90), ("copies", "Kopien", 0, 60), ("hand", "Hand", 1, 15),
                                        ("min", "Mindestens", 1, 5)):
            box = tk.Frame(row, bg=RAIL)
            box.pack(side=tk.LEFT, padx=(0, int(9 * s)))
            tk.Label(box, text=caption, fg=MUTED, bg=RAIL, font=self.font_small, padx=0, pady=0).pack(anchor="w")
            line = tk.Frame(box, bg=RAIL)
            line.pack()
            var = self.calc_vars[key]
            for text, step in (("−", -1), ("+", 1)):
                RoundedButton(line, text=text, font=self.font_bold, padx=int(7 * s), pady=int(3 * s),
                              min_width=int(24 * s), command=lambda v=var, d=step, a=low, b=high: self._step(v, d, a, b)
                              ).pack(side=tk.LEFT if step < 0 else tk.RIGHT)
            field = tk.Entry(line, textvariable=var, width=3, justify=tk.CENTER, font=self.font_bold, bg=RAIL, fg=TEXT,
                             insertbackground=TEXT, relief=tk.FLAT, highlightthickness=0)
            field.pack(side=tk.LEFT)
            field.bind("<KeyRelease>", lambda e: self._update_calculator())
            allow_typing(field)
        self.calc_result = tk.Label(row, text="", fg=TEXT, bg=RAIL, font=font(SIZE_NUM - 3, s, bold=True), padx=0)
        self.calc_result.pack(side=tk.RIGHT, anchor="s")
        self._update_calculator()

    def _step(self, var: tk.IntVar, step: int, low: int, high: int) -> None:
        try:
            value = var.get()
        except tk.TclError:  # Feld leer oder keine Zahl
            value = low
        var.set(max(low, min(high, value + step)))
        self._update_calculator()

    def toggle_calculator(self) -> None:
        self.settings[CALC_OPEN_KEY] = not self.settings.get(CALC_OPEN_KEY, False)
        self.save_settings()
        self._show_strip()

    def _go(self, name: str, command: Callable[[], None]) -> None:
        self._after_scan = None
        if name != "Optionen":  # die Ansicht darunter wartet noch
            self._switching = True
            self._close_options()
            self._switching = False
        if name == "Optionen" or self._open_view()[0] != name:
            command()
        else:
            self._refresh_nav()

    def _need_scan(self, view: Callable[[], None], text: str) -> None:
        """Die Ansicht braucht ein gescanntes Deck: Läuft der Scan noch, öffnet sie sich danach von selbst."""
        self._close_side_panels()  # Status steht in der Deck-Ansicht
        if self.scanning:
            self._after_scan = view
            self.set_status("Deck wird noch gescannt, danach öffnet sich die Ansicht …", INFO)
        else:
            self.set_status(text, WARN)

    def _calibrate(self, callback) -> None:
        self._close_side_panels()
        if callback is not None:
            callback()

    def toggle_options(self) -> None:
        """Optionen über die offene Ansicht legen; der zweite Klick zeigt sie wieder, so wie sie war."""
        if self.options is not None:
            self._close_options()
            return
        self.win.focus_set()  # ein Suchfeld der verdeckten Ansicht soll keine Tasten mehr bekommen
        self.speed.set(self.settings.get(SPEED_KEY, "normal"))  # Overlay-Knopf kann es inzwischen geändert haben
        self.autostart.set(autostart.is_enabled())  # das Tray-Menü kann es inzwischen geändert haben
        self.options = self.options_view
        self.options.open(self.stage)
        self._refresh_nav()

    def _close_options(self) -> None:
        if self.options is not None:
            self.options.close()
            self.options = None
            self._refresh_nav()

    def _on_rate_changed(self) -> None:
        self.settings[motion.RATE_KEY] = motion.set_rate(self.animation_rate.get())
        self.save_settings()

    def _on_colors_changed(self) -> None:
        self.settings[COLORS_KEY] = self.colors.get()
        self.save_settings()
        self.options_view.rebuild()  # der Neustart steht nur da, solange er etwas ändert

    def _on_head_colors(self, colors: tuple) -> None:
        self.rail.set_accent(colors)
        if glow.ON:
            self.options_view.set_light(colors[0])

    def _on_option_changed(self) -> None:
        second_changed = self.show_second.get() != self.settings.get(SHOW_SECOND_KEY, False)
        self.settings[HOVER_SCAN_KEY] = bool(self.hover_scan_enabled.get())
        self.settings[SHOW_SECOND_KEY] = bool(self.show_second.get())
        self.settings[ANIMATION_KEY] = bool(self.animation.get())
        self.save_settings()
        if not self.hover_scan_enabled.get():
            self._set_hover(None)
        motion.set_enabled(self.animation.get())
        if second_changed and self.analysis is not None:
            with self.stats_db.one_connection() if self.stats_db is not None else nullcontext():
                for entry in self.analysis.entries("Main"):
                    self.wall.update_card(self._wall_card(entry))
            if self._picked is not None:
                self._show_strip(slide=False)
            self._show_summary()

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
        self.options_view.rebuild()  # Tempo nur bei Texterkennung
        memory = self.read_method.get() == "memory"  # die Ansicht unter den Optionen weist auf die Lesemethode hin
        if self.winrate is not None:
            self.winrate.tracking = memory
            self.winrate.refresh()
        if self.side is not None:
            self.side.memory = memory
            self.side.refresh()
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
        copies = {e.key: e.copies for zone in ("Main", "Extra") for e in self.analysis.entries(zone)
                  if not e.key.startswith("?")}
        self.set_status("Lade Starter aus den Deck-Guides (Master Duel Meta) …", INFO)
        self._guide_thread = threading.Thread(target=self._guide_worker, args=(self.stats_db, ids, copies),
                                              daemon=True)
        self._guide_thread.start()

    def _guide_worker(self, db: CardStatsDB, ids: List[str], copies: Dict[str, int]) -> None:
        try:
            db.refresh(copies)  # aktuelle Kartentexte (Errata, neue Karten)
            infos = {cid: db.info(cid) for cid in ids}
            infos = {cid: info for cid, info in infos.items() if info is not None}
            archetypes = deck_archetypes((db.info(cid), n) for cid, n in copies.items())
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
        self.history = HistoryPanel(self.stage, self.stats_db, on_import=self._import_code, on_copy=self._copy_code,
                                    on_close=self._on_history_closed, on_open=self._open_history_entry, state=state,
                                    image_folder=self.image_folder)
        self._refresh_nav()

    def _open_history_entry(self, entry) -> None:
        """"Laden" im Verlauf: Deck hier anzeigen, "← Übersicht" führt zurück (Auswahl und Scrollstand bleiben)."""
        self.load_history_deck(entry)
        self._from_history = True

    def _back_to_history(self) -> None:
        self._from_history = False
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
        self.winrate = WinratePanel(self.stage, self.stats_db, self.settings, self.save_settings,
                                    on_open=self._open_winrate_deck, on_close=self._on_winrate_closed,
                                    tracking=self.read_method.get() == "memory", image_folder=self.image_folder)
        self._refresh_nav()

    def _close_winrate(self) -> None:
        if self.winrate is not None:
            self.winrate.close()  # ruft _on_winrate_closed

    def _on_winrate_closed(self) -> None:
        self.winrate = None
        self._refresh_nav()

    def _close_side_panels(self) -> None:
        """Zurück zur Deck-Ansicht: Alle anderen Ansichten liegen an derselben Stelle, höchstens eine ist offen."""
        self._switching = True
        self._close_options()
        self._close_history()
        self._close_winrate()
        self._close_staples()
        self._close_combos()
        self._close_matchup()
        self._close_side()
        self._close_ash_prio()
        self._switching = False
        if not self.closed:
            if self._nav_job is not None:
                self.win.after_cancel(self._nav_job)  # nur der letzte Aufruf zählt
            self._nav_job = self.win.after(1, self._refresh_nav)  # der Aufrufer öffnet danach das neue Fenster

    def _open_view(self) -> tuple:
        """(Name, Ansicht) – ohne offene Ansicht ("Deck", None). Die Optionen liegen über der vorigen Ansicht."""
        return next(((n, p) for n, p in (
            ("Optionen", self.options), ("Verlauf", self.history), ("Winrate", self.winrate), ("Staples", self.staples),
            ("Matchup", self.matchup), ("Ash-Prio", self.ash_prio), ("Side", self.side), ("Combos", self.combos))
            if p is not None), ("Deck", None))

    def _refresh_nav(self) -> None:
        """Marke in der Symbolleiste, Kopfzeile und Ansicht nach dem, was offen ist."""
        if self.closed or self._switching:
            return
        name, panel = self._open_view()
        self.rail.select(name)
        if panel is self._shown:
            return
        self._shown = panel
        self._show_header(name)
        view = self.deck_body if panel is None else panel.win
        for other in self.stage.place_slaves():
            if other is not view:
                other.place_forget()
        self._place_view(panel)

    def _place_view(self, panel) -> None:
        """Ansicht einsetzen. Mit eigenem Deckbild (`banner`) reicht sie bis an den Rand und führt das Bild des Kopfs
        fort; die übrigen haben Rand und gleiten ein Stück herein."""
        if self._slide is not None:
            self._slide.cancel()
            self._slide = None
        view, banner = (self.deck_body, self.deck_banner) if panel is None else (
            panel.win, getattr(panel, "banner", None))
        for other in (self.deck_banner, getattr(self.history, "banner", None), getattr(self.winrate, "banner", None)):
            if other is not None and other is not banner:
                other.twin = None  # nur die offene Ansicht bestimmt den Kopf
        if banner is not None:
            view.place(x=0, y=0, width=0, height=0, relwidth=1, relheight=1)
            if panel is None:
                self._show_art()
            banner.join(self.head)
            return
        self._show_art()
        offset, pad = int(12 * self.s), self._pad
        place = dict(x=pad, relwidth=1, width=-pad, relheight=1, height=-pad)
        view.place(y=offset if motion.enabled() else 0, **place)
        self._slide = motion.tween(view, motion.STANDARD, lambda q: view.place(y=round(offset * (1 - q)), **place))

    def _show_art(self) -> None:
        """Titelkarten des Decks in den Kopf und über die Kartenwand."""
        self.deck_banner.show(artwork.Look(self._covers, DECK_HEAD, shade=62, foil=True))
        if self._shown is not None and not hasattr(self._shown, "banner"):
            self.head.show(artwork.Look(self._covers, HEAD, foil=True))

    def _show_header(self, name: Optional[str]) -> None:
        """Titel, Text daneben und Knöpfe der offenen Ansicht."""
        for child in self.header_slot.winfo_children():
            child.destroy()
        panel, s = self._shown, self.s
        self.back_btn.place_forget()
        self.title_label.move(int(EDGE_PAD * s), int(HEAD / 2 * s))
        if panel is None:
            self.rescan_btn = RoundedButton(self.header_slot, text="Neu scannen", command=self._rescan,
                                            font=self.font_bold, padx=int(12 * s), pady=int(4 * s))
            self.rescan_btn.config(state=tk.DISABLED if self.scanning else tk.NORMAL)
            self.rescan_btn.pack()
            self._place_buttons()
            if self._from_history:
                self.head.put(self.back_btn, EDGE_PAD, 6)
                self.title_label.move(int(EDGE_PAD * s) + self.back_btn.winfo_reqwidth() + int(8 * s),
                                      int(HEAD / 2 * s))
            self._show_note()
            self._show_title()
            return
        if hasattr(panel, "header_buttons"):
            panel.header_buttons(self.header_slot)
        else:  # ein leerer Rahmen behielte sonst die Breite der vorigen Knöpfe
            self.header_slot.config(width=1)
        self._place_buttons()
        self.title_label.config(text=name)
        self._show_note()

    def _place_buttons(self) -> None:
        self.header_slot.update_idletasks()  # Breite der neuen Knöpfe
        self.head.put(self.header_slot, 10 + 6 + self.close_btn.winfo_reqwidth() / self.s, 6, right=True)

    def _show_note(self) -> None:
        """Text neben dem Titel: der Hinweis der offenen Ansicht (die Winrate des Decks steht bei den Kartenzahlen)."""
        self.note_label.move(self.title_label.right() + int(8 * self.s), int((HEAD / 2 + 1) * self.s))
        self.note_label.config(textvariable=getattr(self._shown, "note", None), text="", fg=artwork.SOFT)

    def _show_title(self) -> None:
        """Deckname als Titel der Deck-Ansicht, gekürzt auf den Platz neben den Knöpfen."""
        if self._shown is not None:
            return
        title_font = tkfont.Font(root=self.win, font=self.title_label.cget("font"))
        room = (self._width - self.rail.closed_width - int((EDGE_PAD + 30 + 30) * self.s)
                - self.rescan_btn.winfo_reqwidth() - (int(42 * self.s) if self._from_history else 0))
        self.title_label.config(text=self._fit(self._deck_name or "Deck", title_font, room))

    # ── Side-Profile (Karten für ein Match tauschen) ──
    def toggle_side(self) -> None:
        if self.side is not None:
            self._close_side()
            return
        if self.offline and not self.scanning and self.read_method.get() == "memory":
            self._rescan()  # Deck aus dem Verlauf: erst das Deck im Spiel lesen (mit Texterkennung nur von Hand)
        if self.analysis is None or self.scanning or self.offline:
            self._need_scan(self.toggle_side, "Side-Profile gelten für das Deck im Spiel: erst das Deck scannen"
                            if not self.offline else "Side-Profile gelten für das Deck im Spiel, nicht für den "
                                                     "Verlauf – „Neu scannen“")
            return
        from side_panel import SidePanel  # importiert die Farben von hier
        self._close_side_panels()
        self._show_deck_winrate()  # bestimmt den Namen des angezeigten Decks
        deck, zones, names, unknown = self._deck_cards()
        self.side = SidePanel(self.stage, self.stats_db, self._deck_name or "Deck", deck, zones, names,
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
            self._need_scan(self.toggle_ash_prio, "Erst das Deck scannen, dann den Spickzettel öffnen")
            return
        from ash_panel import AshPrioPanel  # importiert die Farben von hier
        self._close_side_panels()
        self._show_deck_winrate()
        deck, _, names, _ = self._deck_cards()
        self.ash_prio = AshPrioPanel(self.stage, self._deck_name or "Deck", deck, on_close=self._on_ash_prio_closed,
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
        self.matchup = MatchupPanel(self.stage, self.stats_db, self.settings, self.save_settings,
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
            self._need_scan(self.toggle_staples, "Erst das Deck scannen, dann mit den Top-Listen vergleichen")
            return
        from staple_panel import StaplePanel  # importiert die Farben von hier
        self._close_side_panels()
        deck, archetypes, passcodes = self._deck_for_staples()
        self.staples = StaplePanel(self.stage, self.stats_db, deck, archetypes, on_close=self._on_staples_closed,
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
            self._need_scan(self.toggle_combos, "Erst das Deck scannen, dann die Combos dazu suchen")
            return
        from combo_panel import ComboPanel  # importiert die Farben von hier
        self._close_side_panels()
        main, extra, archetypes = self._deck_by_zone()
        self.combos = ComboPanel(self.stage, self.stats_db, main, extra, archetypes, on_close=self._on_combos_closed)
        self._refresh_nav()

    def _close_combos(self) -> None:
        if self.combos is not None:
            self.combos.close()  # ruft _on_combos_closed

    def _on_combos_closed(self) -> None:
        self.combos = None
        self._refresh_nav()

    def _deck_by_zone(self):
        """({englischer Kartenname: Kopien} Main, dasselbe für das Extra Deck, Archetypen des Decks)."""
        zones: Dict[str, Counter] = {"Main": Counter(), "Extra": Counter()}
        cards = []  # (Karteninfo, Kopien)
        for zone, deck in zones.items():
            for entry in self.analysis.entries(zone):
                info = self.analysis.info(entry)
                if info is None and entry.key.startswith("?"):
                    continue  # nicht erkannt
                deck[info.name if info else entry.name] += entry.copies
                cards.append((info, entry.copies))
        return dict(zones["Main"]), dict(zones["Extra"]), deck_archetypes(cards)

    def _deck_for_staples(self):
        """
        ({englischer Kartenname: Kopien}, Archetypen des Decks, {Kartenname: Passcode fürs Bild}) des angezeigten
        Decks (Main + Extra).
        """
        deck: Counter = Counter()
        passcodes: Dict[str, str] = {}
        cards = []  # (Karteninfo, Kopien)
        for zone in ("Main", "Extra"):
            for entry in self.analysis.entries(zone):
                info = self.analysis.info(entry)
                if info is None and entry.key.startswith("?"):
                    continue  # nicht erkannt
                name = info.name if info else entry.name
                deck[name] += entry.copies
                passcodes.setdefault(name, entry.key)
                cards.append((info, entry.copies))
        return dict(deck), deck_archetypes(cards), passcodes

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
            text = f"Winrate {stats.wins / stats.matches * 100:.0f} %" if stats.matches else ""
            details = f"Ranked: {summary(stats)}" if stats.matches else ""
        except Exception:  # Datenbank gesperrt o.Ä. – Winrate ist nur Zusatz
            text = details = ""
        self._set_deck_winrate(text, details)

    def _set_deck_winrate(self, text: str, details: str = "") -> None:
        self.deck_note.set(text)
        self._winrate_text = details
        self._show_title()
        if self.status_label.cget("fg") == MUTED:
            self._show_counts()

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
        self.back_btn.place_forget()
        if self._shown is None:
            self._show_header(None)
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
        self.status_label.config(wraplength=w - self.rail.closed_width - int(2 * EDGE_PAD * s))
        self._show_title()

    # ── Zustand von außen ──
    def set_status(self, text: str, color: str = INFO) -> None:
        """Zeile unter dem Titel; eine Erfolgsmeldung weicht nach kurzer Zeit wieder der Kartenzahl."""
        if self.closed:
            return
        if self._calm_job is not None:
            self.win.after_cancel(self._calm_job)
            self._calm_job = None
        self.status_label.config(text=text, fg=color)
        if self._shown is not None:  # die Deck-Ansicht ist gerade verdeckt: kurz neben dem Titel zeigen
            self.note_label.config(textvariable="", text=text, fg=color)
        if color == GOOD or self._shown is not None:
            self._calm_job = self.win.after(CALM_AFTER_MS, self._show_counts)

    def _show_counts(self) -> None:
        self._calm_job = None
        self._show_note()
        if self.status_label.cget("fg") not in (GOOD, MUTED):
            return
        if self.analysis is not None and not self.scanning:
            self.status_label.config(text=self._counts_text(), fg=MUTED)

    def set_scanning(self) -> None:
        self.scanning = True
        self._stop_watcher()
        self._set_hover(None)
        self._enable_rescan(False)
        self.set_status("Deck wird gescannt …", INFO)
        if self.analysis is None and self._skeleton is None:
            self._skeleton = Skeleton(self.wall.canvas, "grid", self.s)
            self._skeleton.place(x=0, y=0, relwidth=1, relheight=1)

    def _enable_rescan(self, on: bool) -> None:
        if self._shown is None:  # sonst gibt es den Knopf gerade nicht; _show_header setzt ihn beim Zurückkehren
            self.rescan_btn.config(state=tk.NORMAL if on else tk.DISABLED)

    def _drop_skeleton(self) -> None:
        if self._skeleton is not None:
            self._skeleton.stop()
            self._skeleton = None

    def show_error(self, message: str) -> None:
        self.scanning = False
        self._after_scan = None
        self._drop_skeleton()
        self._enable_rescan(True)
        self.set_status(f"Scan nicht möglich: {message}", BAD)

    def set_scan(self, scan: DeckScan, missing_stats: int = 0, live: bool = True) -> None:
        """live=False: Deck aus dem Verlauf – kein Mouseover über dem Spiel und keine Prüfung auf Änderungen."""
        self.scanning = False
        self.offline = not live
        self._from_history = self.offline and self._from_history
        self._drop_skeleton()
        self._set_hover(None)
        self.analysis = DeckAnalysis(scan, self.stats_db)
        self._deck_name = None
        self._shown_reason = None
        if self._shown is None:
            self._show_header(None)
        note = f" · {missing_stats} Karte(n) ohne Stats (offline?)" if missing_stats else ""
        unsure = sum(1 for c in scan.cards if not (c.match.cid and c.match.sure))
        if unsure:
            note += f" · {unsure} Karte(n) unsicher erkannt"
        self.set_status(f"Deck gescannt{note}", GOOD if not note else WARN)
        self.calc_vars["deck"].set(self.analysis.main_size or 40)
        self._render(deal=True)
        if live:
            self._start_watcher(scan)
        else:
            self._stop_watcher()
        view, self._after_scan = self._after_scan, None
        if view is not None:
            view()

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
            self.rail.fold()

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.wall.close()
        self._drop_skeleton()
        self._stop_watcher()
        self._close_side_panels()
        for job in (self._poll_job, self._nav_job, self._calm_job):
            if job is not None:
                try:
                    self.win.after_cancel(job)
                except tk.TclError:
                    pass
        self.hover.destroy()
        self.win.destroy()
        self.on_close()

    # ── Kartenwand ──
    def _render(self, deal: bool = False) -> None:
        self._highlighted = self._picked = self._focus = None
        self.starter_kpi.set_on(False)
        self.handtrap_kpi.set_on(False)
        entries = self.analysis.entries("Main") + self.analysis.entries("Extra")
        with self.stats_db.one_connection() if self.stats_db is not None else nullcontext():
            cards = [self._wall_card(entry) for entry in entries]
            self._show_deck_winrate()
            self._covers = self._deck_covers()
        self._show_art()
        self.wall.set_cards(cards, deal=deal)
        self._show_strip(slide=False)
        self._show_summary()

    def _deck_covers(self) -> tuple:
        """Passcodes der Titelkarten (wie im Verlauf)."""
        from history_panel import covers
        known = [e for zone in ("Main", "Extra") for e in self.analysis.entries(zone) if not e.key.startswith("?")]
        infos = {e.key: self.analysis.info(e) for e in known}
        archetypes = deck_archetypes((infos[e.key], e.copies) for e in known)
        return tuple(covers(Counter({e.key: e.copies for e in known}), ",".join(archetypes), infos))

    def _wall_card(self, entry: DeckEntry) -> WallCard:
        if entry.zone == "Extra":
            return WallCard(entry.key, entry.name, entry.copies, "", None,
                            entry.name + (f", {entry.copies}×" if entry.copies > 1 else ""), extra=True)
        stats = self.analysis.stats(entry)
        starter, handtrap = stats.starter.starter, stats.handtrap.handtrap
        role = ("both" if starter and handtrap else "starter" if starter else "handtrap" if handtrap
                else "unknown" if starter is None or handtrap is None else None)
        chance, tip = f"{stats.first * 100:.0f} %", entry.name
        if self.show_second.get():
            chance = f"{stats.first * 100:.0f} / {stats.second * 100:.0f}"
            tip += f": 1. Zug {pct(stats.first)}, 2. Zug {pct(stats.second)}"
        return WallCard(entry.key, entry.name, entry.copies, chance, role, tip)

    def _entry(self, key: Optional[str]) -> Optional[DeckEntry]:
        if key is None or self.analysis is None:
            return None
        return next((e for e in self.analysis.entries("Main") if e.key == key), None)

    def _show_summary(self) -> None:
        """Chancen auf Starter/Handtrap, Verteilung in der Leiste unten und die Kartenzahlen."""
        analysis = self.analysis
        self.starter_kpi.set(analysis.starter_odds()[0], analysis.starter_copies()[0])
        self.handtrap_kpi.set(analysis.handtrap_odds()[0], analysis.handtrap_copies()[0])
        self._update_overview()
        if self.status_label.cget("fg") == MUTED or not self.status_label.cget("text"):
            self._show_counts()

    def _counts_text(self) -> str:
        analysis = self.analysis
        text = f"{analysis.main_size} Karten, {analysis.sizes.get('Extra', 0)} im Extra Deck"
        if self.deck_note.get():
            text += f", {self.deck_note.get()}"
        unknown = analysis.starter_copies()[1]
        if unknown:
            text += f", {unknown} ohne Einstufung"
        if self.show_second.get():
            text += (f". Als Zweiter {pct(analysis.starter_odds()[1])} Starter, "
                     f"{pct(analysis.handtrap_odds()[1])} Handtrap")
        return text

    def _on_pick(self, key: Optional[str]) -> None:
        """Klick auf eine Karte: unten ihre Einstufung; noch ein Klick (oder daneben) zeigt wieder die Übersicht."""
        if key is None and self._picked is None:
            return  # Extra Deck oder daneben: unten steht schon das Richtige, nicht neu aufbauen
        self._picked = None if key == self._picked else key
        self.wall.select(self._picked)
        self._show_strip()

    def _set_focus(self, role: str) -> None:
        self._focus = None if self._focus == role else role
        self.starter_kpi.set_on(self._focus == "starter")
        self.handtrap_kpi.set_on(self._focus == "handtrap")
        self.wall.focus(self._focus)

    def _toggle_order(self) -> None:
        self.settings[BY_ROLE_KEY] = not self.wall.by_role
        self.save_settings()
        self.wall.set_order(self.settings[BY_ROLE_KEY])
        self._show_order()

    def _show_order(self) -> None:
        self.sort_btn.config(text="Wie im Deck" if self.wall.by_role else "Nach Rolle")

    def _rerate(self, entry: DeckEntry) -> None:
        """Nach einer geänderten Einstufung nur diese Karte und die Zahlen neu setzen; die Reihenfolge bleibt, damit
        die Karte nicht unter der Maus wegspringt."""
        self.wall.update_card(self._wall_card(entry))
        self._show_summary()

    def _rate_starter(self, entry: DeckEntry, value: bool) -> None:
        self.analysis.set_starter(entry, value)
        self._rated(entry)

    def _rate_handtrap(self, entry: DeckEntry, value: bool) -> None:
        self.analysis.set_handtrap(entry, value)
        self._rated(entry)

    def _reset_ratings(self, entry: DeckEntry) -> None:
        """Eigene Einstufung zurücknehmen: wieder automatisch."""
        self.analysis.set_starter(entry, None)
        self.analysis.set_handtrap(entry, None)
        self._rated(entry)

    def _rated(self, entry: DeckEntry) -> None:
        self._rerate(entry)
        # Leiste erst nach der Bewegung des Umschalters neu aufbauen ("Automatisch" kommt dazu bzw. geht)
        self.win.after(motion.STANDARD + 40 if motion.enabled() else 1, self._refresh_card, entry.key)

    def _refresh_card(self, key: str) -> None:
        if not self.closed and self._picked == key:
            self._show_strip(slide=False)

    @staticmethod
    def _fit(text: str, font: tkfont.Font, width: int) -> str:
        if font.measure(text) <= width:
            return text
        while text and font.measure(text + "…") > width:
            text = text[:-1]
        return text + "…"

    def _highlight(self, key: Optional[str]) -> None:
        if self._highlighted != key:
            self._highlighted = key
            self.wall.highlight(key)

    def _update_calculator(self) -> None:
        try:
            deck, copies, hand, at_least = (int(self.calc_vars[k].get()) for k in ("deck", "copies", "hand", "min"))
        except (tk.TclError, ValueError):
            self.calc_result.config(text="–")
            return
        self.calc_result.config(text=f"{pct(p_at_least(deck, min(copies, deck), hand, at_least))}")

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
            if self.wall.poll():
                (self.deck_banner if self._shown is None else self.head).reload()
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
        self.hover.show(rect, entry.name, lambda: self._hover_content(entry))

    def _hover_content(self, entry: DeckEntry) -> HoverContent:
        stats = self.analysis.stats(entry)
        warning = "Deck geändert – bitte neu scannen" if self.watcher and self.watcher.reason else ""
        if entry.key.startswith("?"):
            return HoverContent("Karte nicht erkannt", "", [], warning=warning or "Bitte neu scannen")
        kind = type_line(stats.info)
        if entry.zone == "Extra":
            return HoverContent(entry.name, kind, [HoverRow("Im Extra Deck", f"{entry.copies}×")], warning=warning,
                                picture=entry.key)
        rows = [HoverRow("Im Deck", f"{entry.copies} von {stats.deck_size}"),
                HoverRow("1. Zug", pct(stats.first), stats.first)]
        if self.show_second.get():
            rows.append(HoverRow("2. Zug", pct(stats.second), stats.second))
        if entry.copies >= 2:
            rows.append(HoverRow("2+ Kopien", pct(stats.two_first), stats.two_first))
        badges, notes = [], []
        for role, on, color, result in (("Starter", stats.starter.starter, GOOD, stats.starter),
                                        ("Handtrap", stats.handtrap.handtrap, HAND, stats.handtrap)):
            if on:  # Begründung nur bei Ja
                badges.append((role, color))
                notes.append(f"{role}: " + ("von dir festgelegt" if result.manual else result.reason))
        if stats.starter.starter is None:
            badges.append(("Starter unklar", WARN))
            notes.append(stats.starter.reason)
        return HoverContent(entry.name, kind, rows, tuple(badges), "\n".join(n for n in notes if n), warning, entry.key)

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
