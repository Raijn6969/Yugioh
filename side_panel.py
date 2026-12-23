"""
Side-Profile (Symbolleiste im Deck-Fenster): Karten für ein Match tauschen, z.B. als Zweiter Handtraps raus und
Board-Breaker rein. Oben die Profile des angezeigten Decks mit "Tauschen" bzw. "Zurück", darunter ein neues Profil:
unter "Raus" Karten aus dem Deck anklicken, unter "Rein" Karten suchen (oder einen Vorschlag) anklicken. Rechtsklick
nimmt eine Kopie wieder weg. Die Leiste unten zeigt den Tausch und speichert ihn. Getauscht wird im Deck-Editor wie
bei einem kleinen Import (side_profiles).
"""

import tkinter as tk
from typing import Callable, Dict, List, Optional

import card_images
import side_profiles
from card_grid import CardGrid
from card_stats import SideProfile
from dark_dialog import ask_choice
from debug_log import dlog_changed
from rounded_button import RoundedButton, icon_button, shared_body
from starter_rules import EXTRA_FRAMES
from ui_parts import EDGE_PAD, Field, ScrollFrame, Strip, add_tip, divider
from window_style import (BAD, BG, GOOD, INK, MUTED, RADIUS, RAIL, SIZE_SMALL, SIZE_TEXT, TEXT, WARN,
                          font)

DEFAULT_NAME = "Zweiter"
SEARCH_RESULTS = 20
MAIN_MIN, MAIN_MAX, EXTRA_MAX = 40, 60, 15
COLUMNS = 10
CARD_SIZE = (42, 61)
SWAP_SIZE = (30, 44)    # Leiste unten
DELETE, SEARCH = "\uE74D", "\uE721"
# Vorschläge unter "Rein", solange nicht gesucht wird: übliche Side-Karten gegen aufgebaute Boards und Combos
SUGGESTIONS = ("Lightning Storm", "Harpie's Feather Duster", "Raigeki", "Dark Hole", "Evenly Matched",
               "Dark Ruler No More", "Forbidden Droplet", "Triple Tactics Talent", "Droll & Lock Bird",
               "Nibiru, the Primal Being", "Ghost Ogre & Snow Rabbit", "Ghost Belle & Haunted Mansion",
               "Effect Veiler", "Infinite Impermanence", "D.D. Crow", "Artifact Lancea", "Dimension Shifter",
               "Cosmic Cyclone", "Red Reboot", "There Can Be Only One")


