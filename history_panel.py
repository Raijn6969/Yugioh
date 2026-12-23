"""
Verlauf (Symbolleiste im Deck-Fenster): alle importierten Decks, das letzte oben, mit Suche.

Gespeichert wird in der lokalen Datenbank (card_stats, Tabelle deck_history) – bleibt also auch nach
einem Neustart. Gesucht wird in Deck-Name, Archetypen und Kartennamen (englisch und in der Spielsprache);
mehrere Wörter müssen alle passen. Jede Zeile zeigt drei Karten des Decks als Bildstreifen und seine Winrate. Klick wählt
das Deck: Die Zeile klappt auf und bietet an, es erneut zu importieren, anzusehen (im Deck-Fenster, Analyse aus dem
Deck-Code), den Deck-Code zu kopieren oder es aus dem Verlauf zu löschen; der Kopf nimmt die Farbe des Decks an.
"""

import time
import tkinter as tk
from collections import Counter
from typing import Callable, Dict, List, Optional, Tuple

from PIL import Image, ImageTk

import artwork
import card_images
import foil
import glow
import md_layout
import motion
from card_db import CardMatch
from card_stats import CardStatsDB, HistoryEntry
from dark_dialog import ask_choice
from deck_export import DeckScan, ExportedCard
from rounded_button import RoundedButton, icon_button, shared_body
from starter_rules import EXTRA_FRAMES
from ui_parts import EDGE_PAD, IDLE, PRESSED, Field, ScrollFrame, add_tip, clickable
from utils import parse_deck_code
from window_style import (BG, MUTED, RADIUS, RAIL, SIZE_SMALL, SIZE_TEXT, SIZE_TITLE, TEXT, WARN, font,
                          shared_font)

HINT = "Deck, Archetyp oder Karte suchen"
SEARCH, DELETE = "\uE721", "\uE74D"
ROW, ROW_OPEN = 72, 114  # Zeilenhöhe, gewählt
VISIBLE = 10            # so viele Zeilen sind nach dem Öffnen höchstens zu sehen
BAND, STRIP = 300, 112  # Kartenbilder rechts in der Zeile: Breite, Streifen
HEAD_FROM, HEAD_TO = 43, 90  # die Suche liegt im unteren Teil des Kopfbildes
COPIED_MS = 1600        # so lange steht "Kopiert ✓" auf dem Knopf
PRESS_LIGHT = .07       # so viel heller wird eine gedrückte Zeile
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
    return covers(Counter(parse_deck_code(code) or []), archetypes, infos)


def covers(copies: Counter, archetypes: str, infos: Dict[str, object]) -> List[str]:
    """Bis zu drei Karten, an denen man das Deck erkennt: die häufigsten seiner Archetypen, sonst die ersten Karten."""
    wanted = [a.strip().lower() for a in archetypes.split(",") if a.strip()]

    def rank(cid: str) -> tuple:
        info = infos.get(cid)
        name = f"{getattr(info, 'archetype', None) or ''} {getattr(info, 'name', '')}".lower()
        place = next((i for i, a in enumerate(wanted) if a in name), len(wanted))
        extra = (getattr(info, "frame", None) or "").lower().startswith(EXTRA_FRAMES)
        return place, extra, -copies[cid]
    chosen = sorted(copies, key=rank)[:3]
    artwork.PENDULUM.update(c for c in chosen if "pendulum" in (getattr(infos.get(c), "frame", None) or "").lower())
    return chosen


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


