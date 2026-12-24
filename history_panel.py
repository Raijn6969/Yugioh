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
from functools import lru_cache
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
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
from ui_parts import (EDGE_PAD, HOVER, IDLE, PRESSED, TIP_DELAY_MS, Field, ScrollFrame, add_tip, show_tip, watch)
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
SHADOW = "#0f1012"      # hinter dem Decknamen
PRESS_LIGHT = .07       # so viel heller wird eine gedrückte Zeile
LIGHT_MAX, LIGHT_REACH = .08, (170, 70)  # Licht unter der Maus: höchste Helligkeit, Ausdehnung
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


@lru_cache(maxsize=2)
def _beam(scale: float) -> Image.Image:
    """Weicher Lichtfleck als Maske, die Maus in der Mitte."""
    x, y = (np.exp(-(np.arange(-n, n + 1) / (reach * scale)) ** 2)
            for reach, n in ((r, round(2.4 * r * scale)) for r in LIGHT_REACH))
    return Image.fromarray(np.rint(np.outer(y, x) * 255).astype(np.uint8))


@lru_cache(maxsize=64)
def _light_color(color: str) -> str:
    """Mitte des Lichts zur Deckfarbe: helle Farben schwächer, damit der Text darauf lesbar bleibt."""
    strength = .42
    if glow.ON:  # der kräftige Ton der gewählten Zeile; der helle wäre auf fast schwarzem Grund milchig
        color, strength = "#%02x%02x%02x" % tuple(round(v) for v in glow.steps(color, BG)[2]), .9
    shades = (motion.mix(BG, color, share) for share in np.arange(strength, 0, -.02))
    return next(c for c in shades if artwork.luminance(Image.new("RGB", (1, 1), c)).max() <= LIGHT_MAX)


