"""
IMPORT: KONTROLLE
Deck-Zählung beim Einfügen, Kontrolle am Ende (Deck wie beim Export lesen, Abweichungen korrigieren) und
Abschluss-Buchführung. Mixin für DeckImporterCore (siehe import_engine.py).
"""

import time
from collections import Counter
from typing import Optional, Tuple, List, Dict
from PIL import Image
from utils import clean_text, sanitize_name, is_extra_deck_type
from deck_counter import DeckCounter
import md_layout
import resume_state
import win_api
from debug_log import dlog
from window_style import INFO
from import_constants import (VERIFY_RETRIES, DeckCard)


class CheckMixin:
    def _init_deck_counter(self, sct, automator, expect_empty: bool) -> Optional[DeckCounter]:
        if not self.config.get("DECK_COUNT"):
            dlog("[PRÜFUNG] Deck-Zählung nicht kalibriert → Einfüge-Prüfung aus "
                 "(Kalibrieren → Punkt 'Deck-Kartenzahl').")
            return None
        counter = DeckCounter(sct, self.config, self.tesseract_cmd, automator.scale_x, automator.scale_y)
        value = counter.read()
        if value is None:
            dlog("[PRÜFUNG] Deck-Zählung nicht lesbar → Einfüge-Prüfung für diesen Lauf aus.")
            self.notes.append("Die Deck-Kartenzahl war nicht lesbar, eingefügte Karten wurden nicht "
                              "nachgeprüft. Evtl. den Punkt 'Deck-Kartenzahl' neu kalibrieren.")
            return None
        if expect_empty and value != 0:
            # Zeigt nach dem Leeren nicht 0: entweder falsch gelesen oder Deck nicht geleert.
            # Nicht blind erneut leeren (Klicks könnten woanders landen) → Prüfung aus, Hinweis.
            dlog(f"[PRÜFUNG] Deck-Zählung zeigt nach dem Leeren {value} statt 0 → Prüfung aus.")
            self.notes.append(f"Nach dem Leeren zeigte das Deck {value} statt 0 Karten. Bitte prüfen, ob "
                              f"das alte Deck wirklich geleert wurde.")
            return None
        counter.value = value
        dlog(f"[PRÜFUNG] Deck-Zählung aktiv, Startwert: {value}.")
        return counter

    def _verify_insert(self, automator, x: int, y: int, amount: int, name: str, cid: Optional[str],
                       stalled: bool) -> bool:
        """
        Prüft per Deck-Zählung, ob die Karte angekommen ist, und klickt fehlende Kopien nach.
        Nur für Main-Deck-Karten mit bekanntem Typ (Extra-Deck-Karten ändern die Zahl nicht).
        Returns: True, wenn die Karte trotzdem unsicher ist (→ im Report markieren).
        """
        self._insert_confirmed = False
        # Solange der Speicher-Modus läuft, wird nicht per Kartenzahl geprüft (nach einem Ausfall wieder)
        card_type = self.card_types.get(cid) if cid and self.memory is None else None
        if card_type is None:
            return stalled
        extra = is_extra_deck_type(card_type)
        counter = self.extra_counter if extra else self.deck_counter
        other = self.deck_counter if extra else self.extra_counter
        if not counter or counter.value is None:
            return stalled  # nicht kalibriert / Stand unbekannt → nicht prüfbar
        expected = counter.value + amount
        got = counter.wait_for(expected, 0.8 * self.speed_mult)
        if got is not None and got < expected:
            # Auf schwachen PCs zählt das Spiel evtl. nur verspätet hoch. Erst nach einer zweiten
            # Wartezeit nachklicken: Ein Nachklick auf eine doch angekommene Karte wäre eine Kopie zu viel.
            got = counter.wait_for(expected, 0.8 * self.speed_mult)
        if got is not None and got < expected and other and other.value is not None:
            # Im ANDEREN Deck-Bereich angekommen → es war eine andere Karte (z.B. eine Fusion statt
            # einer Falle). Nachklicken würde nur weitere falsche Kopien einfügen.
            other_now = other.read()
            if other_now is not None and other_now > other.value:
                dlog(f"    [PRÜFUNG] '{name}' ist im {'Main' if extra else 'Extra'} Deck gelandet → falsche Karte, "
                     f"kein Nachklicken.")
                other.value, counter.value = other_now, got
                return True

        for attempt in range(VERIFY_RETRIES):
            if got is None or got >= expected:
                break
            missing = expected - got
            dlog(f"    [PRÜFUNG] '{name}': Deck zeigt {got} statt {expected} → {missing}x nachklicken "
                 f"(Versuch {attempt + 1}/{VERIFY_RETRIES}).")
            self._report_trouble("Klicks beim Einfügen nicht angekommen")
            automator.add_card_to_deck(x, y, missing)
            got = counter.wait_for(expected, 0.8 * self.speed_mult)

        if got == expected:
            counter.value = got
            self._insert_confirmed = True
            if stalled:
                dlog(f"    [PRÜFUNG] '{name}' trotz Ruckler bestätigt ({got} Karten im Deck).")
            return False
        if got is None:
            dlog(f"    [PRÜFUNG] Deck-Zählung nicht lesbar → '{name}' ungeprüft.")
            counter.value = counter.read()
            return stalled
        dlog(f"    [PRÜFUNG] '{name}': Deck zeigt {got}, erwartet {expected} → im Report markiert.")
        counter.value = got
        return True

    def _init_extra_counter(self, sct, automator, expect_empty: bool) -> Optional[DeckCounter]:
        """Kartenzahl des Extra Decks: liegt im festen Abstand unter der Main-Deck-Zahl."""
        main_x, main_y = self.config["DECK_COUNT"]
        ref_main, ref_extra = md_layout.REFERENCE_POINTS["DECK_COUNT"], md_layout.EXTRA_COUNT_POINT
        point = (main_x + (ref_extra[0] - ref_main[0]) * automator.scale_x,
                 main_y + (ref_extra[1] - ref_main[1]) * automator.scale_y)
        counter = DeckCounter(sct, self.config, self.tesseract_cmd, automator.scale_x, automator.scale_y, point=point)
        value = counter.read()
        if expect_empty and value != 0 and self._extra_deck_empty(sct):
            dlog(f"[PRÜFUNG] Extra-Deck-Zahl gelesen als {value}, das Extra Deck ist aber leer → 0.")
            value = 0
        if value is None or (expect_empty and value != 0):
            dlog(f"[PRÜFUNG] Extra-Deck-Zahl {'nicht lesbar' if value is None else f'zeigt {value} statt 0'} "
                 f"→ Extra-Deck-Karten werden nicht nachgeprüft.")
            return None
        counter.value = value
        dlog(f"[PRÜFUNG] Extra-Deck-Zählung aktiv, Startwert: {value}.")
        return counter

    def _extra_deck_empty(self, sct) -> bool:
        """Liegt im Extra Deck wirklich keine Karte? Speicher, sonst Abdeckung des ersten Platzes (wie im Export)."""
        deck = self._memory_deck()
        if deck is not None:
            return not deck[1]
        from deck_export import background_mask, card_coverage  # hier: deck_export importiert dieses Modul
        frame = md_layout.md_frame()
        if frame is None or not frame.is_16_9:
            return False
        shot = sct.grab(frame.region(*md_layout.DECK_PANEL))
        mask = background_mask(Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX"))
        return card_coverage(mask, frame, md_layout.MAIN_FIRST_CARD[0], md_layout.EXTRA_FIRST_Y) < 0.25

    def _final_deck_check(self, sct, automator, cards_ready: List[DeckCard], last_seen_slot_00: str,
                          last_added: str) -> Optional[List[str]]:
        """
        Liest das fertige Deck wie der Export und vergleicht es mit dem Deck-Code. Überzählige Karten
        werden per Rechtsklick entfernt, fehlende erneut gesucht, danach wird noch einmal gelesen.
        Returns: verbleibende Abweichungen fürs Hinweis-Fenster ([] = Deck stimmt genau),
        None wenn die Kontrolle nicht möglich war.
        """
        from deck_export import DeckExporter, DeckScan, compare_deck  # hier: deck_export importiert dieses Modul
        frame = md_layout.md_frame()
        if (self.card_db is None and self.memory is None) or frame is None or not frame.is_16_9:
            dlog("\n[KONTROLLE] Nicht möglich (Kartenliste fehlt oder Master Duel nicht im 16:9-Format).")
            return None
        expected: Dict[str, int] = Counter()
        by_key: Dict[str, DeckCard] = {}
        for card in cards_ready:
            key = clean_text(card.name)
            expected[key] += card.amount
            by_key[key] = card

        exporter = DeckExporter(self.config, self.tesseract_cmd, self.status_callback, lambda **kwargs: None,
                                frame=frame, reader=self)
        exporter.label = "Kontrolle"
        self._open_pool = []  # beim Nachsuchen nichts "nebenbei" einfügen
        state = [last_seen_slot_00, last_added]
        fixed = 0
        for round_no in (1, 2):
            dlog(f"\n[KONTROLLE] Deck lesen (Durchgang {round_no}).")
            self.status_callback("Kontrolle: Deck lesen...", INFO)
            # Maus neben das Deck: Eine hervorgehobene Karte gehört nicht in die Vergleichsbilder fürs Deck-Fenster
            self._park_cursor(automator, frame)
            # Speicher-Modus: Deck direkt aus dem Speicher (ohne Klicks), Bildschirm nur fürs Kartenraster
            memory_deck = self._memory_deck()
            if memory_deck is None and self.card_db is None:  # Speicher ausgefallen: Texterkennung braucht die Liste
                dlog("[KONTROLLE] Nicht möglich (Speicher ausgefallen, Kartenliste fehlt).")
                return None
            try:
                zones = exporter._plan(sct, frame, counts=tuple(map(len, memory_deck)) if memory_deck else None)
            except RuntimeError as e:
                dlog(f"[KONTROLLE] Abgebrochen: {e}")
                return None
            if memory_deck:
                dlog("[KONTROLLE] Deck aus dem Speicher gelesen (ohne Klicks).")
                cards = self._memory_cards(memory_deck)
            else:
                cards = exporter._read_cards(sct, frame, automator, self.card_db, zones)
            # Gelesenes Deck gilt als Scan: Das Deck-Fenster und der Export müssen danach nicht neu lesen
            self.final_scan = DeckScan(frame, zones, cards, exporter.signatures, memory_deck)
            self._park_cursor(automator, frame)
            too_many, too_few = compare_deck(dict(expected), cards)
            unsure = [c for c in cards if not (c.match.cid and c.match.sure)]
            dlog(f"[KONTROLLE] Zu viel: {too_many or '-'} | Fehlt: {too_few or '-'} | unsicher gelesen: {len(unsure)}")
            if not too_many and not too_few:
                break
            if round_no == 2 or unsure or self.card_db is None:
                # Unsicher gelesene Karten könnten genau die "fehlenden" sein → nichts automatisch ändern;
                # ohne Kartenliste lässt sich auch nicht prüfen, ob an einem Platz die richtige Karte liegt
                break
            fixed += self._fix_deck(sct, frame, automator, zones, cards, too_many, too_few, by_key, state)

        if fixed:
            self.notes.append(f"Kontrolle am Ende: {fixed} Abweichung(en) automatisch korrigiert.")
        names = {clean_text(c.match.name): c.match.name for c in cards if c.match.name}
        names.update({key: card.name for key, card in by_key.items()})
        problems = [f"{names.get(k, k)} ({n}x zu viel – bitte entfernen)" for k, n in too_many.items()]
        problems += [f"{names.get(k, k)} ({n}x fehlend)" for k, n in too_few.items()]
        problems += [f"{c.zone} Deck, Platz {c.slot}: nicht sicher erkannt ('{c.raw_ocr.strip()}')" for c in unsure]
        dlog(f"[KONTROLLE] Ergebnis: {'Deck stimmt genau mit dem Deck-Code überein.' if not problems else problems}")
        return problems

    @staticmethod
    def _park_cursor(automator, frame) -> None:
        automator.check_user_interruption()  # sonst würde ein Abbruch per Maus hier überschrieben
        win_api.set_cursor_pos(*frame.point(*md_layout.PARK_POINT))
        automator.last_bot_pos = win_api.get_cursor_pos()  # eigene Bewegung, kein Abbruch
        time.sleep(0.2)

    def _fix_deck(self, sct, frame, automator, zones, cards, too_many: Dict[str, int], too_few: Dict[str, int],
                  by_key: Dict[str, DeckCard], state: list) -> int:
        """Überzählige Karten entfernen, fehlende nachsuchen. Returns: Zahl der Korrekturen."""
        m = self.speed_mult
        fixes = 0
        name_region = frame.region(*md_layout.NAME_REGION)
        layout = {"Main": (md_layout.MAIN_FIRST_CARD[1], md_layout.MAIN_ROWS),
                  "Extra": (md_layout.EXTRA_FIRST_Y, md_layout.EXTRA_ROWS)}
        for zone, positions, _ in zones:
            first_y, rows = layout[zone]
            count = len(positions)
            budget = dict(too_many)
            removals = []  # von hinten nach vorne: davor liegende Karten rücken dann nicht nach
            for card in sorted((c for c in cards if c.zone == zone), key=lambda c: -c.slot):
                key = clean_text(card.match.name)
                if budget.get(key, 0) > 0:
                    budget[key] -= 1
                    removals.append((card.slot - 1, key, card.match.name))
            for index, key, name in removals:
                x, y = frame.point(*md_layout.deck_slot_positions(count, first_y, rows)[index])
                # Sicherheitsprüfung: Liegt dort wirklich diese Karte?
                automator.iron_grip_click(x, y)
                time.sleep(0.15 * m)
                self._last_frame_hash = ""
                _, s_c = self._capture_and_ocr_slot(sct, name_region)
                if clean_text(self.card_db.match(s_c, zone == "Extra").name) != key:
                    dlog(f"    [KONTROLLE] {zone} Platz {index + 1}: '{s_c}' statt '{name}' → nicht entfernt.")
                    continue
                automator.iron_grip_click(x, y, button="right")
                time.sleep(0.35 * m)
                count -= 1
                fixes += 1
                dlog(f"    [KONTROLLE] '{name}' 1x entfernt ({zone} Platz {index + 1}).")

        for counter in (self.deck_counter, self.extra_counter):
            if counter:
                counter.value = counter.read()
        for key, missing in too_few.items():
            card = by_key.get(key)
            if card is None or card.cid in self._zero_hits:  # 0 Treffer: nachsuchen bringt nichts
                continue
            dlog(f"    [KONTROLLE] '{card.name}' fehlt {missing}x → suche nach.")
            found, state[0], state[1] = self._search_single_card(
                sct, automator, DeckCard(card.cid, card.name, missing), [], state[0], state[1])
            fixes += bool(found)
        return fixes

    def _mark_done(self, cid: str, amount: int) -> None:
        """Fortschritt speichern, damit ein abgebrochener Import fortgesetzt werden kann."""
        self._progress[cid] = amount
        self._zero_hits.pop(cid, None)  # doch noch eingefügt (z.B. nebenbei): kein 0-Treffer mehr
        if not self._card_ids or self.preset_ids is not None:
            return  # kein laufender Import (z.B. Tests) bzw. Side-Tausch (nichts fortzusetzen, alles gilt als da)
        try:
            resume_state.save_progress(self._card_ids, self._progress)
        except OSError as e:
            dlog(f"[FORTSETZEN] Fortschritt konnte nicht gespeichert werden: {e}")

    def _write_final_audit(self, original_counts, id_to_name_map, successfully_added) -> Tuple[bool, List]:
        """
        Vergleicht Soll und Ist pro Kartenname und schreibt jede Karte ins Log.
        Alternativ-Artworks (andere ID, gleicher Name) werden zusammengezählt, weil sie im Spiel
        dieselbe Karte sind. Returns: (Fehler vorhanden, Karten für das Hinweis-Fenster).
        """
        popup_failed_cards = []
        has_errors = False

        dlog("\n" + "=" * 85 + "\n")
        dlog(f"{' ' * 30}ABSCHLUSS-REPORT")
        dlog("=" * 85 + "\n\n")

        required: Dict[str, List] = {}  # clean_text → [Anzeigename, Soll]
        for req_id, req_amount in original_counts.items():
            req_name = id_to_name_map.get(req_id, f"Unbekannte ID {req_id}")
            key = clean_text(sanitize_name(req_name)) if req_id in id_to_name_map else f"id:{req_id}"
            entry = required.setdefault(key, [req_name, 0])
            entry[1] += req_amount

        for key, (req_name, req_amount) in required.items():
            items = [item for item in successfully_added if item["expected_clean"] == key]
            actual_amount = sum(item["amount"] for item in items)
            is_fallback = any(item["is_fallback"] for item in items)
            is_stall_suspect = any(item.get("stall_suspect") for item in items)
            label = sanitize_name(req_name)[:40]

            if actual_amount == req_amount and is_stall_suspect:
                # Laut Bot eingefügt, aber während eines System-Rucklers → Klicks evtl. verloren
                has_errors = True
                popup_failed_cards.append(f"{req_name} (Ruckler beim Einfügen – bitte prüfen)")
                dlog(f"{'[RUCKLER]':<15} | {label:<40} | Soll: {req_amount:<2} | Ist: ?  | bitte im Deck prüfen")
            elif actual_amount == req_amount:
                status = "[FALLBACK]" if is_fallback else "[OK]"
                dlog(f"{status:<15} | {label:<40} | Soll: {req_amount:<2} | Ist: {actual_amount:<2}")
            elif actual_amount > req_amount:
                extra = actual_amount - req_amount
                has_errors = True
                popup_failed_cards.append(f"{req_name} ({extra}x zu viel – bitte entfernen)")
                dlog(f"{'[ZU VIELE]':<15} | {label:<40} | Soll: {req_amount:<2} | Ist: {actual_amount:<2} | "
                     f"Zu viel: {extra}")
            else:
                missing = req_amount - actual_amount
                has_errors = True
                popup_failed_cards.append(f"{req_name} ({missing}x fehlend)")
                dlog(f"{'[DECK-LÜCKE]':<15} | {label:<40} | Soll: {req_amount:<2} | Ist: {actual_amount:<2} | "
                     f"Fehlt: {missing} !")

        return has_errors, popup_failed_cards
