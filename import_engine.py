"""
IMPORT ENGINE
Steuert den Deck-Import: Karten suchen, Suchergebnisse per Texterkennung (OCR) prüfen und
passende Karten ins Deck klicken. Jede Entscheidung landet im Diagnose-Log (md_debug.log),
damit sich Fehlklicks im Nachhinein nachvollziehen lassen.
"""

import os
import time
import traceback
from collections import Counter
from typing import Optional, Tuple, List, Dict, Callable
import mss
import pyperclip
from utils import DeckCodeError, clean_text, sanitize_name, parse_clipboard, fetch_card_names, fetch_card_types
from card_engine import CardMatcher
from window_automation import WindowAutomator, get_md_window_size
from deck_counter import DeckCounter
from card_db import CardDB, load_card_db
from auto_calibration import deck_editor_visible
import batch_planner
import md_layout
import resume_state
import vision_engine
import win_api
from match_validator import MatchValidator
from import_memory import MemoryMixin
from import_check import CheckMixin
from import_grid import GridMixin
from import_scan import ScanMixin
from debug_log import dlog
from app_paths import APP_VERSION
from window_style import BAD, GOOD, INFO, WARN
from import_constants import (SPEED_MULTIPLIERS, TEMPO_STEPS, TROUBLE_LIMIT, SECOND_PASS_SPEED, CALIBRATION_KEYS,
    DeckCard)