class DeckRow(tk.Canvas):
    """Ein Deck im Verlauf: Name und Datum, rechts seine Karten als schräge Streifen und die Winrate. In Ruhe sind die
    Bilder gedämpft, unter der Maus und gewählt voll; gewählt klappt die Zeile auf und nimmt die Deckfarbe an."""

    def __init__(self, master: tk.Misc, scale: float, title: str, text: str, warn: str, rate: str, matches: int,
                 few: bool, command: Callable[[], None], painter: artwork.Painter):
        self.s, self.title, self.rate, self.matches, self.few = scale, title, rate, matches, few
        self.text, self.warn = text, warn
        super().__init__(master, bg=BG, highlightthickness=0, bd=0, height=int(ROW * scale), cursor="hand2")
        self.selected = False
        self.colors = artwork.NEUTRAL
        self.full: Optional[Image.Image] = None   # Streifen, volle Farben
        self.calm: Optional[Image.Image] = None
        self._glow = self._open = 0.0             # 0…1: Bilder voll bzw. Zeile aufgeklappt
        self._hover = self._pressed = False
        self._width = 0
        self._shown_glow = None
        self._ground = self._band = self._glow_tween = self._open_tween = None
        self._ground_picture = self._on_ground = None
        self.painter = painter
        self.shine: Optional[foil.Shine] = None   # Folienglanz der gewählten Zeile
        self.buttons: List[tk.Widget] = []
        self._rate_items: List[tuple] = []
        self.bind("<Configure>", self._on_configure)
        clickable(self, command, self._show_state)
        self.bind("<Motion>", self._on_motion, add="+")
        self.bind("<Leave>", lambda e: self.shine and self.shine.rest(), add="+")
        self.bind("<Destroy>", lambda e: self.shine and self.shine.stop(), add="+")

    def set_picture(self, result: tuple) -> None:
        """(volle, ruhige Streifen, Deckfarben) vom Painter."""
        if self.winfo_exists():
            self._drop_shine()
            self.full, self.calm, self.colors = result
            self._on_ground = None
            self._shown_glow = None
            if self._width:  # sonst zeichnet gleich _on_configure
                self.draw()
            self._want_shine()

    # ── Folienglanz ──
    def _want_shine(self) -> None:
        full, scale = self.full, self.s
        if not self.selected or self.shine is not None or not self._width or full is None or full.getbbox() is None:
            return
        plain, alpha = self._solid()[1], full.getchannel("A")

        def deliver(pictures: foil.Frames) -> None:
            if self.winfo_exists() and self.selected and self.shine is None and self.full is full:
                self.shine = foil.Shine(self, plain, pictures, lambda picture: self._paint_band())
            else:
                pictures.stop()
        self.painter.want(None, (), lambda: foil.Frames(
            full, scale, lambda shiny: Image.composite(shiny, plain, alpha)), deliver)

    def _drop_shine(self) -> None:
        if self.shine is not None:
            self.shine.stop()
            self.shine = None

    def _on_motion(self, event) -> None:
        if self.shine is not None and self.selected:
            left, top = self.coords("band")
            self.shine.follow(event.x - round(left) + self.full.width, event.y - round(top))

    # ── Zustand ──
    def _show_state(self, state: int) -> None:
        """Unter der Maus volle Bilder, gedrückt hellt sich die Zeile auf (die gewählte nicht: ein Klick ändert nichts)."""
        self._hover = state != IDLE
        self._pressed = state == PRESSED and not self.selected
        self.config(bg=motion.mix(BG, "#ffffff", PRESS_LIGHT) if self._pressed else BG)
        self._fade()
        self._paint_band()

    def _fade(self) -> None:
        start, end = self._glow, float(self._hover or self.selected)
        if self._glow_tween is not None:
            self._glow_tween.cancel()

        def step(q: float) -> None:
            self._glow = start + (end - start) * q
            if q >= 1 and not self.selected:
                self._drop_shine()
            self._paint_band()
        self._glow_tween = motion.tween(self, motion.STANDARD, step)

    def select(self, on: bool, animate: bool = True) -> None:
        self.selected = on
        self._fade()
        start, end = self._open, float(on)
        if self._open_tween is not None:
            self._open_tween.cancel()
        if not on:
            for button in self.buttons:
                button.destroy()
            self.buttons = []
        if on and self._width:
            self.draw()
        self._want_shine()

        def step(q: float) -> None:
            self._open = start + (end - start) * q
            self.config(height=int((ROW + (ROW_OPEN - ROW) * self._open) * self.s))
            self._place()
            if q >= 1:
                self.draw()
        self._open_tween = motion.tween(self, 260 if animate else 0, step)

    def add_buttons(self, buttons: List[tk.Widget]) -> None:
        """Knöpfe der gewählten Zeile (Kinder dieser Zeichenfläche), von links nach rechts."""
        self.buttons, x, y = buttons, int(EDGE_PAD * self.s), int(69 * self.s)
        for button in buttons:
            button.place(x=x, y=y)
            x += button.winfo_reqwidth() + int(7 * self.s)
        self._settle()

    # ── Zeichnen ──
    def _on_configure(self, event) -> None:
        if event.width != self._width:
            self._width = event.width
            self._drop_shine()
            self.draw()
            self._want_shine()

    def _solid(self) -> Tuple[Image.Image, Image.Image]:
        """(ruhige, volle Streifen) auf dem Grund der Zeile: ohne Durchsichtigkeit zeigt Tk sie zehnmal schneller."""
        if self._on_ground is None:
            size, left = self.full.size, self._width - self.full.width
            ground = (self._ground_picture.crop((left, 0, self._width, size[1])) if self._ground_picture is not None
                      else Image.new("RGB", size, BG))
            self._on_ground = tuple(Image.composite(p.convert("RGB"), ground, p.getchannel("A"))
                                    for p in (self.calm, self.full))
        return self._on_ground

    def _paint_band(self) -> None:
        if self.full is None or not self._width:
            return
        calm, plain = self._solid()
        full = self.shine.image if self.shine is not None else plain
        glow = 1 if self.selected and self.shine is not None else self._glow
        if (glow, self._pressed, id(full)) == self._shown_glow:  # das Bild steht schon (jedes neue kostet 2 ms)
            self.itemconfigure("band", image=self._band)
            return
        self._shown_glow, self._shown = (glow, self._pressed, id(full)), full  # _shown hält die id gültig
        picture = full if glow == 1 else calm if glow == 0 else Image.blend(calm, full, glow)
        if self._pressed:
            picture = Image.blend(picture, Image.new("RGB", picture.size, "#ffffff"), PRESS_LIGHT)
        if self._band is None:
            self._band = ImageTk.PhotoImage(picture, master=self)
        else:
            self._band.paste(picture)
        self.itemconfigure("band", image=self._band)

    def _place(self) -> None:
        """Bild und Winrate halten sich beim Aufklappen am unteren Rand bzw. in der Mitte."""
        height = int(self.cget("height"))
        self.coords("band", self._width, -round((int(ROW_OPEN * self.s) - height) * .35))
        self.coords("line", 0, height - 1, self._width, height - 1)
        for item, dx, dy in self._rate_items:
            self.coords(item, self._width - dx, height - dy)

    def draw(self) -> None:
        self.delete("all")
        s, pad = self.s, int(EDGE_PAD * self.s)
        self._width = width = self.winfo_width() if self.winfo_width() > 1 else int(480 * s)
        height = int(ROW_OPEN * s)
        self._rate_items: List[tuple] = []
        self._on_ground = self._ground_picture = None
        if self.selected:
            if glow.ON:
                ground = glow.spots((width, height), self.colors[0], BG, (
                    (0, height / 2, width * .07, height * .8, .5), (0, height / 2, width * .6, height * .95, .36)))
            else:
                ground = artwork.gradient((width, height), self.colors[1], BG, vertical=False)
            self._ground_picture = ground
            self._ground = ImageTk.PhotoImage(ground, master=self)
            self.create_image(0, 0, image=self._ground, anchor="nw")
        self.create_image(width, 0, anchor="ne", tags="band")
        self._paint_band()
        if self.selected:
            self.create_rectangle(0, 0, max(3, int(4 * s)), height, fill=self.colors[0], width=0)
        strong, small = font(SIZE_TITLE, s, bold=True), font(SIZE_SMALL, s)
        room = width - int((BAND * .8 if self.full is not None else 90) * s)
        title = artwork.shorten(self.title, max(room, int(width * .56)), shared_font(self, strong).measure)
        for shadow in (1, 0):  # Schatten: der Name kann über das Bild reichen
            self.create_text(pad + shadow, int(13 * s) + shadow, text=title, anchor="nw", font=strong,
                             fill="#0f1012" if shadow else TEXT)
        line = self.create_text(pad, int(37 * s), text=self.text, anchor="nw", font=small,
                                fill=artwork.SOFT if self.selected else MUTED)
        if self.warn:
            self.create_text(self.bbox(line)[2] + int(8 * s), int(37 * s), text=self.warn, anchor="nw", font=small,
                             fill=WARN)
        self._draw_rate(strong, small)
        self.create_line(0, 0, 0, 0, fill="#121315", tags="line")
        self._place()
        self._settle()

    def _draw_rate(self, strong: tuple, small: tuple) -> None:
        """Schild unten rechts: Winrate und Zahl der Matches."""
        if not self.matches:
            return
        s = self.s
        measure = shared_font(self, strong).measure, shared_font(self, small).measure
        text, count = self.rate, f"Winrate, {self.matches} Match{'es' if self.matches != 1 else ''}"
        w, h = measure[0](text) + measure[1](count) + int(21 * s), int(25 * s)
        x, y = int(12 * s), int(9 * s)
        self._plate = shared_body(self, w, h, RADIUS, RAIL, RAIL, RAIL)
        right = x + w
        for item, dx, dy in (
                (self.create_image(0, 0, image=self._plate, anchor="sw"), right, y),
                (self.create_text(0, 0, text=text, font=strong, fill=MUTED if self.few else TEXT, anchor="w"),
                 right - int(8 * s), y + h // 2),
                (self.create_text(0, 0, text=count, font=small, fill=MUTED, anchor="e"), x + int(8 * s),
                 y + h // 2)):
            self._rate_items.append((item, dx, dy))

    def _settle(self) -> None:
        """Ecken der Knöpfe an den Verlauf anpassen."""
        for button in self.buttons:
            spot = (button.winfo_x() + button.winfo_reqwidth() // 2, button.winfo_y() + button.winfo_reqheight() // 2)
            picture = self._ground_picture
            button.set_background("#%02x%02x%02x" % picture.getpixel(
                tuple(min(v, limit - 1) for v, limit in zip(spot, picture.size))))

    def texts(self) -> List[str]:
        """Alle Texte der Zeile (für Tests)."""
        if not self.find_all():
            self.draw()
        return [self.itemcget(i, "text") for i in self.find_all() if self.type(i) == "text" and
                self.itemcget(i, "fill") != "#0f1012"]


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
        self._rows_by_id: Dict[int, DeckRow] = {}
        self._covers: Dict[int, List[str]] = {}  # id → Passcodes der gezeigten Karten
        self._copied_job = None
        self.s = s = max(1.0, master.winfo_screenheight() / 1080.0)
        self.font_bold = font(SIZE_TEXT, s, bold=True)
        self.font_small = font(SIZE_SMALL, s)
        self.folder = image_folder

        self.win = tk.Frame(master, bg=BG)  # Ansicht im Deck-Fenster (extras_panel packt sie)
        self.note = tk.StringVar(master=self.win)
        self.painter = artwork.Painter(self.win, image_folder)
        self._build()
        if state:
            self.query.set(state.get("query", ""))
            self.selected = state.get("selected")
        self.refresh(scroll=(state or {}).get("scroll", 0.0))

    # ── Aufbau ──
    def _build(self) -> None:
        s = self.s
        pad = int(EDGE_PAD * s)
        self.query = tk.StringVar(master=self.win)
        self.banner = artwork.Banner(self.win, s, HEAD_TO - HEAD_FROM, top=HEAD_FROM, width=self.master.winfo_width(),
                                     folder=self.folder)
        self.banner.pack(fill=tk.X)
        self.field = Field(self.banner, self.query, HINT, s, SEARCH)
        self.field.place(x=pad, y=int(3 * s), relwidth=1, width=-2 * pad)
        self.search = self.field.entry
        self.query.trace_add("write", lambda *_: self._on_query_changed())
        self.action_buttons: Dict[str, tk.Widget] = {}  # Knöpfe der gewählten Zeile
        self.area = ScrollFrame(self.win, s)
        self.area.pack(fill=tk.BOTH, expand=True)
        self.canvas, self.inner = self.area.canvas, self.area.inner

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
        for i, (entry_id, row) in enumerate(self._rows_by_id.items()):
            self._want_picture(row, tuple(self._covers[entry_id]), later=i >= VISIBLE)
        self._paint_all(animate=False)
        if scroll:  # erst nach dem Layout (der Scrollbereich kennt die Zeilen dann)
            self.win.after(20, lambda: None if self.closed else self.canvas.yview_moveto(scroll))
        else:
            self.canvas.yview_moveto(0)

    def _want_picture(self, row: DeckRow, codes: tuple, later: bool) -> None:
        size, strip, folder = (int(BAND * self.s), int(ROW_OPEN * self.s)), int(STRIP * self.s), self.folder
        lean = 24 * self.s * ROW_OPEN / ROW  # so schräg wie im Kopf, obwohl das Bild höher ist

        def make() -> tuple:
            full = artwork.strips(codes, size, strip, lean, (0, .48), folder)
            return full, artwork.calm(full), artwork.deck_color(codes, folder)
        self.painter.want(("row", codes, size), codes, make, row.set_picture, later)

    def _add_row(self, entry: HistoryEntry, stats) -> DeckRow:
        matches = stats.matches if stats is not None else 0
        details = when(entry.imported_at) + (f", {entry.times}× importiert" if entry.times > 1 else "")
        few = 0 < matches < FEW_MATCHES
        row = DeckRow(self.inner, self.s, entry.name, details, "mit Lücken" if entry.result != "ok" else "",
                      f"{stats.wins / matches * 100:.0f} %" if matches else "", matches, few,
                      command=lambda: self._select(entry.id), painter=self.painter)
        add_tip(row, f"Erst {matches} von {FEW_MATCHES} Matches: nur eine grobe Richtung" if few else
                f"{entry.main} Main, {entry.extra} Extra" + (f", {matches} Matches" if matches else ""), self.s)
        row.pack(fill=tk.X)
        return row

    def _paint_all(self, animate: bool = True) -> None:
        for entry_id, row in self._rows_by_id.items():
            if row.selected != (entry_id == self.selected):
                row.select(entry_id == self.selected, animate)
        self._show_selected()

    def _select(self, entry_id: int) -> None:
        if entry_id != self.selected:
            self.selected = entry_id
            self._paint_all()

    # ── Das gewählte Deck ──
    def _entry(self) -> Optional[HistoryEntry]:
        return next((e for e in self.entries if e.id == self.selected), None)

    def _show_selected(self) -> None:
        """Knöpfe in die gewählte Zeile, Deckfarbe in den Kopf."""
        s, entry = self.s, self._entry()
        self.action_buttons.clear()
        codes = tuple(self._covers.get(entry.id, ())) if entry is not None else ()
        self.banner.show(artwork.Look(codes, HEAD_TO, pictures=False))
        if entry is None:
            return
        row = self._rows_by_id[entry.id]
        for key, label, role, action in (("Importieren", "Importieren", "primary", self._import),
                                         ("Ansehen", "Ansehen", "neutral", self._open),
                                         ("Code kopieren", "Code", "neutral", self._copy)):
            self.action_buttons[key] = RoundedButton(row, text=label, command=lambda a=action: self._act(a), role=role,
                                                     font=self.font_bold, padx=int(12 * s), pady=int(5 * s))
        delete = icon_button(row, DELETE, lambda: self._act(self._delete), s, role="danger")
        add_tip(self.action_buttons["Code kopieren"], "Deck-Code in die Zwischenablage", s)
        add_tip(delete, "Aus dem Verlauf löschen", s)
        self.action_buttons["Löschen"] = delete
        row.add_buttons(list(self.action_buttons.values()))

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
        self._rows_by_id[entry.id].add_buttons(list(self.action_buttons.values()))  # der Knopf ist jetzt breiter
        if self._copied_job is not None:
            self.win.after_cancel(self._copied_job)

        def restore() -> None:
            self._copied_job = None
            if button.winfo_exists():
                button.config(text="Code")
                self._rows_by_id[entry.id].add_buttons(list(self.action_buttons.values()))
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
        self.painter.close()
        if self._copied_job is not None:
            self.win.after_cancel(self._copied_job)
        try:
            self.state = self.get_state()
        except tk.TclError:
            pass
        self.win.destroy()
        self.on_close()
