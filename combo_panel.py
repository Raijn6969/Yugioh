"""
Combos (Symbolleiste im Deck-Fenster): die Community-Combos von Master Duel Meta zum angezeigten Deck.

Die Liste zeigt je Combo die Startkarten als kleine Bilder, die Starthand, die Chance darauf (als Erster, 5 Karten) und
fehlende Karten; standardmäßig nur die Combos, die das Deck spielen kann. Klick auf eine Combo zeigt die ganze Linie:
Starthand, Schritte (jeder Schritt eine Bildzeile, dazwischen die Verbinder) mit Verzweigungen, das Endboard als Bilder
und die Handtraps, gegen die sie durchspielt. Geladen wird im Hintergrund (mdm_combos: einmal online, danach aus der
Datenbank), bei Hybrid-Decks lässt sich zwischen den Deck-Typen umschalten.

Gezeichnet wird auf Zeichenflächen (eine je Zeile bzw. Schritt) statt aus vielen Widgets (siehe card_grid). Die Bilder
der Startkarten lädt der Worker mit den Combos; die der Schritte und des Endboards erst beim Öffnen einer Combo (die
Ansicht erscheint sofort mit Platzhaltern und wird neu gezeichnet, sobald die Bilder da sind).
"""

import re
import threading
import tkinter as tk
import tkinter.font as tkfont
import webbrowser
from typing import Callable, Dict, Iterator, List, Optional, Tuple
from urllib.parse import quote

import card_images
import mdm_combos
from card_grid import CardGrid
from card_list import CardRow, ROW_CARD, Row
from card_stats import name_key
from history_panel import when
from rounded_button import RoundedButton, icon_button
from ui_parts import EDGE_PAD, ScrollFrame, Segment, Skeleton, add_tip, card_tip
from window_style import (BAD, BG, GOOD, INFO, MUTED, PANEL, SIZE_HEAD, SIZE_SMALL, SIZE_TEXT, TEXT, WARN,
                          font)

POLL_MS = 15
COLUMNS = 6             # Startkarten pro Reihe in der Detailansicht
CARD_SIZE = (66, 96)    # Bildgröße bei 1080p: Starthand in der Detailansicht
REFRESH = "\uE72C"      # Symbol "Aktualisieren"
STEP_SIZE = (46, 67)    # … Karten der Schritte und des Endboards
MAX_LIST_CARDS = 5      # Startkarten, die die Zeile der Liste als Bilder zeigt
INDENT = 14             # Einrückung je Ebene bei 1080p
GOOD_ODDS = 0.5         # ab dieser Chance grün
# Attribute für die Platzhalter ("Any FIRE monster"): Farbe und Kanji wie das Symbol im Spiel (selbst gezeichnet)
ATTRIBUTES = {"FIRE": ("#d32f2f", "炎"), "WATER": ("#1e88e5", "水"), "EARTH": ("#795548", "地"),
              "WIND": ("#2e7d32", "風"), "LIGHT": ("#f9a825", "光"), "DARK": ("#6a1b9a", "闇"),
              "DIVINE": ("#ff8f00", "神")}
ATTRIBUTE_RE = re.compile(r"\b(non[- ]?)?(fire|water|earth|wind|light|dark|divine)\b", re.I)
KANJI_FONTS = ("Yu Gothic UI", "Meiryo", "MS Gothic")
_kanji_font: List[Optional[str]] = []   # einmal ermittelt (None = keine passende Schrift)
MDM_DECK_URL = "https://www.masterduelmeta.com/tier-list/deck-types/{name}"


def hand_text(combo: mdm_combos.Combo) -> str:
    """'Elfnote Tinia + beliebig (Non-FIRE)' – Platzhalter mit dem gekürzten Text von Master Duel Meta."""
    parts = []
    for card in combo.start:
        generic = re.sub(r"\s+monster$", "", re.sub(r"^any\s+", "", card.generic.strip(), flags=re.I),
                         flags=re.I) or "Karte"
        parts.append(card.name or f"beliebig ({generic})")
    return " + ".join(parts) or "–"


