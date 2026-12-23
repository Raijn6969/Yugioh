"""
Kartenwand der Deck-Ansicht: jede Karte des Main Decks als Stapel (so viele Bilder wie Kopien), darunter ein Schild mit
der Rolle (Starter grün, Handtrap blau), die Anzahl und die Chance im 1. Zug; darunter das Extra Deck.

Alles liegt auf einer einzigen Zeichenfläche. Unter der Maus hebt sich eine Karte und die Kopien fächern auf, beim
Umsortieren gleiten die Karten an ihren neuen Platz, nach einem Scan werden sie ausgeteilt. focus() blendet alles
außer einer Rolle ab. Die Bilder bereitet ein Hintergrund-Thread vor; poll() (Takt des Deck-Fensters) übernimmt sie.
"""

import os
import queue
import threading
import time
from functools import lru_cache
import tkinter as tk
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Set

from PIL import Image, ImageTk

import card_images
import motion
from card_list import clip_lines
from dark_scrollbar import DarkScrollbar, bind_wheel
from debug_log import dlog
from rounded_button import shared_body
from window_style import (BG, EDGE, GOOD, HAND, HIGHLIGHT, INK, MUTED, PANEL, RADIUS, RADIUS_BIG, SIZE_NUM,
                          SIZE_SMALL, SIZE_TEXT, TEXT, TRACK, WARN, font, show_tip, shared_font)

COLUMNS = 7
CARD = (55, 80)            # Kartengröße bei 1080p
EXTRA_COLUMNS = 8
EXTRA_CARD = (48, 70)
STACK = 3                  # Versatz der Kopien
PITCH = 126                # Höhe einer Reihe
TAG_HEIGHT = 17
LIFT = 4                   # so weit hebt sich eine Karte
DIM_STEPS = 3              # Zwischenstufen beim Abblenden
DIM = 0.8                  # so viel Hintergrund steckt in einer abgeblendeten Karte
ART_BUDGET = 0.002          # Sekunden pro Bildpaket im Tk-Thread
TIP_DELAY_MS = 250

ROLE_STYLE = {"starter": ("Starter", GOOD), "handtrap": ("Handtrap", HAND), "both": ("Beides", TEXT),
              "unknown": ("Unklar", WARN)}


class WallCard(NamedTuple):
    key: str               # Passcode oder "?…"
    name: str
    copies: int
    chance: str            # "33 %" bzw. "33 / 39"
    role: Optional[str]    # Schlüssel in ROLE_STYLE oder None
    tip: str
    extra: bool = False


class _Item:
    """Eine Karte auf der Fläche: Zeichen-Elemente, aktueller Platz und wie weit sie angehoben ist (0…1)."""

    def __init__(self, card: WallCard, index: int):
        self.card, self.index = card, index
        self.images: List[int] = []
        self.name_id = None                # Kartenname, solange es kein Bild gibt
        self.group = f"stack{index}"
        self.drawn = None
        self.x = self.y = 0.0
        self.lift = 0.0
        self.dim = 0
        self.move = self.lifting = self.tagging = None


def _prepare(jobs: list, out: "queue.Queue", stop: threading.Event, cached=None) -> None:
    """Hintergrund-Thread (nur PIL, kein Tk, kein Verweis aufs Fenster): lädt und verkleinert die Bilder."""
    for key, folder, size in jobs:
        if stop.is_set():
            return
        image = card_images.load_resized(key, size, folder)
        if image is not None:
            out.put(((key, size), image))
            if cached is not None:
                cached.append((key, size, image))
        else:  # ein kaputtes Bild darf die übrigen nicht aufhalten
            dlog(f"[DECK-FENSTER] Kartenbild {key} nicht vorbereitet")
    if cached is None:
        return
    for level in range(1, DIM_STEPS + 1):
        for key, size, image in cached:
            if stop.is_set():
                return
            out.put(((key, size, level), Image.blend(image, Image.new("RGB", size, BG),
                                                     DIM * level / DIM_STEPS)))


