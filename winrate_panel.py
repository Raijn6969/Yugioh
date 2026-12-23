"""
Winrate (Symbolleiste im Deck-Fenster): Siege und Niederlagen der eigenen Duelle in Master Duel.

Oben die Winrate als große Zahl auf dem Deckbild, die letzten Ergebnisse als Bildstreifen, vier Balken (als Erster/Zweiter, nach
gewonnenem/verlorenem Münzwurf) und der Verlauf. Darunter, umschaltbar: die Bilanz gegen die Gegner-Decks, die eigenen
Decks (nach Archetypen benannt) und die Matches mit dem Deck des Gegners (sobald bekannt). Filter: Ranked/alle Modi und
Zeitraum (heute, Woche, Monat, alle); ist er leer, steht dort der letzte Spieltag. Klick auf ein Deck: nur dieses Deck
(der Knopf darüber hebt das wieder auf); „Ansehen“ zeigt es im Deck-Fenster. Weniger als 5 Matches sind gedämpft.
Erfasst werden die Duelle von match_history im Speicher-Modus. Knopf „Rückblick“: die Bilanz eines Monats.
"""

import datetime
import time
import tkinter as tk
from typing import Callable, Dict, Iterable, List, Optional, Tuple

import card_images
from card_list import CardRow, ROW_CARD, Row
from card_stats import CardStatsDB, DeckWinStats, MatchEntry, OpponentStats, WinStats
from history_panel import cover_cards, when
from match_history import FINISH_SURRENDER, HISTORY_SIZE, RANKED, REMIND_AT, WIN, history_reminder
from rounded_button import RoundedButton
from season_review import DAY_START_HOUR  # "Heute" beginnt um 5 Uhr: Wer nach Mitternacht weiterspielt, bleibt im Tag
from ui_parts import EDGE_PAD, ScrollFrame, Segment, add_tip
from utils import parse_deck_code
from window_style import BAD, BG, MUTED, SIZE_SMALL, SIZE_TEXT, TEXT, WARN, font
from winrate_parts import (Line, OpponentTable, RESULTS, RateBars, ResultStrip, TrendChart, WinHead, few_text, matches_text,
                           rate_text, result_mark)

MODE_KEY = "WINRATE_MODE"  # Einstellung: "ranked" oder "all"
PERIOD_KEY = "WINRATE_PERIOD"  # Einstellung: Schlüssel aus PERIODS
LIST_KEY = "WINRATE_LIST"  # Einstellung: gezeigte Liste ("opponents", "decks" oder "matches")
PERIODS = (("today", "Heute"), ("week", "Woche"), ("season", "Monat"), ("all", "Alle"))
MATCH_LIMIT = 20   # Matches pro Schub in der Liste
TREND_MIN = 3       # so viele Matches braucht der Verlauf mindestens
UNKNOWN_DECK = "Unbekanntes Deck"
OPPONENT_COLUMNS = ("Bilanz", "Gesamt", "Erster", "Zweiter")


def period_start(period: str, now: Optional[float] = None) -> Optional[float]:
    """Beginn des Zeitraums (Unix-Zeit, lokale Uhr); None = alle Matches. Monat = Ranked-Saison in Master Duel
    (ein Kalendermonat)."""
    now = time.time() if now is None else now
    if period == "week":
        return now - 7 * 86400
    current = datetime.datetime.fromtimestamp(now)
    if period == "today":
        start = current.replace(hour=DAY_START_HOUR, minute=0, second=0, microsecond=0)
        if current < start:
            start -= datetime.timedelta(days=1)
        return start.timestamp()
    if period == "season":
        return current.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
    return None


def day_summary(db: CardStatsDB, mode: Optional[int], now: Optional[float] = None) -> str:
    """'Heute 5–2' für die Statuszeile ("" ohne Match heute)."""
    stats = db.win_stats(mode=mode, since=period_start("today", now))
    return f"Heute {record_text(stats)}" if stats.matches else ""


def trend(matches: List[MatchEntry]) -> List[tuple]:
    """Verlauf: [(Match, Winrate der ersten n Matches bis hierhin)], das älteste zuerst (Matches: das letzte zuerst,
    wie aus der Datenbank). Der letzte Punkt ist die Winrate über alle übergebenen Matches."""
    points, wins = [], 0
    for n, match in enumerate(reversed(matches), 1):
        wins += match.result == WIN
        points.append((match, wins / n))
    return points


