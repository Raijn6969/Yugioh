"""
Matchup (Symbolleiste im Deck-Fenster): die Störkarten deiner Gegner und wie du gegen sie abschneidest.

Aus den erfassten Duellen (matchup_analysis): Kartenbilder der Störkarten, darunter als Balken der Anteil der
Gegner-Decks, die sie spielen, und als Schild deine Winrate gegen diese Decks (rot = deutlich schlechter als sonst,
grau = zu wenige Matches). Beim Darüberfahren die Details (als Erster/Zweiter, ohne die Karte). Umschaltbar: nur das
angezeigte Deck oder alle Decks, Ranked oder alle Modi. Unten stehen die Karten, gegen die du öfter verlierst. Wo es
einen Replay-Mitschnitt gibt, zählt die vollständige Gegner-Liste daraus (der Hinweis nennt, für wie viele Duelle).

Damit das Fenster nicht ruckelt: Auswertung und Bilder (laden, verkleinern) laufen im Hintergrund, die Karten werden
auf eine Zeichenfläche gemalt (card_grid). Fehlende Bilder werden einmal online geladen und dann nachgezeigt.
"""

import queue
import threading
import tkinter as tk
from typing import Callable, List, Optional

import card_images
import matchup_analysis
import motion
from card_grid import CardGrid
from match_history import RANKED
from ui_parts import EDGE_PAD, Segment, Strip, card_tip
from winrate_panel import MODE_KEY
from winrate_parts import FEW_MATCHES, matches_text
from window_style import BAD, BG, MUTED, PANEL, RAIL, SIZE_NUM, SIZE_SMALL, SIZE_TEXT, SIZE_TITLE, TEXT, WARN, font

COLUMNS = 7
CARD_SIZE = (61, 89)
WORST_SIZE = (47, 68)   # Leiste unten
MAX_THREATS = 35
MAX_WORST = 4
WORSE = 0.1     # so viel schlechter als sonst → rot
POLL_MS = 15
IMAGES_LOADED = object()  # Meldung des Hintergrund-Threads: fehlende Bilder sind jetzt da


def rate(wins: int, matches: int) -> Optional[float]:
    return wins / matches if matches else None


def rate_text(wins: int, matches: int) -> str:
    return f"{wins / matches * 100:.0f} %" if matches else "–"


def record_text(record: matchup_analysis.Record) -> str:
    text = f"{rate_text(record.wins, record.matches)} · {record.wins}–{record.losses}"
    return text + (f"–{record.draws}" if record.draws else "")


def worst(matchup: matchup_analysis.Matchup) -> List[matchup_analysis.Threat]:
    """Karten, gegen die du deutlich öfter verlierst als sonst (genug Matches), die schlimmste zuerst."""
    overall = rate(matchup.overall.wins, matchup.overall.matches)
    bad = [t for t in matchup.threats if t.against.matches >= FEW_MATCHES
           and t.against.wins / t.against.matches <= overall - WORSE]
    return sorted(bad, key=lambda t: (t.against.wins / t.against.matches, -t.decks))[:MAX_WORST]


