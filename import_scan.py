"""
IMPORT: SUCHEN UND EINFÜGEN
Einzelsuche, Archetyp-Sammelsuche und Durchlauf des Raster mit Scrollen; fügt gefundene Karten ein.
Mixin für DeckImporterCore (siehe import_engine.py).
"""

import time
from typing import Optional, Tuple, List, Dict
from difflib import SequenceMatcher
from utils import clean_text, sanitize_name
from window_automation import WindowAutomator
import batch_planner
from debug_log import dlog
from window_style import INFO
from import_constants import (BATCH_MATCH_THRESHOLD, OPPO_MATCH_THRESHOLD, AMBIGUITY_MARGIN, GHOST_RATIO,
    SINGLE_RESULT_OVERLAP_MIN, SINGLE_RESULT_OVERLAP_SHARE, MAX_GRID_SLOTS, GRID_BOTTOM_LIMIT, END_REPEAT_STREAK,
    END_EMPTY_STREAK, SCROLL_NOTCHES, MAX_SCROLL_PAGES, POST_ADD_PAUSE, POST_ADD_PAUSE_CONFIRMED, BLIND_CARD,
    DeckCard, common_prefix_len)


class ScanMixin:
    def _search_single_card(self, sct, automator, card: DeckCard, successfully_added,
                            last_seen_slot_00: str, last_added_ocr_clean: str) -> Tuple[bool, str, str]:
        """Eine Karte einzeln suchen und einfügen. Returns: (gefunden, last_seen_slot_00, last_added)."""
        clean_name = sanitize_name(card.name)
        self.status_callback(f"-> {clean_name[:15]}", INFO)
        dlog(f"\n[SUCHE] '{clean_name}' (ID: {card.cid}, Erwartet: {card.amount}x)")

        self._begin_search(automator, clean_name)

        found, last_added_ocr_clean, first_slot_text = self._scan_slots_for_card(
            sct, automator, clean_name, card.amount,
            last_added_ocr_clean, successfully_added, last_seen_slot_00, cid=card.cid
        )
        if first_slot_text and first_slot_text != BLIND_CARD:
            last_seen_slot_00 = first_slot_text
        return found, last_seen_slot_00, last_added_ocr_clean

    def _add_card(self, automator: WindowAutomator, x: int, y: int, amount: int, name: str,
                  cid: Optional[str] = None) -> bool:
        """
        Fügt die Karte ein und prüft sie (falls möglich) per Deck-Zählung.
        Returns: True, wenn unsicher ist, ob die Karte angekommen ist (→ im Report markieren).
        """
        stalled = automator.add_card_to_deck(x, y, amount)
        # Sofort als eingefügt merken: Bricht der Import danach ab, darf "Fortsetzen" diese
        # Karte nicht noch einmal einfügen (sonst eine Kopie zu viel).
        if cid is not None:
            self._mark_done(cid, amount)
        if stalled:
            dlog(f"    [RUCKLER] System-Hänger beim Einfügen von '{name}' erkannt. "
                 f"Klicks evtl. verloren.")
        return self._verify_insert(automator, x, y, amount, name, cid, stalled)

    def _pause_after_insert(self) -> None:
        """
        Kurz warten, bevor die Maus weitermacht. Hat die Deck-Zählung bestätigt, dass das Spiel
        die Karte angenommen hat, reicht eine kürzere Pause (das Warten auf die Zahl lief ja schon).
        """
        pause = POST_ADD_PAUSE_CONFIRMED if self._insert_confirmed else POST_ADD_PAUSE
        time.sleep(pause * self.speed_mult)

    def _compute_batch_groups(self, cards_ready: List) -> Dict[str, List]:
        """
        Erkennt Karten-Gruppen, die denselben Archetype-Präfix teilen (Sammelsuche statt einzeln suchen).
        Delegiert an batch_planner.compute_batch_groups.
        """
        return batch_planner.compute_batch_groups(cards_ready, self._BATCH_NOISE)

    def _batch_scan_for_archetype(
        self, sct, automator, prefix: str, group_cards: List, successfully_added: List,
        last_seen_slot_00: str = "",
        opportunistic_cards: Optional[Dict[str, Tuple]] = None
    ) -> Tuple[set, str]:
        """
        Tippt den Archetype-Präfix einmal und matched alle sichtbaren Slots
        gegen alle ausstehenden Gruppenkarten in einem einzigen Scan-Durchgang.
        Wartet aktiv bis Slot 0 neue Ergebnisse zeigt (kein blindes Sleep).
        Returns: (Set von gefundenen cids, aktueller Slot-0-Text für last_seen_slot_00).
        """
        # Pending: clean_name -> (cid, raw_name, amount)
        pending: Dict[str, Tuple] = {}
        for cid, raw_name, amount in group_cards:
            pending[sanitize_name(raw_name)] = (cid, raw_name, amount)

        found_cids: set = set()
        max_y = getattr(automator, "origin", (0, 0))[1] + 1080 * automator.scale_y * GRID_BOTTOM_LIMIT

        dlog(f"\n[BATCH] Archetype-Präfix '{prefix}' | {len(group_cards)} Karten\n")
        for cn in pending:
            dlog(f"    - '{cn}'\n")

        self._begin_search(automator, prefix)

        # ── Aktiv warten bis Slot 0 neue Suchergebnisse zeigt ──
        # Zuverlässiges Signal: Such-Prefix muss in der OCR auftauchen.
        # Der reine "hat sich geändert"-Check ist unzuverlässig weil das Detail-Panel
        # zwischen Slot-0-Klicks andere Karten der ALTEN Suche zeigen kann (z.B. nach
        # Swordsoul-Batch hovert Maus auf Swordsoul Assessment statt Blackout).
        monitor0, x0, y0 = self._get_slot_geometry(0, automator)
        automator.iron_grip_click(x0, y0)
        time.sleep(0.20 * self.speed_mult)
        new_slot0_text = ""
        prefix_clean = clean_text(prefix)  # z.B. "kewl tune" → "kewltune"

        for wait_try in range(20):  # max ~2,5 Sekunden (×1.5 bei slow → ~3,75s)
            self._last_frame_hash = ""
            _, s0 = self._capture_and_ocr_slot(sct, monitor0)
            self._grid_seen.add(s0)
            # Such-Prefix in OCR → neues Such-Ergebnis geladen.
            # Ausnahme: Zeigt Slot 0 exakt dieselbe Karte wie vor der Suche (z.B. Artmage Power
            # Patron war schon vorher in Slot 0), kann das noch die alte Anzeige sein. Dann erst
            # nach Mindest-Ladezeit inkl. Re-Klick (wait_try >= 4, ~0.75s) akzeptieren.
            is_same_as_before = bool(last_seen_slot_00) and s0 == last_seen_slot_00
            if s0 and prefix_clean and prefix_clean in s0 and (not is_same_as_before or wait_try >= 4):
                new_slot0_text = s0
                dlog(f"    [BATCH] Slot 0 geladen nach {wait_try} Retries: '{s0}'\n")
                break
            # Nach ~1,5 s noch kein Ergebnis der Archetyp-Suche → Suche kam nicht an, neu eintippen
            if wait_try == 10:
                dlog(f"    [SUCHE NEU] Such-Prefix '{prefix_clean}' nach {wait_try} Versuchen nicht in Slot 0 "
                     f"→ tippe '{prefix}' erneut.")
                self._report_trouble("Suche kam nicht im Spiel an")
                self._type_search_term(automator, prefix)
                time.sleep(0.40 * self.speed_mult)
                automator.iron_grip_click(x0, y0)
            # Alle 3 Retries Slot 0 erneut klicken, damit das Detail-Panel aktualisiert wird
            elif wait_try > 0 and wait_try % 3 == 0:
                automator.iron_grip_click(x0, y0)
                time.sleep(0.05 * self.speed_mult)
            time.sleep(0.125 * self.speed_mult)
        else:
            new_slot0_text = last_seen_slot_00
            dlog(f"    [BATCH] WARNUNG: Such-Prefix '{prefix_clean}' nicht in Slot 0 erkannt nach 2.5s. "
                 f"Fahre trotzdem fort.\n")
            self._report_trouble("Archetyp-Suche nicht rechtzeitig geladen")

        self._last_frame_hash = ""

        # Verfolgt OCR-Text der zuletzt eingefügten Karte.
        # Wird als last_seen_slot_00 für den nächsten Batch/Einzel-Scan zurückgegeben,
        # damit der Folge-Scan weiß, was VOR dem neuen Suchergebnis im Panel stand.
        last_added_s_c = new_slot0_text

        # Ende-Erkennung wie im Einzel-Scan: Nach dem letzten Such-Ergebnis zeigt das Panel
        # beim Klick auf leere Slots weiter die letzte Karte. 4x identischer Text in Folge
        # (eine Karte hat max. 3 Raritäten) oder 6 leere Reads = Ergebnisliste zu Ende.
        repeat_streak = 0
        empty_streak = 0
        prev_s_c = ""

        for slot in range(MAX_GRID_SLOTS):
            if not pending:
                break

            monitor, target_x, target_y = self._get_slot_geometry(slot, automator)
            if target_y > max_y:
                break

            raw_ocr, s_c = self._read_slot(sct, automator, monitor, target_x, target_y, prev_s_c)

            if not s_c:
                empty_streak += 1
                if empty_streak >= END_EMPTY_STREAK:
                    dlog(f"    [BATCH] Ende erkannt: {empty_streak} leere Slots in Folge (Slot {slot:02d}).\n")
                    break
                continue
            empty_streak = 0

            repeat_streak = repeat_streak + 1 if s_c == prev_s_c else 0
            prev_s_c = s_c
            if repeat_streak >= END_REPEAT_STREAK:
                dlog(f"    [BATCH] Ende der Such-Ergebnisse erkannt: 4x '{s_c}' in Folge (Slot {slot:02d}).\n")
                break

            # ── BATCH BEST-MATCH: Karte mit höchster Ratio gewinnt ──
            # Verhindert dass zwei ähnliche Archetype-Karten sich gegenseitig
            # falsch matchen (z.B. Asophiel ↔ Kaspitell, Irene ↔ Gibrine).
            # Nach dem Einfügen zeigt der nächste Slot oft dieselbe Karte in anderer Seltenheit;
            # die darf nicht der ähnlich benannten nächsten Karte zugeordnet werden (Knight → Night).
            candidates = self._plausible_candidates(pending, s_c, BATCH_MATCH_THRESHOLD)
            best_key, best_ratio, best_truncated = (candidates[0] if candidates else (None, 0.0, False))

            # ── AMBIGUITÄTS-CHECK: Zwei Karten die per Truncation gleich gut matchen
            # können nicht unterschieden werden (z.B. zwei Varuroon-Varianten teilen
            # 'radianttyphoonvaruroon' als Präfix). Diesen Slot überspringen, damit
            # der Einzel-Scan mit vollem Namen die richtige Variante findet.
            is_ambiguous = False
            if best_truncated and len(candidates) >= 2:
                second_ratio = candidates[1][1]
                if second_ratio >= BATCH_MATCH_THRESHOLD and (best_ratio - second_ratio) < AMBIGUITY_MARGIN:
                    is_ambiguous = True
                    dlog(f"    [BATCH] Slot {slot:02d} '{s_c}' AMBIGUOUS - mehrere Karten matchen via Truncation "
                         f"({best_key!r}={best_ratio:.3f} vs {candidates[1][0]!r}={second_ratio:.3f}). "
                         f"Überspringe → Einzel-Scan.\n")

            hit = None
            if best_key and best_ratio >= BATCH_MATCH_THRESHOLD and not is_ambiguous:
                hit = ("BATCH", pending, best_key, best_ratio)

            # ── OPPORTUNISTIC MATCH: Slot passt zu keiner Archetype-Karte,
            # aber zu einer anderen Deck-Karte die gerade sichtbar ist ──
            elif opportunistic_cards and not is_ambiguous:
                ranked = self._plausible_candidates(opportunistic_cards, s_c, OPPO_MATCH_THRESHOLD)
                if ranked and ranked[0][1] >= OPPO_MATCH_THRESHOLD:
                    hit = ("BATCH-OPPO", opportunistic_cards, ranked[0][0], ranked[0][1])

            if not hit and not is_ambiguous:
                best_info = f" (am ähnlichsten: {best_key!r} {best_ratio:.3f})" if best_key else ""
                dlog(f"    [BATCH] Slot {slot:02d} '{s_c}' → keine offene Deck-Karte{best_info}")
            if hit:
                tag, source, key, ratio = hit
                cid, _, amount = source.pop(key)
                match_type = "EXACT" if ratio >= 0.99 else "FUZZY"
                dlog(f"    [{tag}] Slot {slot:02d} '{s_c}' ==> MATCH '{key}' "
                     f"({amount}x, {match_type}, ratio={ratio:.3f})\n")
                stalled = self._add_card(automator, target_x, target_y, amount, key, cid)
                self._pause_after_insert()
                found_cids.add(cid)
                last_added_s_c = s_c  # Panel zeigt jetzt diese Karte – für nächsten Sync merken
                successfully_added.append({
                    "expected_clean": clean_text(key),
                    "expected_raw": key,
                    "actual_ocr": raw_ocr,
                    "amount": amount,
                    "is_fallback": False,
                    "stall_suspect": stalled,
                })

        if pending:
            dlog(f"    [BATCH] Nicht im Raster (→ Einzel-Scan): {[r for _, r, _ in pending.values()]}\n")

        group_hits = len(found_cids & {c for c, _, _ in group_cards})
        oppo_hits = len(found_cids) - group_hits
        dlog(f"    [BATCH] Ergebnis: {group_hits}/{len(group_cards)} gefunden"
             f"{f' (+{oppo_hits} opportunistisch)' if oppo_hits else ''}\n")

        # last_added_s_c statt new_slot0_text zurückgeben: zeigt was das Panel
        # NACH dem Scan zeigt (letzte eingefügte Karte), nicht was am Anfang
        # beim Warten auf Slot 0 gelesen wurde.
        return found_cids, last_added_s_c

    def _open_cards(self, exclude=()) -> Dict[str, Tuple[str, str, int]]:
        """Noch nicht eingefügte Karten dieses Laufs: {sanitize_name: (cid, Name, Anzahl)}."""
        return {sanitize_name(c.name): (c.cid, c.name, c.amount) for c in self._open_pool
                if c.cid not in self._progress and c.cid not in exclude}

    def _take_along(self, automator, slot: int, x: int, y: int, s_c: str, raw_ocr: str,
                    target_cid: Optional[str], successfully_added: List) -> bool:
        """
        Zeigt ein Slot bei der Suche nach einer Karte eine ANDERE noch offene Deck-Karte
        (z.B. Suche 'Cyber Dragon Nova' zeigt 'Cyber Dragon Infinity'), wird sie direkt
        eingefügt. Ihre eigene Suche entfällt dann. Gleiche Regeln wie bei der Archetyp-Suche:
        strenge Schwelle, keine ähnlichen Namen, nicht mehrdeutig.
        Returns: True, wenn eine Karte eingefügt wurde.
        """
        if not s_c or s_c == BLIND_CARD:
            return False
        others = self._open_cards(exclude={target_cid})
        if not others:
            return False
        ranked = self._plausible_candidates(others, s_c, OPPO_MATCH_THRESHOLD)
        if not ranked or ranked[0][1] < OPPO_MATCH_THRESHOLD:
            return False
        key, ratio, _ = ranked[0]
        if len(ranked) > 1 and ranked[1][1] >= OPPO_MATCH_THRESHOLD and ratio - ranked[1][1] < AMBIGUITY_MARGIN:
            dlog(f"    [NEBENBEI] Slot {slot:02d} '{s_c}' passt zu mehreren Deck-Karten → nicht einfügen.")
            return False
        cid, _, amount = others[key]
        dlog(f"    [NEBENBEI] Slot {slot:02d} '{s_c}' ist '{key}' aus dem Deck ({amount}x, ratio={ratio:.3f}) "
             f"→ direkt einfügen, eigene Suche entfällt.")
        self._insert_found_card(automator, slot, x, y, amount, key, cid, raw_ocr, successfully_added)
        return True

    def _insert_found_card(self, automator, slot: int, x: int, y: int, amount: int, clean_name: str,
                           cid: Optional[str], raw_ocr: str, successfully_added: List) -> None:
        if slot > 0:
            # Slot erneut anklicken: Der Klick fürs Lesen kann vom Spiel noch verarbeitet werden
            automator.iron_grip_click(x, y)
            time.sleep(0.15 * self.speed_mult)
        stalled = self._add_card(automator, x, y, amount, clean_name, cid)
        self._pause_after_insert()
        successfully_added.append({
            "expected_clean": clean_text(clean_name),
            "expected_raw": clean_name,
            "actual_ocr": raw_ocr,
            "amount": amount,
            "is_fallback": False,
            "stall_suspect": stalled,
        })

    def _scan_scrolled_pages(self, sct, automator, clean_name: str, target_clean: str, amount: int,
                             cid: Optional[str], successfully_added: List,
                             first_page: List[str]) -> Tuple[bool, str]:
        """
        Die Ergebnisliste ist länger als das sichtbare Raster: per Mausrad weiterscrollen und die
        sichtbaren Slots erneut lesen. Eine Raste verschiebt das Raster in Master Duel um ca. ¾
        Zeile, 4 Rasten also um genau 3 Zeilen – dann liegen die Klickpositionen wieder mittig auf
        den Karten. Jede Seite wird komplett gelesen (Überlappung schadet nicht). Danach wird
        wieder nach oben gescrollt, damit die nächste Suche das Raster wie gewohnt vorfindet.
        Returns: (gefunden, gelesener Text der eingefügten Zielkarte).
        """
        max_y = getattr(automator, "origin", (0, 0))[1] + 1080 * automator.scale_y * GRID_BOTTOM_LIMIT
        visible = [g for g in (self._get_slot_geometry(s, automator) for s in range(MAX_GRID_SLOTS))
                   if g[2] <= max_y]
        if not visible:
            return False, ""
        notches = max(1, int(self.config.get("SCROLL_NOTCHES", SCROLL_NOTCHES)))
        _, anchor_x, anchor_y = visible[0]
        scrolled = 0
        previous_page = first_page

        try:
            for page in range(1, MAX_SCROLL_PAGES + 1):
                dlog(f"    [SCROLL] Alle {len(visible)} sichtbaren Slots voll, '{clean_name}' nicht dabei "
                     f"→ scrolle {notches} Raste(n) weiter (Seite {page}/{MAX_SCROLL_PAGES}).")
                automator.scroll(anchor_x, anchor_y, -notches)
                scrolled += notches
                time.sleep(0.30 * self.speed_mult)
                self._last_frame_hash = ""

                page_texts = []
                repeat_streak, empty_streak = 0, 0
                prev_text = self._last_clean_ocr  # Panel-Text vor dem ersten Klick dieser Seite
                end_of_list = False
                for slot, (monitor, x, y) in enumerate(visible):
                    if slot == 0:
                        # Direkt nach dem Scrollen schluckt das Spiel oft den ersten Klick → nachklicken
                        raw_ocr, s_c = self._click_until_panel_changes(sct, automator, monitor, x, y, prev_text)
                    else:
                        raw_ocr, s_c = self._read_slot(sct, automator, monitor, x, y, prev_text)
                    page_texts.append(s_c)
                    dlog(f"[{time.strftime('%H:%M:%S')}] Seite {page} Slot {slot:02d} -> '{s_c}'")

                    empty_streak = empty_streak + 1 if not s_c else 0
                    repeat_streak = repeat_streak + 1 if (s_c and s_c == prev_text and slot > 0) else 0
                    panel_changed = s_c != prev_text
                    prev_text = s_c
                    if repeat_streak >= END_REPEAT_STREAK or empty_streak >= END_EMPTY_STREAK:
                        dlog("    [SCROLL] Ende der Ergebnisliste erreicht.")
                        end_of_list = True
                        break

                    match_type = self._match_slot_text(clean_name, target_clean, s_c)
                    if match_type:
                        self._log_row_shift(previous_page, page_texts)
                        dlog(f"    ==> MATCH ({match_type})! Klicke Slot {slot:02d} auf Seite {page}")
                        self._insert_found_card(automator, slot, x, y, amount, clean_name, cid,
                                                raw_ocr, successfully_added)
                        return True, s_c
                    if panel_changed:
                        self._take_along(automator, slot, x, y, s_c, raw_ocr, cid, successfully_added)

                self._log_row_shift(previous_page, page_texts)
                if end_of_list:
                    break
                if page_texts == previous_page:
                    dlog("    [SCROLL] Raster hat sich nicht mehr bewegt → Ende der Liste.")
                    break
                previous_page = page_texts
            return False, ""
        finally:
            if scrolled:
                self._scroll_back_to_top(sct, automator, visible[0], scrolled, first_page[0] if first_page else "")

    def _scroll_back_to_top(self, sct, automator, slot0_geometry, scrolled: int, expected_slot0: str) -> None:
        """
        Zurück nach oben scrollen (2 Rasten extra schaden nicht, oben ist Schluss) und prüfen,
        ob Slot 0 wieder die erste Karte zeigt. Sonst würde die nächste Suche anfangs Karten aus
        dem verschobenen alten Raster lesen.
        """
        monitor, x, y = slot0_geometry
        for attempt in range(2):
            automator.scroll(x, y, scrolled + 2)
            time.sleep(0.30 * self.speed_mult)
            # Der erste Klick nach dem Scrollen geht oft verloren → bis zur Reaktion nachklicken
            _, s_c = self._click_until_panel_changes(sct, automator, monitor, x, y, self._last_clean_ocr)
            if not expected_slot0 or s_c == expected_slot0:
                return
            dlog(f"    [SCROLL] Slot 0 zeigt nach dem Zurückscrollen '{s_c}' statt '{expected_slot0}' "
                 f"→ scrolle erneut nach oben.")
            self._report_trouble("Zurückscrollen nicht angekommen")

    def _scan_slots_for_card(
        self, sct, automator, clean_name, amount,
        last_added_ocr_clean, successfully_added, last_seen_slot_00, cid: Optional[str] = None
    ) -> Tuple[bool, str, str]:
        self._last_frame_hash = ""
        found = False
        first_slot_text = ""
        consecutive_empty = 0
        ghost_streak = 0
        repeat_streak = 0
        target_clean = clean_text(clean_name)
        max_y = getattr(automator, "origin", (0, 0))[1] + 1080 * automator.scale_y * GRID_BOTTOM_LIMIT
        grid_full = False  # Alle sichtbaren Slots zeigten Karten → Liste geht evtl. weiter
        # Was das Panel vor dieser Suche zeigte. Liest Slot 0 noch das, ist die Anzeige evtl. alt
        # → dann dort nichts nebenbei einfügen (es könnte eine ganz andere Karte angeklickt sein).
        previous_text = {last_seen_slot_00, self._last_clean_ocr}
        page_texts: List[str] = []  # Gelesene Texte pro Slot (Vergleich nach dem Scrollen)

        for slot in range(MAX_GRID_SLOTS):
            monitor, target_x, target_y = self._get_slot_geometry(slot, automator)

            if target_y > max_y:
                dlog(f"    [INFO] Raster-Limit erreicht. Zeile wird ignoriert (Y:{target_y:.0f} > Max:{max_y:.0f}).")
                grid_full = True
                break

            is_exact = False
            is_fuzzy = False

            if slot == 0:
                s_c, raw_ocr, is_exact, is_fuzzy = self._sync_and_stabilize_slot_00(
                    sct, automator, monitor, target_x, target_y, last_seen_slot_00, clean_name
                )
                first_slot_text = s_c
                self._grid_seen.add(s_c)

                if s_c == BLIND_CARD:
                    self._report_trouble("Texterkennung liest nichts")
                    break

                if not s_c or (s_c == last_seen_slot_00 and not is_exact and not is_fuzzy):
                    dlog(f"    [WARNUNG] Slot 00 Timeout! Zeigt immer noch: '{s_c}'. Raster wird weiter gescannt.")
                    self._report_trouble("Slot 0 zeigt noch die alte Karte")
            else:
                raw_ocr, s_c = self._read_slot(sct, automator, monitor, target_x, target_y, page_texts[-1])

            # In-Line Ghost Detection: zeigt der Slot (fast) dieselbe Karte wie Slot 0?
            is_ghost = bool(slot > 0 and s_c and first_slot_text and first_slot_text != BLIND_CARD
                            and SequenceMatcher(None, s_c, first_slot_text).ratio() >= GHOST_RATIO)
            ghost_streak = ghost_streak + 1 if is_ghost else 0
            # Gleicher Text wie der vorige Slot (trotz Nachklick in _read_slot): Ende der Liste,
            # leere Slots zeigen weiter die letzte Karte
            repeat_streak = repeat_streak + 1 if (slot > 0 and s_c and s_c == page_texts[-1]) else 0
            consecutive_empty = consecutive_empty + 1 if not s_c else 0

            page_texts.append(s_c)
            type_str = " (Ghost von Slot 00)" if is_ghost else ""
            dlog(f"[{time.strftime('%H:%M:%S')}] Slot {slot:02d} -> '{s_c}'{type_str} | "
                 f"empty_streak={consecutive_empty} | ghost_streak={ghost_streak}")

            if ghost_streak >= END_REPEAT_STREAK:
                dlog("    [EARLY EXIT] 4x selbe Karte gelesen (Max 3 Raritäten). Raster wird abgebrochen.")
                break
            if repeat_streak >= END_REPEAT_STREAK:
                dlog(f"    [EARLY EXIT] 4x '{s_c}' in Folge → Ende der Ergebnisse.")
                break

            if consecutive_empty >= END_EMPTY_STREAK:
                dlog(f"    [EARLY EXIT] {consecutive_empty} leere Slots in Folge. Raster beendet.")
                break

            if not is_exact and not is_fuzzy:
                match_type = self._match_slot_text(clean_name, target_clean, s_c)
                is_exact = match_type == "EXACT"
                is_fuzzy = match_type == "FUZZY"

            if is_exact or is_fuzzy:
                found = True
                last_added_ocr_clean = s_c
                dlog(f"    ==> MATCH ({'EXACT' if is_exact else 'FUZZY'})! Klicke Slot {slot:02d}")
                self._insert_found_card(automator, slot, target_x, target_y, amount, clean_name, cid,
                                        raw_ocr, successfully_added)
                break

            # Andere offene Deck-Karte im Raster → gleich mitnehmen (nur wenn das Panel sicher neu ist)
            if s_c not in previous_text and self._take_along(
                    automator, slot, target_x, target_y, s_c, raw_ocr, cid, successfully_added):
                last_added_ocr_clean = s_c
            previous_text = {s_c}
        else:
            grid_full = True  # Alle MAX_GRID_SLOTS gelesen, ohne Ende der Liste

        # ── Mehr Ergebnisse als sichtbar (z.B. 'Cyber Dragon' → 30+ Cyber-Karten): weiterscrollen
        if not found and grid_full and first_slot_text != BLIND_CARD:
            found, scrolled_text = self._scan_scrolled_pages(
                sct, automator, clean_name, target_clean, amount, cid, successfully_added, page_texts)
            if found:
                last_added_ocr_clean = scrolled_text

        if (not found and first_slot_text != target_clean
                and first_slot_text in self._deck_clean_names):
            dlog(f"    [FAILSAFE BLOCK] Slot 00 zeigt '{first_slot_text}', eine andere Karte aus dem Deck. "
                 f"Kein Fallback.")
        elif not found and first_slot_text:
            found = self.validator.evaluate_fallback(
                target_clean, first_slot_text, last_added_ocr_clean, last_seen_slot_00
            )

            # ── SINGLE-RESULT OVERRULE: ghost_streak >= 3 bestätigt, dass die Suche nur EIN
            # Ergebnis hat. Teilt die OCR dann einen starken Anfang mit dem Ziel, wird die Karte
            # trotz Validator-VETO akzeptiert – auch bei kurzen Namen, wo der Overrule nicht greift.
            # Beispiel: 'stellarwindwolfrayet' vs OCR 'stellarwindwoltraw' → 14 gleiche Zeichen.
            if not found and ghost_streak >= END_REPEAT_STREAK and first_slot_text != BLIND_CARD:
                common, ocr_len = common_prefix_len(target_clean, first_slot_text)
                if (common >= SINGLE_RESULT_OVERLAP_MIN and ocr_len > 0
                        and common >= SINGLE_RESULT_OVERLAP_SHARE * ocr_len):
                    found = True
                    dlog(f"    [SINGLE-RESULT OVERRULE] Einziges Ergebnis (ghost_streak={ghost_streak}), "
                         f"Char-Overlap {common}/{ocr_len} → akzeptiere '{clean_name}'")

            if found:
                click_x, click_y = self.config["FIRST_CARD"]
                automator.iron_grip_click(click_x, click_y)
                time.sleep(0.15 * self.speed_mult)
                stalled = self._add_card(automator, click_x, click_y, amount, clean_name, cid)
                self._pause_after_insert()

                successfully_added.append({
                    "expected_clean": target_clean,
                    "expected_raw": clean_name,
                    "actual_ocr": "FORCED_FALLBACK_SLOT00" if first_slot_text != BLIND_CARD else "BLIND_TRUST_FALLBACK",
                    "amount": amount,
                    "is_fallback": True,
                    "stall_suspect": stalled,
                })

        return found, last_added_ocr_clean, first_slot_text
