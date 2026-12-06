"""
IMPORT: RASTER LESEN
Slots der Suchergebnisse per Texterkennung lesen, mit der gesuchten Karte abgleichen, Slot 0 nach einer neuen
Suche synchronisieren. Mixin für DeckImporterCore (siehe import_engine.py).
"""

import time
import hashlib
from typing import Optional, Tuple, List, Dict
from difflib import SequenceMatcher
from PIL import Image, ImageOps
from input_utils import type_card_name
from utils import clean_text, search_text, get_cached_ocr
from window_automation import WindowAutomator
from card_db import ocr_fold
import vision_engine
from match_validator import knight_night_conflict
from debug_log import dlog
from import_constants import (GHOST_RATIO, BETTER_MATCH_MARGIN, ULTRA_LONG_NAME, ULTRA_LONG_MIN_OCR,
    PREFIX_OVERLAP_MIN, PREFIX_OVERLAP_SHARE, RETYPE_AFTER_READS, BLIND_CARD, common_prefix_len, name_score,
    number_card_overrule)


class GridMixin:
    def _type_search_term(self, automator: WindowAutomator, clean_name: str):
        type_card_name(automator, search_text(clean_name), self.config)

    def _begin_search(self, automator: WindowAutomator, term: str) -> None:
        """Neue Suche starten; merkt sich, welche Karten das bisherige Raster zeigte."""
        self._previous_grid, self._grid_seen = self._grid_seen, set()
        self._search_term = clean_text(search_text(term))
        self._type_search_term(automator, term)

    @staticmethod
    def _rank_candidates(names, s_c: str) -> List[Tuple[str, float, bool]]:
        """
        Bewertet jeden Namen gegen den gelesenen Text (siehe name_score).
        Returns: [(name, ratio, per_Abschneiden_gematcht)] absteigend nach Ratio; bei
        Gleichstand bleibt die ursprüngliche Reihenfolge erhalten.
        """
        ranked = [(name, *name_score(clean_text(name), s_c)) for name in names]
        ranked.sort(key=lambda c: -c[1])
        return ranked

    def _get_slot_geometry(self, slot: int, automator: WindowAutomator) -> Tuple[dict, int, int]:
        row, col = slot // 6, slot % 6
        target_x = self.config["FIRST_CARD"][0] + int(col * self.config.get("OFFSET_X", 88) * automator.scale_x)
        target_y = self.config["FIRST_CARD"][1] + int(row * self.config.get("OFFSET_Y", 140) * automator.scale_y)
        # Kartenname im Detail-Panel (relativ zum Spielbereich, siehe WindowAutomator.origin)
        ox, oy = getattr(automator, "origin", (0, 0))
        x1, y1 = int(15 * automator.scale_x), int(115 * automator.scale_y)
        x2, y2 = int(380 * automator.scale_x), int(155 * automator.scale_y)
        monitor = {"top": oy + y1, "left": ox + x1, "width": x2 - x1, "height": y2 - y1}
        return monitor, target_x, target_y

    def _capture_and_ocr_slot(self, sct, monitor: dict) -> Tuple[str, str]:
        if self.memory is not None:
            read = self._read_memory_slot()
            if read is not None:
                return read
        sct_img = sct.grab(monitor)
        img = Image.frombytes("RGB", sct_img.size, sct_img.bgra, "raw", "BGRX").convert('L')
        img_inverted = ImageOps.invert(img)

        img_processed = img_inverted.point(lambda p: 0 if p < 150 else 255)
        img_hash = hashlib.md5(img_processed.tobytes()).hexdigest()

        if img_hash == self._last_frame_hash:
            img.close()
            img_inverted.close()
            img_processed.close()
            return self._last_raw_ocr, self._last_clean_ocr

        def ocr(im):
            return vision_engine.do_ocr(im, self.tesseract_cmd, self.ocr_lang)

        # Cache-Schlüssel enthält die Sprache, damit ein Sprachwechsel keine alten Ergebnisse liefert
        raw_ocr = get_cached_ocr(f"{img_hash}_{self.ocr_lang}", ocr, img_processed)
        s_c = clean_text(raw_ocr)

        if not s_c:
            img_hash_raw = hashlib.md5(img_inverted.tobytes()).hexdigest() + "_raw_" + self.ocr_lang
            raw_ocr = get_cached_ocr(img_hash_raw, ocr, img_inverted)
            s_c = clean_text(raw_ocr)

        if not s_c:
            img_dark = img_inverted.point(lambda p: 0 if p < 80 else 255)
            img_hash_dark = hashlib.md5(img_dark.tobytes()).hexdigest() + "_dark_" + self.ocr_lang
            raw_ocr = get_cached_ocr(img_hash_dark, ocr, img_dark)
            s_c = clean_text(raw_ocr)
            img_dark.close()

        self._last_frame_hash = img_hash
        self._last_raw_ocr = raw_ocr
        self._last_clean_ocr = s_c

        img.close()
        img_inverted.close()
        img_processed.close()
        return raw_ocr, s_c

    def _check_match_with_overrule(self, clean_name, s_c) -> Tuple[bool, str]:
        """Validator-Entscheidung plus Overrule für abgeschnittene ultra-lange Namen."""
        if self.memory is not None:  # Speicher liefert den vollständigen Namen → nur exakt zählt
            exact = s_c == clean_text(clean_name)
            return exact, "EXACT" if exact else "NONE"
        is_match, match_type = self.validator.check_match(clean_name, s_c)

        # --- OVERRULE FÜR ABGESCHNITTENE ULTRA-LANGE NAMEN ---
        # clean_text() nötig: clean_name hat noch Großbuchstaben/Bindestriche/Leerzeichen,
        # s_c ist bereits lowercase ohne Sonderzeichen → Vergleich muss auf gleicher Basis sein.
        _cname_t = clean_text(clean_name)
        if not is_match and len(_cname_t) > ULTRA_LONG_NAME and s_c and len(s_c) >= ULTRA_LONG_MIN_OCR:
            overrule_reason = None
            # Pfad 1: SequenceMatcher-Ratio auf Präfix-Slice
            if SequenceMatcher(None, _cname_t[:len(s_c)], s_c).ratio() >= 0.85:
                overrule_reason = "ratio"
            else:
                # Pfad 2: Char-für-Char-Präfix-Overlap (toleriert OCR-Korruption am Ende
                # wie 'sinistar3b' statt 'sinistersov' bei Qixing Longyuan)
                common, ocr_len = common_prefix_len(_cname_t, s_c)
                if common >= PREFIX_OVERLAP_MIN and common >= PREFIX_OVERLAP_SHARE * ocr_len:
                    overrule_reason = f"prefix-overlap {common}/{ocr_len}"
            if overrule_reason:
                is_match = True
                match_type = "FUZZY"
                dlog(f"        [OVERRULE] Ultra-Long Truncation Match ({overrule_reason}) für '{clean_name}'\n")

        if is_match and match_type != "EXACT":
            reason = self._wrong_card_reason(_cname_t, s_c)
            if reason:
                dlog(f"        [VETO] '{s_c}' ist nicht '{clean_name}' ({reason}).\n")
                return False, "NONE"
        return is_match, match_type

    def _wrong_card_reason(self, name_clean: str, s_c: str) -> Optional[str]:
        """
        Gemeinsamer Schutz für Einzel-, Archetyp- und Nebenbei-Treffer: Ein ähnlicher Name ist
        trotzdem die falsche Karte, wenn
          - er Knight statt Night liest (oder umgekehrt),
          - er exakt eine ANDERE Karte aus dem Deck ist (Suche 'Clockwork Night' zeigt 'Clockwork Knight'),
          - eine andere Deck-Karte deutlich besser passt (abgeschnitten 'mitsuruginomikotoaram' ähnelt
            '...saji' zu 86 %, ist aber Aramasa in anderer Seltenheit).
        Returns: Grund, oder None wenn nichts dagegen spricht.
        """
        if s_c == name_clean:
            return None
        if knight_night_conflict(name_clean, s_c):
            return "Knight/Night-Konflikt"
        # Ist der Text eindeutig eine andere Karte (auch eine, die gar nicht im Deck ist)?
        # 'dracotailgulame' ähnelt 'Dracotail Flame' zu 90 %, ist aber Dracotail Gulamel.
        real = self.card_db.identify(s_c) if self.card_db else None
        if real and clean_text(real) != name_clean:
            if not self._cut_off_target(name_clean, s_c, clean_text(real)):
                return f"laut Kartenliste '{real}'"
            dlog(f"        [KEIN VETO] '{s_c}' ist der abgeschnittene Anfang von '{name_clean}'; "
                 f"'{real}' kann bei der Suche '{self._search_term}' nicht erscheinen.")
        if s_c in self._deck_clean_names:
            return "andere Karte aus dem Deck"
        scores = self._deck_scores(s_c)
        own = scores[name_clean] if name_clean in scores else name_score(name_clean, s_c)[0]
        better = max(((score, other) for other, score in scores.items() if other != name_clean), default=None)
        if better and better[0] > own + BETTER_MATCH_MARGIN:
            return f"passt besser zu '{better[1]}' ({better[0]:.2f} statt {own:.2f})"
        return None

    def _cut_off_target(self, name_clean: str, s_c: str, other_clean: str) -> bool:
        """
        Liest das Panel den abgeschnittenen Namen der gesuchten Karte, der zufällig genau eine andere Karte ist?
        ("Wynn the Wind Charmer, Verdant" wird zu "Wynn the Wind Charmer".) Nur dann, wenn die andere Karte
        bei dieser Suche gar nicht erscheinen kann (Suchbegriff steht nicht in ihrem Namen).
        """
        term = self._search_term
        if not term or term in other_clean:
            return False
        texts = [s_c] + ([s_c[1:]] if s_c.startswith("l") and len(s_c) > 1 else [])  # 'l' = Symbol-Artefakt
        target = ocr_fold(name_clean)
        return any(len(t) < len(target) and target.startswith(ocr_fold(t)) for t in texts)

    def _deck_scores(self, s_c: str) -> Dict[str, float]:
        """name_score des gelesenen Texts für jede Deck-Karte (für denselben Text nur einmal berechnet)."""
        key = (s_c, id(self._deck_clean_names))
        if self._deck_scores_for != key:
            self._deck_scores_for = key
            self._deck_scores_cache = {name: name_score(name, s_c)[0] for name in self._deck_clean_names}
        return self._deck_scores_cache

    def _plausible_candidates(self, names, s_c: str, threshold: float) -> List[Tuple[str, float, bool]]:
        """
        _rank_candidates ohne Namen, die laut _wrong_card_reason sicher nicht passen. Geprüft wird
        nur, was die Schwelle erreicht – nur solche Kandidaten können eingefügt werden.
        """
        if self.memory is not None:  # Speicher-Modus: vollständige Namen → nur exakte Treffer
            return [(name, 1.0, False) for name in names if clean_text(name) == s_c]
        result = []
        for name, ratio, truncated in self._rank_candidates(names, s_c):
            reason = self._wrong_card_reason(clean_text(name), s_c) if ratio >= threshold else None
            if reason is None:
                result.append((name, ratio, truncated))
            else:
                dlog(f"        [VETO] '{s_c}' passt zu '{name}' (ratio={ratio:.3f}), aber {reason}.\n")
        return result

    def _try_fast_sync(self, sct, automator, monitor, target_x, target_y, stale_texts, clean_name, t0):
        """
        Schnellstart nach dem Tippen: Liest Slot 0 sofort mit, statt fix 0,8s zu warten.
        Akzeptiert NUR, wenn die Anzeige beweisbar die neue Suche zeigt:
          - gelesener Text ist die gesuchte Karte (Match),
          - und NICHT die alte Anzeige (stale_texts: letzte Slot-0-Karte / zuletzt gelesene Karte),
          - zweimal gleich gelesen im Abstand >= 0,1s,
          - frühestens 0,35s nach dem Tippen, danach 0,1s Beruhigung vor dem Einfügen.
        Ohne Treffer wird Slot 0 alle 0,15s neu angeklickt (der erste Klick kann das alte Raster
        getroffen haben) und wie bisher bei 0,6s ein Klick garantiert.
        Returns: (Ergebnis oder None, Zeitpunkt des letzten Klicks). Bei None übernimmt die alte Logik.
        """
        m = self.speed_mult
        min_accept = 0.35 * m
        legacy_click_at = 0.60 * m  # Hier klickt die alte Logik zum zweiten Mal
        fast_window = 0.80 * m      # Ab hier liest die alte Logik → dann übernimmt sie
        last_click = t0
        candidate, candidate_since = None, 0.0

        # Eine begonnene Kontrolle (Treffer einmal gesehen) darf nach Fensterende noch zu Ende laufen
        while (time.perf_counter() - t0 < fast_window
               or (candidate is not None and time.perf_counter() - candidate_since < 0.20 * m)):
            self._last_frame_hash = ""
            raw_ocr, s_c = self._capture_and_ocr_slot(sct, monitor)
            now = time.perf_counter()

            if s_c and s_c not in stale_texts:
                is_match, match_type = self._check_match_with_overrule(clean_name, s_c)
                if is_match:
                    if s_c == candidate and now - candidate_since >= 0.10 * m and now - t0 >= min_accept:
                        dlog(f"    [SYNC SCHNELL] Neue Suche geladen, Treffer '{s_c}' stabil "
                             f"nach {now - t0:.2f}s (statt fix 0,80s).\n")
                        time.sleep(0.10 * m)  # Beruhigung, bevor die Maus zum Einfügen startet
                        return (s_c, raw_ocr, match_type == "EXACT", match_type == "FUZZY"), last_click
                    if s_c != candidate:
                        candidate, candidate_since = s_c, now
                else:
                    candidate = None
            else:
                candidate = None

            # Neu anklicken: garantierter Klick zum alten Zeitpunkt (0,6s) und alle 0,15s,
            # solange noch kein Treffer zu sehen ist (Suche evtl. erst nach dem Klick geladen).
            need_legacy_click = now - t0 >= legacy_click_at and last_click - t0 < legacy_click_at
            if need_legacy_click or (candidate is None and now - last_click >= 0.15 * m):
                automator.iron_grip_click(target_x, target_y)
                last_click = time.perf_counter()

            time.sleep(0.05 * m)
        return None, last_click

    def _sync_and_stabilize_slot_00(self, sct, automator, monitor, target_x, target_y, last_seen_slot_00,
                                    clean_name) -> Tuple[str, str, bool, bool]:
        retries = 0
        empty_reads = 0
        stable_ocr = 0
        current_text = ""
        final_s_c, final_raw = "", ""

        is_exact_match = False
        is_fuzzy_match = False

        dlog(f"    [SYNC START] Führe Commit & Select aus (Alte Karte: '{last_seen_slot_00}')\n")

        t0 = time.perf_counter()
        # Was das Panel VOR der neuen Suche gezeigt haben kann: letzte Slot-0-Karte und
        # die zuletzt gelesene Karte (z.B. die gerade eingefügte Karte aus Slot 3).
        stale_texts = {t for t in (last_seen_slot_00, self._last_clean_ocr) if t and t != BLIND_CARD}

        automator.iron_grip_click(target_x, target_y)
        time.sleep(0.12 * self.speed_mult)

        # Schnellstart nur mit Beweis, dass die neue Suche geladen ist (siehe _try_fast_sync).
        # Nur möglich, wenn bekannt ist, was vorher angezeigt wurde. Karten, die schon im alten
        # Raster zu sehen waren, beweisen nichts: Das Panel kann sie noch aus dem alten Raster zeigen.
        last_click = t0
        if stale_texts:
            fast, last_click = self._try_fast_sync(sct, automator, monitor, target_x, target_y,
                                                   stale_texts | self._previous_grid, clean_name, t0)
            if fast:
                return fast

        # Kein Beweis → alte, sichere Logik mit denselben Zeiten wie bisher:
        # Klick frühestens bei 0,60s, danach 0,20s warten, erst dann lesen.
        m = self.speed_mult
        if last_click - t0 < 0.60 * m:
            remaining = 0.60 * m - (time.perf_counter() - t0)
            if remaining > 0:
                time.sleep(remaining)
            automator.iron_grip_click(target_x, target_y)
            time.sleep(0.20 * m)
        else:
            since_click = time.perf_counter() - last_click
            if since_click < 0.20 * m:
                time.sleep(0.20 * m - since_click)
        self._last_frame_hash = ""
        retyped = False

        while retries < 15:
            raw_ocr, s_c = self._capture_and_ocr_slot(sct, monitor)

            is_match, match_type = self._check_match_with_overrule(clean_name, s_c)

            # FAST-PATH SHORTCUT
            if is_match and match_type == "EXACT":
                dlog(f"    [SYNC FAST-PATH] Sofortiger EXACT Match auf '{s_c}'. Beende Sync vorzeitig.\n")
                return s_c, raw_ocr, True, False

            dlog(f"    [SYNC READ] Retry {retries} -> Gelesen: '{s_c if s_c else '(LEER)'}'\n")

            if not s_c:
                empty_reads += 1
                if empty_reads >= 5:
                    dlog("      -> BLIND-TRUST: Multi-Channel OCR fehlgeschlagen. Tesseract ist blind.\n")
                    return BLIND_CARD, "(LEER)", False, False
            else:
                empty_reads = 0

            is_valid_state = False
            if s_c:
                if s_c != last_seen_slot_00 or is_match:
                    is_valid_state = True
                    if is_match:
                        if match_type == "EXACT": is_exact_match = True
                        if match_type == "FUZZY": is_fuzzy_match = True

            if is_valid_state:
                if s_c == current_text:
                    stable_ocr += 1
                else:
                    stable_ocr = 0
                    current_text = s_c

                if stable_ocr >= 1:
                    final_s_c = s_c
                    final_raw = raw_ocr
                    dlog(f"    [SYNC ERFOLG] Slot 00 stabilisiert nach {retries} Retries.\n")
                    break

            time.sleep(0.12 * self.speed_mult)
            retries += 1

            # Zeigt das Panel nach ~1,5 s immer noch die alte Karte, ist die Suche nicht im Spiel
            # angekommen (das Raster zeigt dann noch die Ergebnisse der vorigen Suche). Einmal neu
            # eintippen statt bis zum Timeout zu warten und das alte Raster abzusuchen.
            # Vorher Slot 0 noch einmal anklicken: Auf langsamen PCs lädt die Suche evtl. erst jetzt,
            # das Panel zeigt die neue Karte aber erst nach einem Klick.
            if retries == RETYPE_AFTER_READS and not retyped and s_c in stale_texts and not is_match:
                automator.iron_grip_click(target_x, target_y)
                time.sleep(0.15 * self.speed_mult)
                self._last_frame_hash = ""
                _, s_check = self._capture_and_ocr_slot(sct, monitor)
                if s_check and s_check not in stale_texts:
                    continue  # Suche ist doch da → normal weiterlesen
                retyped = True
                dlog(f"    [SUCHE NEU] Panel zeigt nach {time.perf_counter() - t0:.1f}s noch '{s_c}' "
                     f"→ Suche kam nicht an, tippe '{clean_name}' erneut.")
                self._report_trouble("Suche kam nicht im Spiel an")
                self._type_search_term(automator, clean_name)
                time.sleep(0.60 * self.speed_mult)
                automator.iron_grip_click(target_x, target_y)
                time.sleep(0.20 * self.speed_mult)
                self._last_frame_hash = ""
                retries = 0
                continue

            if retries == 8:
                automator.iron_grip_click(target_x, target_y)
                time.sleep(0.10 * self.speed_mult)

        if not final_s_c:
            final_raw, final_s_c = self._capture_and_ocr_slot(sct, monitor)

        return final_s_c, final_raw, is_exact_match, is_fuzzy_match

    def _read_slot(self, sct, automator, monitor: dict, x: int, y: int, prev_text: str) -> Tuple[str, str]:
        """
        Slot anklicken und das Detail-Panel lesen.
        Zeigt das Panel denselben Text wie beim vorigen Slot, wird einmal nachgeklickt:
          - bleibt der Text gleich → wirklich dieselbe Karte (andere Seltenheit) oder leerer Slot,
          - ändert er sich → Master Duel hat den ersten Klick verzögert verarbeitet (Spiel hängt,
            z.B. weil der PC ausgelastet ist). Das zählt als Tempo-Problem → ggf. automatisch langsamer.
        Returns: (raw_ocr, s_c).
        """
        automator.iron_grip_click(x, y)
        time.sleep(0.040 * self.speed_mult)
        raw_ocr, s_c = self._capture_and_ocr_slot(sct, monitor)
        if s_c and s_c == prev_text:
            time.sleep(0.10 * self.speed_mult)
            automator.iron_grip_click(x, y)
            time.sleep(0.08 * self.speed_mult)
            self._last_frame_hash = ""
            raw_retry, s_retry = self._capture_and_ocr_slot(sct, monitor)
            # Nur eine wirklich andere Karte zählt als Lag, nicht dieselbe Karte mit einem
            # anders gelesenen Buchstaben ('tearlamentskashtira' vs. 'ttearlamentskashtira')
            if s_retry and SequenceMatcher(None, s_retry, s_c).ratio() < GHOST_RATIO:
                dlog(f"    [LAG] Panel zeigte noch '{s_c}' – nach erneutem Klick '{s_retry}'. "
                     f"Master Duel reagiert verzögert.")
                self._lag_events += 1
                self._report_trouble("Master Duel reagiert verzögert auf Klicks")
                raw_ocr, s_c = raw_retry, s_retry
        self._grid_seen.add(s_c)
        return raw_ocr, s_c

    def _match_slot_text(self, clean_name: str, target_clean: str, s_c: str) -> Optional[str]:
        """Passt der gelesene Slot-Text zur gesuchten Karte? Returns: "EXACT", "FUZZY" oder None."""
        is_match, match_type = self._check_match_with_overrule(clean_name, s_c)
        if is_match:
            return match_type
        if s_c:
            number = number_card_overrule(target_clean, s_c)
            if number:
                dlog(f"        [OVERRULE] Number-Card Match (Nummer {number}, "
                     f"abgeschnittener Rest) für '{clean_name}'.")
                return "FUZZY"
        return None

    def _click_until_panel_changes(self, sct, automator, monitor, x: int, y: int,
                                   old_text: str) -> Tuple[str, str]:
        """Klickt den Slot (alle 0,15 s erneut), bis das Panel etwas anderes als old_text zeigt (max. 0,6 s)."""
        deadline = time.perf_counter() + 0.6 * self.speed_mult
        automator.iron_grip_click(x, y)
        last_click = time.perf_counter()
        while True:
            time.sleep(0.05 * self.speed_mult)
            self._last_frame_hash = ""
            raw_ocr, s_c = self._capture_and_ocr_slot(sct, monitor)
            now = time.perf_counter()
            if s_c != old_text or now >= deadline:
                self._grid_seen.add(s_c)
                return raw_ocr, s_c
            if now - last_click >= 0.15 * self.speed_mult:
                automator.iron_grip_click(x, y)
                last_click = now

    def _log_row_shift(self, before: List[str], after: List[str]) -> None:
        rows = self._detect_row_shift(before, after)
        dlog(f"    [SCROLL] Raster um {rows} Zeile(n) verschoben." if rows else
             "    [SCROLL] Verschiebung nicht eindeutig erkennbar (evtl. SCROLL_NOTCHES anpassen).")

    @staticmethod
    def _detect_row_shift(before: List[str], after: List[str]) -> Optional[int]:
        """
        Um wie viele Zeilen ist das Raster gescrollt? Vergleicht die gelesenen Texte beider Seiten
        (nur zur Diagnose im Log). Returns: Zeilen, oder None wenn nicht eindeutig.
        """
        for rows in range(1, len(before) // 6 + 1):
            shifted = before[rows * 6:]
            pairs = [(a, b) for a, b in zip(shifted, after) if a and b]
            if len(pairs) >= 6 and sum(a == b for a, b in pairs) >= 0.7 * len(pairs):
                return rows
        return None