class SidePanel:
    def __init__(self, master: tk.Misc, db, deck_name: str, deck: Dict[str, int], zones: Dict[str, str],
                 names: Dict[str, str], on_swap: Callable[[List[str], str], None], on_close: Callable[[], None],
                 unknown: int = 0, memory: bool = True, image_folder: str = card_images.FOLDER):
        self.master = master
        self.db = db
        self.deck_name = deck_name
        self.deck = dict(deck)            # {Passcode: Kopien} des angezeigten Decks (Main + Extra)
        self.zones = dict(zones)          # {Passcode: "Main"/"Extra"}
        self.names = dict(names)          # {Passcode: Name}
        self.on_swap = on_swap            # (Ziel-Deck, Name des Tauschs)
        self.on_close = on_close
        self.unknown = unknown            # nicht erkannte Karten im Deck → kein Tausch möglich
        self.memory = memory              # Lesemethode "Speicher" (sonst Texterkennung: Tausch weniger sicher)
        self.closed = False
        self.cards_out: Dict[str, int] = {}
        self.cards_in: Dict[str, int] = {}
        self.s = s = max(1.0, master.winfo_screenheight() / 1080.0)
        self.font_bold = font(SIZE_TEXT, s, bold=True)
        self.font_small = font(SIZE_SMALL, s)
        self.photos, self.swap_photos = (
            card_images.PhotoCache(master, (int(w * s), int(h * s)), image_folder) for w, h in (CARD_SIZE, SWAP_SIZE))
        self._shown_in: List[str] = []    # Passcodes unter "Rein", wie sie im Raster stehen

        self.win = tk.Frame(master, bg=BG)  # Ansicht im Deck-Fenster (extras_panel packt sie)
        self.note = tk.StringVar(master=self.win, value="Karten für ein Match tauschen")
        self.loader = card_images.PictureLoader(self.win, [self.photos, self.swap_photos], self._pictures_ready)
        self._build()
        self.refresh()

    # ── Aufbau ──
    def _build(self) -> None:
        s = self.s
        edge = (0, int(EDGE_PAD * s))
        self.info_label = tk.Label(self.win, text="", fg=MUTED, bg=BG, font=self.font_small, anchor="w",
                                   justify=tk.LEFT, wraplength=int(450 * s), padx=0, bd=0)
        self.info_label.pack(fill=tk.X, padx=edge)
        # Leiste unten: der Tausch, Name und Speichern
        self.strip = Strip(self.win, s, height=126)
        self.strip.pack(side=tk.BOTTOM, fill=tk.X, padx=edge, pady=(int(8 * s), 0))
        box = self.strip.content(slide=False)
        self.feedback = tk.Label(box, text="", fg=MUTED, bg=RAIL, font=self.font_small, anchor="ne",
                                 justify=tk.RIGHT, wraplength=int(190 * s), padx=0, bd=0)
        row = tk.Frame(box, bg=RAIL)
        row.pack(side=tk.BOTTOM, fill=tk.X)
        self.save_btn = RoundedButton(row, text="Profil speichern", command=self.save, role="primary",
                                      font=self.font_bold, padx=int(12 * s), pady=int(4 * s))
        self.save_btn.pack(side=tk.RIGHT)
        self.clear_btn = RoundedButton(row, text="Leeren", command=self.clear, role="neutral", font=self.font_bold,
                                       padx=int(12 * s), pady=int(4 * s))
        self.clear_btn.pack(side=tk.RIGHT, padx=int(8 * s))
        tk.Label(row, text="Name", fg=MUTED, bg=RAIL, font=self.font_small, padx=0, bd=0).pack(side=tk.LEFT,
                                                                                        padx=(0, int(6 * s)))
        self.name_var = tk.StringVar(master=self.win, value=DEFAULT_NAME)
        Field(row, self.name_var, "z. B. Zweiter", s, bg=BG).pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.feedback.pack(side=tk.RIGHT, fill=tk.Y)
        self.swap_canvas = tk.Canvas(box, bg=RAIL, highlightthickness=0, bd=0, width=1, height=1)
        self.swap_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.swap_canvas.bind("<Configure>", lambda e: self._draw_swap())

        area = ScrollFrame(self.win, s)
        area.pack(fill=tk.BOTH, expand=True)
        body = area.inner
        self.profiles_frame = tk.Frame(body, bg=BG)
        self.profiles_frame.pack(fill=tk.X)
        self.out_grid = CardGrid(body, self.photos, s, COLUMNS, scrollable=False)
        head = tk.Frame(body, bg=BG)
        head.pack(fill=tk.X, pady=(int(8 * s), int(6 * s)))
        tk.Label(head, text="Rein", fg=TEXT, bg=BG, font=self.font_bold, padx=0, bd=0).pack(side=tk.LEFT)
        tk.Label(head, text=f"Karte suchen und anklicken, höchstens {side_profiles.MAX_COPIES} Kopien", fg=MUTED,
                 bg=BG, font=self.font_small).pack(side=tk.LEFT, padx=(int(5 * s), 0))
        self.search_var = tk.StringVar(master=self.win)
        Field(body, self.search_var, "Kartenname", s, SEARCH).pack(fill=tk.X, pady=(0, int(6 * s)))
        self.search_var.trace_add("write", lambda *a: self._show_results())
        self.in_grid = CardGrid(body, self.photos, s, COLUMNS, scrollable=False)

    def _pictures_ready(self) -> None:
        self.out_grid.finish()
        self.in_grid.finish()
        self._draw_swap()

    # ── Inhalt ──
    def refresh(self) -> None:
        if self.closed:
            return
        if self.unknown:
            self.info_label.config(text=f"{self.unknown} Karte(n) im Deck nicht erkannt – erst „Neu scannen“, dann "
                                        f"lässt sich tauschen.", fg=WARN)
        elif not self.memory:
            self.info_label.config(text="Tipp: Mit „Speicher lesen“ (Optionen) tauscht die Kontrolle am Ende "
                                        "zuverlässiger.", fg=WARN)
        else:
            self.info_label.config(text="„Tauschen“ ändert das Deck wie ein kleiner Import, „Zurück“ macht es "
                                        "rückgängig.", fg=MUTED)
        self._show_profiles()
        self._show_out()
        self._show_results()
        self._check()

    def _profiles(self) -> List[SideProfile]:
        """Profile dieses Decks und jedes, das gerade auf dieses Deck angewendet ist (ein Tausch kann den
        Decknamen ändern, z.B. viele Karten eines anderen Archetyps – „Zurück“ muss trotzdem erreichbar sein)."""
        try:
            return [p for p in self.db.side_profiles(None)
                    if p.deck_name == self.deck_name or side_profiles.is_active(self.deck, p)]
        except Exception:  # Datenbank gerade gesperrt
            return []

    def _show_profiles(self) -> None:
        s = self.s
        for child in self.profiles_frame.winfo_children():
            child.destroy()
        profiles = self._profiles()
        self._learn_names([cid for p in profiles for cid in (*p.cards_out, *p.cards_in)])
        for profile in profiles:
            active = side_profiles.is_active(self.deck, profile)
            row = tk.Frame(self.profiles_frame, bg=BG)
            row.pack(fill=tk.X, pady=int(6 * s))
            small = dict(font=self.font_bold, padx=int(11 * s), pady=int(4 * s))
            delete = icon_button(row, DELETE, lambda p=profile: self.delete(p), s, role="danger")
            delete.pack(side=tk.RIGHT, padx=(int(8 * s), 0))
            add_tip(delete, "Profil löschen", s)
            ready = not self.unknown
            if ready and side_profiles.can_revert(self.deck, profile):
                RoundedButton(row, text="Zurück", role="neutral", command=lambda p=profile: self.revert(p),
                              **small).pack(side=tk.RIGHT, padx=(int(8 * s), 0))
            if ready and side_profiles.can_apply(self.deck, profile):
                RoundedButton(row, text="Tauschen", role="neutral", command=lambda p=profile: self.apply(p),
                              **small).pack(side=tk.RIGHT)
            text = tk.Frame(row, bg=BG)
            text.pack(side=tk.LEFT, fill=tk.X, expand=True)
            title = profile.name + (" ist angewendet" if active else "")
            tk.Label(text, text=title, fg=TEXT, bg=BG, font=self.font_bold, anchor="w", padx=0, bd=0).pack(fill=tk.X)
            for sign, cards, color in (("−", profile.cards_out, BAD), ("+", profile.cards_in, GOOD)):
                if cards:
                    tk.Label(text, text=f"{sign} {side_profiles.describe(cards, self.names)}", fg=color, bg=BG,
                             font=self.font_small, anchor="w", justify=tk.LEFT, padx=0,
                             wraplength=int(260 * s)).pack(fill=tk.X)
            divider(self.profiles_frame).pack(fill=tk.X)

    def _ordered_deck(self) -> List[str]:
        return sorted(self.deck, key=lambda cid: (self.zones.get(cid) == "Extra", self.names.get(cid, cid)))

    def _show_out(self) -> None:
        self.out_grid.clear()
        self.out_grid.section("Raus", "Klick nimmt eine Kopie heraus, Rechtsklick legt sie zurück")
        self._out_order = self._ordered_deck()
        for cid in self._out_order:
            self.out_grid.card(self.names.get(cid, cid), cid, **self._out_parts(cid),
                               on_click=lambda c=cid: self.take_out(c),
                               on_right_click=lambda c=cid: self.take_out(c, -1))
        self.loader.want(self._out_order)
        self.out_grid.finish()

    def _out_parts(self, cid: str) -> dict:
        """Unter der Karte: rotes Schild "−2", sonst die Zahl der Kopien."""
        chosen = self.cards_out.get(cid, 0)
        return {"badge": (f"−{chosen}", BAD) if chosen else None, "left": "" if chosen else f"{self.deck[cid]}×"}

    def _in_parts(self, cid: str) -> dict:
        chosen = self.cards_in.get(cid, 0)
        return {"badge": (f"+{chosen}", GOOD) if chosen else None}

    def _suggestions(self) -> List[str]:
        """Übliche Side-Karten, die nicht schon dreimal im Deck sind."""
        try:
            found = self.db.ids_by_name(SUGGESTIONS)
        except Exception:  # Datenbank gerade gesperrt
            return []
        result = []
        for name in SUGGESTIONS:
            ids = found.get(name)
            if ids:
                cid = min(ids, key=lambda c: (len(c), c))  # das Original
                self.names.setdefault(cid, name)
                if self.deck.get(cid, 0) < side_profiles.MAX_COPIES:
                    result.append(cid)
        return result

    def _show_results(self) -> None:
        """Raster unter "Rein": schon gewählte Karten, dann die Treffer der Suche bzw. Vorschläge."""
        if self.closed:
            return
        text = self.search_var.get().strip()
        searching = len(text) >= 2
        try:
            found = self.db.search_cards(text, SEARCH_RESULTS) if searching else []
        except Exception:
            found = []
        for cid, name in found:
            self.names.setdefault(cid, name)
        cards = [cid for cid, _ in found] if searching else self._suggestions()
        self._shown_in = list(dict.fromkeys([*self.cards_in, *cards]))
        self.in_grid.clear()
        for cid in self._shown_in:
            self.in_grid.card(self.names.get(cid, cid), cid, **self._in_parts(cid),
                              on_click=lambda c=cid: self.put_in(c), on_right_click=lambda c=cid: self.put_in(c, -1))
        if searching and not found:
            self.in_grid.message("Keine Karte gefunden", MUTED)
        self.loader.want(self._shown_in)
        self.in_grid.finish()

    def _draw_swap(self) -> None:
        """Leiste unten: was rausgeht → was reinkommt."""
        c, s = self.swap_canvas, self.s
        c.delete("all")
        w, h = self.swap_photos.size
        if not self.cards_out and not self.cards_in:
            c.create_text(0, int(8 * s), text="Noch nichts gewählt. Oben Karten anklicken.", fill=MUTED,
                          font=self.font_small, anchor="nw")
            return
        self._images = []
        x, gap, tag = 0, int(5 * s), int(15 * s)
        room = (c.winfo_width() - int(26 * s)) // (2 * (w + gap))  # so viele Karten je Seite
        for cards, sign, color in ((self.cards_out, "−", BAD), (self.cards_in, "+", GOOD)):
            if color == GOOD:
                c.create_text(x + int(10 * s), h // 2, text="→", fill=MUTED, font=font(SIZE_TEXT, s, bold=True))
                x += int(26 * s)
            for cid, count in list(cards.items())[:max(1, room)]:
                photo = self.swap_photos.get(cid)
                if photo is not None:
                    c.create_image(x, 0, image=photo, anchor="nw")
                else:
                    c.create_rectangle(x, 0, x + w, h, fill=BG, width=0)
                self._images.append(shared_body(c, w, tag, RADIUS, color, color, RAIL))
                c.create_image(x, h + int(2 * s), image=self._images[-1], anchor="nw")
                c.create_text(x + w // 2, h + int(2 * s) + tag // 2, text=f"{sign}{count}", fill=INK,
                              font=font(SIZE_SMALL, s, bold=True))
                x += w + gap

    # ── Bearbeiten ──
    def take_out(self, cid: str, step: int = 1) -> None:
        self.cards_out[cid] = min(self.deck.get(cid, 0), max(0, self.cards_out.get(cid, 0) + step))
        self.cards_out = side_profiles.clean(self.cards_out)
        if cid in self.deck:
            self.out_grid.update(self._out_order.index(cid), **self._out_parts(cid))
        self._check()

    def put_in(self, cid: str, step: int = 1) -> None:
        room = side_profiles.MAX_COPIES - self.deck.get(cid, 0) + self.cards_out.get(cid, 0)
        self.cards_in[cid] = min(room, max(0, self.cards_in.get(cid, 0) + step))
        self.cards_in = side_profiles.clean(self.cards_in)
        if step > 0 and cid not in self.cards_in:
            self.feedback.config(text=f"{self.names.get(cid, cid)}: schon 3× im Deck.", fg=WARN)
            return
        if cid in self._shown_in:
            self.in_grid.update(self._shown_in.index(cid), **self._in_parts(cid))
        else:
            self._show_results()
        self._check()

    def clear(self) -> None:
        self.cards_out, self.cards_in = {}, {}
        self._show_out()
        self._show_results()
        self._check()

    def _zone(self, cid: str) -> str:
        if cid in self.zones:
            return self.zones[cid]
        info = self.db.info(cid)
        self.zones[cid] = "Extra" if info and (info.frame or "").lower().startswith(EXTRA_FRAMES) else "Main"
        return self.zones[cid]

    def _sizes(self) -> Dict[str, int]:
        """Kartenzahl von Main und Extra nach dem Tausch."""
        sizes = {"Main": 0, "Extra": 0}
        for cid in side_profiles.swap(self.deck, self.cards_out, self.cards_in):
            sizes[self._zone(cid)] += 1
        return sizes

    def _problem(self) -> Optional[str]:
        if not self.cards_out and not self.cards_in:
            return "Nichts gewählt."
        too_many = [cid for cid in self.cards_in
                    if self.deck.get(cid, 0) - self.cards_out.get(cid, 0) + self.cards_in[cid]
                    > side_profiles.MAX_COPIES]
        if too_many:
            return f"{self.names.get(too_many[0], too_many[0])} wäre danach mehr als 3× im Deck."
        sizes = self._sizes()
        if not MAIN_MIN <= sizes["Main"] <= MAIN_MAX:
            return f"Main Deck hätte danach {sizes['Main']} Karten (erlaubt {MAIN_MIN}–{MAIN_MAX})."
        if sizes["Extra"] > EXTRA_MAX:
            return f"Extra Deck hätte danach {sizes['Extra']} Karten (höchstens {EXTRA_MAX})."
        return None

    def _check(self) -> None:
        self._draw_swap()
        problem = self._problem()
        if not (self.cards_out or self.cards_in):  # die Leiste sagt schon, was zu tun ist
            self.feedback.config(text="")
        elif problem:
            self.feedback.config(text=problem, fg=WARN)
        else:
            sizes = self._sizes()
            self.feedback.config(text=f"Danach: Main {sizes['Main']}, Extra {sizes['Extra']} Karten", fg=MUTED)
        self.save_btn.config(role="primary" if problem is None else "neutral")

    def save(self) -> None:
        name = self.name_var.get().strip()
        problem = self._problem() or (None if name else "Bitte einen Namen eingeben.")
        if problem:
            self.feedback.config(text=problem, fg=WARN)
            return
        profile = SideProfile(self.deck_name, name, dict(self.cards_out), dict(self.cards_in))
        if any(p.name == name and (p.cards_out, p.cards_in) != (profile.cards_out, profile.cards_in)
               for p in self.db.side_profiles(self.deck_name)):
            if not ask_choice(self.master, "Profil ersetzen", f"„{name}“ gibt es schon mit anderen Karten.",
                              [("Ersetzen", True, "danger"), ("Abbrechen", False, "neutral")]) or self.closed:
                return
        self.db.save_side_profile(profile)
        self.clear()
        self.feedback.config(text=f"„{name}“ gespeichert.", fg=GOOD)
        self._show_profiles()

    def delete(self, profile: SideProfile) -> None:
        self.db.delete_side_profile(profile.deck_name, profile.name)
        self._show_profiles()

    def apply(self, profile: SideProfile) -> None:
        self._swap(side_profiles.swap(self.deck, profile.cards_out, profile.cards_in), profile.name)

    def revert(self, profile: SideProfile) -> None:
        self._swap(side_profiles.swap(self.deck, profile.cards_in, profile.cards_out), f"{profile.name} zurück")

    def _swap(self, target: List[str], label: str) -> None:
        self.close()  # der Tausch klickt im Deck-Editor; das Deck-Fenster schließt sich ohnehin
        self.on_swap(target, label)

    def _learn_names(self, ids: List[str]) -> None:
        todo = [cid for cid in ids if cid not in self.names]
        if todo:
            try:
                self.names.update({cid: info.name for cid, info in self.db.infos(todo).items()})
            except Exception as e:  # ohne Namen zeigt die Liste die Kartennummern
                dlog_changed("side-names", f"[SIDE] Kartennamen nicht geladen: {e}")

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.loader.close()
        self.win.destroy()
        self.on_close()