def record_text(stats: WinStats) -> str:
    """'13–8' bzw. '13–8–1' mit Unentschieden"""
    text = f"{stats.wins}–{stats.losses}"
    return text + f"–{stats.draws}" if stats.draws else text


def summary(stats: WinStats) -> str:
    """'62 % · 13–8 · Erster 70 % · Zweiter 55 %' – für das Deck-Fenster und die Deck-Zeilen."""
    parts = [f"{rate_text(stats.wins, stats.matches)} · {record_text(stats)}"]
    if stats.first:
        parts.append(f"Erster {rate_text(stats.first_wins, stats.first)}")
    if stats.second:
        parts.append(f"Zweiter {rate_text(stats.second_wins, stats.second)}")
    return " · ".join(parts)


def coin_streak(matches: List[MatchEntry]) -> Optional[tuple]:
    """(gewonnen?, Anzahl) der letzten Münzwürfe mit gleichem Ausgang (Matches: das letzte zuerst; unbekannte
    Münzwürfe zählen nicht); None ohne bekannten Münzwurf."""
    known = [m.coin for m in matches if m.coin is not None]
    if not known:
        return None
    count = next((i for i, coin in enumerate(known) if coin != known[0]), len(known))
    return known[0], count


def coin_note(stats: WinStats, streak: Optional[tuple]) -> str:
    """Satz unter den Münzwurf-Balken: aktuelle Serie bzw. Hinweis ohne Daten."""
    if not stats.coin_known:
        return ("Münzwurf: für diese Matches nicht erfasst – wird seit V9.2 bei jedem Duell mitgeschrieben."
                if stats.matches else "")
    if streak is not None and streak[1] >= 2:
        return f"Münzwurf zuletzt {streak[1]}× in Folge {'gewonnen' if streak[0] else 'verloren'}"
    return ""


