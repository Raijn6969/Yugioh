"""
Staples (Symbolleiste im Deck-Fenster): das angezeigte Deck mit den Top-Listen in Master Duel vergleichen.

Für die häufigsten Archetypen des Decks holt staple_analysis die Auswertung von Master Duel Meta (im Hintergrund,
danach offline aus der Datenbank) und vergleicht mit dem passendsten Deck-Typ; bei Hybrid-Decks lässt sich
umschalten. Oben ein Balken mit der Aufteilung, darunter als Kartenbilder (card_images, einmal geladen): andere
Kopienzahl als üblich, Karten, die dir fehlen, und Karten, die kaum eine Top-Liste spielt. Unter jedem Bild die
Kurzfassung, beim Darüberfahren Name und Details. Unten: wie nah das Deck an den Top-Listen ist.
"""

import threading
import tkinter as tk
from typing import Callable, Dict, List, Optional

import card_images
import motion
import staple_analysis
from card_grid import CardGrid
from card_stats import name_key
from history_panel import when
from rounded_button import RoundedButton, icon_button
from ui_parts import EDGE_PAD, Meter, Segment, Skeleton, Strip, add_tip, card_tip
from window_style import (BAD, BG, EDGE, GOOD, INFO, MUTED, PANEL, RAIL, SIZE_NUM, SIZE_SMALL, SIZE_TITLE, TEXT, WARN,
                          font)

POLL_MS = 100
COLUMNS = 7             # Karten pro Reihe
CARD_SIZE = (61, 89)    # Bildgröße bei 1080p (Seitenverhältnis wie die Karten)
REFRESH = "\uE72C"      # Symbol "Aktualisieren"
FEW_LISTS = 10          # darunter ist der Vergleich nur eine grobe Richtung


def share_text(share: float) -> str:
    return f"{share * 100:.0f} %"


def lists_text(count: int) -> str:
    return f"{count} Liste" if count == 1 else f"{count} Listen"


def avg_text(value: float) -> str:
    return f"{value:.1f}".replace(".", ",")


