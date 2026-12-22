"""
Verlauf (Symbolleiste im Deck-Fenster): alle importierten Decks, das letzte oben, mit Suche.

Gespeichert wird in der lokalen Datenbank (card_stats, Tabelle deck_history) – bleibt also auch nach
einem Neustart. Gesucht wird in Deck-Name, Archetypen und Kartennamen (englisch und in der Spielsprache);
mehrere Wörter müssen alle passen. Jede Zeile zeigt drei Karten des Decks und seine Winrate. Klick wählt das Deck; die
Leiste unten wirkt darauf: ansehen (im Deck-Fenster, Analyse aus dem Deck-Code), erneut importieren, Deck-Code
kopieren oder aus dem Verlauf löschen.
"""

import time
import tkinter as tk
from collections import Counter
from typing import Callable, Dict, List, Optional

import card_images
import md_layout
from card_db import CardMatch
from card_list import FAN_STEP, CardRow, ROW_CARD, Row
from card_stats import CardStatsDB, HistoryEntry
from dark_dialog import ask_choice
from deck_export import DeckScan, ExportedCard
from rounded_button import RoundedButton, icon_button
from starter_rules import EXTRA_FRAMES
from ui_parts import EDGE_PAD, Field, ScrollFrame, Strip, add_tip
from utils import parse_deck_code
from window_style import BG, MUTED, RAIL, SIZE_SMALL, SIZE_TEXT, SIZE_TITLE, TEXT, WARN, font

HINT = "Deck, Archetyp oder Karte suchen"
SEARCH, DELETE = "\uE721", "\uE74D"
BIG_CARD = (66, 96)     # Leiste unten
COPIED_MS = 1600        # so lange steht "Kopiert ✓" auf dem Knopf
FEW_MATCHES = 5         # darunter sagt eine Winrate wenig: gedämpft anzeigen
SHOWN = 50  # mehr Zeilen kosten spürbar Zeit; die Suche geht über alle
SEARCH_DELAY_MS = 150  # Erst suchen, wenn kurz nicht getippt wurde


def deck_from_history(code: str, db: CardStatsDB) -> DeckScan:
    """
    Deck aus einem gespeicherten Deck-Code wie einen Scan aufbauen (für die Analyse im Deck-Fenster).
    Main/Extra nach den Kartendaten, Reihenfolge wie im Code. Ohne Bildschirm: keine Positionen im Spiel.
    """
    ids = parse_deck_code(code)
    if not ids:
        raise ValueError("kein Deck-Code")
    zones = {"Main": [], "Extra": []}
    for cid in ids:
        info = db.info(cid)
        extra = info is not None and (info.frame or "").lower().startswith(EXTRA_FRAMES)
        name = info.name if info is not None else f"Karte {cid}"
        zone = "Extra" if extra else "Main"
        zones[zone].append(ExportedCard(zone, len(zones[zone]) + 1, name, CardMatch(cid, name, True)))
    layout = [(zone, [(0, 0)] * len(cards), md_layout.MIN_COLUMNS) for zone, cards in zones.items()]
    return DeckScan(None, layout, zones["Main"] + zones["Extra"], {})


def cover_cards(code: str, archetypes: str, infos: Dict[str, object]) -> List[str]:
    """Bis zu drei Karten, an denen man das Deck erkennt: die häufigsten seiner Archetypen, sonst die ersten Karten."""
    copies = Counter(parse_deck_code(code) or [])
    wanted = [a.strip().lower() for a in archetypes.split(",") if a.strip()]

    def rank(cid: str) -> tuple:
        info = infos.get(cid)
        name = f"{getattr(info, 'archetype', None) or ''} {getattr(info, 'name', '')}".lower()
        place = next((i for i, a in enumerate(wanted) if a in name), len(wanted))
        extra = (getattr(info, "frame", None) or "").lower().startswith(EXTRA_FRAMES)
        return place, extra, -copies[cid]
    return sorted(copies, key=rank)[:3]