class DeckRow:
    """Ein Deck im Verlauf: Name und Datum, rechts seine Karten als schräge Streifen und die Winrate. In Ruhe sind die
    Bilder gedämpft, unter der Maus und gewählt voll. Unter der Maus folgt ihr ein Licht in der Deckfarbe; gewählt klappt
    die Zeile auf und nimmt die Farbe ganz an.

    Alle Zeilen liegen auf einer Zeichenfläche (Elemente mit `tag`, ab Höhe `y`): Beim Aufklappen rücken die Zeilen
    darunter in jedem Bild nach, und eigene Fenster verschiebt Tk zehnmal langsamer. Was unten übersteht, verdeckt die
    nächste Zeile (`below`)."""

    def __init__(self, canvas: tk.Canvas, scale: float, key: int, title: str, text: str, warn: str, rate: str,
                 matches: int, few: bool, tip: str, command: Callable[[], None], painter: artwork.Painter):
        self.canvas, self.s, self.tag, self.below = canvas, scale, f"row{key}", "floor"
        self.title, self.rate, self.matches, self.few = title, rate, matches, few
        self.text, self.warn, self.tip, self.command, self.painter = text, warn, tip, command, painter
        self.y, self.height, self.width = 0, int(ROW * scale), 0
        self.selected, self.alive = False, True
        self.moving = False                       # klappt gerade: resize() malt das Bild je Takt einmal
        self.colors = artwork.NEUTRAL
        self.full: Optional[Image.Image] = None   # Streifen, volle Farben
        self.calm: Optional[Image.Image] = None
        self.open = self._glow = 0.0              # 0…1: Zeile aufgeklappt bzw. Bilder voll
        self._hover = self._pressed = False
        self._shown_glow = None
        self._ground = self._band = self._glow_tween = None
        self._ground_picture = self._on_ground = None
        self.shine: Optional[foil.Shine] = None   # Folienglanz der gewählten Zeile
        self._spot: Optional[Tuple[int, int]] = None  # Licht unter der Maus (nicht in der gewählten Zeile)
        self._light = None
        self.buttons: List[tuple] = []            # (Element, Knopf, x, y)
        self._rate_items: List[tuple] = []

    def set_picture(self, result: tuple) -> None:
        """(volle, ruhige Streifen, Deckfarben) vom Painter."""
        if self.alive:
            self._drop_shine()
            self.full, self.calm, self.colors = result
            self._on_ground = self._shown_glow = None
            if self.width:  # sonst zeichnet gleich set_width
                self.draw()
            self._want_shine()

    def set_width(self, width: int) -> None:
        if width != self.width:
            self.width = width
            self._drop_shine()
            self.draw()
            self._want_shine()

    def drop(self) -> None:
        """Zeile verschwindet: nichts mehr bewegen, Knöpfe weg."""
        self.alive = False
        self._drop_shine()
        if self._glow_tween is not None:
            self._glow_tween.cancel()
        self._drop_buttons()
        self.canvas.delete(self.tag)

    # ── Folienglanz ──
    def _want_shine(self) -> None:
        full, scale = self.full, self.s
        if not self.selected or self.shine is not None or not self.width or full is None or full.getbbox() is None:
            return
        plain, alpha = self._solid()[1], full.getchannel("A")

        def deliver(pictures: foil.Frames) -> None:
            if self.alive and self.selected and self.shine is None and self.full is full:
                self.shine = foil.Shine(self.canvas, plain, pictures, lambda picture: self._repaint())
            else:
                pictures.stop()
        self.painter.want(None, (), lambda: foil.Frames(
            full, scale, lambda shiny: Image.composite(shiny, plain, alpha)), deliver)

    def _drop_shine(self) -> None:
        if self.shine is not None:
            self.shine.stop()
            self.shine = None

    def follow(self, x: float, y: float) -> None:
        """Maus in der Zeile (Pixel ab ihrer linken oberen Ecke)."""
        if self.selected:
            if self.shine is not None:
                self.shine.follow(round(x) - self.width + self.full.width, round(y) + self._hidden())
        elif self._hover and motion.enabled() and (round(x), round(y)) != self._spot:
            self._spot = round(x), round(y)
            if not self._glow_tween.active:  # sonst zeichnet es der nächste Takt
                self._paint_light()

    # ── Zustand ──
    def show_state(self, state: int) -> None:
        """Unter der Maus volle Bilder, gedrückt hellt sich die Zeile auf (die gewählte nicht: ein Klick ändert nichts)."""
        self._hover = state != IDLE
        self._pressed = state == PRESSED and not self.selected
        self.canvas.itemconfigure(f"{self.tag}ground", fill=self._fill())
        self.canvas.itemconfigure(f"{self.tag}text", fill=self._text_color())
        if self.shine is not None and state == IDLE:
            self.shine.rest()
        self._fade()
        self._repaint()

    def _text_color(self) -> str:
        return artwork.SOFT if self.selected or self._hover else MUTED

    def _fill(self) -> str:
        return motion.mix(BG, "#ffffff", PRESS_LIGHT) if self._pressed else BG

    def _fade(self) -> None:
        start, end = self._glow, float(self._hover or self.selected)
        if self._glow_tween is not None:
            self._glow_tween.cancel()

        def step(q: float) -> None:
            self._glow = start + (end - start) * q
            if q >= 1 and not self.selected:
                self._drop_shine()
                if not end:
                    self._spot = None
            self._repaint()
        self._glow_tween = motion.tween(self.canvas, motion.STANDARD, step)

    def select(self, on: bool) -> None:
        """Farben und Glanz; auf- und zuklappen lässt sie der Verlauf (resize)."""
        self.selected, self._spot = on, None
        self._fade()
        if not on:
            self._drop_buttons()
        elif self.width:
            self.draw()
        self._want_shine()

    def resize(self, share: float) -> None:
        """So weit aufgeklappt (0…1)."""
        self.open = share
        self.height = int(ROW * self.s) + round((int(ROW_OPEN * self.s) - int(ROW * self.s)) * share)
        self._place()
        self._paint_band()

    def move_to(self, y: int) -> None:
        if y != self.y:
            for tag in (self.tag, f"{self.tag}buttons") if self.buttons else (self.tag,):
                self.canvas.move(tag, 0, y - self.y)
            self.y = y

    def add_buttons(self, buttons: List[tk.Widget]) -> None:
        """Knöpfe der gewählten Zeile (Kinder der Zeichenfläche), von links nach rechts."""
        self.canvas.delete(f"{self.tag}buttons")
        self.buttons, x, y = [], int(EDGE_PAD * self.s), int(69 * self.s)
        for button in buttons:
            item = self.canvas.create_window(x, self.y + y, window=button, anchor="nw", tags=f"{self.tag}buttons")
            self.buttons.append((item, button, x, y))
            x += button.winfo_reqwidth() + int(7 * self.s)
        self._place_buttons()
        self._settle()

    def _drop_buttons(self) -> None:
        self.canvas.delete(f"{self.tag}buttons")
        for _item, button, _x, _y in self.buttons:
            button.destroy()
        self.buttons = []

    # ── Zeichnen ──
    def _hidden(self) -> int:
        """So viel fehlt oben vom Bild: Es ist so hoch wie die offene Zeile."""
        return round((int(ROW_OPEN * self.s) - self.height) * .35)

    def _solid(self) -> Tuple[Image.Image, Image.Image]:
        """(ruhige, volle Streifen) auf dem Grund der Zeile: ohne Durchsichtigkeit zeigt Tk sie zehnmal schneller."""
        if self._on_ground is None:
            size, left = self.full.size, self.width - self.full.width
            ground = (self._ground_picture.crop((left, 0, self.width, size[1])) if self._ground_picture is not None
                      else Image.new("RGB", size, BG))
            self._on_ground = tuple(Image.composite(p.convert("RGB"), ground, p.getchannel("A"))
                                    for p in (self.calm, self.full))
        return self._on_ground

    def _repaint(self) -> None:
        if not self.moving and not self._paint_light():
            self._paint_band()

    def _paint_light(self) -> bool:
        """Weiches Licht in der Deckfarbe unter der Maus, hinter den Karten: ein Bild über die ganze Zeile, auch über
        dem Band. False: Es leuchtet nichts."""
        item = f"{self.tag}light"
        if self._spot is None or not self._glow or not self.width:
            self.canvas.itemconfigure(item, state=tk.HIDDEN)
            return False
        size, beam, (x, y) = (self.width, self.height), _beam(self.s), self._spot
        left, top = beam.width // 2 - x, beam.height // 2 - y
        color = motion.mix(BG, _light_color(self.colors[0]), self._glow)
        picture = Image.composite(Image.new("RGB", size, color), Image.new("RGB", size, BG),
                                  beam.crop((left, top, left + size[0], top + size[1])))
        if self.full is not None:
            box = 0, self._hidden(), self.full.width, self._hidden() + self.height
            cards = self.full.crop(box)
            if self._glow < 1:
                cards = Image.blend(self.calm.crop(box), cards, self._glow)
            picture.paste(cards, (self.width - cards.width, 0), cards)
        if self._pressed:
            picture = Image.blend(picture, Image.new("RGB", size, "#ffffff"), PRESS_LIGHT)
        if self._light is None or (self._light.width(), self._light.height()) != size:
            self._light = ImageTk.PhotoImage(picture, master=self.canvas)
        else:
            self._light.paste(picture)
        self.canvas.itemconfigure(item, image=self._light, state=tk.NORMAL)
        return True

    def _paint_band(self) -> None:
        if self.full is None or not self.width:
            return
        calm, plain = self._solid()
        full = self.shine.image if self.shine is not None else plain
        glow = 1 if self.selected and self.shine is not None else self._glow
        state = glow, self._pressed, id(full), self.height
        if state != self._shown_glow:  # sonst steht das Bild schon
            self._shown_glow, self._shown = state, full  # _shown hält die id gültig
            box = 0, self._hidden(), full.width, self._hidden() + self.height
            picture = (full.crop(box) if glow == 1 else calm.crop(box) if glow == 0 else
                       Image.blend(calm.crop(box), full.crop(box), glow))
            if self._pressed:
                picture = Image.blend(picture, Image.new("RGB", picture.size, "#ffffff"), PRESS_LIGHT)
            if self._band is None or self._band.height() != self.height:
                self._band = ImageTk.PhotoImage(picture, master=self.canvas)
            else:
                self._band.paste(picture)
        self.canvas.itemconfigure(f"{self.tag}band", image=self._band)

    def _place(self) -> None:
        """Grund, Linie und Winrate folgen beim Aufklappen dem unteren Rand."""
        c, tag, y, bottom = self.canvas, self.tag, self.y, self.y + self.height
        c.coords(f"{tag}ground", 0, y, self.width, bottom)
        c.coords(f"{tag}line", 0, bottom - 1, self.width, bottom - 1)
        for item, dx, dy in self._rate_items:
            c.coords(item, self.width - dx, bottom - dy)
        self._place_buttons()

    def _place_buttons(self) -> None:
        for item, button, _x, y in self.buttons:  # erst, wenn sie in die Zeile passen
            fits = y + button.winfo_reqheight() <= self.height
            self.canvas.itemconfigure(item, state=tk.NORMAL if fits else tk.HIDDEN)

    def _new(self, kind: str, *at, part: str = "", **options) -> int:
        """Element dieser Zeile anlegen (Koordinaten ab ihrer Oberkante)."""
        at = [v + self.y if i % 2 else v for i, v in enumerate(at)]
        return getattr(self.canvas, f"create_{kind}")(*at, tags=(self.tag, self.tag + part), **options)

    def draw(self) -> None:
        self.canvas.delete(self.tag)
        s, pad, width = self.s, int(EDGE_PAD * self.s), self.width
        height = int(ROW_OPEN * s)
        self._rate_items = []
        self._on_ground = self._ground_picture = self._shown_glow = None
        self._new("rectangle", 0, 0, width, self.height, fill=self._fill(), width=0, part="ground")
        if self.selected:
            if glow.ON:
                ground = glow.spots((width, height), self.colors[0], BG, (
                    (0, height / 2, width * .07, height * .8, .5), (0, height / 2, width * .6, height * .95, .36)))
            else:
                ground = artwork.gradient((width, height), self.colors[1], BG, vertical=False)
            self._ground_picture = ground
            self._ground = ImageTk.PhotoImage(ground, master=self.canvas)
            self._new("image", 0, 0, image=self._ground, anchor="nw")
        self._new("image", width, 0, anchor="ne", part="band")
        self._paint_band()
        self._new("image", 0, 0, anchor="nw", state=tk.HIDDEN, part="light")
        self._paint_light()
        if self.selected:
            self._new("rectangle", 0, 0, max(3, int(4 * s)), height, fill=self.colors[0], width=0)
        strong, small = font(SIZE_TITLE, s, bold=True), font(SIZE_SMALL, s)
        room = width - int((BAND * .8 if self.full is not None else 90) * s)
        title = artwork.shorten(self.title, max(room, int(width * .56)), shared_font(self.canvas, strong).measure)
        for shadow in (1, 0):  # Schatten: der Name kann über das Bild reichen
            self._new("text", pad + shadow, int(13 * s) + shadow, text=title, anchor="nw", font=strong,
                      fill=SHADOW if shadow else TEXT)
        line = self._new("text", pad, int(37 * s), text=self.text, anchor="nw", font=small,
                         fill=self._text_color(), part="text")
        if self.warn:
            self._new("text", self.canvas.bbox(line)[2] + int(8 * s), int(37 * s), text=self.warn, anchor="nw",
                      font=small, fill=WARN)
        self._draw_rate(strong, small)
        self._new("line", 0, 0, 0, 0, fill="#121315", part="line")
        self._place()
        self._settle()
        self.canvas.tag_lower(self.tag, self.below)

    def _draw_rate(self, strong: tuple, small: tuple) -> None:
        """Schild unten rechts: Winrate und Zahl der Matches."""
        if not self.matches:
            return
        s, canvas = self.s, self.canvas
        measure = shared_font(canvas, strong).measure, shared_font(canvas, small).measure
        text, count = self.rate, f"Winrate, {self.matches} Match{'es' if self.matches != 1 else ''}"
        w, h = measure[0](text) + measure[1](count) + int(21 * s), int(25 * s)
        x, y = int(12 * s), int(9 * s)
        self._plate = shared_body(canvas, w, h, RADIUS, RAIL, RAIL, RAIL)
        right = x + w
        for item, dx, dy in (
                (self._new("image", 0, 0, image=self._plate, anchor="sw"), right, y),
                (self._new("text", 0, 0, text=text, font=strong, fill=MUTED if self.few else TEXT, anchor="w"),
                 right - int(8 * s), y + h // 2),
                (self._new("text", 0, 0, text=count, font=small, fill=MUTED, anchor="e"), x + int(8 * s),
                 y + h // 2)):
            self._rate_items.append((item, dx, dy))

    def _settle(self) -> None:
        """Ecken der Knöpfe an den Verlauf anpassen."""
        picture = self._ground_picture
        for _item, button, x, y in self.buttons if picture is not None else ():
            spot = x + button.winfo_reqwidth() // 2, y + button.winfo_reqheight() // 2
            button.set_background("#%02x%02x%02x" % picture.getpixel(
                tuple(min(v, limit - 1) for v, limit in zip(spot, picture.size))))

    def texts(self) -> List[str]:
        """Alle Texte der Zeile (für Tests)."""
        c = self.canvas
        return [c.itemcget(i, "text") for i in c.find_withtag(self.tag) if c.type(i) == "text" and
                c.itemcget(i, "fill") != SHADOW]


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
        self.rows: List[DeckRow] = []
        self._over: Optional[DeckRow] = None  # Zeile unter der Maus
        self._down: Optional[DeckRow] = None  # hier wurde die Maustaste gedrückt
        self._tip = self._tip_job = self._slide = None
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
        watch(self.win, self.query, self._on_query_changed)
        self.action_buttons: Dict[str, tk.Widget] = {}  # Knöpfe der gewählten Zeile
        self.area = ScrollFrame(self.win, s, inner=False)
        self.area.pack(fill=tk.BOTH, expand=True)
        self.canvas, self._width = self.area.canvas, self.area.expected_width
        for event, action in (("<Configure>", self._on_configure), ("<Motion>", self._on_motion),
                              ("<Leave>", lambda e: self._hover(None)), ("<ButtonPress-1>", self._on_press),
                              ("<ButtonRelease-1>", self._on_release), ("<Unmap>", lambda e: self._hover(None)),
                              ("<MouseWheel>", lambda e: self.canvas.after_idle(self._recheck)),
                              ("<Destroy>", lambda e: self._on_destroy())):
            self.canvas.bind(event, action, add="+")

    # ── Maus ──
    def _row_at(self, event) -> Optional[DeckRow]:
        y = self.canvas.canvasy(event.y)
        inside = 0 <= event.x < self.canvas.winfo_width() and 0 <= event.y < self.canvas.winfo_height()
        return next((r for r in self.rows if r.y <= y < r.y + r.height), None) if inside else None

    def _hover(self, row: Optional[DeckRow]) -> None:
        if row is self._over:
            return
        old, self._over = self._over, row
        self._hide_tip()
        if old is not None:
            old.show_state(IDLE)
        self.canvas.config(cursor="hand2" if row is not None else "")
        if row is not None and self._down in (None, row):
            row.show_state(PRESSED if row is self._down else HOVER)
            self._tip_job = self.canvas.after(TIP_DELAY_MS, self._show_tip, row)

    def _on_motion(self, event) -> None:
        row = self._row_at(event)
        self._hover(row)
        if row is not None:
            row.follow(event.x, self.canvas.canvasy(event.y) - row.y)

    def _on_press(self, event) -> None:
        """Reagiert schon beim Drücken, gewählt wird beim Loslassen über derselben Zeile."""
        self._hover(self._row_at(event))
        self._hide_tip()
        self._down = self._over
        if self._down is not None:
            self._down.show_state(PRESSED)

    def _on_release(self, event) -> None:
        down, self._down = self._down, None
        if down is None:
            return
        row, self._over = self._row_at(event), None
        if row is not down:
            down.show_state(IDLE)
        self._hover(row)
        if row is down:
            down.command()

    def _recheck(self) -> None:
        """Die Zeilen sind unter der ruhenden Maus weitergerückt."""
        if self.closed:
            return
        x, y = self.canvas.winfo_pointerxy()
        if self.canvas.winfo_containing(x, y) is self.canvas:
            spot = tk.Event()
            spot.x, spot.y = x - self.canvas.winfo_rootx(), y - self.canvas.winfo_rooty()
            self._on_motion(spot)

    def _show_tip(self, row: DeckRow) -> None:
        self._tip_job, c = None, self.canvas
        bottom = min(c.winfo_height(), row.y + row.height - round(c.canvasy(0)))
        self._tip = show_tip(c, row.tip, c.winfo_rootx(), c.winfo_rooty() + bottom + int(5 * self.s), self.s)

    def _hide_tip(self) -> None:
        if self._tip_job is not None:
            self.canvas.after_cancel(self._tip_job)
        if self._tip is not None:
            self._tip.destroy()
        self._tip = self._tip_job = None

    # ── Anordnung ──
    def _on_configure(self, event) -> None:
        if event.width != self._width:
            self._width = event.width
            for row in self.rows:
                row.set_width(self._width)
            self._arrange()

    def _arrange(self) -> None:
        """Zeilen lückenlos untereinander; die Fläche darunter verdeckt, was aus der letzten übersteht."""
        y, width = 0, self._width
        for row in self.rows:
            row.move_to(y)
            y += row.height
        if (y, width) != self._size:
            self._size, c = (y, width), self.canvas
            c.coords("floor", 0, y, width, y + int(ROW_OPEN * self.s))
            c.coords("more", width // 2, y + int((8 if self.rows else 24) * self.s))
            c.itemconfigure("more", width=int(400 * self.s))
            end = c.bbox("more")
            c.config(scrollregion=(0, 0, width, max(y, end[3] + int(8 * self.s) if end else 0)))

    def _unfold(self, animate: bool) -> None:
        """Die gewählte Zeile auf, alle anderen zu: in einer Bewegung, damit alles darunter ruhig stehen bleibt."""
        moves = [(row, row.open, float(row.selected)) for row in self.rows if row.open != row.selected]
        if self._slide is not None:
            self._slide.cancel()
        for row in self.rows:
            row.moving = row.open != row.selected

        def step(q: float) -> None:
            for row, start, end in moves:
                row.resize(start + (end - start) * q)
            self._arrange()
            if q >= 1:
                for row, _start, _end in moves:
                    row.moving = False
                    row.draw()
                self._recheck()
        self._slide = motion.tween(self.canvas, 260 if animate else 0, step)

    def _on_destroy(self) -> None:
        """Die Zeichenfläche ist schon weg: nur anhalten, was sonst weiterliefe."""
        self._hide_tip()
        for row in self.rows:
            row.alive = False
            row._drop_shine()

    def _clear(self) -> None:
        self._hide_tip()
        if self._slide is not None:
            self._slide.cancel()
        for row in self.rows:
            row.drop()
        self.rows, self._over, self._down, self._size = [], None, None, None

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
        self._clear()
        self.canvas.delete("all")
        text = "" if self.entries else error or (
            "Nichts gefunden" if query else
            "Noch keine Decks importiert.\nJeder Import landet hier und lässt sich wiederholen.")
        if len(self.entries) > SHOWN:
            text = f"+ {len(self.entries) - SHOWN} weitere – Suche nutzen"
        self.canvas.create_rectangle(0, 0, 0, 0, fill=BG, width=0, tags="floor")
        if text:
            self.canvas.create_text(0, 0, text=text, fill=WARN if error else MUTED, font=self.font_small, anchor="n",
                                    justify=tk.CENTER, tags="more")
        shown = self.entries[:SHOWN]
        stats = self._load_details(shown)
        self._rows_by_id = {entry.id: self._new_row(entry, stats.get(entry.name)) for entry in shown}
        self.rows = list(self._rows_by_id.values())
        for row, below in zip(self.rows, self.rows[1:]):
            row.below = below.tag
        self._arrange()
        for row in reversed(self.rows):  # von unten: Jede Zeile legt sich unter die nächste
            row.set_width(self._width)
        if self.selected not in self._rows_by_id:  # gewähltes Deck nicht mehr sichtbar (Suche): das oberste
            self.selected = shown[0].id if shown else None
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

    def _new_row(self, entry: HistoryEntry, stats) -> DeckRow:
        matches = stats.matches if stats is not None else 0
        details = when(entry.imported_at) + (f", {entry.times}× importiert" if entry.times > 1 else "")
        few = 0 < matches < FEW_MATCHES
        tip = (f"Erst {matches} von {FEW_MATCHES} Matches: nur eine grobe Richtung" if few else
               f"{entry.main} Main, {entry.extra} Extra" + (f", {matches} Matches" if matches else ""))
        return DeckRow(self.canvas, self.s, entry.id, entry.name, details, "mit Lücken" if entry.result != "ok" else "",
                       f"{stats.wins / matches * 100:.0f} %" if matches else "", matches, few, tip,
                       command=lambda: self._select(entry.id), painter=self.painter)

    def _paint_all(self, animate: bool = True) -> None:
        for entry_id, row in self._rows_by_id.items():
            if row.selected != (entry_id == self.selected):
                row.select(entry_id == self.selected)
        self._show_selected()
        self._unfold(animate)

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
            self.action_buttons[key] = RoundedButton(self.canvas, text=label, command=lambda a=action: self._act(a), role=role,
                                                     font=self.font_bold, padx=int(12 * s), pady=int(5 * s))
        delete = icon_button(self.canvas, DELETE, lambda: self._act(self._delete), s, role="danger")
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