class WinratePanel:
    def __init__(self, master: tk.Misc, db: CardStatsDB, settings: dict, save_settings: Callable[[], None],
                 on_open: Callable[[str, str], None], on_close: Callable[[], None], tracking: bool,
                 image_folder: str = card_images.FOLDER):
        self.master = master
        self.db = db
        self.settings = settings
        self.save_settings = save_settings
        self.on_open = on_open        # (Deck-Name, Deck-Code) → im Deck-Fenster anzeigen
        self.on_close = on_close
        self.tracking = tracking      # Speicher-Modus an → Matches werden übernommen
        self.closed = False
        self.duel = None                       # Duell-Übersicht (duel_view), None = zu
        self.review = None                     # Monatsrückblick (review_panel), None = zu
        self._shown_matches: List[MatchEntry] = []
        self._matches: List[MatchEntry] = []   # alle des Zeitraums
        self._decks: List[DeckWinStats] = []
        self._opponents: List[OpponentStats] = []
        self._replay_by_match: Dict[str, int] = {}
        self._pending: set = set()             # Duelle, deren Gegner-Deck noch fehlt
        self._covers: Dict[str, List[str]] = {}  # Deck-Code → Passcodes der gezeigten Karten
        self.image_folder = image_folder
        self.match_limit = MATCH_LIMIT        # so viele Matches zeigt die Liste gerade
        self.selected: Optional[str] = None   # gewähltes Deck, None = alle
        self.s = s = max(1.0, master.winfo_screenheight() / 1080.0)
        self.font_bold = font(SIZE_TEXT, s, bold=True)
        self.font_small = font(SIZE_SMALL, s)
        self.photos = card_images.PhotoCache(master, (int(ROW_CARD[0] * s), int(ROW_CARD[1] * s)), image_folder)

        self.win = tk.Frame(master, bg=BG)  # Ansicht im Deck-Fenster (extras_panel packt sie)
        self.note = tk.StringVar(master=self.win)  # steht neben dem Titel
        self.loader = card_images.PictureLoader(self.win, [self.photos], self._pictures_ready)
        self._build()
        self.refresh()

    @property
    def mode(self) -> Optional[int]:
        return None if self.settings.get(MODE_KEY) == "all" else RANKED

    @property
    def period(self) -> str:
        period = self.settings.get(PERIOD_KEY)
        return period if period in dict(PERIODS) else "all"

    @property
    def list_name(self) -> str:
        name = self.settings.get(LIST_KEY)
        return name if name in ("opponents", "decks", "matches") else "opponents"

    # ── Aufbau ──
    def header_buttons(self, parent: tk.Misc) -> None:
        s = self.s
        self.review_btn = RoundedButton(parent, text="Rückblick", command=self.toggle_review, role="neutral",
                                        font=self.font_bold, padx=int(12 * s), pady=int(4 * s))
        self.review_btn.pack()

    def _build(self) -> None:
        s = self.s
        edge = int(EDGE_PAD * s)
        self.hero = self.banner = WinHead(self.win, s, self.master.winfo_width(), self.image_folder)
        self.hero.pack(fill=tk.X)
        self.mode_segment = Segment(self.hero, [("ranked", "Ranked"), ("all", "Alle Modi")],
                                    "all" if self.mode is None else "ranked", self._set_mode, s)
        self.period_segment = Segment(self.hero, PERIODS, self.period, self._set_period, s)
        self.hero.put(self.mode_segment, EDGE_PAD, 4)
        self.hero.put(self.period_segment, EDGE_PAD + 8 + self.mode_segment.total / s, 4)
        self.info_label = tk.Label(self.win, text="", fg=MUTED, bg=BG, font=self.font_small, anchor="w",
                                   justify=tk.LEFT, wraplength=int(450 * s), padx=0, bd=0)
        self.filter_btn = RoundedButton(self.win, text="", command=lambda: self.select(None), role="active",
                                        font=self.font_bold, padx=int(12 * s), pady=int(4 * s))
        add_tip(self.filter_btn, "Wieder alle Decks zeigen", s)
        self.results = ResultStrip(self.win, s, self._view_match, lambda m: self._covers.get(m.deck_code, ()),
                                   self.image_folder)
        self.results.pack(fill=tk.X, padx=edge, pady=(int(3 * s), 0))
        self.all_btn = RoundedButton(self.win, text="Alle Matches zeigen", command=self._show_all, role="primary",
                                     font=self.font_bold, padx=int(14 * s), pady=int(6 * s))

        self.details = tk.Frame(self.win, bg=BG)  # alles, was nur mit Matches im Zeitraum Sinn hat
        self.bars = RateBars(self.details, s)
        self.bars.pack(fill=tk.X, padx=edge, pady=(int(6 * s), 0))
        self.coin_label = tk.Label(self.details, text="", fg=MUTED, bg=BG, font=self.font_small, anchor="w",
                                   justify=tk.LEFT, wraplength=int(450 * s), padx=0, bd=0)
        self.chart = TrendChart(self.details, s)
        self.hero.on_colors = lambda colors: (self.chart.set_color(colors[0]), self.bars.set_color(colors[0]))
        self.list_segment = Segment(self.details, self._list_names(), self.list_name, self._set_list, s)
        self.list_segment.pack(anchor="w", padx=edge, pady=(int(6 * s), int(2 * s)))
        self.area = ScrollFrame(self.details, s)
        self.area.pack(fill=tk.BOTH, expand=True, padx=(edge, 0))
        self.canvas, self.inner = self.area.canvas, self.area.inner

    def _list_names(self) -> list:
        return [("opponents", f"Gegner-Decks {len(self._opponents)}"), ("decks", f"Decks {len(self._decks)}"),
                ("matches", f"Matches {len(self._matches)}")]

    # ── Filter ──
    def _set_mode(self, key: str) -> None:
        self.settings[MODE_KEY] = key
        self._filter_changed()

    def _set_period(self, key: str) -> None:
        self.settings[PERIOD_KEY] = key
        self._filter_changed()

    def _filter_changed(self) -> None:
        self.match_limit = MATCH_LIMIT
        self.save_settings()
        self.refresh()

    def _show_all(self) -> None:
        self.period_segment.set("all")
        self._set_period("all")

    def _set_list(self, name: str) -> None:
        self.settings[LIST_KEY] = name
        self.save_settings()
        self._show_list()

    def select(self, deck_name: Optional[str]) -> None:
        self.selected = None if deck_name == self.selected else deck_name
        self.match_limit = MATCH_LIMIT
        self.refresh()

    def _more_matches(self) -> None:
        pos = self.canvas.yview()[0]
        self.match_limit += MATCH_LIMIT
        self._show_list()
        self.canvas.update_idletasks()
        self.canvas.yview_moveto(pos)  # nicht nach oben springen

    # ── Inhalt ──
    def refresh(self) -> None:
        if self.closed:
            return
        self.mode_segment.set("all" if self.mode is None else "ranked")
        self.period_segment.set(self.period)
        since = period_start(self.period)
        try:
            with self.db.one_connection():
                self._decks = self.db.deck_win_stats(self.mode, since)
                if self.selected not in {d.deck_name for d in self._decks}:
                    self.selected = None
                stats = self.db.win_stats(self.selected, self.mode, since)
                self._matches = self.db.matches(self.selected, self.mode, 1_000_000, since)  # ganzer Zeitraum
                self._opponents = self.db.opponent_stats(self.selected, self.mode, since)
                self._pending = self.db.unconfirmed_dids()
                try:
                    self._replay_by_match = self.db.replay_starts_by_match()
                except Exception:  # ältere Datenbank ohne Mitschnitte
                    self._replay_by_match = {}
        except Exception as e:  # Datenbank gesperrt/defekt → Fenster bleibt benutzbar
            self._info(f"Matches nicht lesbar: {e}", BAD)
            return
        self._show_info()
        self._shown_matches = self._matches
        if self.selected:
            self.filter_btn.config(text=f"Nur {self.selected}  ✕")
            self.filter_btn.pack(anchor="w", padx=int(EDGE_PAD * self.s), pady=(0, int(6 * self.s)), before=self.results)
        else:
            self.filter_btn.pack_forget()
        if not stats.matches:
            self._show_empty()
            return
        self.all_btn.pack_forget()
        self.details.pack(fill=tk.BOTH, expand=True)
        self.note.set(f"{matches_text(stats.matches)}, zuletzt {when(stats.last_played, short=True)}")
        self._load_covers((m.deck_code, m.deck_name) for m in self._matches[:RESULTS])
        self.hero.picture_look(self._covers.get(self._matches[0].deck_code, ()))
        self.hero.set(stats, self._sum_text(stats))
        self.results.show(self._matches)
        self.bars.show(stats)
        self._show_coin(stats)
        if len(self._matches) >= TREND_MIN:
            self.chart.pack(fill=tk.X, padx=int(EDGE_PAD * self.s), before=self.list_segment)
            self.chart.show(trend(self._matches))
        else:
            self.chart.pack_forget()
        self.list_segment.set_options(self._list_names())
        self._show_list()

    @staticmethod
    def _sum_text(stats: WinStats) -> str:
        parts = [f"{stats.wins} {'Sieg' if stats.wins == 1 else 'Siege'}",
                 f"{stats.losses} {'Niederlage' if stats.losses == 1 else 'Niederlagen'}"]
        if stats.draws:
            parts.append(f"{stats.draws} Remis")
        return ", ".join(parts)

    def _show_empty(self) -> None:
        """Kein Match im Zeitraum: der letzte Spieltag und ein Weg zu allen Matches."""
        self.details.pack_forget()
        self.note.set("")
        last = self.db.matches(self.selected, self.mode, 1)
        if not last:
            self.hero.picture_look(())
            self.hero.set(WinStats(), "", "Noch keine Matches", "Jedes Duell wird am Ergebnis-Bildschirm erfasst.")
            self.results.show([])
            self.all_btn.pack_forget()
            return
        start = period_start("today", last[0].played_at)
        stats = self.db.win_stats(self.selected, self.mode, start)
        self._shown_matches = self.db.matches(self.selected, self.mode, 1_000_000, start)
        title = {"today": "Heute noch kein Match", "week": "Diese Woche noch kein Match",
                 "season": "Diesen Monat noch kein Match"}.get(self.period, "Kein Match")
        self._load_covers((m.deck_code, m.deck_name) for m in self._shown_matches[:RESULTS])
        self.hero.picture_look(self._covers.get(last[0].deck_code, ()))
        self.hero.set(stats, self._sum_text(stats), title, f"Zuletzt gespielt am "
                      f"{time.strftime('%d.%m.%Y', time.localtime(start))}: {self._sum_text(stats)}")
        self.results.show(self._shown_matches)
        self.all_btn.pack(anchor="w", padx=int(EDGE_PAD * self.s), pady=(int(16 * self.s), 0))

    def _info(self, text: str, color: str = MUTED) -> None:
        self.info_label.config(text=text, fg=color)
        if text:
            self.info_label.pack(fill=tk.X, pady=(0, int(6 * self.s)), padx=int(EDGE_PAD * self.s), after=self.hero)
        else:
            self.info_label.pack_forget()

    def _show_info(self) -> None:
        """Hinweis über der Zahl: Erfassung aus, oder die Match History sollte bald geöffnet werden."""
        if not self.tracking:
            self._info("Matches werden nur mit „Speicher lesen“ übernommen (Optionen → Karten lesen).", WARN)
            return
        count = len(self._pending)
        if count >= REMIND_AT[0]:  # im Fenster durchgehend, nicht nur bei 15/18 wie die Meldung
            self._info(history_reminder(count) or (
                f"{count} Matches seit dem letzten Blick in die Match History – bitte bald öffnen "
                f"(sie zeigt nur die letzten {HISTORY_SIZE}, sonst fehlen die Gegner-Decks)."), WARN)
        else:
            self._info("")

    def _show_coin(self, stats: WinStats) -> None:
        note = coin_note(stats, coin_streak(self._matches))
        if stats.coin_known:
            note = (f"Münzwurf {stats.coin_won} von {stats.coin_known} Mal gewonnen "
                    f"({rate_text(stats.coin_won, stats.coin_known)})" + (
                        ". " + note.replace("Münzwurf zuletzt", "Zuletzt") if note else ""))
        self.coin_label.config(text=note)
        if note:
            self.coin_label.pack(fill=tk.X, padx=int(EDGE_PAD * self.s), after=self.bars)
        else:
            self.coin_label.pack_forget()

    # ── Liste unten ──
    def _show_list(self) -> None:
        for child in self.inner.winfo_children():
            child.destroy()
        self.rows: List[CardRow] = []
        {"opponents": self._list_opponents, "decks": self._list_decks, "matches": self._list_matches}[self.list_name]()
        self.canvas.yview_moveto(0)

    def _empty_list(self, text: str) -> None:
        tk.Label(self.inner, text=text, fg=MUTED, bg=BG, font=self.font_small, wraplength=int(400 * self.s)).pack(
            fill=tk.X, pady=int(20 * self.s))

    def _load_covers(self, decks: Iterable[Tuple[str, str]]) -> None:
        """Titelkarten zu [(Deck-Code, Deckname)] merken, alle neuen mit einer Abfrage."""
        new = {code: name for code, name in decks if code and code not in self._covers}
        cards = {code: parse_deck_code(code) or [] for code in new}
        try:
            infos = self.db.infos({cid for ids in cards.values() for cid in ids}) if new else {}
        except Exception:  # Datenbank gerade gesperrt: ohne Bilder
            infos = {}
        for code, name in new.items():
            self._covers[code] = cover_cards(code, name.replace(" / ", ","), infos)

    def _list_opponents(self) -> None:
        if not self._opponents:
            self._empty_list("Noch keine Gegner-Decks bekannt.\nÖffne in Master Duel die Match History, dann kommen "
                             "sie dazu.")
            return
        last: Dict[str, str] = {}  # Gegner-Deck → Code aus dem letzten Match dagegen
        for match in self._matches:
            if match.opp_name and match.opp_code:
                last.setdefault(match.opp_name, match.opp_code)
        self._load_covers((code, name) for name, code in last.items())
        self.table = OpponentTable(self.inner, OPPONENT_COLUMNS, self.s, self.image_folder)
        self.table.pack(fill=tk.X)
        lines, rates = [], []
        for o in self._opponents:
            pairs = ((o.stats.wins, o.stats.matches), (o.stats.first_wins, o.stats.first),
                     (o.stats.second_wins, o.stats.second))
            lines.append(Line(o.opp_name, (record_text(o.stats), *(rate_text(*p) for p in pairs)),
                              few_text(o.stats.matches)))
            rates.append(tuple(wins / matches if matches else None for wins, matches in pairs))
        self.table.show_rates(lines, rates, [next(iter(self._covers.get(last.get(o.opp_name, ""), ())), "")
                                             for o in self._opponents])

    def _list_decks(self) -> None:
        self._load_covers((d.deck_code, d.deck_name) for d in self._decks)
        for deck in self._decks:
            stats, few = deck.stats, few_text(deck.stats.matches)
            row = CardRow(self.inner, Row(
                deck.deck_name or UNKNOWN_DECK,
                (f"„{deck.md_deck}“, " if deck.md_deck else "") + f"zuletzt {when(stats.last_played)}",
                pictures=self._covers.get(deck.deck_code, ()), fan=True,
                right=rate_text(stats.wins, stats.matches), right_color=MUTED if few else TEXT,
                right_note=f"{record_text(stats)}, {matches_text(stats.matches)}",
                action=("Ansehen", lambda d=deck: self._open(d)) if deck.deck_code else None),
                self.photos, self.s, command=lambda d=deck: self.select(d.deck_name))
            if few:
                add_tip(row, few, self.s)
            row.pack(fill=tk.X)
            if deck.deck_name == self.selected:
                row.select(True)
            self.rows.append(row)
        self.loader.want(cid for deck in self._decks for cid in self._covers.get(deck.deck_code, ()))

    def _pictures_ready(self) -> None:
        if self.list_name == "decks":
            for row in self.rows:
                row.draw()

    def _list_matches(self) -> None:
        shown = self._matches[:self.match_limit]
        for i, match in enumerate(shown):
            row = self._match_row(match, i)
            row.pack(fill=tk.X)
            self.rows.append(row)
        rest = len(self._matches) - len(shown)
        if rest > 0:
            self.more_btn = RoundedButton(self.inner, text=f"{min(MATCH_LIMIT, rest)} weitere (noch {rest})",
                                          command=self._more_matches, role="neutral", font=self.font_bold,
                                          padx=int(12 * self.s), pady=int(5 * self.s))
            self.more_btn.pack(pady=int(10 * self.s))

    def _match_row(self, match: MatchEntry, index: int = 0) -> CardRow:
        """Ergebnis, eigenes und gegnerisches Deck, Einzelheiten; rechts der Knopf zum Replay-Mitschnitt."""
        pending = match.did in self._pending
        title = match.deck_name or match.md_deck or ("Details folgen" if pending else UNKNOWN_DECK)
        if match.opp_name:  # bei gewähltem Deck steht es schon oben
            title = f"gegen {match.opp_name}" if self.selected else f"{title} gegen {match.opp_name}"
        details = [when(match.played_at, short=True)]
        if match.first is not None:
            details.append("Erster" if match.first else "Zweiter")
        if match.coin is not None:
            details.append("Münze gewonnen" if match.coin else "Münze verloren")
        if match.turns:
            details.append(f"{match.turns} Züge" if match.turns != 1 else "1 Zug")
        if match.finish == FINISH_SURRENDER:
            details.append("Aufgabe")
        if pending:
            details.append("Match History öffnen")
        replay = ("Replay", lambda: self.view_duel(index, replay=True)) if self._has_replay(match) else None
        return CardRow(self.inner, Row(title, ", ".join(details), mark=result_mark(match.result), action=replay), None,
                       self.s, command=lambda: self.view_duel(index), height=34)

    # ── Duell und Rückblick ──
    def _view_match(self, match: MatchEntry) -> None:
        self.view_duel(self._shown_matches.index(match))

    def _has_replay(self, match: MatchEntry) -> bool:
        """Gibt es einen Mitschnitt? (genaue Zuordnung: jeder Mitschnitt gehört zu genau einem Match)"""
        return match.did in self._replay_by_match

    def view_duel(self, index: int, replay: bool = False) -> None:
        """Duell-Übersicht für dieses Match (◀/▶ blättern); replay: mit Replay-Mitschnitt, sonst nur die Decklisten."""
        from duel_view import DuelView
        if self.duel is not None:
            self.duel.close()
        self.duel = DuelView(self.win, self.db, list(self._shown_matches), index, on_close=self._on_duel_closed,
                             replay=replay, settings=self.settings, save_settings=self.save_settings)

    def _on_duel_closed(self) -> None:
        self.duel = None

    def toggle_review(self) -> None:
        """Monatsrückblick öffnen bzw. schließen (liegt über diesem Fenster)."""
        if self.review is not None:
            self.review.close()  # ruft _on_review_closed
            return
        from review_panel import ReviewPanel
        self._cover = tk.Frame(self.win, bg=BG)  # deckt die Winrate-Ansicht ganz ab
        self._cover.place(x=0, y=0, relwidth=1, relheight=1)
        self.review = ReviewPanel(self._cover, self.db, self.settings, on_close=self._on_review_closed)
        pad = int(EDGE_PAD * self.s)
        self.review.win.place(x=pad, y=pad // 2, relwidth=1, width=-pad, relheight=1, height=-pad - pad // 2)
        self._note = self.note.get()
        self.note.set("")  # die Matches im Titel gehören zur Winrate-Ansicht

    def _on_review_closed(self) -> None:
        self.review = None
        self._cover.destroy()
        self.note.set(self._note)

    def _open(self, deck: DeckWinStats) -> None:
        self.on_open(deck.deck_name, deck.deck_code)

    # ── Zustand von außen ──
    def set_visible(self, visible: bool) -> None:
        if not self.closed:
            if self.duel is not None:
                self.duel.set_visible(visible)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.loader.close()
        if self.duel is not None:
            self.duel.close()
        if self.review is not None:
            self.review.close()
        self.win.destroy()
        self.on_close()
