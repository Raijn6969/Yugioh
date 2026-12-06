"""
IMPORT-KONSTANTEN
Schwellen, Raster- und Tempo-Werte sowie DeckCard des Deck-Imports (aus import_engine.py herausgelöst,
damit die Teilmodule sie ohne Kreis-Import nutzen können; import_engine reicht alle Namen weiter).
"""

from typing import NamedTuple

import batch_planner
from input_utils import FocusLostError
from window_automation import UserInterrupt

# ── Abgleich-Schwellen (SequenceMatcher-Ratio 0..1) ──
BATCH_MATCH_THRESHOLD = 0.85   # Archetyp-Suche: Karte der Gruppe
OPPO_MATCH_THRESHOLD = 0.92    # Archetyp-Suche: nebenbei sichtbare andere Deck-Karte (strenger)
AMBIGUITY_MARGIN = 0.05        # Liegen zwei Kandidaten näher beieinander, sind sie nicht unterscheidbar
GHOST_RATIO = 0.88             # Slot zeigt (fast) dieselbe Karte wie Slot 0
BETTER_MATCH_MARGIN = 0.03     # Passt eine andere Deck-Karte um so viel besser → nicht diese Karte

# ── Sonderregeln für lange / abgeschnittene Namen ──
ULTRA_LONG_NAME = 25           # Längere Namen werden im Detail-Panel oft abgeschnitten
ULTRA_LONG_MIN_OCR = 12
PREFIX_OVERLAP_MIN = 12        # Mindestens so viele Zeichen am Anfang identisch …
PREFIX_OVERLAP_SHARE = 0.6     # … und mindestens dieser Anteil der gelesenen Zeichen
SINGLE_RESULT_OVERLAP_MIN = 10       # Lockerer, wenn die Suche nur ein Ergebnis hat
SINGLE_RESULT_OVERLAP_SHARE = 0.5

# ── Raster ──
MAX_GRID_SLOTS = 42            # 7 Zeilen à 6 Karten
GRID_BOTTOM_LIMIT = 0.93       # Anteil der Bildschirmhöhe; darunter liegt kein Slot mehr
END_REPEAT_STREAK = 3          # 4x dieselbe Karte in Folge = Ende der Ergebnisse (max. 3 Raritäten)
END_EMPTY_STREAK = 6           # So viele leere Reads in Folge = Ende der Ergebnisse
SCROLL_NOTCHES = 4             # Mausrad-Rasten pro Seite (1 Raste ≈ ¾ Zeile → 4 Rasten = 3 Zeilen)
MAX_MEMORY_NOTCHES = 400       # Speicher-Modus: weiter wird nicht gescrollt (≈ 13 s, ~280 Reihen)
# Abbrüche, die nie in den normalen Ablauf zurückfallen dürfen (Maus bewegt, Master Duel nicht mehr vorne)
ABORTS = (UserInterrupt, FocusLostError)
# Scroll-Leiste rechts neben der Kartenliste: ein Klick darauf springt sofort dorthin. Gemessen bei 1920×1080
# (FIRST_CARD 1370/379, Abstand 88/140): Griff x 1856–1867, Leiste y 302–1003. Relativ zum kalibrierten Raster:
SCROLLBAR_X = 5.585        # Mitte der Leiste, in Kartenabständen rechts von FIRST_CARD
SCROLLBAR_TOP = -0.55      # Oberkante, in Reihenabständen über FIRST_CARD
SCROLLBAR_LENGTH = 5.014   # Länge der Leiste, in Reihenabständen
MAX_SCROLL_PAGES = 3           # So oft wird höchstens weitergescrollt
RETYPE_AFTER_READS = 4         # Zeigt Slot 0 so lange (~1,5 s) die alte Karte → Suche neu eintippen

# ── Pause nach dem Einfügen (× Tempo), bevor die Maus weitermacht ──
POST_ADD_PAUSE = 0.35            # Standard
POST_ADD_PAUSE_CONFIRMED = 0.15  # Deck-Zählung hat bestätigt, dass das Spiel die Karte angenommen hat

BLIND_CARD = "BLIND_CARD"      # Marker: Texterkennung liefert dauerhaft nichts

SPEED_MULTIPLIERS = {"fast": 0.85, "normal": 1.0, "slow": 1.5}

# ── Selbstheilung ──
TEMPO_STEPS = (0.85, 1.0, 1.5, 2.0)   # Stufen der automatischen Verlangsamung
TROUBLE_LIMIT = 2                     # So viele Timing-Probleme → eine Stufe langsamer
SECOND_PASS_SPEED = 2.0               # Tempo im zweiten Durchgang für nicht gefundene Karten
VERIFY_RETRIES = 2                    # Nachklick-Versuche, wenn die Deck-Zählung nicht stimmt
CALIBRATION_KEYS = ("SEARCH_BAR", "FIRST_CARD", "TRASH_BTN", "TRASH_CONFIRM", "UNOWNED_BTN")


class DeckCard(NamedTuple):
    cid: str
    name: str
    amount: int


common_prefix_len = batch_planner.common_prefix_len
name_score = batch_planner.name_score
number_card_overrule = batch_planner.number_card_overrule