class StaplePanel:
    def __init__(self, master: tk.Misc, db, deck: Dict[str, int], archetypes: List[str],
                 on_close: Callable[[], None], session=None,
                 passcodes: Optional[Dict[str, str]] = None, image_folder: str = card_images.FOLDER):
        self.master = master
        self.db = db
        self.deck = deck                  # {englischer Kartenname: Kopien}
        self.archetypes = archetypes      # Archetypen des Decks, der stärkste zuerst
        self.on_close = on_close
        self.session = session            # für Tests (requests-kompatibel)
        # {name_key: Passcode} fürs Kartenbild – eigene Karten vom Deck-Fenster, die übrigen von Master Duel Meta
        self.passcodes = {name_key(name): code for name, code in (passcodes or {}).items()}
        self.image_folder = image_folder
        self.closed = False
        self.comparisons: List[staple_analysis.Comparison] = []
        self.shown = 0                    # Index des angezeigten Vergleichs
        self._result = None               # vom Hintergrund-Thread: Vergleiche oder Fehlertext
        self._thread: Optional[threading.Thread] = None
        self._poll_job = None
        self.s = s = max(1.0, master.winfo_screenheight() / 1080.0)
        self.font_small = font(SIZE_SMALL, s)
        self.font_strong = font(SIZE_SMALL, s, bold=True)
        self.photos = card_images.PhotoCache(master, (int(CARD_SIZE[0] * s), int(CARD_SIZE[1] * s)), image_folder)
        self._tip: Optional[tk.Toplevel] = None

        self.skeleton: Optional[Skeleton] = None
        self.refresh_btn: Optional[RoundedButton] = None
        self._shares = (0.0, 0.0, 0.0)    # Aufteilung im Balken oben, wie sie gerade zu sehen ist

        self.win = tk.Frame(master, bg=BG)  # Ansicht im Deck-Fenster (extras_panel packt sie)
        self.note = tk.StringVar(master=self.win, value="Vergleich mit Top-Listen")
        self._build()
        self.load()

    # ── Aufbau ──
    def header_buttons(self, parent: tk.Misc) -> None:
        self.refresh_btn = icon_button(parent, REFRESH, lambda: self.load(refresh=True), self.s)
        self.refresh_btn.pack()
        add_tip(self.refresh_btn, "Top-Listen neu laden", self.s)

    def _build(self) -> None:
        s = self.s
        edge = (0, int(EDGE_PAD * s))
        self.top = tk.Frame(self.win, bg=BG)
        self.top.pack(fill=tk.X, padx=edge)
        self.type_segment: Optional[Segment] = None  # Umschalten zwischen den Deck-Typen (Hybrid-Decks)
        self.status_label = tk.Label(self.top, text="", fg=INFO, bg=BG, font=self.font_small, anchor="w",
                                     justify=tk.LEFT, wraplength=int(440 * s), padx=0, bd=0)
        # Aufteilung: Balken mit Legende
        self.split = tk.Canvas(self.win, bg=BG, height=int(9 * s), highlightthickness=0, bd=0)
        self.split.bind("<Configure>", lambda e: self._draw_split(self._shares))
        self.legend = tk.Frame(self.win, bg=BG)
        self.counts: Dict[str, tk.Label] = {}
        for key, caption, color in (("matching", "wie die Top-Listen", GOOD), ("different", "andere Anzahl", WARN),
                                    ("only_mine", "nur bei dir", EDGE)):
            tk.Frame(self.legend, bg=color, width=int(8 * s), height=int(8 * s)).pack(side=tk.LEFT)
            count = self.counts[key] = tk.Label(self.legend, text="", fg=TEXT, bg=BG, font=self.font_strong,
                                                padx=0, bd=0)
            count.pack(side=tk.LEFT, padx=(int(6 * s), int(4 * s)))
            tk.Label(self.legend, text=caption, fg=MUTED, bg=BG, font=self.font_small, padx=0, bd=0).pack(
                side=tk.LEFT, padx=(0, int(16 * s)))
        # Leiste unten zuerst packen, damit sie das Raster (füllt den Rest) nicht verdrängt
        self.strip = Strip(self.win, s, height=82)
        self.grid = CardGrid(self.win, self.photos, s, COLUMNS)

    def _status(self, text: str, color: str) -> None:
        """Meldung statt des Umschalters (lädt, Fehler, nichts gefunden); leer = weg."""
        self.status_label.config(text=text, fg=color)
        if text:
            self.status_label.pack(fill=tk.X, pady=(0, int(4 * self.s)))
        else:
            self.status_label.pack_forget()

    def _loading(self, on: bool) -> None:
        """Graue Platzhalter über dem Raster, solange geladen wird."""
        if self.refresh_btn is not None and self.refresh_btn.winfo_exists():
            self.refresh_btn.config(state=tk.DISABLED if on else tk.NORMAL)
        if on and self.skeleton is None:
            self.skeleton = Skeleton(self.win, "grid", self.s)
            self.skeleton.place(in_=self.grid.frame, x=0, y=0, relwidth=1, width=-int(EDGE_PAD * self.s), relheight=1)
        elif not on and self.skeleton is not None:
            self.skeleton.stop()
            self.skeleton = None

    # ── Laden (Hintergrund) ──
    def load(self, refresh: bool = False) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        if not self.archetypes:
            self._status("Keine Archetypen im Deck erkannt – nichts zum Vergleichen.", WARN)
            return
        self._status(f"Lade Top-Listen zu {', '.join(self.archetypes)} …", INFO)
        self._loading(True)
        self._thread = threading.Thread(target=self._worker, args=(refresh,), daemon=True)
        self._thread.start()
        self._poll()

    def _worker(self, refresh: bool) -> None:
        kwargs = {"session": self.session} if self.session is not None else {}
        try:
            found = [s for s in (staple_analysis.load(self.db, a, refresh, **kwargs) for a in self.archetypes) if s]
            comparisons = staple_analysis.best_match(self.deck, found)
            self._load_images(comparisons)
            self._result = comparisons
        except Exception as e:  # offline, Seite geändert …
            self._result = f"Top-Listen nicht geladen: {e}"

    def _load_images(self, comparisons) -> None:
        """Passcodes aller angezeigten Karten bestimmen und fehlende Bilder laden (offline: Platzhalter)."""
        cards = [d.card for c in comparisons for d in c.different + c.missing + c.only_mine]
        for card in cards:
            if card.passcode:
                self.passcodes.setdefault(name_key(card.name), card.passcode)
        unknown = [card.name for card in cards if name_key(card.name) not in self.passcodes]
        if unknown:
            for name, ids in self.db.ids_by_name(unknown).items():
                self.passcodes.setdefault(name_key(name), min(ids, key=int))
        session = {"session": self.session} if self.session is not None else {}
        card_images.download((self.passcodes.get(name_key(card.name)) for card in cards), folder=self.image_folder,
                             **session)
        self.photos.prepare(self.passcodes.get(name_key(card.name)) for card in cards)  # Anzeige ohne Ruckler

    def _poll(self) -> None:
        self._poll_job = None
        if self.closed:
            return
        if self._result is None:
            self._poll_job = self.win.after(POLL_MS, self._poll)
            return
        result, self._result = self._result, None
        self._loading(False)
        if isinstance(result, str):
            self._status(result, BAD)
            return
        self.comparisons, self.shown = result, 0
        if not result:
            self._status(f"Master Duel Meta kennt keine Top-Listen zu {', '.join(self.archetypes)}.", WARN)
            return
        self._status("", INFO)
        if self.type_segment is not None:
            self.type_segment.destroy()
        self.type_segment = Segment(self.top, [(i, f"{c.stats.deck_type}, {lists_text(c.stats.lists)}")
                                               for i, c in enumerate(result)], 0, self.show, self.s)
        self.type_segment.pack(anchor="w", pady=(0, int(4 * self.s)))
        edge = (0, int(EDGE_PAD * self.s))
        self.split.pack(fill=tk.X, padx=edge, pady=(int(8 * self.s), int(6 * self.s)), before=self.grid.frame)
        self.legend.pack(fill=tk.X, padx=edge, before=self.grid.frame)
        self.strip.pack(side=tk.BOTTOM, fill=tk.X, padx=edge, pady=(int(8 * self.s), 0), before=self.grid.frame)
        self.render()

    # ── Anzeige ──
    def show(self, index: int) -> None:
        self.shown = index
        self.type_segment.set(index)
        self.render()

    def render(self) -> None:
        comparison = self.comparisons[self.shown]
        counts = {"matching": comparison.matching, "different": len(comparison.different),
                  "only_mine": len(comparison.only_mine)}
        for key, value in counts.items():
            self.counts[key].config(text=str(value))
        total = sum(counts.values()) or 1
        start, end = self._shares, tuple(value / total for value in counts.values())
        motion.tween(self.split, motion.SLOW, lambda q: self._draw_split(
            tuple(a + (b - a) * q for a, b in zip(start, end))))
        self._show_overlap(comparison)
        self._hide_tip()
        self.grid.clear()
        if comparison.different:
            self._grid("Andere Anzahl", "du spielst mehr oder weniger Kopien als üblich", [
                (d.card, f"{d.mine} statt {d.card.usual}", share_text(d.card.usual_share),
                 f"du {d.mine}× · {share_text(d.card.usual_share)} der Listen {d.card.usual}× "
                 f"(Ø {avg_text(d.card.avg)})", WARN) for d in comparison.different])
        if comparison.missing:
            self._grid("Fehlt dir", "spielen viele Top-Listen, du nicht", [
                (d.card, share_text(d.card.share), f"meist {d.card.usual}×",
                 f"{share_text(d.card.share)} der Listen spielen sie · meist {d.card.usual}×", PANEL)
                for d in comparison.missing])
        if comparison.only_mine:
            self._grid("Nur bei dir", "kommt in den Top-Listen kaum vor", [
                (d.card, share_text(d.card.share) if d.card.share else "nur du", f"du {d.mine}×",
                 f"du {d.mine}× · " + (f"in {share_text(d.card.share)} der Top-Listen" if d.card.share
                                        else "in keiner Top-Liste"), PANEL) for d in comparison.only_mine])
        if not (comparison.different or comparison.missing or comparison.only_mine):
            self.grid.message("Dein Deck spielt die Karten wie die Top-Listen.", GOOD)
        self.grid.finish()

    def _draw_split(self, shares: tuple) -> None:
        self._shares = shares
        self.split.delete("all")
        width, height, x = self.split.winfo_width(), self.split.winfo_height(), 0.0
        for share, color in zip(shares, (GOOD, WARN, EDGE)):
            if share:
                self.split.create_rectangle(round(x), 0, max(round(x) + 2, round(x + share * width) - 2), height,
                                            fill=color, width=0)
            x += share * width

    def _show_overlap(self, comparison: staple_analysis.Comparison) -> None:
        """Leiste unten: Anteil der eigenen Karten, die auch die Top-Listen spielen."""
        s, stats = self.s, comparison.stats
        box = self.strip.content()
        left = tk.Frame(box, bg=RAIL, width=int(116 * s))
        left.pack(side=tk.LEFT, fill=tk.Y)
        left.pack_propagate(False)
        self.overlap_label = tk.Label(left, text="", fg=TEXT, bg=RAIL, font=font(SIZE_NUM, s, bold=True), anchor="w",
                                      padx=0, pady=0, bd=0)
        self.overlap_label.pack(fill=tk.X)
        meter = Meter(left, height=int(7 * s))
        meter.pack(fill=tk.X, pady=(int(6 * s), 0))
        meter.set(comparison.overlap)
        motion.count_to(self.overlap_label, 0, comparison.overlap * 100, lambda v: f"{v:.0f} %")
        text = tk.Frame(box, bg=RAIL)
        text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(int(14 * s), 0))
        tk.Label(text, text="So nah bist du an den Top-Listen", fg=TEXT, bg=RAIL, font=font(SIZE_TITLE, s, bold=True),
                 anchor="w", padx=0, pady=0).pack(fill=tk.X)
        few = " Wenige Listen: nur eine grobe Richtung." if stats.lists < FEW_LISTS else ""
        self.source_label = tk.Label(
            text, text=f"So viele deiner Karten spielen auch die {lists_text(stats.lists)} von Master Duel Meta. "
                       f"Stand {when(stats.fetched_at)}.{few}",
            fg=MUTED, bg=RAIL, font=self.font_small, anchor="w", justify=tk.LEFT, padx=0, bd=0)
        self.source_label.pack(fill=tk.X)
        text.bind("<Configure>", lambda e: self.source_label.config(wraplength=max(1, e.width)))

    def _grid(self, title: str, hint: str, cards) -> None:
        """Abschnitt mit Kartenbildern: [(Karte, Schild, Zeile, Details, Farbe des Schilds)]."""
        self.grid.section(title, hint)
        for card, badge, line, detail, color in cards:
            self.grid.card(card.name, self.passcodes.get(name_key(card.name)), badge=(badge, color), left=line,
                           on_enter=lambda e, n=card.name, d=detail: self._show_tip(e, n, d),
                           on_leave=self._hide_tip)

    def _show_tip(self, event, name: str, detail: str) -> None:
        self._hide_tip()
        self._tip = card_tip(self.win, event, name, detail, self.s)

    def _hide_tip(self, _event=None) -> None:
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None

    # ── Zustand von außen ──
    def set_visible(self, visible: bool) -> None:
        if not self.closed:
            if not visible:
                self._hide_tip()  # sonst bleibt er als eigenes Fenster über anderen Programmen stehen

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self._hide_tip()
        self._loading(False)
        if self._poll_job is not None:
            try:
                self.win.after_cancel(self._poll_job)
            except tk.TclError:
                pass
        self.win.destroy()
        self.on_close()