def _download(passcodes: List[str], folder: str, done: threading.Event) -> None:
    """Hintergrund-Thread ohne Verweis aufs Fenster: Hielte er es, könnte sein Ende das (inzwischen geschlossene)
    Fenster in diesem Thread aufräumen – Tk stürzt dann ab."""
    try:
        card_images.download(passcodes, folder=folder)
    except Exception:  # offline: die Platzhalter bleiben
        pass
    done.set()


class CardWall(tk.Frame):
    def __init__(self, master: tk.Misc, scale: float, on_pick: Callable[[Optional[str]], None],
                 image_folder: str = card_images.FOLDER):
        super().__init__(master, bg=BG)
        self.s, self.on_pick, self.folder = scale, on_pick, image_folder
        self.size = int(CARD[0] * scale), int(CARD[1] * scale)
        self.extra_size = int(EXTRA_CARD[0] * scale), int(EXTRA_CARD[1] * scale)
        self.tag_width = self.size[0] + 2 * int(STACK * scale)
        self.font_small = font(SIZE_SMALL, scale)
        self.font_strong = font(SIZE_SMALL, scale, bold=True)
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0, bd=0)
        bar = DarkScrollbar(self, command=self.canvas.yview, bg=BG, scale=scale)
        self._visible = (0, float("inf"))

        def scroll(first, last):
            bar.set(first, last)
            height = getattr(self, "content_height", 0)
            self._visible = float(first) * height, float(last) * height

        self.canvas.config(yscrollcommand=scroll)
        self._art_job = self._focus_move = None
        bar.pack(side=tk.RIGHT, fill=tk.Y, padx=(int(4 * scale), int(3 * scale)))
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        bind_wheel(self.canvas)

        self.items: List[_Item] = []
        self.selected: Optional[str] = None   # angeklickt
        self.highlighted: Optional[str] = None  # Maus liegt im Spiel auf dieser Karte
        self.by_role = True                   # Starter zuerst, dann Handtraps – sonst wie im Deck
        self._focus: Optional[str] = None
        self._pictures: Dict[tuple, Image.Image] = {}  # (Passcode, Größe) → fertiges Bild
        self._photos: Dict[tuple, object] = {}         # (Passcode, Größe, Abblendstufe) → PhotoImage
        self._queue: "queue.Queue" = queue.Queue()
        self._stop = threading.Event()
        self.download: Optional[threading.Thread] = None
        self._downloaded = threading.Event()
        self._loading = False                          # Bilder werden geladen, poll() hat das Ende noch nicht gesehen
        self._tried: Set[str] = set()                  # für dieses Deck schon versucht: ohne Internet keine Schleife
        self._width = 0
        self._hover: Optional[_Item] = None
        self._tip = self._tip_job = None
        self.canvas.bind("<Configure>", self._on_configure)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", lambda e: self._set_hover(None))
        self.canvas.bind("<Button-1>", self._on_click)

    # ── Inhalt ──
    def set_cards(self, cards: Sequence[WallCard], deal: bool = False) -> None:
        """Neu aufbauen; deal: die Karten vom Stapel oben rechts aus austeilen."""
        self._set_hover(None)
        self._stop_moves()
        self.canvas.delete("all")
        self.selected = self.highlighted = self._focus = None
        self.items = [_Item(card, i) for i, card in enumerate(cards)]
        keys = {(c.key, self.extra_size if c.extra else self.size) for c in cards}
        self._photos = {k: v for k, v in self._photos.items() if not k[0] or k[:2] in keys}
        self._pictures = {k: v for k, v in self._pictures.items() if k in keys}
        for item in self.items:
            self._create(item)
        self.canvas.yview_moveto(0)
        self._layout(animate=False)
        if not self._loading:  # sonst laufen die Bilder des vorigen Decks noch: nicht doppelt holen
            self._tried = set()
        self._load_missing()
        self._start_pictures()
        if deal and motion.enabled():
            self._deal()

    def update_card(self, card: WallCard) -> None:
        """Rolle oder Chance einer Karte geändert: nur ihr Schild und ihre Zahlen."""
        item = self.item(card.key)
        if item is None:
            return
        old, item.card = item.card.role, card
        self.canvas.itemconfigure(item.chance_id, text=card.chance)
        if old != card.role:
            self._show_role(item, animate=True)
            self._paint(item, self._dim_level(item))

    def item(self, key: Optional[str]) -> Optional[_Item]:
        return next((i for i in self.items if i.card.key == key), None)

    def _create(self, item: _Item) -> None:
        c, card = self.canvas, item.card
        # hinterste Kopie zuerst: die vorderste sitzt unten links
        item.images = [c.create_image(0, 0, tags=item.group, anchor="nw", image=self._photo(item, 0))
                       for _ in range(1 if card.extra else card.copies)]
        if not os.path.exists(card_images.image_path(card.key, self.folder)):
            width, height = self.extra_size if card.extra else self.size
            name = clip_lines(card.name, width - int(4 * self.s), max(2, height // int(16 * self.s) - 1),
                              shared_font(self, self.font_small).measure)
            item.name_id = c.create_text(0, 0, tags=item.group, text=name, font=self.font_small, fill=TEXT,
                                         justify=tk.CENTER)
        if card.extra:
            return
        item.tag_id = c.create_image(0, 0, tags=item.group, anchor="nw")
        item.tag_text = c.create_text(0, 0, tags=item.group, text="", font=self.font_strong, fill=INK)
        item.count_id = c.create_text(0, 0, tags=item.group, text=f"{card.copies}×", font=self.font_strong, fill=TEXT,
                                      anchor="nw")
        item.chance_id = c.create_text(0, 0, tags=item.group, text=card.chance, font=self.font_small, fill=MUTED,
                                       anchor="ne")
        self._show_role(item, animate=False)

    def _show_role(self, item: _Item, animate: bool) -> None:
        """Schild unter der Karte: klappt auf, wenn sie eine Rolle hat."""
        if item.tagging is not None:
            item.tagging.cancel()
        role = item.card.role
        full = int(TAG_HEIGHT * self.s)
        if role is None:
            self.canvas.itemconfigure(item.tag_id, image="")
            self.canvas.itemconfigure(item.tag_text, text="")
            return
        text, color = ROLE_STYLE[role]
        color = self._dimmed(color, item.dim)
        self.canvas.itemconfigure(item.tag_text, text="")

        def step(q: float) -> None:
            height = max(2, round(full * q))
            item.tag_image = shared_body(self, self.tag_width, height, RADIUS, color, color, BG)
            self.canvas.itemconfigure(item.tag_id, image=item.tag_image)
            if q > 0.7:
                self.canvas.itemconfigure(item.tag_text, text=text)

        item.tagging = motion.tween(self, motion.STANDARD if animate else 0, step)

    # ── Plätze ──
    def _order(self) -> List[_Item]:
        main = [i for i in self.items if not i.card.extra]
        if self.by_role:
            rank = {"starter": 0, "both": 0, "handtrap": 1, "unknown": 2}
            main.sort(key=lambda i: rank.get(i.card.role, 3))
        return main

    def set_order(self, by_role: bool) -> None:
        self.by_role = by_role
        self._layout(animate=True)

    def _layout(self, animate: bool) -> None:
        s = self.s
        width = self._width or int(468 * s)
        gap = (width - COLUMNS * self.tag_width) / (COLUMNS - 1)
        top = int(6 * s)
        main = self._order()
        for place, item in enumerate(main):
            self._move(item, round(place % COLUMNS * (self.tag_width + gap)),
                       top + place // COLUMNS * int(PITCH * s), animate)
        y = top + -(-len(main) // COLUMNS) * int(PITCH * s)
        self.canvas.delete("heading")
        extras = [i for i in self.items if i.card.extra]
        if extras:
            self.canvas.create_text(0, y, text="Extra Deck", font=self.font_small, fill=MUTED, anchor="nw",
                                    tags="heading")
            y += int(22 * s)
            w, h = self.extra_size
            gap = (width - EXTRA_COLUMNS * w) / (EXTRA_COLUMNS - 1)
            for place, item in enumerate(extras):
                self._move(item, round(place % EXTRA_COLUMNS * (w + gap)),
                           y + place // EXTRA_COLUMNS * (h + int(6 * s)), animate)
            y += -(-len(extras) // EXTRA_COLUMNS) * (h + int(6 * s)) - int(4 * s)
        self.canvas.config(scrollregion=(0, 0, width, y))
        self.content_height = y

    def _move(self, item: _Item, x: float, y: float, animate: bool, delay: int = 0) -> None:
        if item.move is not None:
            item.move.cancel()
        start = item.x, item.y
        if start == (x, y):
            self._put(item)
            return

        def step(q: float) -> None:
            item.x, item.y = start[0] + (x - start[0]) * q, start[1] + (y - start[1]) * q
            if q < 1 and item.drawn is not None:
                top, bottom = self._visible
                if (min(item.y, item.drawn[1]) > bottom + LIFT * self.s or
                        max(item.y, item.drawn[1]) + PITCH * self.s < top):
                    return
            self._put(item)

        item.move = motion.tween(self, motion.SLOW if animate else 0, step, delay=delay)

    def _put(self, item: _Item) -> None:
        c, s = self.canvas, self.s
        x, y = round(item.x), round(item.y)
        lift, fan = round(LIFT * s * item.lift), 2 * s * item.lift
        previous = item.drawn
        item.drawn = x, y, lift, fan
        if previous is not None:
            px, py, old_lift, old_fan = previous
            if (px, py) != (x, y):
                c.move(item.group, x - px, y - py)
            if (lift, fan) == (old_lift, old_fan):
                return
        width, height = self.extra_size if item.card.extra else self.size
        offset = 0 if item.card.extra else STACK * s
        if item.name_id is not None:  # mittig auf der vordersten Kopie
            c.coords(item.name_id, x + width // 2, y + round(2 * offset) - lift + height // 2)
        if item.card.extra:
            c.coords(item.images[0], x, y - lift)
            return
        for back, image in enumerate(reversed(item.images)):
            c.coords(image, x + round(back * (offset + fan)), y + round((2 - back) * offset) - lift)
        if previous is None:
            bottom = self.size[1] + 2 * offset
            c.coords(item.tag_id, x, y + round(bottom + 3 * s))
            c.coords(item.tag_text, x + round(self.tag_width / 2), y + round(bottom + (3 + TAG_HEIGHT / 2) * s))
            line = y + round(bottom + (4 + TAG_HEIGHT) * s)
            c.coords(item.count_id, x, line)
            c.coords(item.chance_id, x + self.tag_width, line)

    def _deal(self) -> None:
        for order, item in enumerate(self._order() + [i for i in self.items if i.card.extra]):
            target = item.x, item.y
            item.x, item.y = float(self._width or 468 * self.s), -float(self.size[1])
            self._put(item)
            self._move(item, *target, animate=True, delay=order * 9)

    def _stop_moves(self) -> None:
        if self._focus_move:
            self._focus_move.cancel()
            self._focus_move = None
        for item in self.items:
            for move in (item.move, item.lifting, item.tagging):
                if move is not None:
                    move.cancel()

    # ── Anheben, Auswahl, Hervorheben ──
    def _raise(self, item: _Item) -> None:
        up = item is self._hover or item.card.key in (self.selected, self.highlighted)
        start, end = item.lift, float(up)
        if item.lifting is not None:  # auch wenn sie noch nicht losgelaufen ist: sonst bliebe die Karte oben
            item.lifting.cancel()
        if start == end:
            return

        def step(q: float) -> None:
            item.lift = start + (end - start) * q
            self._put(item)

        item.lifting = motion.tween(self, motion.QUICK + 40, step)

    def _mark(self, attribute: str, key: Optional[str]) -> None:
        old = getattr(self, attribute)
        if old == key:
            return
        setattr(self, attribute, key)
        for item in (self.item(old), self.item(key)):
            if item is not None:
                self._raise(item)

    def select(self, key: Optional[str]) -> None:
        self._mark("selected", key)

    def highlight(self, key: Optional[str]) -> None:
        """Karte, auf der die Maus im Spiel liegt: angehoben, mit heller Linie darunter, und im Blick."""
        self._mark("highlighted", key)
        self.canvas.delete("spot")
        item = self.item(key)
        if item is None:
            return
        height = self.extra_size[1] if item.card.extra else int((PITCH - 6) * self.s)
        width = self.extra_size[0] if item.card.extra else self.tag_width
        x, top = item.drawn[:2]
        y = top + height
        self.canvas.create_rectangle(x, y, x + width, y + max(2, int(2 * self.s)), fill=TEXT, width=0,
                                     tags=("spot", item.group))
        total = max(1, self.content_height)
        first, last = self.canvas.yview()
        if item.y / total < first:
            self.canvas.yview_moveto(item.y / total)
        elif (y + 4) / total > last:
            self.canvas.yview_moveto((y + 4) / total - (last - first))

    def focus(self, role: Optional[str]) -> None:
        """Nur diese Rolle ("starter"/"handtrap") bleibt hell, None = alles."""
        if self._focus_move:
            self._focus_move.cancel()
        self._focus = role
        levels = [(item, item.dim, self._dim_level(item), item.card.role) for item in self.items]

        def step(q: float) -> None:
            for item, start, end, original_role in levels:
                # update_card setzt die Helligkeit bei einer neuen Einstufung selbst.
                if item.card.role == original_role:
                    self._paint(item, round(start + (end - start) * q))

        self._focus_move = motion.tween(self, motion.STANDARD, step)

    def _dim_level(self, item: _Item) -> int:
        shown = self._focus is None or item.card.role in (self._focus, "both")
        return 0 if shown else DIM_STEPS

    def _paint(self, item: _Item, level: int) -> None:
        if level == item.dim:
            return
        item.dim = level
        self._refresh(item)
        if not item.card.extra:
            self._show_role(item, animate=False)
            self.canvas.itemconfigure(item.count_id, fill=self._dimmed(TEXT, level))
            self.canvas.itemconfigure(item.chance_id, fill=self._dimmed(MUTED, level))

    # ── Bilder ──
    def _photo(self, item: _Item, level: int):
        size = self.extra_size if item.card.extra else self.size
        key = item.card.key if (item.card.key, size) in self._pictures else ""
        ident = key, size, level
        if ident not in self._photos:
            image = self._pictures.get((key, size)) or Image.new("RGB", size, PANEL)
            if level:
                image = Image.blend(image, Image.new("RGB", size, BG), DIM * level / DIM_STEPS)
            self._photos[ident] = ImageTk.PhotoImage(image, master=self)
        return self._photos[ident]

    def _refresh(self, item: _Item) -> None:
        photo = self._photo(item, item.dim)
        for image in item.images:
            self.canvas.itemconfigure(image, image=photo)
        if item.name_id is not None:
            if (item.card.key, self.extra_size if item.card.extra else self.size) in self._pictures:
                self.canvas.delete(item.name_id)
                item.name_id = None
            else:
                self.canvas.itemconfigure(item.name_id, fill=self._dimmed(TEXT, item.dim))

    @staticmethod
    @lru_cache(maxsize=64)
    def _dimmed(color: str, level: int) -> str:
        return motion.mix(color, BG, DIM * level / DIM_STEPS)

    def _start_pictures(self) -> None:
        """Vorhandene, noch nicht fertige Bilder im Hintergrund laden (ersetzt eine laufende Vorbereitung)."""
        self._stop.set()
        self._stop, self._queue = threading.Event(), queue.Queue()
        jobs = []
        for item in self.items:
            size = self.extra_size if item.card.extra else self.size
            path = card_images.image_path(item.card.key, self.folder)
            if item.card.key.isdigit() and (item.card.key, size) not in self._pictures and os.path.exists(path):
                jobs.append((item.card.key, self.folder, size))
        cached = [(key, size, image) for (key, size), image in self._pictures.items()
                  if any((key, size, level) not in self._photos for level in range(1, DIM_STEPS + 1))]
        if jobs or cached:
            threading.Thread(target=_prepare, args=(jobs, self._queue, self._stop, cached), daemon=True).start()

    def _load_missing(self) -> None:
        """Fehlende Kartenbilder einmal im Hintergrund laden; poll() zeigt sie danach und holt die eines inzwischen
        gezeigten anderen Decks nach."""
        missing = [i.card.key for i in self.items if i.card.key.isdigit() and i.card.key not in self._tried
                   and not os.path.exists(card_images.image_path(i.card.key, self.folder))]
        if not missing or self._loading:
            return
        self._loading = True
        self._tried.update(missing)
        self._downloaded = threading.Event()
        self.download = threading.Thread(target=_download, args=(missing, self.folder, self._downloaded), daemon=True)
        self.download.start()

    def poll(self) -> bool:
        """Fertige Bilder übernehmen. Returns: Sind gerade fehlende Bilder aus dem Internet dazugekommen?"""
        loaded = self._downloaded.is_set()
        if loaded:
            self._downloaded.clear()
            self._loading = False
            self._load_missing()
            self._start_pictures()
        if self._art_job is None:
            self._drain_art()
        return loaded

    def _drain_art(self):
        self._art_job = None
        deadline = time.perf_counter() + ART_BUDGET
        while not self._stop.is_set():
            try:
                ident, image = self._queue.get_nowait()
            except queue.Empty:
                return
            if len(ident) == 3:
                if ident not in self._photos:
                    self._photos[ident] = ImageTk.PhotoImage(image, master=self)
            else:
                self._pictures[ident] = image
                for item in self.items:
                    if (item.card.key, self.extra_size if item.card.extra else self.size) == ident:
                        self._refresh(item)
            if time.perf_counter() >= deadline:
                self._art_job = self.after(3, self._drain_art)
                return

    def picture_path(self, key: str) -> str:
        return card_images.image_path(key, self.folder)

    # ── Maus ──
    def _on_configure(self, event) -> None:
        if event.width != self._width:
            self._width = event.width
            self._layout(animate=False)

    def _at(self, event) -> Optional[_Item]:
        x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        for item in self.items:
            width, height = self.extra_size if item.card.extra else (self.tag_width, int((PITCH - 6) * self.s))
            if item.x <= x < item.x + width and item.y - LIFT * self.s <= y < item.y + height:
                return item
        return None

    def _on_motion(self, event) -> None:
        self._set_hover(self._at(event), event)

    def _set_hover(self, item: Optional[_Item], event=None) -> None:
        if item is self._hover:
            return
        old, self._hover = self._hover, item
        self._hide_tip()
        self.canvas.config(cursor="hand2" if item and not item.card.extra else "")
        for changed in (old, item):
            if changed is not None and changed in self.items:
                self._raise(changed)
        if item is not None:
            self._tip_job = self.after(TIP_DELAY_MS, self._show_tip)

    def _show_tip(self) -> None:
        self._tip_job = None
        item = self._hover
        if item is None or not self.canvas.winfo_viewable():
            return
        width = shared_font(self, self.font_strong).measure(item.card.tip) + int(18 * self.s)
        x = self.canvas.winfo_rootx() + int(item.x)
        x = min(x, self.winfo_toplevel().winfo_rootx() + self.winfo_toplevel().winfo_width() - width)
        y = self.canvas.winfo_rooty() + int(item.y - self.canvas.canvasy(0) - 30 * self.s)
        self._tip = show_tip(self, item.card.tip, x, y, self.s)

    def _hide_tip(self) -> None:
        if self._tip_job is not None:
            self.after_cancel(self._tip_job)
            self._tip_job = None
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None

    def _on_click(self, event) -> None:
        item = self._at(event)
        self.on_pick(item.card.key if item is not None and not item.card.extra else None)

    def close(self) -> None:
        self._stop.set()
        if self._art_job is not None:
            self.after_cancel(self._art_job)
            self._art_job = None
        self._hide_tip()
        self._stop_moves()



class Kpi(tk.Canvas):
    """Kennzahl über der Wand ("86,9 % Starter 13×") mit Balken; zugleich Knopf, der nur diese Karten hell lässt."""

    WIDTH, HEIGHT = 172, 48

    def __init__(self, master: tk.Misc, caption: str, color: str, command: Callable[[], None], scale: float):
        self.s, self.caption, self.color, self.command = scale, caption, color, command
        self.w, self.h = int(self.WIDTH * scale), int(self.HEIGHT * scale)
        super().__init__(master, width=self.w, height=self.h, bg=BG, highlightthickness=0, bd=0, cursor="hand2")
        self.value, self.copies = 0.0, 0
        self.on = False
        self._shown, self._glow = 0.0, 0.0
        self._background = BG
        self._count = self._fade = None
        self.bind("<Button-1>", lambda e: self.command())
        self.bind("<Enter>", lambda e: self._fade_to(1.0))
        self.bind("<Leave>", lambda e: self._fade_to(0.0))
        self._draw()

    @property
    def text(self) -> str:
        return percent(self.value)

    def set_background(self, color: str) -> None:
        """Farbe hinter den runden Ecken."""
        self._background = color
        self._draw()

    def set(self, value: float, copies: int) -> None:
        self.value, self.copies = value, copies
        start = self._shown
        if self._count is not None:
            self._count.cancel()

        def step(q: float) -> None:
            self._shown = start + (value - start) * q
            self._draw()

        self._count = motion.tween(self, motion.SLOW, step)

    def set_on(self, on: bool) -> None:
        self.on = on
        self._draw()

    def _fade_to(self, end: float) -> None:
        start = self._glow
        if self._fade is not None:
            self._fade.cancel()

        def step(q: float) -> None:
            self._glow = start + (end - start) * q
            self._draw()

        self._fade = motion.tween(self, motion.QUICK, step)

    def _draw(self) -> None:
        self.delete("all")
        s, pad = self.s, int(8 * self.s)
        fill = HIGHLIGHT if self.on else motion.mix(BG, PANEL, self._glow)
        border = TEXT if self.on else motion.mix(TRACK, EDGE, self._glow)
        self.config(bg=self._background)
        self._image = shared_body(self, self.w, self.h, RADIUS_BIG, fill, border, self._background)
        self.create_image(0, 0, image=self._image, anchor="nw")
        base = int(31 * s)
        number = self.create_text(pad, base, text=percent(self._shown), fill=self.color, anchor="sw",
                                  font=font(SIZE_NUM - 3, s, bold=True))
        x = self.bbox(number)[2] + int(5 * s)
        name = self.create_text(x, base - int(3 * s), text=self.caption, fill=TEXT, anchor="sw",
                                font=font(SIZE_TEXT, s, bold=True))
        self.create_text(self.bbox(name)[2] + int(4 * s), base - int(3 * s), text=f"{self.copies}×", fill=MUTED,
                         anchor="sw", font=font(SIZE_TEXT, s))
        top, right = int(33 * s), self.w - pad
        self.create_rectangle(pad, top, right, top + int(7 * s), fill=TRACK, width=0)
        self.create_rectangle(pad, top, pad + (right - pad) * self._shown, top + int(7 * s), fill=self.color, width=0)


def percent(value: float) -> str:
    return f"{value * 100:.1f} %".replace(".", ",")
