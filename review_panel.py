"""
Rückblick (Knopf "Rückblick" in der Winrate-Ansicht): die Bilanz eines Monats (season_review) mit denselben Bausteinen.

Der Monat ist mit den Pfeilen wählbar (Standard: der aktuelle, in den ersten Tagen eines Monats der Vormonat); Ranked
bzw. alle Modi wie in der Winrate-Ansicht. „Als HTML“ speichert den Rückblick als eine Datei im Downloads-Ordner
(review_export), die man verschicken kann. Der Rückblick liegt über der Winrate-Ansicht.
"""

import datetime
import os
import threading
import time
import tkinter as tk
from typing import Callable, List, Optional, Tuple

import review_export
import season_review as sr
from bug_report import reveal
from match_history import RANKED
from rounded_button import RoundedButton, icon_button
from ui_parts import EDGE_PAD, ScrollFrame, add_tip
from window_style import BAD, BG, GOOD, MUTED, SIZE_SMALL, SIZE_TEXT, SIZE_TITLE, TEXT, font
from winrate_parts import Hero, Line, RateBars, Table, few_text, matches_text

MODE_KEY = "WINRATE_MODE"  # wie in der Winrate-Ansicht: "ranked" oder "all"
POLL_MS = 100
BEFORE, AFTER = "\uE76B", "\uE76C"