def repeats_title(combo: mdm_combos.Combo) -> bool:
    """Die Startkarten stehen schon im Titel (z.B. „A + B“ bzw. „A 1 card combo“): keine zweite Zeile dafür."""
    return hand_text(combo).lower() in combo.title.lower()


def attributes(text: str) -> List[Tuple[str, bool]]:
    """Attribute im Platzhalter-Text in Reihenfolge, ohne Doppelte: "Non-FIRE" → [("FIRE", True)] (True = verneint)."""
    found: Dict[str, bool] = {}
    for match in ATTRIBUTE_RE.finditer(text):
        found.setdefault(match.group(2).upper(), bool(match.group(1)))
    return list(found.items())


def kanji_font() -> Optional[str]:
    """Erste vorhandene Schrift mit Kanji (None: keine – dann stehen zwei Buchstaben im Symbol)."""
    if not _kanji_font:
        families = set(tkfont.families())
        _kanji_font.append(next((f for f in KANJI_FONTS if f in families), None))
    return _kanji_font[0]


def draw_attribute(canvas: tk.Canvas, x: float, y: float, size: float, attribute: str, crossed: bool = False,
                   scale: float = 1.0) -> None:
    """Attributsymbol (farbiger Kreis, Kanji, ab 28·scale oben der Name) in das Quadrat bei (x, y); crossed = "Non-"."""
    color, kanji = ATTRIBUTES[attribute]
    cx, cy = x + size / 2, y + size / 2
    canvas.create_oval(x, y, x + size, y + size, fill=color, outline="#f5f5f5", width=2 if size >= 20 * scale else 1)
    family, named = kanji_font(), size >= 28 * scale
    glyph = kanji if family else attribute[:2]
    canvas.create_text(cx, cy + (size * 0.08 if named else 0), text=glyph, fill="white",
                       font=(family or "Helvetica", -int(size * (0.42 if family else 0.34)), "bold"))
    if named:
        canvas.create_text(cx, y + size * 0.2, text=attribute, fill="white",
                           font=("Helvetica", -max(6, int(size * 0.17)), "bold"))
    if crossed:  # dunkel unterlegt, damit der weiße Strich auf jeder Attributfarbe zu sehen ist
        for color, width in (("#111111", max(4, int(4 * scale))), ("#ffffff", max(2, int(2 * scale)))):
            canvas.create_line(x + size * 0.88, y + size * 0.12, x + size * 0.12, y + size * 0.88, fill=color,
                               width=width, capstyle=tk.ROUND)


def odds_text(odds: Optional[float], at_most: bool = False) -> Tuple[str, str]:
    """(Text, Farbe) der Chance auf die Starthand."""
    if odds is None:
        return "–", MUTED
    if at_most:
        return f"höchstens {odds * 100:.0f} % als Erster", INFO
    return f"{odds * 100:.0f} % als Erster", GOOD if odds >= GOOD_ODDS else INFO


def walk_steps(steps: List[mdm_combos.Step], level: int = 0) -> Iterator[Tuple[int, str, object, int]]:
    """(Einrückung, Art, Inhalt, Nummer): "step" = Step (nummeriert), "cond"/"branch" = Textzeile zur Verzweigung."""
    for i, step in enumerate(steps, 1):
        yield level, "step", step, i
        if step.branches:
            yield level, "cond", f"◆ {step.branch_label or 'Verzweigung'}", 0
            for branch in step.branches:
                yield level + 1, "branch", f"▸ {branch.label}", 0
                yield from walk_steps(branch.steps, level + 2)


def card_names(combo: mdm_combos.Combo) -> List[str]:
    """Alle Kartennamen der Combo (Startkarten, Schritte, Endboard) ohne Doppelte."""
    entries = [e for _, kind, item, _ in walk_steps(combo.steps) if kind == "step" for e in item.entries]
    names = [c.name for c in combo.start] + [e.card for e in entries + combo.end]
    return list(dict.fromkeys(n for n in names if n))