class MatchupPanel:
    def __init__(self, master: tk.Misc, db, settings: dict, save_settings: Callable[[], None],
                 on_close: Callable[[], None], deck_name: Optional[str] = None,
                 image_folder: str = card_images.FOLDER):
        self.master = master
        self.db = db
        self.settings = settings
        self.save_settings = save_settings
        self.on_close = on_close
        self.deck_name = deck_name        # Deck im Deck-Fenster (None = keins)
        self.only_deck = deck_name is not None
        self._note = ""                   # Hinweis über dem Info-Satz (Wechsel auf "Alle Decks" ohne Daten)
        self.closed = False
        self.matchup: Optional[matchup_analysis.Matchup] = None
        self.s = s = max(1.0, master.winfo_screenheight() / 1080.0)
        self.font_small = font(SIZE_SMALL, s)
        self._shown_rate = 0.0
        self.photos = card_images.PhotoCache(master, (int(CARD_SIZE[0] * s), int(CARD_SIZE[1] * s)), image_folder)
        self.small_photos = card_images.PhotoCache(master, (int(WORST_SIZE[0] * s), int(WORST_SIZE[1] * s)),
                                                   image_folder)
        self.image_folder = image_folder
        self._tip: Optional[tk.Toplevel] = None
        self._results: "queue.Queue" = queue.Queue()  # vom Hintergrund-Thread: (Durchgang, Ergebnis)
        self._thread: Optional[threading.Thread] = None
        self._generation = 0                           # Filter umgestellt → ältere Ergebnisse verwerfen
        self._poll_job = None

        self.win = tk.Frame(master, bg=BG)  # Ansicht im Deck-Fenster (extras_panel packt sie)
        self.note = tk.StringVar(master=self.win, value="Störkarten deiner Gegner")
        self._build()
        self.refresh()

    @property
    def mode(self) -> Optional[int]:
        return None if self.settings.get(MODE_KEY) == "all" else RANKED

    # ── Aufbau ──
    def _build(self) -> None:
        s = self.s
        edge = (0, int(EDGE_PAD * s))
        filters = tk.Frame(self.win, bg=BG)
        filters.pack(fill=tk.X, padx=edge)
        self.deck_segment = None
        if self.deck_name is not None:
            self.deck_segment = Segment(filters, [(True, "Dieses Deck"), (False, "Alle Decks")], self.only_deck,
                                        self._set_deck_filter, s)
            self.deck_segment.pack(side=tk.LEFT, padx=(0, int(10 * s)))
        self.mode_segment = Segment(filters, [("ranked", "Ranked"), ("all", "Alle Modi")],
                                    "all" if self.mode is None else "ranked", self._set_mode, s)
        self.mode_segment.pack(side=tk.LEFT)

        head = tk.Frame(self.win, bg=BG)
        head.pack(fill=tk.X, padx=edge, pady=(int(10 * s), int(4 * s)))
        self.rate_label = tk.Label(head, text="", fg=TEXT, bg=BG, font=font(SIZE_NUM, s, bold=True), padx=0, bd=0)
        self.rate_label.pack(side=tk.LEFT, anchor="n", padx=(0, int(12 * s)))
        text = tk.Frame(head, bg=BG)
        text.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.sum_label = tk.Label(text, text="", fg=TEXT, bg=BG, font=font(SIZE_TEXT, s, bold=True), anchor="w",
                                  padx=0, pady=0, bd=0)
        self.info_label = tk.Label(text, text="Werte die Duelle aus …", fg=MUTED, bg=BG, font=self.font_small,
                                   anchor="w", justify=tk.LEFT, padx=0, pady=0, bd=0)
        self.info_label.pack(fill=tk.X)
        text.bind("<Configure>", lambda e: self.info_label.config(wraplength=max(1, e.width)))

        # Leiste unten zuerst packen, damit sie das Raster (füllt den Rest) nicht verdrängt
        self.strip = Strip(self.win, s)
        self.grid = CardGrid(self.win, self.photos, s, COLUMNS)

    # ── Auswerten (Hintergrund) ──
    def _set_mode(self, key: str) -> None:
        self.settings[MODE_KEY] = key
        self.save_settings()
        self._note = ""
        self.refresh()

    def _set_deck_filter(self, only_deck: bool) -> None:
        self.only_deck = only_deck
        self._note = ""
        self.refresh()

    def refresh(self) -> None:
        """Neu auswerten – im Hintergrund, damit das Fenster nicht hängt (Ergebnis kommt über _poll)."""
        if self.closed:
            return
        if self.deck_segment is not None:
            self.deck_segment.set(self.only_deck)
        self._generation += 1
        self._thread = threading.Thread(target=self._worker, daemon=True, args=(
            self._generation, self.deck_name if self.only_deck else None, self.mode))
        self._thread.start()
        if self._poll_job is None:
            self._poll()

    def _worker(self, generation: int, deck_name: Optional[str], mode: Optional[int]) -> None:
        try:
            matchup = matchup_analysis.analyse(self.db, deck_name, mode)
        except Exception as e:  # Datenbank gesperrt/defekt → Fenster bleibt benutzbar
            self._results.put((generation, f"Duelle nicht lesbar: {e}"))
            return
        passcodes = [t.passcode for t in matchup.threats[:MAX_THREATS]]
        self.photos.prepare(passcodes)
        self.small_photos.prepare(t.passcode for t in worst(matchup))
        self._results.put((generation, matchup))
        missing = self.photos.missing(passcodes)
        if missing:  # einmal online laden, dann nachträglich zeigen
            card_images.download(missing, folder=self.image_folder)
            self.photos.prepare(missing)
            self.small_photos.prepare(t.passcode for t in worst(matchup) if t.passcode in missing)
            self._results.put((generation, IMAGES_LOADED))

    def _poll(self) -> None:
        self._poll_job = None
        if self.closed:
            return
        fallback = False
        while not self._results.empty():
            generation, result = self._results.get()
            if generation != self._generation:
                continue  # Filter inzwischen umgestellt
            if result is IMAGES_LOADED:
                self.photos.forget_missing()
                self.small_photos.forget_missing()
                position = self.grid.canvas.yview()[0]
                self._render_threats()
                self.grid.canvas.yview_moveto(position)  # Scroll-Stand bleibt
            elif isinstance(result, str):
                self.info_label.config(text=result, fg=BAD)
            else:
                self.matchup = result
                if not result.opponents and self.only_deck:  # nichts für dieses Deck: gleich alle Decks zeigen
                    self.only_deck, fallback = False, True
                    self._note = f"Noch keine Gegner-Decks mit „{self.deck_name}“ – hier alle Decks:"
                    break
                self._show()
        if fallback:
            self.refresh()
            return
        if (self._thread is not None and self._thread.is_alive()) or not self._results.empty():
            self._poll_job = self.win.after(POLL_MS, self._poll)

    # ── Anzeige ──
    def _show(self) -> None:
        matchup = self.matchup
        whose = f"mit „{self.deck_name}“" if self.only_deck else "aller Decks"
        if not matchup.opponents:
            text, color = f"Noch keine Gegner-Decks ({whose}) – Match History in Master Duel öffnen.", WARN
        else:
            text, color = ("Balken: Anteil der Gegner-Decks. Schild: deine Winrate dagegen.", MUTED)
            if matchup.unknown:
                text += f"\n{matchup.unknown} weitere ohne Gegner-Deck – Match History in Master Duel öffnen"
            if matchup.from_replays:
                text += (f"\n{matchup.from_replays} Gegnerdeck{'s' if matchup.from_replays != 1 else ''} vollständig "
                         f"aus Replays")
        self.info_label.config(text=f"{self._note}\n{text}" if self._note else text, fg=color)
        overall = matchup.overall
        if matchup.opponents:
            self.sum_label.config(text=f"Winrate in {matches_text(matchup.opponents)}, im Schnitt "
                                       f"{matchup.per_deck:.1f} Störkarten pro Deck".replace(".", ","))
            self.sum_label.pack(fill=tk.X, before=self.info_label)
            target = overall.wins / overall.matches * 100 if overall.matches else 0.0
            motion.count_to(self.rate_label, self._shown_rate, target, lambda v: f"{v:.0f} %")
            self._shown_rate = target
        else:  # ohne Daten wäre es nur ein Null-Wert ohne Bezug
            self.sum_label.pack_forget()
            motion.count_to(self.rate_label, 0, 0, lambda v: "", 0)
        self._render_threats(animate=True)

    def _render_threats(self, animate: bool = False) -> None:
        self._hide_tip()
        self.grid.clear()
        overall = rate(self.matchup.overall.wins, self.matchup.overall.matches)
        for threat in self.matchup.threats[:MAX_THREATS]:
            against = rate(threat.against.wins, threat.against.matches)
            few = threat.against.matches < FEW_MATCHES
            bad = not few and against <= overall - WORSE
            self.grid.card(threat.name, threat.passcode, bar=(threat.share, MUTED if few else TEXT),
                           left=f"{threat.share * 100:.0f} %",
                           badge=(rate_text(threat.against.wins, threat.against.matches), BAD if bad else PANEL),
                           faded=few, on_enter=lambda e, t=threat: self._show_tip(e, t), on_leave=self._hide_tip)
        self.grid.finish(animate)
        self._render_worst()

    def _render_worst(self) -> None:
        """Leiste unten: die Karten, gegen die du am schlechtesten abschneidest (nur wenn es welche gibt)."""
        cards, s = worst(self.matchup) if self.matchup.opponents else [], self.s
        if not cards:
            self.strip.pack_forget()
            return
        self.strip.pack(side=tk.BOTTOM, fill=tk.X, padx=(0, int(EDGE_PAD * s)), pady=(int(8 * s), 0),
                        before=self.grid.frame)
        box = self.strip.content()
        size, gap = self.small_photos.size[0], int(9 * s)
        right = tk.Frame(box, bg=RAIL, width=len(cards) * (size + gap) - gap)
        right.pack(side=tk.RIGHT, fill=tk.Y)
        right.pack_propagate(False)
        grid = CardGrid(right, self.small_photos, s, len(cards), scrollable=False)
        for threat in cards:
            grid.card(threat.name, threat.passcode,
                      badge=(rate_text(threat.against.wins, threat.against.matches), BAD),
                      on_enter=lambda e, t=threat: self._show_tip(e, t), on_leave=self._hide_tip)
        grid.finish()
        text = tk.Frame(box, bg=RAIL)
        text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, int(12 * s)))
        tk.Label(text, text="Hier verlierst du öfter", fg=TEXT, bg=RAIL, font=font(SIZE_TITLE, s, bold=True),
                 anchor="w", padx=0, bd=0).pack(fill=tk.X)
        hint = tk.Label(text, text="Gegen Decks mit diesen Karten liegt deine Winrate deutlich unter deinem Schnitt.",
                        fg=MUTED, bg=RAIL, font=self.font_small, anchor="w", justify=tk.LEFT, padx=0, bd=0)
        hint.pack(fill=tk.X)
        text.bind("<Configure>", lambda e: hint.config(wraplength=max(1, e.width)))

    def _show_tip(self, event, threat: matchup_analysis.Threat) -> None:
        self._hide_tip()
        against, without = threat.against, threat.without
        lines = [f"{threat.kind} · in {threat.decks} von {self.matchup.opponents} Gegner-Decks",
                 f"Gegen Decks mit der Karte: {record_text(against)}"]
        order = []
        if against.first:
            order.append(f"als Erster {rate_text(against.first_wins, against.first)}")
        if against.second:
            order.append(f"als Zweiter {rate_text(against.second_wins, against.second)}")
        if order:
            lines.append("   " + " · ".join(order))
        lines.append(f"Ohne die Karte: {record_text(without)}" if without.matches else "Ohne die Karte: keine Matches")
        if against.matches < FEW_MATCHES:
            lines.append(f"Erst {matches_text(against.matches)} – nur eine grobe Richtung")
        self._tip = card_tip(self.win, event, threat.name, "\n".join(lines), self.s)

    def _hide_tip(self, _event=None) -> None:
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self._hide_tip()
        if self._poll_job is not None:
            try:
                self.win.after_cancel(self._poll_job)
            except tk.TclError:
                pass
        self.win.destroy()
        self.on_close()