class DeckImporterCore(MemoryMixin, CheckMixin, GridMixin, ScanMixin):
    def __init__(
        self,
        config: dict,
        tesseract_cmd: str,
        status_callback: Callable,
        finish_callback: Callable,
        start_callback: Optional[Callable] = None,
        resume: Optional[dict] = None,
        memory: bool = False,
        card_ids: Optional[List[str]] = None
    ):
        self.config = config
        self.tesseract_cmd = tesseract_cmd
        self.status_callback = status_callback
        self.finish_callback = finish_callback
        self.start_callback = start_callback  # Wird nach dem Countdown aufgerufen (Start des Timers)

        self.validator = MatchValidator(CardMatcher())

        self._last_frame_hash = ""
        self._last_raw_ocr = ""
        self._last_clean_ocr = ""

        # Speed-Profil skaliert kritische Wartezeiten für unterschiedliche Hardware (nur Texterkennung;
        # im Speicher-Modus immer Normal, die Selbstheilung regelt langsame PCs).
        profile = "normal" if memory else self.config.get("SPEED_PROFILE", "normal")
        self.speed_mult = SPEED_MULTIPLIERS.get(profile, 1.0)

        # Texterkennungs-Sprache: Deutsch nur, wenn der deutsche Sprachdatensatz vorhanden ist
        self.wants_german = self.config.get("LANGUAGE", "en") == "de"
        deu_data = os.path.join(os.path.dirname(tesseract_cmd), "tessdata", "deu.traineddata")
        self.ocr_lang = "deu" if (self.wants_german and os.path.exists(deu_data)) else "eng"

        # Selbstheilung
        self.resume = resume              # Gespeicherter Stand eines abgebrochenen Imports
        # Deck direkt statt aus der Zwischenablage (Side-Tausch: Ziel-Deck, zusammen mit resume = alles da)
        self.preset_ids = list(card_ids) if card_ids is not None else None
        self.share = 0.0                  # Anteil der abgearbeiteten Karten 0…1 (Fortschrittslinie der Leiste)
        self._progress: Dict[str, int] = {}   # cid → eingefügte Anzahl (für "Fortsetzen")
        self._card_ids: List[str] = []
        self.deck_names: Dict[str, str] = {}  # Passcode → Name in Spielsprache
        self.card_types: Dict[str, str] = {}
        self._deck_clean_names: set = set()  # Alle Kartennamen des Decks (clean_text)
        self._open_pool: List[DeckCard] = []  # Karten dieses Laufs (für "nebenbei einfügen")
        self._deck_scores_for: Optional[tuple] = None
        self._deck_scores_cache: Dict[str, float] = {}
        self.deck_counter: Optional[DeckCounter] = None
        self.extra_counter: Optional[DeckCounter] = None  # Kartenzahl des Extra Decks
        self.card_db: Optional[CardDB] = None  # alle Karten (YGOPRODeck), für Abgleich und Kontrolle
        self._trouble = 0
        self._auto_slowed = False
        self._search_done = False         # Letzte Speicher-Suche vom Spiel bestätigt (Liste getauscht)?
        self._zero_hits: Dict[str, str] = {}  # cid → Name: Master Duel fand die Karte mit 0 Treffern
        self._lag_events = 0              # Wie oft das Spiel verzögert auf Klicks reagiert hat
        self._insert_confirmed = False    # Letzte Einfügung per Deck-Zählung bestätigt?
        self._grid_seen: set = set()      # Texte, die bei der aktuellen Suche im Raster gelesen wurden
        self._previous_grid: set = set()  # … und bei der vorigen Suche (siehe Schnell-Sync)
        self.notes: List[str] = []        # Hinweise für den Nutzer am Ende
        self._search_term = ""            # Aktueller Suchbegriff (clean_text)
        # Speicher-Modus: Karte im Detail-Panel per ID aus dem Speicher statt per Texterkennung
        self.use_memory = memory
        self.memory = None                # md_memory.DeckEditorMemory, solange der Speicher-Modus läuft
        self.memory_fallback = False      # Speicher fiel aus, es lief mit Texterkennung weiter (Hinweis danach)
        self._kid_names: Dict[int, str] = {}  # Konami-ID → Name (Deck-Karten in der Spielsprache)
        self._kid_passcodes: Dict[int, str] = {}  # Konami-ID → Passcode (Deck-Karten: wie im Deck-Code)
        self._deck_kids: Dict[str, int] = {}       # Passcode der Deck-Karten → Konami-ID
        # Artworks, die nur Master Duel kennt (eigene Konami-ID): Passcode → weitere Konami-IDs der Karte
        self._card_aliases: Dict[str, List[int]] = {}
        self._name_passcodes: Dict[str, str] = {}  # clean_text(Name) → Passcode, um Artworks zuzuordnen
        self._unnamed: set = set()                 # Konami-IDs ohne lesbaren Namen (nicht erneut anklicken)
        self._scrollbar_ok: Optional[bool] = None  # Springt ein Klick auf die Scroll-Leiste? (None = ungeprüft)
        self._stats_db = None                      # CardStatsDB, merkt gelernte Artworks für spätere Importe
        self.final_scan = None            # Deck am Ende der Kontrolle (DeckScan, fürs Deck-Fenster)

    def execute_import(self):
        dlog(f"\n===== Import {time.strftime('%H:%M:%S')} | MD DECK IMPORTER {APP_VERSION} =====")
        dlog(f"=== Tempo: {'normal (Speicher)' if self.use_memory else self.config.get('SPEED_PROFILE', 'normal')} | "
             f"Sprache: {self.config.get('LANGUAGE', 'en')} | Texterkennung: {self.ocr_lang} ===")
        if self.wants_german and self.ocr_lang != "deu":
            dlog("[WARNUNG] Sprache Deutsch gewählt, aber Tesseract-OCR/tessdata/deu.traineddata fehlt. "
                 "Texterkennung läuft auf Englisch (Umlaute werden schlechter erkannt).")
        # Die Suche läuft über die Zwischenablage. Danach den vorherigen Inhalt (meist den
        # Deck-Code) wiederherstellen, damit man direkt erneut importieren kann.
        original_clipboard = self._read_clipboard()
        try:
            self._run_import()
        except Exception as e:
            dlog(f"\n[CRITICAL ERROR]: {e}\n{traceback.format_exc()}")
            message = str(e)
            if self._progress and self.preset_ids is None:  # ein Side-Tausch speichert nichts zum Fortsetzen
                message += (f"\n\nFortschritt gespeichert ({len(self._progress)} Karten eingefügt). "
                            "Beim nächsten Start mit demselben Deck-Code kannst du fortsetzen.")
            self.status_callback("Abbruch / Fehler", BAD)
            self.finish_callback(success=False, has_errors=True, failed_cards=[], message=message)
        finally:
            self._restore_clipboard(original_clipboard)
            self.memory = None  # Verbindung bleibt für den nächsten Import bestehen (md_memory.shared)

    @staticmethod
    def _read_clipboard() -> Optional[str]:
        try:
            return pyperclip.paste()
        except Exception as e:
            dlog(f"[ZWISCHENABLAGE] Konnte nicht gelesen werden: {e}")
            return None

    @staticmethod
    def _restore_clipboard(text: Optional[str]) -> None:
        if text is None:
            return
        try:
            pyperclip.copy(text)
        except Exception as e:
            dlog(f"[ZWISCHENABLAGE] Konnte nicht wiederhergestellt werden: {e}")

    def _prepare_import(self):
        """Deck-Code lesen, Start prüfen, Namen auflösen, Speicher-Modus vorbereiten.
        Returns: (Zähler der Deck-Code-IDs, Karten, Passcode → Name) oder None, wenn schon abgebrochen wurde."""
        try:
            card_ids = self.preset_ids if self.preset_ids is not None else parse_clipboard()
        except DeckCodeError as e:
            self.status_callback("Fehler: Deck-Code beschädigt!", BAD)
            self.finish_callback(success=False, has_errors=True, failed_cards=[],
                                 message=f"{e}\n\nBitte den Deck-Code neu kopieren und erneut starten.")
            return None
        if not card_ids:
            self.status_callback("Fehler: Kein YDKE/YDK!", BAD)
            self.finish_callback(success=False, has_errors=True, failed_cards=[],
                                 message="Kein Deck-Code in der Zwischenablage. Bitte einen YDKE-Link "
                                         "oder eine YDK-Liste kopieren und erneut starten.")
            return None
        self._card_ids = card_ids

        # ── Prüfung vor dem Start: lieber klar abbrechen als blind falsch klicken ──
        problem = self._preflight()
        if problem:
            dlog(f"[CHECK] Abbruch vor dem Start: {problem}")
            self.status_callback("Start nicht möglich", BAD)
            self.finish_callback(success=False, has_errors=True, failed_cards=[], message=problem)
            return None

        original_counts = Counter(card_ids)
        cards_ready, id_to_name_map = self._resolve_card_names(original_counts, self.config.get("LANGUAGE", "en"))
        if not cards_ready:  # vor dem Leeren abbrechen: es gäbe nichts einzufügen
            self.status_callback("Start nicht möglich", BAD)
            self.finish_callback(success=False, has_errors=True, failed_cards=[],
                                 message="YGOPRODeck kennt keine Karte aus diesem Deck-Code. "
                                         "Das Deck im Spiel wurde nicht verändert.")
            return None
        self.deck_names = id_to_name_map  # Namen in Spielsprache (für die Suche im Verlauf)
        self._deck_clean_names = {clean_text(sanitize_name(c.name)) for c in cards_ready}
        if self.config.get("DECK_COUNT"):
            self.card_types = fetch_card_types([c.cid for c in cards_ready])
        self.card_db = self._load_card_db()
        if self.use_memory:
            self._setup_memory(cards_ready, id_to_name_map)
        return original_counts, cards_ready, id_to_name_map

    def _run_import(self):
        prepared = self._prepare_import()
        if prepared is None:
            return
        original_counts, cards_ready, id_to_name_map = prepared

        done = dict(self.resume["done"]) if self.resume else {}
        self._progress = dict(done)

        for i in range(3, 0, -1):
            self.status_callback(f"Maus loslassen! ({i}s)", WARN)
            time.sleep(1)

        import_t0 = time.perf_counter()
        if self.start_callback:
            self.start_callback()

        automator = WindowAutomator(self.config)
        automator.last_bot_pos = win_api.get_cursor_pos()

        successfully_added = []
        if done:
            dlog(f"[FORTSETZEN] {len(done)} Karten waren schon eingefügt → Deck wird nicht geleert.")
            for cid, amount in done.items():
                name = sanitize_name(id_to_name_map.get(cid, ""))
                successfully_added.append({"expected_clean": clean_text(name), "expected_raw": name,
                                           "actual_ocr": "FORTGESETZT", "amount": amount,
                                           "is_fallback": False, "stall_suspect": False})
        else:
            self._clear_existing_deck(automator)

        remaining = [c for c in cards_ready if c.cid not in done]
        self._open_pool = remaining  # Karten, die bei jeder Suche nebenbei eingefügt werden dürfen
        last_added_ocr_clean = ""
        batch_groups = self._compute_batch_groups(remaining)

        if batch_groups:
            dlog(f"[BATCH-PLAN] {len(batch_groups)} Archetype-Gruppen erkannt:")
            for pfx, grp in batch_groups.items():
                dlog(f"    '{pfx}' -> {len(grp)} Karten")
        else:
            dlog("[BATCH-PLAN] Keine Batch-Gruppen gefunden.")

        with mss.MSS() as sct:
            self.deck_counter = self._init_deck_counter(sct, automator, expect_empty=not done)
            if self.deck_counter:
                self.extra_counter = self._init_extra_counter(sct, automator, expect_empty=not done)

            monitor, t_x, t_y = self._get_slot_geometry(0, automator)
            automator.iron_grip_click(t_x, t_y)
            time.sleep(0.35)
            _, last_seen_slot_00 = self._capture_and_ocr_slot(sct, monitor)

            dlog(f"[INIT] Start-Sicherheits-Scan auf Slot 00 registriert: '{last_seen_slot_00}'")

            failed, last_seen_slot_00, last_added_ocr_clean = self._main_pass(
                sct, automator, remaining, batch_groups, successfully_added, last_seen_slot_00, last_added_ocr_clean)
            last_seen_slot_00, last_added_ocr_clean = self._retry_failed(
                sct, automator, failed, successfully_added, last_seen_slot_00, last_added_ocr_clean)

            if self._zero_hits:
                self.notes.append(
                    f"Master Duel findet {len(self._zero_hits)} Karte(n) nicht (0 Treffer): "
                    f"{', '.join(self._zero_hits.values())}. Ist im Deck-Editor ein Filter aktiv (z. B. Seltenheit)? "
                    f"Sonst: nicht im Besitz und Crafting aus, oder anderer Name in Master Duel.")

            # ── Kontrolle: Deck wie beim Export lesen und mit dem Deck-Code vergleichen ──
            check = self._final_deck_check(sct, automator, cards_ready, last_seen_slot_00, last_added_ocr_clean)

        self._finish_import(check, original_counts, id_to_name_map, successfully_added, import_t0)

    def _main_pass(self, sct, automator, remaining, batch_groups, successfully_added, last_seen_slot_00,
                   last_added_ocr_clean):
        """Hauptdurchlauf: jede Karte per Batch, Speicher oder Einzelsuche einfügen.
        Returns: (nicht gefundene Karten, last_seen_slot_00, last_added_ocr_clean)."""
        failed: List[DeckCard] = []
        cid_to_batch_prefix: Dict[str, str] = {}
        for prefix, group in batch_groups.items():
            for c, _, _ in group:
                cid_to_batch_prefix[c] = prefix
        batch_done_cids: set = set()
        batch_triggered: set = set()

        for i, card in enumerate(remaining):
            self.share = i / len(remaining)
            cid, raw_name, amount = card
            clean_name = sanitize_name(raw_name)

            # ── BATCH: Bereits via Archetype-Scan gefunden ──
            if cid in batch_done_cids:
                self.status_callback(f"-> {clean_name[:15]} [BATCH✓]", GOOD)
                dlog(f"\n[BATCH SKIP] '{clean_name}' wurde bereits im Batch-Scan gefunden.")
                continue
            # ── Schon bei der Suche nach einer anderen Karte nebenbei eingefügt ──
            if cid in self._progress:
                self.status_callback(f"-> {clean_name[:15]} [✓]", GOOD)
                dlog(f"\n[NEBENBEI SKIP] '{clean_name}' wurde schon bei einer anderen Suche eingefügt.")
                continue

            # ── BATCH: Erste Karte dieser Gruppe → Batch-Scan auslösen ──
            prefix = cid_to_batch_prefix.get(cid)
            if prefix and prefix not in batch_triggered:
                batch_triggered.add(prefix)
                group = [g for g in batch_groups[prefix] if g[0] not in self._progress]
                if self.memory is not None:
                    # Speicher-Modus: eine Suche, dann jede sichtbare Deck-Karte direkt anklicken.
                    # Was dabei nicht sichtbar war, wird unten einzeln gesucht.
                    batch_done_cids.update(self._memory_batch(automator, prefix, successfully_added))
                else:
                    self.status_callback(f"[BATCH] {prefix[:12]}...", INFO)

                    # Opportunistic: alle noch offenen Karten außerhalb der Gruppe.
                    # Der Batch kann diese direkt einfügen, falls sie in den Such-Ergebnissen
                    # sichtbar sind (z.B. Mirror Swordknight im Chimera-Batch).
                    opportunistic_cards = self._open_cards(exclude={c for c, _, _ in group})

                    found_in_batch, batch_slot0 = self._batch_scan_for_archetype(
                        sct, automator, prefix, group, successfully_added,
                        last_seen_slot_00=last_seen_slot_00,
                        opportunistic_cards=opportunistic_cards
                    )
                    batch_done_cids.update(found_in_batch)
                    # last_seen_slot_00 aktualisieren, damit Folge-Einzel-Scans korrekt synchen
                    if batch_slot0:
                        last_seen_slot_00 = batch_slot0
                    not_found_in_batch = [c for c, _, _ in group if c not in found_in_batch]
                    if not_found_in_batch:
                        dlog(f"    [BATCH] {len(not_found_in_batch)} Karten fallen auf Einzel-Scan zurück.")
                if cid in batch_done_cids or cid in self._progress:
                    continue
                # Aktuelle Karte NICHT im Batch → einzeln suchen

            found = self._memory_search_card(automator, card, successfully_added) if self.memory else None
            if found is None:  # normaler Ablauf (ohne Speicher oder Karte nicht direkt erreichbar)
                found, last_seen_slot_00, last_added_ocr_clean = self._search_single_card(
                    sct, automator, card, successfully_added, last_seen_slot_00, last_added_ocr_clean)
            if not found:
                failed.append(card)
        return failed, last_seen_slot_00, last_added_ocr_clean

    def _retry_failed(self, sct, automator, failed, successfully_added, last_seen_slot_00, last_added_ocr_clean):
        """Zweiter Durchgang. Returns: (last_seen_slot_00, last_added_ocr_clean)."""
        # ── Zweiter Durchgang: nicht gefundene Karten mit langsamem Tempo erneut suchen.
        # Sicher, weil diese Karten nachweislich nie angeklickt wurden (keine Kopie zu viel).
        # Inzwischen nebenbei bei einer anderen Suche eingefügte Karten fallen heraus.
        failed = [c for c in failed if c.cid not in self._progress and c.cid not in self._zero_hits]
        if failed:
            dlog(f"\n[NACHLAUF] {len(failed)} Karte(n) nicht gefunden → zweiter Versuch mit "
                 f"langsamem Tempo (×{SECOND_PASS_SPEED}).")
            self.status_callback("Zweiter Durchgang...", WARN)
            normal_mult = self.speed_mult
            self.speed_mult = max(self.speed_mult, SECOND_PASS_SPEED)
            recovered = 0
            for card in failed:
                found, last_seen_slot_00, last_added_ocr_clean = self._search_single_card(
                    sct, automator, card, successfully_added, last_seen_slot_00, last_added_ocr_clean)
                recovered += bool(found)
            self.speed_mult = normal_mult
            dlog(f"[NACHLAUF] {recovered} von {len(failed)} Karte(n) nachgeholt.")
            if recovered:
                self.notes.append(f"{recovered} Karte(n) wurden im zweiten Durchgang nachgeholt.")
        return last_seen_slot_00, last_added_ocr_clean

    def _finish_import(self, check, original_counts, id_to_name_map, successfully_added, import_t0):
        """Abschluss: Buchführung, Hinweise, Fortschritt löschen, Ergebnis melden."""
        has_errors, popup_failed_cards = self._write_final_audit(
            original_counts, id_to_name_map, successfully_added
        )
        if check is not None:
            # Das gelesene Deck ist verlässlicher als die Buchführung über die Klicks.
            # Karten ohne Namen kennt die Kontrolle aber nicht → immer melden.
            unknown = [f"Unbekannte ID {cid} ({amount}x fehlend)" for cid, amount in original_counts.items()
                       if cid not in id_to_name_map]
            popup_failed_cards = check + unknown
            has_errors = bool(popup_failed_cards)
        else:
            self.notes.append("Das Deck konnte am Ende nicht kontrolliert werden – bitte kurz ansehen.")
            if self.resume:  # Tausch/Fortsetzen: "schon eingefügt" ist ohne Kontrolle nur angenommen
                has_errors = True
                popup_failed_cards = popup_failed_cards + ["Gesamtes Deck: nicht kontrolliert"]

        minutes, secs = divmod(int(time.perf_counter() - import_t0), 60)
        dlog(f"\n[DAUER] Import in {minutes}:{secs:02d} min abgeschlossen.")

        if self._auto_slowed:
            self.notes.append(f"Master Duel hat mehrmals langsamer reagiert als erwartet, das Tempo wurde "
                              f"automatisch auf ×{self.speed_mult:.2f} erhöht. Passiert das öfter, "
                              f"stelle 'Tempo: Langsam' ein.")
        if self._lag_events:
            dlog(f"[LAG] Master Duel hat {self._lag_events}x verzögert auf Klicks reagiert.")
            if not self.deck_counter:
                self.notes.append(
                    f"Master Duel hat {self._lag_events}x verzögert auf Klicks reagiert (PC ausgelastet?). "
                    f"Ob dabei Karten nicht eingefügt wurden, kann der Import nur prüfen, wenn der Punkt "
                    f"'Deck-Kartenzahl' kalibriert ist. Bitte das Deck kurz kontrollieren und beim nächsten "
                    f"Kalibrieren den 6. Punkt setzen.")
        if self.preset_ids is None:  # ein Side-Tausch lässt den Stand eines abgebrochenen Imports stehen
            resume_state.clear_progress()
        self.finish_callback(success=True, has_errors=has_errors, failed_cards=popup_failed_cards,
                             notes=self.notes, scan=self.final_scan)

    # =====================================================================
    # SELBSTHEILUNG: Start-Prüfung, Tempo-Anpassung, Deck-Prüfung, Fortsetzen
    # =====================================================================

    def _preflight(self) -> Optional[str]:
        """Prüft vor dem ersten Klick, ob alles bereit ist. Returns: Fehlermeldung oder None."""
        problem = vision_engine.check_tesseract(self.tesseract_cmd, "eng")
        if problem:
            return problem

        size = get_md_window_size()
        if size is None:
            return ("Master Duel wurde nicht gefunden. Bitte das Spiel starten, den Deck-Editor "
                    "öffnen und den Import erneut starten.")
        calibrated = self.config.get("CALIBRATED_SIZE")
        if calibrated and (abs(calibrated[0] - size[0]) > 4 or abs(calibrated[1] - size[1]) > 4):
            return (f"Die Fenstergröße von Master Duel hat sich seit der Kalibrierung geändert "
                    f"({calibrated[0]}×{calibrated[1]} → {size[0]}×{size[1]}). Bitte neu kalibrieren.")
        frame = md_layout.md_frame()
        if frame and frame.is_16_9:
            try:  # vor dem ersten Klick: sonst klickt der Import im Menü oder Duell herum
                with mss.MSS() as sct:
                    if not deck_editor_visible(sct, frame, self.tesseract_cmd):
                        return ("Der Deck-Editor ist nicht zu sehen. Bitte in Master Duel ein Deck zum Bearbeiten "
                                "öffnen (nichts davor legen) und erneut starten.")
            except RuntimeError as e:  # Texterkennung antwortet nicht: nicht deswegen blockieren
                dlog(f"[CHECK] Deck-Editor nicht prüfbar ({e}) → weiter.")
        origin = [frame.left, frame.top] if frame else None
        if not calibrated:
            # Ältere Kalibrierung ohne gespeicherte Größe: aktuellen Stand als Referenz merken
            self.config["CALIBRATED_SIZE"] = list(size)
            if origin:
                self.config["CALIBRATED_ORIGIN"] = origin
            dlog(f"[CHECK] Fenstergröße {size[0]}×{size[1]} als Kalibrierungs-Referenz gemerkt.")
        saved = self.config.get("CALIBRATED_ORIGIN")
        if saved and origin and list(saved) != origin:
            # Fenster verschoben (Fenstermodus, anderer Monitor): Punkte nur für diesen Lauf mitverschieben,
            # die gespeicherte Kalibrierung bleibt (Overlay.config ist dasselbe Dict, deshalb eine Kopie)
            dx, dy = origin[0] - saved[0], origin[1] - saved[1]
            self.config = dict(self.config)
            for key in (*CALIBRATION_KEYS, "DECK_COUNT"):
                point = self.config.get(key)
                if isinstance(point, (list, tuple)) and len(point) == 2:
                    self.config[key] = [point[0] + dx, point[1] + dy]
            dlog(f"[CHECK] Fenster ist um ({dx:+d}, {dy:+d}) gegenüber der Kalibrierung verschoben "
                 f"→ Kalibrierpunkte für diesen Lauf mitverschoben.")

        vx, vy, vw, vh = win_api.virtual_screen_rect()
        for key in CALIBRATION_KEYS:
            point = self.config.get(key)
            if not point or not (vx <= point[0] < vx + vw and vy <= point[1] < vy + vh):
                return f"Kalibrierpunkt '{key}' fehlt oder liegt außerhalb des Bildschirms. Bitte neu kalibrieren."
        dlog(f"[CHECK] Start-Prüfung ok: Master Duel {size[0]}×{size[1]}, Texterkennung bereit.")
        return None

    def _report_trouble(self, reason: str) -> None:
        """Anzeichen, dass Master Duel langsamer ist als das Tempo. Häufen sie sich → langsamer."""
        self._trouble += 1
        dlog(f"    [TEMPO] Anzeichen für zu schnelles Tempo: {reason} ({self._trouble}/{TROUBLE_LIMIT})")
        if self._trouble < TROUBLE_LIMIT:
            return
        self._trouble = 0
        slower = next((step for step in TEMPO_STEPS if step > self.speed_mult + 1e-9), None)
        if slower is None:
            return
        dlog(f"    [TEMPO] Automatisch verlangsamt: ×{self.speed_mult:.2f} → ×{slower:.2f}")
        self.speed_mult = slower
        self._auto_slowed = True
        self.status_callback("Tempo automatisch verlangsamt", WARN)


    def _load_card_db(self) -> Optional[CardDB]:
        try:
            return load_card_db(self.config.get("LANGUAGE", "en"), lambda text: self.status_callback(text, INFO))
        except Exception as e:
            dlog(f"[KARTENLISTE] Nicht verfügbar ({e}) → ohne Abgleich mit allen Karten und ohne Kontrolle am Ende.")
            return None

    # =====================================================================
    # KONTROLLE AM ENDE: Deck lesen (wie beim Export) und korrigieren
    # =====================================================================


    def _resolve_card_names(self, original_counts: Counter, lang: str) -> Tuple[List[DeckCard], Dict[str, str]]:
        self.status_callback("API Check...", INFO)
        names = fetch_card_names(list(original_counts.keys()), lang, strict=True)

        cards_ready = []
        id_to_name_map = {}
        for cid, amount in original_counts.items():
            name = names.get(str(cid))
            if name:
                cards_ready.append(DeckCard(str(cid), name, amount))
                id_to_name_map[str(cid)] = name
            else:
                dlog(f"[API] Kein Kartenname für ID {cid} gefunden → wird im Abschluss-Report gemeldet.")
        return cards_ready, id_to_name_map

    def _clear_existing_deck(self, automator: WindowAutomator):
        self.status_callback("Leere Deck...", WARN)
        automator.iron_grip_click(*self.config["TRASH_BTN"])
        time.sleep(0.4)
        automator.iron_grip_click(*self.config["TRASH_CONFIRM"])
        time.sleep(0.5)
        active = automator.is_crafting_active()
        if active is None:  # Pixel nicht lesbar: nicht klicken (der Klick schaltet um, evtl. wäre er schon aktiv)
            dlog("[DECK LEEREN] Crafting-Knopf: Farbe nicht lesbar → Zustand unbekannt, nicht angeklickt.")
        elif not active:
            dlog("[DECK LEEREN] Crafting-Knopf: aus → angeklickt")
            automator.iron_grip_click(*self.config["UNOWNED_BTN"])
            time.sleep(0.15)
        else:
            dlog("[DECK LEEREN] Crafting-Knopf: an → nicht geklickt")
        if self.memory is not None:  # Speicher sagt, wann das Spiel fertig geleert hat (nur lesen)
            from md_memory import wait_for
            sizes = wait_for(lambda: tuple(map(len, self._memory_deck() or ([], []))), lambda s: s == (0, 0),
                             timeout=1.5 * self.speed_mult)
            if self.memory is not None:  # sonst ausgefallen: sizes wäre (0, 0)
                dlog(f"[DECK LEEREN] Deck laut Speicher: Main {sizes[0]}, Extra {sizes[1]} Karten.")


    # =====================================================================
    # ARCHETYPE-BATCH-SCAN (V49 - Speed Boost)
    # =====================================================================

    # Erste Wörter, die zu generisch sind für eine Batch-Suche
    _BATCH_NOISE = batch_planner.BATCH_NOISE


    def apply_saved_speed(self):
        """Speicher-Modus fiel aus → ab jetzt das gespeicherte Tempo (nie schneller als die Selbstheilung)."""
        saved = SPEED_MULTIPLIERS.get(self.config.get("SPEED_PROFILE", "normal"), 1.0)
        self.speed_mult = max(self.speed_mult, saved)
        for counter in (self.deck_counter, self.extra_counter):
            if counter:  # im Speicher-Modus wurde nicht mitgezählt → Stand neu lesen
                counter.value = counter.read()
        dlog(f"[TEMPO] Texterkennung statt Speicher → gespeichertes Tempo, ×{self.speed_mult:.2f}")