class ReviewPanel:
    def __init__(self, master: tk.Misc, db, settings: dict, on_close: Callable[[], None],
                 now: Optional[float] = None, reveal_file: Callable[[str], None] = reveal):
        self.master = master
        self.db = db
        self.settings = settings
        self.on_close = on_close
        self.reveal_file = reveal_file
        self.closed = False
        self.now = now                     # nur für Tests: "heute"
        self.year, self.month = sr.default_month(now)
        self.review: Optional[sr.Review] = None
        self._export_result = None
        self._exporting = False
        self.s = s = max(1.0, master.winfo_screenheight() / 1080.0)
        self.font_bold = font(SIZE_TEXT, s, bold=True)
        self.font_small = font(SIZE_SMALL, s)
        self.font_head = font(SIZE_TITLE, s, bold=True)

        self.win = tk.Frame(master, bg=BG)  # deckt die Winrate-Ansicht (winrate_panel platziert es)
        self._build()
        self.refresh()

    @property
    def mode(self) -> Optional[int]:
        return None if self.settings.get(MODE_KEY) == "all" else RANKED

    @property
    def mode_label(self) -> str:
        return "Ranked" if self.mode == RANKED else "alle Modi"

    # ── Aufbau ──
    def _build(self) -> None:
        s = self.s
        edge = (0, int(EDGE_PAD * s))
        nav = tk.Frame(self.win, bg=BG)
        nav.pack(fill=tk.X, padx=edge)
        button = dict(font=self.font_bold, padx=int(12 * s), pady=int(4 * s))
        self.prev_btn = icon_button(nav, BEFORE, lambda: self.step(-1), s)
        self.prev_btn.pack(side=tk.LEFT)
        self.month_label = tk.Label(nav, text="", fg=TEXT, bg=BG, font=self.font_head, width=15)
        self.month_label.pack(side=tk.LEFT, padx=int(4 * s))
        self.next_btn = icon_button(nav, AFTER, lambda: self.step(1), s)
        self.next_btn.pack(side=tk.LEFT)
        add_tip(self.prev_btn, "Einen Monat zurück", s)
        add_tip(self.next_btn, "Einen Monat vor", s)
        RoundedButton(nav, text="Zurück", command=self.close, role="neutral", **button).pack(side=tk.RIGHT)
        self.export_btn = RoundedButton(nav, text="Als HTML", command=self.export_html, role="neutral", **button)
        self.export_btn.pack(side=tk.RIGHT, padx=(0, int(8 * s)))
        add_tip(self.export_btn, "Als Datei zum Verschicken in „Downloads“ speichern", s)
        self.mode_label_widget = tk.Label(nav, text="", fg=MUTED, bg=BG, font=self.font_small)
        self.mode_label_widget.pack(side=tk.LEFT, padx=(int(10 * s), 0))
        self.status_label = tk.Label(self.win, text="", fg=MUTED, bg=BG, font=self.font_small, anchor="w", padx=0,
                                     justify=tk.LEFT, wraplength=int(450 * s))  # nur beim Export gepackt
        self.area = ScrollFrame(self.win, s)
        self.area.pack(fill=tk.BOTH, expand=True, pady=(int(8 * s), 0))
        self.canvas, self.inner = self.area.canvas, self.area.inner

    # ── Inhalt ──
    def _today(self) -> float:
        return time.time() if self.now is None else self.now

    def _current_month(self) -> Tuple[int, int]:
        today = datetime.datetime.fromtimestamp(self._today())
        return today.year, today.month

    def _earliest_month(self) -> Optional[Tuple[int, int]]:
        try:
            first = self.db.first_played()
        except Exception:
            return None
        if not first:
            return None
        moment = datetime.datetime.fromtimestamp(first)
        return moment.year, moment.month

    def step(self, delta: int) -> None:
        """Einen Monat vor/zurück – nicht in die Zukunft und nicht vor den ältesten gespeicherten Monat."""
        target = sr.next_month(self.year, self.month) if delta > 0 else sr.previous_month(self.year, self.month)
        earliest = self._earliest_month()
        if target > self._current_month() or (delta < 0 and earliest is not None and target < earliest):
            return
        self.year, self.month = target
        self.refresh()

    def refresh(self) -> None:
        if self.closed:
            return
        earliest = self._earliest_month()
        self.month_label.config(text=sr.month_name(self.year, self.month))
        self.mode_label_widget.config(text=self.mode_label)
        shown = (self.year, self.month)
        self.prev_btn.config(state="normal" if earliest is not None and shown > earliest else "disabled")
        self.next_btn.config(state="normal" if shown < self._current_month() else "disabled")
        for child in self.inner.winfo_children():
            child.destroy()
        try:
            self.review = sr.build(self.db, self.year, self.month, self.mode)
        except Exception as e:  # Datenbank gesperrt/defekt → Fenster bleibt benutzbar
            self.review = None
            self._note(f"Rückblick nicht lesbar: {e}", BAD)
            return
        review = self.review
        total = review.total
        if not total.matches:
            self._note(f"In diesem Monat gibt es keine erfassten Matches ({self.mode_label}).")
            self.canvas.yview_moveto(0)
            return
        self.hero = Hero(self.inner, self.s)
        self.hero.pack(fill=tk.X)
        self.hero.show(total.wins, total.matches, f"{total.wins} Siege, {total.losses} Niederlagen",
                       matches_text(total.matches) + (f", Münzwurf {total.coin_won} von {total.coin_known} gewonnen"
                                                      if total.coin_known else ", Münzwurf nicht erfasst"))
        self.bars = RateBars(self.inner, self.s)
        self.bars.pack(fill=tk.X, pady=(int(10 * self.s), 0))
        self.bars.show(total)
        self._section("Decks", f"die {len(review.decks)} meistgespielten von {review.deck_count}"
                      if review.deck_count > len(review.decks) else "")
        self._table([self._stats_line(deck.deck_name or "Unbekanntes Deck", deck.stats) for deck in review.decks])
        self._section("Gegner-Decks", f"mit mindestens {sr.MIN_MATCHUP} Matches")
        found = [self._stats_line(f"{label}: {opponent.opp_name}", opponent.stats)
                 for label, opponent in (("Am besten gegen", review.best), ("Am schwersten gegen", review.worst))
                 if opponent is not None]
        if found:
            self._table(found)
        else:
            self._note(f"Noch zu wenige Matches: ein Gegner-Deck braucht mindestens {sr.MIN_MATCHUP}.")
        self._section("Serien und aktivster Tag")
        facts = [("Längste Siegserie", f"{review.win_streak} in Folge"),
                 ("Längste Niederlagenserie", f"{review.loss_streak} in Folge")]
        if review.busiest:
            day = review.busiest
            facts.append(("Aktivster Tag", f"{sr.day_text(day)}, {sr.record_text(day)}, {matches_text(day.duels)}"))
        self._table([Line(name, (value,)) for name, value in facts], ("",))
        self.canvas.yview_moveto(0)

    @staticmethod
    def _stats_line(name: str, stats) -> Line:
        return Line(name, (sr.rate_text(stats.wins, stats.matches), sr.record_text(stats), str(stats.matches)),
                    few_text(stats.matches))

    def _table(self, lines: List[Line], columns: Tuple[str, ...] = ("Gesamt", "Bilanz", "Matches")) -> None:
        table = Table(self.inner, columns, self.s)
        table.pack(fill=tk.X)
        table.show(lines)

    def _section(self, title: str, hint: str = "") -> None:
        s = self.s
        line = tk.Frame(self.inner, bg=BG)
        line.pack(fill=tk.X, pady=(int(14 * s), int(2 * s)))
        tk.Label(line, text=title, fg=TEXT, bg=BG, font=self.font_head, padx=0, bd=0).pack(side=tk.LEFT)
        tk.Label(line, text=hint, fg=MUTED, bg=BG, font=self.font_small, padx=0, bd=0).pack(
            side=tk.LEFT, anchor="s", padx=(int(8 * s), 0))

    def _note(self, text: str, color: str = MUTED) -> None:
        tk.Label(self.inner, text=text, fg=color, bg=BG, font=self.font_small, anchor="w", justify=tk.LEFT, padx=0,
                 wraplength=int(450 * self.s)).pack(fill=tk.X, pady=(int(4 * self.s), 0))

    # ── Als HTML ──
    def export_html(self) -> None:
        """Rückblick als HTML in den Downloads-Ordner (im Hintergrund) und im Explorer markieren."""
        if self.review is None or self._exporting:
            return
        self._exporting = True
        self._status("Exportiere als HTML …", MUTED)
        review, mode_label = self.review, self.mode_label
        self._export_result = None

        def work():
            try:
                result = ("ok", review_export.export(review, mode_label))
            except Exception as e:  # Ordner nicht beschreibbar …
                result = ("error", str(e))
            self._export_result = result

        threading.Thread(target=work, daemon=True, name="review-export").start()
        self._wait_export()

    def _status(self, text: str, color: str) -> None:
        self.status_label.config(text=text, fg=color)
        self.status_label.pack(fill=tk.X, pady=(int(4 * self.s), 0), before=self.area)

    def _wait_export(self) -> None:
        if self.closed:
            return
        if self._export_result is None:
            self.win.after(POLL_MS, self._wait_export)
            return
        kind, value = self._export_result
        self._exporting = False
        if kind == "ok":
            self._status(f"Gespeichert: {os.path.basename(value)} (Downloads)", GOOD)
            self.reveal_file(value)
        else:
            self._status(f"Export fehlgeschlagen: {value}", BAD)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.win.destroy()
        self.on_close()
