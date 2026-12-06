"""
IMPORT: SPEICHER-MODUS
Suchergebnisse, Plätze und Einfügen aus dem Speicher von Master Duel (nur lesend) statt per Texterkennung.
Mixin für DeckImporterCore (siehe import_engine.py).
"""

import time
import traceback
from typing import Optional, Tuple, List, Dict, Callable
from input_utils import submit_search
from utils import clean_text, search_text, sanitize_name
from card_db import CardMatch
from md_memory import PREMIUM_NAMES, ListScroll, MemoryUnavailable, SearchEntry
from debug_log import dlog
from window_style import INFO
from import_constants import (MAX_GRID_SLOTS, GRID_BOTTOM_LIMIT, MAX_MEMORY_NOTCHES, ABORTS, SCROLLBAR_X,
    SCROLLBAR_TOP, SCROLLBAR_LENGTH, DeckCard)


class MemoryMixin:
    # ── Speicher-Modus: Karten direkt anspringen statt Platz für Platz zu lesen ──
    def _memory_search_card(self, automator, card: DeckCard, successfully_added: List) -> Optional[bool]:
        """
        Eine Karte suchen, ihre Plätze in den Suchergebnissen aus dem Speicher lesen und direkt anklicken.
        Returns: True = eingefügt, None = hier nicht möglich → normaler Ablauf für diese Karte.
        """
        kid = self._deck_kids.get(card.cid)
        if kid is None:
            return None
        clean_name = sanitize_name(card.name)
        self.status_callback(f"-> {clean_name[:15]}", INFO)
        dlog(f"\n[SUCHE] '{clean_name}' (ID: {card.cid}, Konami-ID {kid}, Erwartet: {card.amount}x) – per Speicher")
        before = self._progress.get(card.cid, 0)
        try:
            entries = self._memory_search(automator, clean_name)
            if not entries and self._search_done:
                # Von Master Duel bestätigt: 0 Treffer → weder Texterkennung noch Nachlauf können etwas finden
                dlog("    [SPEICHER] 0 Suchergebnisse (von Master Duel bestätigt) → Karte nicht gefunden, "
                     "kein Texterkennungs-Versuch.")
                self._zero_hits[card.cid] = clean_name
                return False
            plan = self._memory_plan(automator, entries, card)
            if plan is None:
                return None
            return self._memory_insert_plan(automator, plan, card, successfully_added) or None
        except ABORTS:
            raise
        except (OSError, MemoryUnavailable) as e:
            self._memory_failed(e)
        except Exception as e:  # unerwarteter Fehler: nicht den ganzen Import abbrechen
            self._memory_error(e)
        # Schon (teilweise) eingefügt → nicht noch einmal normal suchen (Kopien zu viel), die Kontrolle prüft
        return True if self._progress.get(card.cid, 0) > before else None

    def _memory_batch(self, automator, prefix: str, successfully_added: List) -> set:
        """
        Sammelsuche: einmal nach dem Archetyp suchen und jede noch offene Deck-Karte aus den Ergebnissen direkt
        anklicken – auch Karten anderer Gruppen; weiter unten liegende werden hingescrollt (von oben nach unten).
        Returns: eingefügte Passcodes.
        """
        dlog(f"\n[BATCH] Sammelsuche '{prefix}' – per Speicher")
        self.status_callback(f"[BATCH] {prefix[:12]}...", "magenta")
        done = set()
        open_cards = [c for c in self._open_pool if c.cid not in self._progress]
        try:
            entries = self._memory_search(automator, prefix)
            visible = self._visible_slots(automator)
            self._memory_identify(automator, entries)
            positions = {c.cid: self._memory_position(entries, c.cid) for c in open_cards}
            positions = {cid: index for cid, index in positions.items() if index is not None}
            found = sorted((c for c in open_cards if c.cid in positions), key=lambda c: positions[c.cid])
            shown = [f"{sanitize_name(c.name)} (Platz {positions[c.cid]})" for c in found
                     if positions[c.cid] < visible]
            hidden = [f"{sanitize_name(c.name)} (Platz {positions[c.cid]})" for c in found
                      if positions[c.cid] >= visible]
            dlog(f"    [BATCH] Sichtbar ({len(shown)}): {', '.join(shown) or '-'}")
            if hidden:
                dlog(f"    [BATCH] Weiter unten (> Platz {visible - 1}, wird hingescrollt): {', '.join(hidden)}")
            for card in found:
                if card.cid in self._progress:
                    continue
                dlog(f"\n[BATCH] '{sanitize_name(card.name)}' (Konami-ID {self._deck_kids.get(card.cid)}, "
                     f"Erwartet: {card.amount}x)")
                self.status_callback(f"-> {sanitize_name(card.name)[:15]} [BATCH]", "magenta")
                plan = self._memory_plan(automator, entries, card)
                if plan and self._memory_insert_plan(automator, plan, card, successfully_added):
                    done.add(card.cid)
        except ABORTS:
            raise
        except (OSError, MemoryUnavailable) as e:
            self._memory_failed(e)
        except Exception as e:  # unerwarteter Fehler: Rest einzeln suchen
            self._memory_error(e)
        # Auch nach einem Fehler: schon (teilweise) eingefügte Karten nicht noch einmal suchen
        done.update(c.cid for c in open_cards if c.cid in self._progress)
        dlog(f"    [BATCH] Ergebnis: {len(done)} Karte(n) direkt eingefügt.")
        return done

    def _memory_search(self, automator, term: str) -> List[SearchEntry]:
        """Suchbegriff eintippen und die neuen Suchergebnisse (Anzeige-Reihenfolge) abwarten."""
        m = self.speed_mult
        t0 = time.perf_counter()
        before = self.memory.search_list_address()
        self._begin_search(automator, term)
        typed = time.perf_counter() - t0
        # Getippt ist noch nicht gesucht: Master Duel wendet die Suche erst beim Abschicken an → Enter
        submit_search()
        done, waited = self._memory_wait_results(before, 1.0 * m)
        how = "Enter"
        if not done:
            # Enter nicht angekommen: wie im normalen Ablauf mit einem Klick in die Kartenliste abschicken
            _, x, y = self._get_slot_geometry(0, automator)
            automator.iron_grip_click(x, y)
            done, more = self._memory_wait_results(before, 1.5 * m)
            how, waited = "Klick auf Platz 0", waited + more
        entries = self.memory.search_entries()
        self._search_done = done
        dlog(f"    [SPEICHER] Suche '{search_text(term)}': getippt in {typed:.2f}s, abgeschickt per {how}, "
             f"{len(entries)} Ergebnisse nach {waited:.2f}s" + ("" if done else " – Liste hat nicht gewechselt!"))
        return entries

    def _memory_wait_results(self, before: int, timeout: float) -> Tuple[bool, float]:
        """
        Warten, bis das Spiel die Ergebnisliste getauscht hat (neue Adresse) und die Kartenliste genauso viele
        Karten anzeigt. Returns: (fertig?, gewartete Sekunden).
        """
        from md_memory import wait_for
        t0 = time.perf_counter()
        state = wait_for(lambda: (self.memory.search_list_address(), self.memory.grid_count(),
                                  len(self.memory.search_results())),
                         lambda s: s[0] != before and s[1] == s[2], timeout=timeout, interval=0.02)
        return state[0] != before and state[1] == state[2], time.perf_counter() - t0

    def _kids_of(self, cid: str) -> List[int]:
        """Alle Konami-IDs einer Deck-Karte: die von YGOPRODeck und die nur in Master Duel bekannten Artworks."""
        kid = self._deck_kids.get(cid)
        return ([kid] if kid is not None else []) + self._card_aliases.get(cid, [])

    def _memory_position(self, entries: List[SearchEntry], cid: str) -> Optional[int]:
        """Erster Platz in den Suchergebnissen, an dem die Karte liegt (irgendein Artwork, irgendeine Ausführung)."""
        kids = set(self._kids_of(cid))
        return next((i for i, entry in enumerate(entries) if entry.kid in kids), None)

    def _memory_plan(self, automator, entries: List[SearchEntry],
                     card: DeckCard) -> Optional[List[Tuple[int, SearchEntry, int]]]:
        """
        Welche Plätze wie oft einfügen: [(Platz, Eintrag, Kopien)] – liegt einer weiter unten, wird beim Einfügen
        hingescrollt. Zuerst, was der Spieler besitzt – Alt-Arts vor dem Original, jeweils Royal vor Shiny vor
        normal –, je höchstens so oft wie vorhanden; was fehlt, kommt in normaler Ausführung dazu
        (möglichst Original-Artwork). Unbekannte Konami-IDs im sichtbaren Raster könnten Alt-Arts der Karte
        sein → werden erst benannt: alle, wenn die Karte sonst gar nicht in den Ergebnissen ist, sonst nur die,
        die der Spieler besitzt. None = nicht in den Ergebnissen → normaler Ablauf.
        """
        def candidates():
            kids = set(self._kids_of(card.cid))
            return [(i, entry) for i, entry in enumerate(entries) if entry.kid in kids]

        found = candidates()
        if self._memory_identify(automator, entries, owned_only=bool(found)):
            found = candidates()
        if not found:
            dlog(f"    [SPEICHER] Nicht in den {len(entries)} Suchergebnissen → normaler Ablauf.")
            return None
        original = self._deck_kids.get(card.cid)
        plan, remaining = [], card.amount
        for index, entry in sorted(found, key=lambda c: (c[1].kid == original, -c[1].premium, c[0])):
            take = min(max(entry.owned, 0), remaining)
            if take:
                plan.append([index, entry, take])
                remaining -= take
        if remaining:
            # Nicht (genug) im Besitz: normale Ausführung im Original-Artwork; gibt es das nicht, dasselbe
            # Artwork wie schon geplant, sonst das erste (nicht besessene Alt-Arts nur, wenn es nicht anders geht)
            normal = [c for c in found if c[1].premium == 1] or found
            planned = {p[0] for p in plan}
            index, entry = next((c for c in normal if c[1].kid == original),
                                next((c for c in normal if c[0] in planned), normal[0]))
            part = next((p for p in plan if p[0] == index), None)
            if part:
                part[2] += remaining
            else:
                plan.append([index, entry, remaining])
        if len(plan) > 1 or plan[0][1].premium != 1 or plan[0][1].kid != original:
            dlog("    [SPEICHER] Auswahl: " + ", ".join(
                f"{copies}x {PREMIUM_NAMES.get(entry.premium, entry.premium)}"
                f"{'' if entry.kid == original else ' Alt-Art'} (Platz {index}, {entry.owned} im Besitz)"
                for index, entry, copies in plan))
        return [tuple(p) for p in plan]

    def _memory_identify(self, automator, entries: List[SearchEntry], owned_only: bool = False) -> bool:
        """
        Unbekannte Konami-IDs im sichtbaren Raster (z.B. Artworks, die nur Master Duel kennt) anklicken und ihren
        Namen aus dem Detail-Panel lesen; gelernte bleiben gespeichert. `owned_only`: nur Karten, die der Spieler
        besitzt. Returns: ob dabei eine Karte zugeordnet wurde.
        """
        from md_memory import wait_for
        scroll = self._list_scroll()
        unknown = {}
        for i in self._memory_visible_range(automator, scroll, len(entries)):
            entry = entries[i]
            if (entry.kid and entry.kid not in self._kid_names and entry.kid not in self._unnamed
                    and (entry.owned > 0 or not owned_only)):
                unknown.setdefault(entry.kid, i)
        if not unknown:
            return False
        dlog(f"    [SPEICHER] {len(unknown)} unbekannte Konami-ID(s) im Raster (andere Artworks?) → anklicken und "
             f"Namen lesen: {', '.join(f'{kid} (Platz {i})' for kid, i in unknown.items())}")
        learned = False
        for kid, index in unknown.items():
            x, y = self._memory_point(automator, index, scroll)
            automator.iron_grip_click(x, y)
            if wait_for(self.memory.shown_card, lambda v: v == kid, timeout=1.0 * self.speed_mult) != kid:
                dlog(f"    [SPEICHER] Platz {index}: Anzeige wechselt nicht zu {kid} → übersprungen.")
                continue
            learned = self._learn_kid(kid) is not None or learned
        return learned

    def _learn_kid(self, kid: int) -> Optional[str]:
        """
        Konami-ID der angezeigten Karte, die keiner bekannten Karte zugeordnet ist, über den angezeigten Namen
        zuordnen (Master Duel hat eigene Artworks, z.B. 3 Polymerization). Returns: Passcode oder None.
        """
        try:
            name = self.memory.shown_name()
        except Exception as e:
            dlog(f"    [SPEICHER] Name zu Konami-ID {kid} nicht lesbar ({e}).")
            name = ""
        if not name:
            self._unnamed.add(kid)
            return None
        self._kid_names[kid] = name
        cid = self._name_passcodes.get(clean_text(name))
        if cid is None:
            self._unnamed.add(kid)
            dlog(f"    [SPEICHER] Konami-ID {kid} ist '{name}' – keiner bekannten Karte zuzuordnen.")
            return None
        self._kid_passcodes[kid] = cid
        if cid in self._deck_kids and kid not in self._kids_of(cid):
            self._card_aliases.setdefault(cid, []).append(kid)
        if self._stats_db is not None:
            try:
                self._stats_db.learn_konami_alias(kid, cid)
            except Exception as e:
                dlog(f"    [SPEICHER] Artwork nicht gespeichert ({e}).")
        dlog(f"    [SPEICHER] Konami-ID {kid} ist '{name}' (anderes Artwork, Passcode {cid}) – gemerkt.")
        return cid

    def _memory_insert_plan(self, automator, plan: List[Tuple[int, SearchEntry, int]], card: DeckCard,
                            successfully_added: List) -> bool:
        """Alle geplanten Plätze einfügen. Returns: ob mindestens einer geklappt hat."""
        inserted = False
        for index, entry, copies in plan:
            inserted = self._memory_insert_at(automator, index, entry, copies, card, successfully_added) or inserted
        return inserted

    def _memory_insert_at(self, automator, index: int, entry: SearchEntry, copies: int, card: DeckCard,
                          successfully_added: List) -> bool:
        """Platz anklicken, per ID bestätigen, einfügen und per Speicher prüfen, ob alle Kopien angekommen sind."""
        from md_memory import wait_for
        m = self.speed_mult
        kid, wanted = entry.kid, (entry.kid, entry.premium)
        clean_name = sanitize_name(card.name)
        for attempt in range(2):
            point = self._memory_scroll_to(automator, index)
            if point is None:
                dlog("    [SPEICHER] → normaler Ablauf.")
                return False
            x, y = point
            t0 = time.perf_counter()
            automator.iron_grip_click(x, y)
            shown = wait_for(lambda: (self.memory.shown_card(), self.memory.shown_premium()),
                             lambda v: v == wanted, timeout=1.0 * m)
            if shown == wanted:
                dlog(f"    [SPEICHER] Platz {index:02d} angeklickt, Anzeige bestätigt nach "
                     f"{time.perf_counter() - t0:.2f}s.")
                break
            dlog(f"    [SPEICHER] Platz {index} zeigt {self._kid_names.get(shown[0], shown[0])} "
                 f"({PREMIUM_NAMES.get(shown[1], shown[1])}) statt der Karte.")
            # Kartenliste war evtl. noch nicht aktualisiert → Position neu lesen und noch einmal klicken
            index = self._memory_entry_index(self.memory.search_entries(), entry)
            if attempt or index is None:
                dlog("    [SPEICHER] → normaler Ablauf.")
                return False
        in_deck = self._memory_deck_count(kid)
        t0 = time.perf_counter()
        # Kein erneutes Anklicken und keine feste Pause wie im normalen Ablauf: Die Karte ist gerade angeklickt
        # und bestätigt, und ob sie angekommen ist, steht im Deck (Speicher) – weiter, sobald sie dort ist.
        stalled = self._add_card(automator, x, y, copies, clean_name)
        self._mark_done(card.cid, self._progress.get(card.cid, 0) + copies)
        successfully_added.append({"expected_clean": clean_text(clean_name), "expected_raw": clean_name,
                                   "actual_ocr": clean_name, "amount": copies, "is_fallback": False,
                                   "stall_suspect": stalled})
        target = in_deck + copies
        now = wait_for(lambda: self._memory_deck_count(kid), lambda n: n >= target, timeout=1.5 * m)
        dlog(f"    [SPEICHER] Eingefügt: {now - in_deck}/{copies} im Deck nach {time.perf_counter() - t0:.2f}s.")
        if now < target:
            if self.memory.shown_card() != kid:  # nie blind nachklicken: es könnte eine andere Karte sein
                dlog(f"    [SPEICHER] Nur {now - in_deck} von {copies} angekommen, Anzeige zeigt eine andere "
                     f"Karte → nicht nachklicken (Kontrolle am Ende prüft).")
                successfully_added[-1]["stall_suspect"] = True
                return True
            dlog(f"    [SPEICHER] Nur {now - in_deck} von {copies} angekommen → {target - now}x nachklicken.")
            automator.add_card_to_deck(x, y, target - now)
            now = wait_for(lambda: self._memory_deck_count(kid), lambda n: n >= target, timeout=1.5 * m)
            successfully_added[-1]["stall_suspect"] = now < target
        return True

    @staticmethod
    def _memory_entry_index(entries: List[SearchEntry], entry: SearchEntry) -> Optional[int]:
        """Platz dieser Karte in dieser Ausführung in den Suchergebnissen."""
        wanted = (entry.kid, entry.premium)
        return next((i for i, e in enumerate(entries) if (e.kid, e.premium) == wanted), None)

    # ── Scrollen im Speicher-Modus: Scroll-Stand aus dem Speicher → Bildschirmposition jeder Karte ──
    def _list_scroll(self) -> ListScroll:
        """
        Scroll-Stand der Kartenliste, auf die Liste begrenzt: Nach einer neuen Suche mit weniger Ergebnissen kann
        noch der alte Stand drinstehen (echter Fall: 315 bei 1 Ergebnis, Liste gar nicht scrollbar).
        """
        scroll = self.memory.list_scroll()
        return scroll._replace(position=min(max(scroll.position, 0.0), scroll.maximum))

    def _memory_point(self, automator, index: int, scroll: Optional[ListScroll] = None) -> Optional[Tuple[int, int]]:
        """
        Bildschirmposition von Platz `index` beim aktuellen Scroll-Stand; None = gerade nicht (gut) sichtbar.
        Reihenabstand: kalibrierter Abstand in Pixeln ↔ Reihenhöhe der Liste in Einheiten des Spiels.
        """
        scroll = scroll or self._list_scroll()
        row, col = divmod(index, scroll.columns)
        pitch = self.config.get("OFFSET_Y", 140) * automator.scale_y
        first_x, first_y = self.config["FIRST_CARD"]
        x = first_x + int(col * self.config.get("OFFSET_X", 88) * automator.scale_x)
        y = first_y + round((row * scroll.row_height - scroll.position) / scroll.row_height * pitch)
        bottom = getattr(automator, "origin", (0, 0))[1] + 1080 * automator.scale_y * GRID_BOTTOM_LIMIT
        if y < first_y - 0.25 * pitch or y > bottom:  # oben angeschnitten bzw. unter dem Raster
            return None
        return x, y

    def _memory_visible_range(self, automator, scroll: ListScroll, count: int) -> range:
        """Plätze, die beim Scroll-Stand `scroll` zu sehen sind."""
        top = int(scroll.position // scroll.row_height)
        first = next((row for row in range(max(0, top - 1), top + 3)
                      if self._memory_point(automator, row * scroll.columns, scroll)), None)
        if first is None:
            return range(0)
        last = first
        while self._memory_point(automator, (last + 1) * scroll.columns, scroll):
            last += 1
        return range(first * scroll.columns, min(count, (last + 1) * scroll.columns))

    def _memory_scroll_to(self, automator, index: int) -> Optional[Tuple[int, int]]:
        """
        Platz `index` ins Bild holen, so dass seine Reihe die zweite sichtbare wird: weiter weg erst per Klick auf
        die Scroll-Leiste (springt sofort), den Rest mit Mausrad-Rasten; nach jedem Schritt den echten
        Scroll-Stand lesen und nachjustieren. Returns: Bildschirmposition.
        """
        scroll = self._list_scroll()
        point = self._memory_point(automator, index, scroll)
        if point is not None:
            return point
        row = index // scroll.columns
        goal = min(max(0.0, (row - 1) * scroll.row_height), scroll.maximum)
        t0, total, jumps = time.perf_counter(), 0, 0
        if self._scrollbar_ok is not False:
            scroll, jumps = self._memory_scrollbar_jump(
                automator, scroll, goal, lambda s: self._memory_point(automator, index, s) is not None)
        for _ in range(3):
            point = self._memory_point(automator, index, scroll)
            if point is not None:
                dlog(f"    [SPEICHER] Platz {index} (Reihe {row}) hingescrollt: {jumps} Klick(s) auf die Scroll-Leiste,"
                     f" {total:+d} Raste(n), Position {scroll.position:.0f} nach {time.perf_counter() - t0:.2f}s.")
                return point
            notches = round((goal - scroll.position) / scroll.wheel_step)
            if notches == 0 or abs(total) + abs(notches) > MAX_MEMORY_NOTCHES:
                break
            # Maus über die Kartenliste (Mitte des Rasters), dann scrollen: Rad nach unten = negativ
            _, ax, ay = self._get_slot_geometry(14, automator)
            automator.scroll(ax, ay, -notches)
            total += notches
            start = scroll.position
            scroll = self._memory_wait_scroll(start, min(max(0.0, start + notches * scroll.wheel_step),
                                                         scroll.maximum))
        point = self._memory_point(automator, index, scroll)
        if point is not None:
            return point
        dlog(f"    [SPEICHER] Platz {index} (Reihe {row}) nicht ins Bild zu holen (Position {scroll.position:.0f}, "
             f"Ziel {goal:.0f}, {jumps} Klick(s) auf die Leiste, {total:+d} Raste(n)).")
        return None

    def _memory_scrollbar_jump(self, automator, scroll: ListScroll, goal: float,
                               visible: Callable[[ListScroll], bool]) -> Tuple[ListScroll, int]:
        """
        Auf die Scroll-Leiste klicken, wo der Griff für `goal` sitzen würde – Master Duel springt sofort dorthin
        (ohne Gleiten, mit der Griffmitte an die Klickstelle). Griff = Sichtbereich / Listenlänge der Leiste.
        Läge der Klick auf dem Griff selbst (bewegt nichts, kurze Strecke), knapp daneben klicken – aber nur,
        wenn die Karte danach sichtbar ist (`visible`). Danach den echten Stand lesen und einmal nachklicken.
        Bewegt sich beim ersten Klick nichts, wird ab dann nur noch das Mausrad benutzt.
        Returns: (Scroll-Stand, Anzahl Klicks).
        """
        if scroll.maximum <= 0:
            return scroll, 0  # Liste passt ganz ins Bild: keine Leiste
        pitch = self.config.get("OFFSET_Y", 140) * automator.scale_y
        first_x, first_y = self.config["FIRST_CARD"]
        x = first_x + round(SCROLLBAR_X * self.config.get("OFFSET_X", 88) * automator.scale_x)
        top = first_y + SCROLLBAR_TOP * pitch
        length = SCROLLBAR_LENGTH * pitch
        handle = length * scroll.view_height / (scroll.maximum + scroll.view_height)

        def handle_top(position: float) -> float:
            return top + position / scroll.maximum * (length - handle)

        def landing(click_y: float) -> float:
            """Scroll-Stand, wenn die Griffmitte an click_y springt."""
            return min(max(0.0, (click_y - top - handle / 2) / (length - handle) * scroll.maximum), scroll.maximum)

        y = handle_top(goal) + handle / 2
        clicks = 0
        for attempt in range(2):
            y = min(max(y, top + 2), top + length - 2)
            grip = handle_top(scroll.position)
            if grip <= y <= grip + handle:
                # Klick träfe den Griff selbst (bewegt nichts): knapp daneben, falls die Karte dann sichtbar ist
                y = grip + handle + 2 if goal > scroll.position else grip - 2
                if not (top < y < top + length and visible(scroll._replace(position=landing(y)))):
                    break  # → Rest per Mausrad
            start = scroll.position
            automator.iron_grip_click(x, round(y))
            clicks += 1
            scroll = self._memory_wait_scroll(start, goal)
            if abs(scroll.position - start) < 1:
                if self._scrollbar_ok is None:
                    self._scrollbar_ok = False
                    dlog(f"    [SPEICHER] Klick auf die Scroll-Leiste ({x}, {round(y)}) hat nichts bewegt → ab jetzt "
                         f"nur Mausrad.")
                break
            self._scrollbar_ok = True
            if visible(scroll):
                break
            y += (goal - scroll.position) / scroll.maximum * (length - handle)  # Abweichung in Pixel der Leiste
        return scroll, clicks

    def _memory_wait_scroll(self, start: float, expected: float) -> ListScroll:
        """
        Warten, bis die Kartenliste nach dem Scrollen da ist: Das Spiel gleitet zur Zielposition und wird dabei
        immer langsamer – fast am Ziel (`expected`, ≈ 3 Pixel) reicht zum Klicken. Sonst warten, bis sie steht;
        steht sie noch auf `start`, erst kurz abwarten, ob sie losgleitet (sonst würde zu früh nachjustiert).
        """
        m = self.speed_mult
        t0 = time.perf_counter()
        last = self._list_scroll()
        while time.perf_counter() - t0 < 3.0 * m:
            if abs(last.position - expected) < 3.0:
                return last
            time.sleep(0.03)
            current = self._list_scroll()
            moved = abs(current.position - start) >= 0.5
            if abs(current.position - last.position) < 0.5 and (moved or time.perf_counter() - t0 > 0.3 * m):
                return current
            last = current
        return last

    def _memory_error(self, error: Exception) -> None:
        """Unerwarteter Fehler im Speicher-Modus: protokollieren, diese Karte(n) im normalen Ablauf."""
        dlog(f"    [SPEICHER] Fehler: {error!r} → normaler Ablauf.\n{traceback.format_exc()}")

    def _memory_failed(self, error: Exception) -> None:
        dlog(f"    [SPEICHER] Ausgefallen ({error}) → weiter mit Texterkennung.")
        self.notes.append(f"Speicher-Modus während des Imports ausgefallen ({error}) – Rest per Texterkennung.")
        self.memory, self.memory_fallback = None, True
        self.apply_saved_speed()

    def _memory_deck_count(self, kid: int) -> int:
        main, extra = self.memory.deck()
        return main.count(kid) + extra.count(kid)

    def _visible_slots(self, automator) -> int:
        """So viele Plätze der Kartenliste sind ohne Scrollen sichtbar."""
        max_y = getattr(automator, "origin", (0, 0))[1] + 1080 * automator.scale_y * GRID_BOTTOM_LIMIT
        return sum(1 for s in range(MAX_GRID_SLOTS) if self._get_slot_geometry(s, automator)[2] <= max_y)

    def _setup_memory(self, cards_ready: List[DeckCard], id_to_name_map: Dict[str, str]) -> None:
        """Speicher-Modus vorbereiten. Klappt etwas nicht, läuft der Import normal mit Texterkennung."""
        self.status_callback("Speicher-Modus: lese Master Duel...", INFO)
        try:
            from card_stats import CardStatsDB
            import md_memory
            db = CardStatsDB()
            kids = db.konami_ids(c.cid for c in cards_ready)
            missing = [c.name for c in cards_ready if c.cid not in kids]
            if missing:
                raise RuntimeError(f"keine Konami-ID für {', '.join(missing[:3])}")
            names = db.konami_names()
            # Deck-Karten unter demselben Namen wie bei der Suche (Spielsprache), sonst englisch
            names.update({kids[cid]: name for cid, name in id_to_name_map.items() if cid in kids})
            passcodes = db.konami_passcodes()
            passcodes.update({kid: cid for cid, kid in kids.items()})
            aliases: Dict[str, List[int]] = {}
            for kid, cid in passcodes.items():  # früher gelernte Artworks der Deck-Karten
                if cid in kids and kid != kids[cid]:
                    aliases.setdefault(cid, []).append(kid)
                    names[kid] = names.get(kids[cid], names.get(kid, ""))
            self._name_passcodes = {clean_text(name): passcodes[kid] for kid, name in names.items()
                                    if kid in passcodes and name}
            self._name_passcodes.update({clean_text(names[kid]): cid for cid, kid in kids.items() if kid in names})
            t0 = time.perf_counter()
            memory = md_memory.shared()  # meist schon beim Start des Overlays im Hintergrund aufgebaut
            memory.find_editor()
            self.memory, self._kid_names, self._kid_passcodes, self._deck_kids = memory, names, passcodes, kids
            self._card_aliases, self._stats_db = aliases, db
            self.card_types = {}  # Einfügen wird über den Speicher geprüft, nicht über die Kartenzahl (Texterkennung)
            dlog(f"[SPEICHER] Aktiv: Deck-Editor gefunden ({time.perf_counter() - t0:.2f}s). Karten werden per "
                 f"ID aus dem Speicher gelesen statt per Texterkennung.")
        except Exception as e:
            dlog(f"[SPEICHER] Nicht möglich ({e}) → Import mit Texterkennung.")
            self.notes.append(f"Speicher-Modus nicht möglich ({e}) – der Import lief mit Texterkennung.")
            self.memory_fallback = True
            self.apply_saved_speed()

    def _memory_deck(self) -> Optional[Tuple[List[int], List[int]]]:
        """(Main, Extra) als Konami-IDs aus dem Speicher; None = Speicher-Modus nicht (mehr) verfügbar."""
        if self.memory is None:
            return None
        try:
            return self.memory.deck()
        except Exception as e:
            dlog(f"[SPEICHER] Deck nicht lesbar ({e}) → Kontrolle per Texterkennung.")
            self.memory, self.memory_fallback = None, True
            self.apply_saved_speed()
            return None

    def _memory_cards(self, deck: Tuple[List[int], List[int]]) -> list:
        """Deck aus dem Speicher als ExportedCard-Liste (Reihenfolge wie in der Anzeige), ohne Klicks."""
        from deck_export import ExportedCard
        cards = []
        for zone, ids in zip(("Main", "Extra"), deck):
            for slot, kid in enumerate(ids, start=1):
                name = self._kid_names.get(kid, f"Karte {kid}")
                cid = self._kid_passcodes.get(kid)
                note = "" if cid else f"Konami-ID {kid} unbekannt"
                cards.append(ExportedCard(zone, slot, name, CardMatch(cid, name, cid is not None, note)))
                dlog(f"    [SPEICHER] {zone} #{slot:02d} → {name} ({kid})")
        return cards

    def _read_memory_slot(self) -> Optional[Tuple[str, str]]:
        """Angezeigte Karte aus dem Speicher als (Name, clean_text). None = Speicher-Modus fällt aus."""
        try:
            kid = self.memory.shown_card()
        except Exception as e:  # z.B. Editor geschlossen, Spiel beendet
            dlog(f"[SPEICHER] Lesen fehlgeschlagen ({e}) → weiter mit Texterkennung.")
            self.notes.append(f"Speicher-Modus während des Imports ausgefallen ({e}) – Rest per Texterkennung.")
            self.memory, self.memory_fallback = None, True
            self.apply_saved_speed()
            return None
        if kid and kid not in self._kid_names and kid not in self._unnamed:
            self._learn_kid(kid)
        name = sanitize_name(self._kid_names.get(kid, f"Karte {kid}" if kid else ""))
        s_c = clean_text(name)
        self._last_frame_hash, self._last_raw_ocr, self._last_clean_ocr = f"mem:{kid}", name, s_c
        return name, s_c