def date_text(iso: str) -> str:
    """'2026-10-02T12:30:00.000Z' → '02.10.2026'."""
    parts = iso[:10].split("-")
    return ".".join(reversed(parts)) if len(parts) == 3 else iso


class ComboPanel:
    def __init__(self, master: tk.Misc, db, main: Dict[str, int], extra: Dict[str, int], archetypes: List[str],
                 on_close: Callable[[], None], session=None,
                 image_folder: str = card_images.FOLDER):
        self.master = master
        self.db = db
        self.main = main                  # {englischer Kartenname: Kopien}
        self.extra = extra
        self.archetypes = archetypes      # Archetypen des Decks, der stärkste zuerst
        self.on_close = on_close
        self.session = session            # für Tests (requests-kompatibel)
        self.image_folder = image_folder
        self.closed = False
        self.sets: List[Tuple[mdm_combos.ComboSet, List[mdm_combos.ComboMatch]]] = []
        self.shown_type = 0               # Index des angezeigten Deck-Typs
        self.only_playable = True
        self.visible: List[mdm_combos.ComboMatch] = []   # Combos der Liste (nach Filter)
        self.detail: Optional[mdm_combos.ComboMatch] = None
        self._drawn_codes = 0                            # so viele Passcodes waren beim letzten Zeichnen bekannt
        self.passcodes: Dict[str, str] = {}              # {name_key: Passcode} der Startkarten
        self.grid: Optional[CardGrid] = None             # Startkarten der Detailansicht
        self._tip: Optional[tk.Toplevel] = None
        self._tried: set = set()          # name_key der Karten, deren Bild schon gesucht wurde (auch ohne Erfolg)
        self._image_threads: List[threading.Thread] = []
        self._images_done: List[str] = []                # Combos, deren Bilder inzwischen geladen sind
        self._image_job = None
        self._result = None               # vom Hintergrund-Thread: Combos oder Fehlertext
        self._thread: Optional[threading.Thread] = None
        self._poll_job = None
        self.s = s = max(1.0, master.winfo_screenheight() / 1080.0)
        self.font_bold = font(SIZE_TEXT, s, bold=True)
        self.font_small = font(SIZE_SMALL, s)
        self.font_small_bold = font(SIZE_SMALL, s, bold=True)
        self.skeleton: Optional[Skeleton] = None
        self.refresh_btn: Optional[RoundedButton] = None
        self.photos, self.small, self.step_photos = (
            card_images.PhotoCache(master, (int(w * s), int(h * s)), image_folder)
            for w, h in (CARD_SIZE, ROW_CARD, STEP_SIZE))

        self.win = tk.Frame(master, bg=BG)  # Ansicht im Deck-Fenster (extras_panel packt sie)
        self.note = tk.StringVar(master=self.win, value="von Master Duel Meta")
        self._build()
        self.load()

    # ── Aufbau ──
    def header_buttons(self, parent: tk.Misc) -> None:
        self.refresh_btn = icon_button(parent, REFRESH, lambda: self.load(refresh=True), self.s)
        self.refresh_btn.pack()
        add_tip(self.refresh_btn, "Combos neu laden", self.s)

    def _build(self) -> None:
        s = self.s
        edge = (0, int(EDGE_PAD * s))
        self.status_label = tk.Label(self.win, text="", fg=INFO, bg=BG, font=self.font_small, anchor="w",
                                     justify=tk.LEFT, wraplength=int(450 * s), padx=0, bd=0)
        self.bar = tk.Frame(self.win, bg=BG)       # Liste: Umschalter · Detail: Zurück / Master Duel Meta
        self.bar.pack(fill=tk.X, padx=edge, pady=(0, int(6 * s)))
        # Hinweis unten zuerst packen, damit ihn die Liste (füllt den Rest) nicht verdrängt
        self.footer = tk.Label(self.win, text="", fg=MUTED, bg=BG, font=self.font_small, anchor="w", justify=tk.LEFT,
                               wraplength=int(450 * s), padx=0, bd=0)
        self.footer.pack(side=tk.BOTTOM, fill=tk.X, padx=edge, pady=(int(8 * s), 0))
        self.area = ScrollFrame(self.win, s)
        self.area.pack(fill=tk.BOTH, expand=True)
        self.canvas, self.inner = self.area.canvas, self.area.inner

    def _status(self, text: str, color: str) -> None:
        """Meldung über der Liste (lädt, Fehler, nichts gefunden); leer = weg."""
        self.status_label.config(text=text, fg=color)
        if text:
            self.status_label.pack(fill=tk.X, before=self.bar, pady=(0, int(6 * self.s)))
        else:
            self.status_label.pack_forget()

    def _loading(self, on: bool) -> None:
        """Graue Platzhalter über der Liste, solange geladen wird."""
        if self.refresh_btn is not None and self.refresh_btn.winfo_exists():
            self.refresh_btn.config(state=tk.DISABLED if on else tk.NORMAL)
        if on and self.skeleton is None:
            self.skeleton = Skeleton(self.win, "rows", self.s)
            self.skeleton.place(in_=self.area, x=0, y=0, relwidth=1, width=-int(EDGE_PAD * self.s), relheight=1)
        elif not on and self.skeleton is not None:
            self.skeleton.stop()
            self.skeleton = None

    # ── Laden (Hintergrund) ──
    def load(self, refresh: bool = False) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        if not self.archetypes:
            self._status("Keine Archetypen im Deck erkannt – keine Combos zu suchen.", WARN)
            return
        self._status(f"Lade Combos zu {', '.join(self.archetypes)} …", INFO)
        self._loading(True)
        self._thread = threading.Thread(target=self._worker, args=(refresh,), daemon=True)
        self._thread.start()
        self._poll()

    def _worker(self, refresh: bool) -> None:
        kwargs = {"session": self.session} if self.session is not None else {}
        try:
            found: Dict[str, mdm_combos.ComboSet] = {}
            for archetype in self.archetypes:
                combo_set = mdm_combos.load(self.db, archetype, refresh, **kwargs)
                if combo_set and combo_set.combos:
                    found.setdefault(combo_set.deck_type, combo_set)  # zwei Archetypen, ein Deck-Typ
            sets = [(c, mdm_combos.ranked(c.combos, self.main, self.extra)) for c in found.values()]
        except Exception as e:  # offline, Seite geändert …
            self._result = f"Combos nicht geladen: {e}"
            return
        self._result = sets  # die Liste erscheint sofort, die Bilder der Startkarten kommen danach
        try:
            self._load_images([card.name for c, _ in sets for combo in c.combos for card in combo.start if card.name])
        except Exception:
            pass  # ohne Bilder bleiben die grauen Felder
        finally:
            self._images_done.append("")  # Kennung "Liste"

    def _load_images(self, names: List[str]) -> None:
        """Passcodes der Karten bestimmen und fehlende Bilder laden (offline: Platzhalter). Läuft im Hintergrund."""
        names = list(dict.fromkeys(names))
        self._tried.update(name_key(n) for n in names)
        unknown = [n for n in names if name_key(n) not in self.passcodes]
        for name, ids in (self.db.ids_by_name(unknown).items() if unknown else ()):
            self.passcodes[name_key(name)] = min(ids, key=lambda cid: (len(cid), cid))  # das Original
        codes = [self.passcodes.get(name_key(n)) for n in names]
        session = {"session": self.session} if self.session is not None else {}
        card_images.download(codes, folder=self.image_folder, **session)
        for cache in (self.photos, self.small, self.step_photos):
            cache.prepare(codes)  # Anzeige ohne Ruckler

    def _image_worker(self, mdm_id: str, names: List[str]) -> None:
        try:
            self._load_images(names)
        except Exception:
            pass  # ohne Bilder bleiben die Platzhalter
        finally:
            self._images_done.append(mdm_id)

    def _fetch_images(self, combo: mdm_combos.Combo) -> None:
        """Fehlende Bilder der Combo im Hintergrund laden; danach wird die Ansicht neu gezeichnet."""
        need = [n for n in card_names(combo) if name_key(n) not in self._tried
                and (self.passcodes.get(name_key(n)) is None or self.photos.missing([self.passcodes[name_key(n)]]))]
        if not need:
            return
        self._tried.update(name_key(n) for n in need)
        thread = threading.Thread(target=self._image_worker, args=(combo.mdm_id, need), daemon=True)
        self._image_threads.append(thread)
        thread.start()
        if self._image_job is None:
            self._poll_images()

    def _poll_images(self) -> None:
        self._image_job = None
        if self.closed:
            return
        done, self._images_done = self._images_done, []
        if done:
            missed = [cache.forget_missing() for cache in (self.photos, self.small, self.step_photos)]
            if not any(missed) and len(self.passcodes) == self._drawn_codes:  # alle Bilder waren schon da
                redraw = None
            elif self.detail is not None and (self.detail.combo.mdm_id in done or "" in done):
                redraw = self._draw_detail
            elif self.detail is None and "" in done and self.sets:  # Startkarten der Liste sind da
                redraw = self.render
            else:
                redraw = None
            if redraw is not None:
                top = self.canvas.yview()[0]
                redraw()
                self.win.update_idletasks()  # Scrollbereich neu berechnen, dann die Stelle wieder ansteuern
                self.canvas.yview_moveto(top)
        self._image_threads = [t for t in self._image_threads if t.is_alive()]
        worker = self._thread is not None and self._thread.is_alive()  # lädt noch die Bilder der Liste
        if self._image_threads or self._images_done or worker:
            self._image_job = self.win.after(POLL_MS, self._poll_images)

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
        self.sets, self.shown_type, self.detail = result, 0, None
        if not result:
            self._status(f"Keine Combos gefunden zu {', '.join(self.archetypes)}.", WARN)
            self._clear()
            return
        self._status("", INFO)
        self.render()
        if self._image_job is None:
            self._poll_images()  # meldet, wenn der Worker die Bilder der Liste geladen hat

    # ── Anzeige ──
    def _clear(self) -> None:
        self._hide_tip()
        self._drawn_codes = len(self.passcodes)  # kommen Karten dazu, fehlen in dieser Zeichnung ihre Bilder
        for frame in (self.inner, self.bar):
            for child in frame.winfo_children():
                child.destroy()
        self.grid = None
        self.canvas.yview_moveto(0)

    def _button(self, text: str, command) -> RoundedButton:
        s = self.s
        button = RoundedButton(self.bar, text=text, command=command, role="neutral", font=self.font_bold,
                               padx=int(12 * s), pady=int(4 * s))
        button.pack(side=tk.LEFT, padx=(0, int(8 * s)))
        return button

    def render(self) -> None:
        """Liste der Combos des gewählten Deck-Typs."""
        if self.closed or not self.sets:
            return
        s = self.s
        self.detail = None
        combo_set, matches = self.sets[self.shown_type]
        playable = sum(1 for m in matches if not m.missing)
        self._clear()
        self.type_segment = Segment(self.bar, [(i, c.deck_type) for i, (c, _) in enumerate(self.sets)],
                                    self.shown_type, self.show_type, s)
        self.filter_segment = Segment(self.bar, [(True, f"Spielbar {playable}"), (False, f"Alle {len(matches)}")],
                                      self.only_playable, self.show_filter, s)
        wide = self.type_segment.total + self.filter_segment.total > int(450 * s)  # viele Deck-Typen: untereinander
        self.type_segment.pack(side=tk.TOP if wide else tk.LEFT, anchor="w", pady=(0, int(6 * s) if wide else 0))
        self.filter_segment.pack(side=tk.TOP if wide else tk.RIGHT, anchor="w")
        hint = " „höchstens“: Es braucht noch eine bestimmte Art Karte." if any(m.at_most for m in matches) else ""
        self.footer.config(text=f"Prozent: die genannten Karten sind unter den ersten 5 Karten.{hint} "
                                f"Stand {when(combo_set.fetched_at)}")
        self._fill()

    def _fill(self) -> None:
        """Die Zeilen der Liste (nach dem Filter)."""
        self._hide_tip()
        for child in self.inner.winfo_children():
            child.destroy()
        self.canvas.yview_moveto(0)
        _, matches = self.sets[self.shown_type]
        self.visible = [m for m in matches if not (self.only_playable and m.missing)]
        if not self.visible:
            tk.Label(self.inner, text="Keine Combo ist mit deinem Deck spielbar. „Alle“ zeigt auch die anderen.",
                     fg=MUTED, bg=BG, font=self.font_small, justify=tk.CENTER,
                     wraplength=int(400 * self.s)).pack(fill=tk.X, pady=int(24 * self.s))
        for i, match in enumerate(self.visible):
            self._row(i, match)

    def _row(self, index: int, match: mdm_combos.ComboMatch) -> None:
        """Eine Zeile: links die Startkarten als Bilder, daneben Titel und Starthand, rechts Chance und Stimmen."""
        combo = match.combo
        cards = combo.start[:MAX_LIST_CARDS]

        def placeholder(canvas, i, x, y, w, h) -> None:
            """„beliebig …“: Attributsymbol(e) mittig, bei zwei übereinander; sonst ein Fragezeichen."""
            if cards[i].name:
                return  # Bild fehlt noch
            attrs = attributes(cards[i].generic)
            if 1 <= len(attrs) <= 2:
                size = min(w - int(6 * self.s), (h - int(6 * self.s)) // len(attrs))
                top = y + (h - size * len(attrs)) // 2
                for j, (attribute, crossed) in enumerate(attrs):
                    draw_attribute(canvas, x + (w - size) // 2, top + j * size, size, attribute, crossed, self.s)
            else:
                canvas.create_text(x + w // 2, y + h // 2, text="?", fill=MUTED, font=self.font_bold)

        votes = f"{combo.votes} Stimme" if combo.votes == 1 else f"{combo.votes} Stimmen"
        CardRow(self.inner, Row(
            combo.title, "" if repeats_title(combo) else hand_text(combo), star=combo.featured,
            warn="Fehlt: " + ", ".join(match.missing) if match.missing else "",
            pictures=[self.passcodes.get(name_key(c.name)) if c.name else None for c in cards],
            placeholder=placeholder, right="–" if match.odds is None else
            ("höchstens " if match.at_most else "") + f"{match.odds * 100:.0f} %",
            right_note=votes, text_lines=2 if match.at_most else 1), self.small, self.s,
                command=lambda: self.show_combo(index)).pack(fill=tk.X)

    def show_combo(self, index: int) -> None:
        """Detailansicht der Combo (Index in der angezeigten Liste); fehlende Bilder kommen danach nach."""
        if self.closed or not 0 <= index < len(self.visible):
            return
        self.detail = self.visible[index]
        self._draw_detail()
        self._fetch_images(self.detail.combo)

    def _draw_detail(self) -> None:
        s = self.s
        match = self.detail
        combo = match.combo
        self._clear()
        self._button("Zurück zur Liste", self.back)
        self._button("Im Browser öffnen", self.open_site)
        self._label(combo.title, font(SIZE_HEAD, self.s, bold=True), TEXT)
        info = [f"von {combo.author}"] if combo.author else []
        self._label(" · ".join(info + [f"{combo.votes} Stimmen"] + ([f"Stand {date_text(combo.updated)}"]
                                                              if combo.updated else [])), self.font_small, MUTED)
        odds, color = odds_text(match.odds, match.at_most)
        self._label(odds if repeats_title(combo) else f"Starthand: {hand_text(combo)}  ·  {odds}",
                    self.font_small_bold, color, (int(6 * s), 0))
        if match.missing:
            self._label("Fehlt: " + ", ".join(match.missing), self.font_small, WARN)
        self._hand(combo)
        if combo.steps:
            self._section("Schritte")
            self._steps(combo.steps)
        if combo.end:
            self._section("Endboard")
            self._entries(combo.end, connectors=False)
        if combo.vs_handtraps:
            self._section("Spielt durch")
            self._label(", ".join(combo.vs_handtraps), self.font_small, TEXT)

    def _label(self, text: str, font: tuple, color: str, pady=(0, 0), indent: int = 0) -> None:
        s = self.s
        tk.Label(self.inner, text=text, fg=color, bg=BG, font=font, anchor="w", justify=tk.LEFT, padx=0, bd=0,
                 wraplength=int(460 * s) - indent).pack(fill=tk.X, padx=(indent, 0), pady=pady)

    def _section(self, title: str) -> None:
        self._label(title, self.font_bold, TEXT, (int(14 * self.s), int(4 * self.s)))

    def _hand(self, combo: mdm_combos.Combo) -> None:
        """Benannte Startkarten als Kartenbilder, Platzhalter als Text darunter."""
        s = self.s
        cards = [c for c in combo.start if c.name]
        if cards:
            self._section("Starthand")
            holder = tk.Frame(self.inner, bg=BG)
            holder.pack(fill=tk.X)
            grid = self.grid = CardGrid(holder, self.photos, s, COLUMNS, scrollable=False)
            for card in cards:
                grid.card(card.name, self.passcodes.get(name_key(card.name)))
            grid.finish()
        for card in combo.start:
            if not card.name:
                self._placeholder(card)

    def _placeholder(self, card: mdm_combos.HandCard) -> None:
        """Zeile "beliebig: …"; mit ein oder zwei Attributen steht davor das Symbol."""
        text = f"beliebig: {card.generic}" + (f" ({card.label})" if card.label else "")
        attrs = attributes(card.generic)
        if not 1 <= len(attrs) <= 2:
            self._label(text, self.font_small, MUTED)
            return
        s = self.s
        size, gap = int(22 * s), int(4 * s)
        row = tk.Frame(self.inner, bg=BG)
        row.pack(fill=tk.X, pady=(0, int(2 * s)))
        canvas = tk.Canvas(row, bg=BG, highlightthickness=0, bd=0, width=len(attrs) * (size + gap), height=size)
        canvas.pack(side=tk.LEFT)
        for i, (attribute, crossed) in enumerate(attrs):
            draw_attribute(canvas, i * (size + gap), 0, size, attribute, crossed, s)
        tk.Label(row, text=text, fg=MUTED, bg=BG, font=self.font_small, anchor="w", justify=tk.LEFT,
                 wraplength=int(430 * s) - len(attrs) * (size + gap)).pack(side=tk.LEFT, fill=tk.X)

    def _steps(self, steps: List[mdm_combos.Step]) -> None:
        colors = {"cond": WARN, "branch": TEXT}
        for level, kind, item, number in walk_steps(steps):
            indent = int(INDENT * self.s) * level
            if kind == "step":
                self._entries(item.entries, f"{number}.", indent)
            else:
                self._label(item, self.font_small_bold, colors[kind], indent=indent)

    def _entries(self, entries: List[mdm_combos.Entry], number: str = "", indent: int = 0,
                 connectors: bool = True) -> None:
        """
        Einträge als Bildzeile auf einer Zeichenfläche: Kartenbild, darunter die Aktion; dazwischen → bzw. + (der
        Verbinder des Eintrags davor), mittig zwischen den Bildkanten und auf Bildhöhe. Passt nicht alles in eine
        Reihe, geht es darunter weiter; der Verbinder steht dann hinter dem letzten Bild der Reihe (ist dort kein
        Platz: vor dem ersten der neuen Reihe). Einträge ohne Karte sind nur Text. Beim Darüberfahren erscheint der
        Kartenname mit der Aktion.
        """
        s = self.s
        w, h = self.step_photos.size
        item_w, joint = w + int(20 * s), int(18 * s) if connectors else 0
        margin = (item_w - w) // 2          # Rand des Bildes im Eintragskasten
        left = int(24 * s) if number else 0
        total = int(460 * s) - indent
        gap = int(6 * s)
        font_joint = font(13, s, bold=True)
        canvas = tk.Canvas(self.inner, bg=BG, highlightthickness=0, bd=0, width=total, height=1)
        canvas.pack(fill=tk.X, padx=(indent, 0), pady=(0, int(4 * s)))
        if number:
            canvas.create_text(0, int(2 * s), text=number, fill=TEXT, font=self.font_small_bold, anchor="nw")

        def joint_at(x: float, row_y: float, has_card: bool, sign: str) -> None:
            canvas.create_text(x, row_y + (h // 2 if has_card else int(8 * s)), text=sign, fill=INFO, font=font_joint)

        x, y, bottom = left, 0, 0
        prev_right, prev_y, prev_card = 0, 0, False   # rechte Kante, Reihe und Bild des vorigen Eintrags
        for i, entry in enumerate(entries):
            sign = "+" if i and entries[i - 1].connector == "plus" else "→"
            mode = "same"                   # Verbinder zwischen den Bildern, am Reihenende oder vor der neuen Reihe
            start = x + joint if i else left
            if i and start + item_w + int(8 * s) > total:  # neue Reihe
                half = (margin if prev_card else 0) + joint // 2
                mode = "end" if connectors and prev_right + half + int(8 * s) <= total else "begin"
                start = left if mode == "end" else left + joint
                y = bottom + gap
                bottom = y
            px = start + margin if entry.card else start   # linke Kante: Bild bzw. Text
            if i and connectors:
                if mode == "end":
                    joint_at(prev_right + half, prev_y, True, sign)
                else:
                    middle = ((prev_right if mode == "same" else left) + px) / 2  # zwischen den Kanten
                    joint_at(middle, y, bool(entry.card) or prev_card, sign)
            tag = f"entry{i}"
            top = y
            if entry.card:
                photo = self.step_photos.get(self.passcodes.get(name_key(entry.card)))
                if photo is not None:
                    canvas.create_image(px, y, image=photo, anchor="nw", tags=(tag,))
                else:
                    canvas.create_rectangle(px, y, px + w, y + h, fill=PANEL, outline="", tags=(tag,))
                    canvas.create_text(px + w // 2, y + h // 2, text=entry.card, fill=TEXT, font=self.font_small,
                                       width=w - int(6 * s), justify=tk.CENTER, tags=(tag,))
                top = y + h + int(3 * s)
                bottom = max(bottom, y + h)
                canvas.tag_bind(tag, "<Enter>", lambda e, en=entry: self._show_tip(e, en.card, en.label))
                canvas.tag_bind(tag, "<Leave>", lambda e: self._hide_tip())
            if entry.label:
                label = canvas.create_text(start + item_w // 2, top, text=entry.label, anchor="n", justify=tk.CENTER,
                                           fill=MUTED if entry.card else TEXT, font=self.font_small, tags=(tag,),
                                           width=item_w + joint - int(4 * s))  # unter den Bildern ist Platz
                bottom = max(bottom, canvas.bbox(label)[3])
            x = start + item_w
            prev_right, prev_y, prev_card = (px + w if entry.card else start + item_w), y, bool(entry.card)
        canvas.config(height=bottom + int(2 * s))

    def _show_tip(self, event, name: str, detail: str) -> None:
        """Kartenname und Aktion neben der Maus."""
        self._hide_tip()
        self._tip = card_tip(self.win, event, name, detail, self.s)

    def _hide_tip(self) -> None:
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None

    def back(self) -> None:
        self.render()

    def show_filter(self, only_playable: bool) -> None:
        self.only_playable = only_playable
        self._fill()  # die Umschalter bleiben stehen, die Marke gleitet

    def show_type(self, index: int) -> None:
        self.shown_type = index
        _, matches = self.sets[index]
        self.filter_segment.set_options([(True, f"Spielbar {sum(1 for m in matches if not m.missing)}"),
                                         (False, f"Alle {len(matches)}")])
        self._fill()

    def open_site(self) -> None:
        """Deck-Typ auf Master Duel Meta im Browser (nur auf Klick)."""
        if self.sets:
            webbrowser.open(MDM_DECK_URL.format(name=quote(self.sets[self.shown_type][0].deck_type, safe="")))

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
        for job in (self._poll_job, self._image_job):
            if job is not None:
                try:
                    self.win.after_cancel(job)
                except tk.TclError:
                    pass
        self.win.destroy()
        self.on_close()