def when(timestamp: float, short: bool = False) -> str:
    """'heute 14:32', 'gestern 09:10' oder '28.09.2026 18:05' (short: '28.09. 18:05')"""
    day = time.strftime("%Y-%m-%d", time.localtime(timestamp))
    today = time.strftime("%Y-%m-%d")
    yesterday = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
    clock = time.strftime("%H:%M", time.localtime(timestamp))
    if day == today:
        return f"heute {clock}"
    if day == yesterday:
        return f"gestern {clock}"
    return time.strftime("%d.%m. %H:%M" if short else "%d.%m.%Y %H:%M", time.localtime(timestamp))


class HistoryPanel:
    def __init__(self, master: tk.Misc, db: CardStatsDB, on_import: Callable[[str], None],
                 on_copy: Callable[[str], None], on_close: Callable[[], None],
                 on_open: Callable[[HistoryEntry], None] = lambda entry: None, state: Optional[dict] = None,
                 image_folder: str = card_images.FOLDER):
        self.master = master
        self.db = db
        self.on_open = on_open
        self.on_import = on_import
        self.on_copy = on_copy
        self.on_close = on_close
        self.closed = False
        self.entries: List[HistoryEntry] = []
        self._search_job = None
        self.selected: Optional[int] = None  # id des gewählten Decks
        self.state: dict = {}                # Auswahl, Suche, Scrollstand beim Schließen (für "← Übersicht")
        self._rows_by_id: Dict[int, CardRow] = {}
        self._covers: Dict[int, List[str]] = {}  # id → Passcodes der gezeigten Karten
        self._copied_job = None
        self.s = s = max(1.0, master.winfo_screenheight() / 1080.0)
        self.font_bold = font(SIZE_TEXT, s, bold=True)
        self.font_small = font(SIZE_SMALL, s)
        self.photos, self.big_photos = (
            card_images.PhotoCache(master, (int(w * s), int(h * s)), image_folder) for w, h in (ROW_CARD, BIG_CARD))

        self.win = tk.Frame(master, bg=BG)  # Ansicht im Deck-Fenster (extras_panel packt sie)
        self.note = tk.StringVar(master=self.win)
        self.loader = card_images.PictureLoader(self.win, [self.photos, self.big_photos], self._pictures_ready)
        self._build()
        if state:
            self.query.set(state.get("query", ""))
            self.selected = state.get("selected")
        self.refresh(scroll=(state or {}).get("scroll", 0.0))

    # ── Aufbau ──
    def _build(self) -> None:
        s = self.s
        edge = (0, int(EDGE_PAD * s))
        self.query = tk.StringVar(master=self.win)
        self.field = Field(self.win, self.query, HINT, s, SEARCH)
        self.field.pack(fill=tk.X, padx=edge, pady=(0, int(6 * s)))
        self.search = self.field.entry
        self.query.trace_add("write", lambda *_: self._on_query_changed())
        # Leiste unten: das gewählte Deck
        self.strip = Strip(self.win, s)
        self.action_buttons: Dict[str, RoundedButton] = {}
        self.area = ScrollFrame(self.win, s)
        self.area.pack(fill=tk.BOTH, expand=True)
        self.canvas, self.inner = self.area.canvas, self.area.inner

    def _pictures_ready(self) -> None:
        for row in self._rows_by_id.values():
            row.draw()
        self._draw_cover()

    # ── Liste ──
    def _on_query_changed(self) -> None:
        self._cancel_search()
        self._search_job = self.win.after(SEARCH_DELAY_MS, self.refresh)

    def _cancel_search(self) -> None:
        """Ausstehende Such-Verzögerung abbrechen (sonst feuert sie doppelt bzw. nach dem Schließen: Tcl-Fehler)."""
        if self._search_job is not None:
            self.win.after_cancel(self._search_job)
        self._search_job = None

    def _show_count(self) -> None:
        query, count = self.query.get().strip(), len(self.entries)
        self.note.set(f"{count} Treffer für „{query}“" if query else
                      f"{count} Deck{'' if count == 1 else 's'}, das letzte oben")

    def _load_details(self, entries: List[HistoryEntry]) -> Dict[str, object]:
        """Erkennungskarten der Decks (gemerkt) und die Winrate je Deckname."""
        new = [e for e in entries if e.id not in self._covers]
        try:
            infos = self.db.infos({cid for e in new for cid in (parse_deck_code(e.code) or [])}) if new else {}
            stats = {d.deck_name: d.stats for d in self.db.deck_win_stats()}
        except Exception:  # Datenbank gerade gesperrt: Liste ohne Bilder und Winrate
            infos, stats = {}, {}
        for entry in new:
            self._covers[entry.id] = cover_cards(entry.code, entry.archetypes, infos)
        return stats

    def refresh(self, scroll: float = 0.0) -> None:
        self._cancel_search()
        if self.closed:
            return
        query = self.query.get().strip()
        try:
            self.entries = self.db.history(query)
        except Exception as e:  # Datenbank gesperrt/defekt → Fenster bleibt benutzbar
            self.entries = []
            error = f"Verlauf nicht lesbar: {e}"
            self.note.set("")
        else:
            error = ""
            self._show_count()
        for child in self.inner.winfo_children():
            child.destroy()
        if not self.entries:
            text = error or ("Nichts gefunden" if query else
                             "Noch keine Decks importiert.\nJeder Import landet hier und lässt sich wiederholen.")
            tk.Label(self.inner, text=text, fg=WARN if error else MUTED, bg=BG, font=self.font_small,
                     wraplength=int(400 * self.s)).pack(fill=tk.X, pady=int(24 * self.s))
        shown = self.entries[:SHOWN]
        stats = self._load_details(shown)
        self._rows_by_id = {entry.id: self._add_row(entry, stats.get(entry.name)) for entry in shown}
        self.rows = list(self._rows_by_id.values())
        if self.selected not in self._rows_by_id:  # gewähltes Deck nicht mehr sichtbar (Suche): das oberste
            self.selected = shown[0].id if shown else None
        if len(self.entries) > SHOWN:
            tk.Label(self.inner, text=f"+ {len(self.entries) - SHOWN} weitere – Suche nutzen", fg=MUTED, bg=BG,
                     font=self.font_small).pack(pady=int(8 * self.s))
        self.loader.want(cid for entry in shown for cid in self._covers[entry.id])
        self._paint_all()
        self._show_selected()
        if scroll:  # erst nach dem Layout (der Scrollbereich kennt die Zeilen dann)
            self.win.after(20, lambda: None if self.closed else self.canvas.yview_moveto(scroll))
        else:
            self.canvas.yview_moveto(0)

    def _add_row(self, entry: HistoryEntry, stats) -> CardRow:
        matches = stats.matches if stats is not None else 0
        details = when(entry.imported_at) + (f", {entry.times}× importiert" if entry.times > 1 else "")
        row = CardRow(self.inner, Row(
            entry.name, details, warn="mit Lücken importiert" if entry.result != "ok" else "",
            pictures=self._covers[entry.id], fan=True,
            right=f"{stats.wins / matches * 100:.0f} %" if matches else "",
            right_color=MUTED if matches < FEW_MATCHES else TEXT,
            right_note=(f"{matches} Match" if matches == 1 else f"{matches} Matches") if matches else "keine Matches"),
            self.photos, self.s, command=lambda: self._select(entry.id))
        if 0 < matches < FEW_MATCHES:
            add_tip(row, f"Erst {matches} von {FEW_MATCHES} Matches: nur eine grobe Richtung", self.s)
        row.pack(fill=tk.X)
        return row

    def _paint_all(self) -> None:
        for entry_id, row in self._rows_by_id.items():
            if row.selected != (entry_id == self.selected):
                row.select(entry_id == self.selected)

    def _select(self, entry_id: int) -> None:
        if entry_id != self.selected:
            self.selected = entry_id
            self._paint_all()
            self._show_selected()

    # ── Leiste unten ──
    def _entry(self) -> Optional[HistoryEntry]:
        return next((e for e in self.entries if e.id == self.selected), None)

    def _show_selected(self) -> None:
        """Das gewählte Deck mit großen Bildern und den Knöpfen."""
        s, entry = self.s, self._entry()
        self.action_buttons.clear()
        if entry is None:
            self.strip.pack_forget()
            return
        self.strip.pack(side=tk.BOTTOM, fill=tk.X, padx=(0, int(EDGE_PAD * s)), pady=(int(8 * s), 0), before=self.area)
        box = self.strip.content()
        w, h = self.big_photos.size
        self.cover = tk.Canvas(box, width=w + 2 * int(FAN_STEP * 1.6 * s), height=h, bg=RAIL, highlightthickness=0,
                               bd=0)
        self.cover.pack(side=tk.LEFT, anchor="n")
        self._draw_cover()
        text = tk.Frame(box, bg=RAIL)
        text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(int(14 * s), 0))
        tk.Label(text, text=entry.name, fg=TEXT, bg=RAIL, font=font(SIZE_TITLE, s, bold=True), anchor="w", padx=0,
                 bd=0).pack(fill=tk.X)
        tk.Label(text, text=f"{entry.main} Main, {entry.extra} Extra, {when(entry.imported_at)}", fg=MUTED, bg=RAIL,
                 font=self.font_small, anchor="w", padx=0, bd=0).pack(fill=tk.X, pady=(int(2 * s), 0))
        bar = tk.Frame(text, bg=RAIL)
        bar.pack(side=tk.BOTTOM, fill=tk.X)
        for label, role, action in (("Ansehen", "neutral", self._open), ("Importieren", "primary", self._import),
                                    ("Code kopieren", "neutral", self._copy)):
            button = RoundedButton(bar, text=label, command=lambda a=action: self._act(a), role=role,
                                   font=self.font_bold, padx=int(11 * s), pady=int(5 * s))
            button.pack(side=tk.LEFT, padx=(0, int(8 * s)))
            self.action_buttons[label] = button
        delete = icon_button(bar, DELETE, lambda: self._act(self._delete), s, role="danger")
        delete.pack(side=tk.RIGHT)
        add_tip(delete, "Aus dem Verlauf löschen", s)
        self.action_buttons["Löschen"] = delete

    def _draw_cover(self) -> None:
        entry = self._entry()
        if entry is None:
            return
        self.cover.delete("all")
        for i in reversed(range(len(self._covers.get(entry.id, ())))):  # die erste Karte liegt vorn
            photo = self.big_photos.get(self._covers[entry.id][i])
            if photo is not None:
                self.cover.create_image(i * int(FAN_STEP * 1.6 * self.s), 0, image=photo, anchor="nw")

    def _act(self, action: Callable[[HistoryEntry], None]) -> None:
        entry = self._entry()
        if entry is not None:
            action(entry)

    def get_state(self) -> dict:
        return {"query": self.query.get(), "selected": self.selected, "scroll": self.canvas.yview()[0]}

    def _open(self, entry: HistoryEntry) -> None:
        self.close()
        self.on_open(entry)

    def _import(self, entry: HistoryEntry) -> None:
        code = entry.code
        self.close()
        self.on_import(code)

    def _copy(self, entry: HistoryEntry) -> None:
        self.on_copy(entry.code)
        button = self.action_buttons["Code kopieren"]
        button.config(text="Kopiert ✓")
        if self._copied_job is not None:
            self.win.after_cancel(self._copied_job)

        def restore() -> None:
            self._copied_job = None
            if button.winfo_exists():
                button.config(text="Code kopieren")
        self._copied_job = self.win.after(COPIED_MS, restore)

    def _delete(self, entry: HistoryEntry) -> None:
        if not ask_choice(self.master, "Deck löschen", f"„{entry.name}“ ({when(entry.imported_at)}) löschen?",
                          [("Löschen", True, "danger"), ("Abbrechen", None, "neutral")], kind="warning"):
            return
        self.db.delete_history(entry.id)
        self.selected = None
        self.refresh()

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self._cancel_search()
        self.loader.close()
        if self._copied_job is not None:
            self.win.after_cancel(self._copied_job)
        try:
            self.state = self.get_state()
        except tk.TclError:
            pass
        self.win.destroy()
        self.on_close()
