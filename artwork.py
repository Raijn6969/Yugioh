"""
Artwork-Stil: Kopfbereiche und Zeilen zeigen die Bilder des Decks als schräge Streifen, dazu die Farbe des Decks.

Gerechnet wird nur mit Pillow und im Hintergrund (Painter); Banner ist die Zeichenfläche für Köpfe und Hauptleiste mit
Texten (BannerText) und Knöpfen darauf. Bewegt wird wie überall nur kurz nach einer Bedienung (Bild wischt herein) oder
solange etwas läuft (Lichtstreifen, sweep). Fehlende Kartenbilder lädt der Painter nach und liefert dann noch einmal.
"""

import colorsys
import os
import queue
import threading
import time
import tkinter as tk
from functools import lru_cache
from typing import Callable, Dict, Iterator, List, NamedTuple, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps, ImageTk

import card_images
import foil
import glow
import motion
from debug_log import dlog
from window_style import (BAD, BG, EDGE, FONT_STRONG, GOOD, PANEL, SIZE_SMALL, SIZE_TEXT, TEXT, WARN, font,
                          show_tip)

SOFT = "#cfd1d5"                        # Nebentext auf farbigem Grund (heller als MUTED)
LOSS = "#d8473a"                        # Fläche für Niederlagen (BAD ist nur Schrift: neben Grün zu ähnlich hell)
NEUTRAL = ("#a6a9b0", "#33353a")        # Deckfarbe ohne Bilder: (hell, dunkel)
ART, ART_PENDULUM = (.125, .185, .875, .70), (.07, .18, .93, .62)  # Ausschnitt des Bildes in der Karte
PENDULUM: set = set()                   # Passcodes mit Pendel-Rahmen (trägt history_panel.covers ein)
# Anteil jedes Farbtons (24 Stufen) im Durchschnitt vieler Kartenbilder: Die Deckfarbe ist der Ton, der ein Deck
# davon unterscheidet, sonst wäre fast alles orange oder blau
USUAL = (.078, .102, .122, .063, .019, .008, .005, .004, .006, .009, .011, .014, .062, .132, .115, .051, .019, .018,
         .014, .010, .012, .020, .040, .070)
TAKEN = (0, 7, 8, 9, 13, 14, 15)        # Rot, Grün und Blau heißen schon Niederlage, Starter/Sieg und Handtrap
KEEP = 160                              # so viele fertige Bilder bleiben je Zwischenspeicher
WIPE_MS, SWEEP_MS, EMBLEM_MS, RING_MS = 420, 1800, 320, 850

_arts: Dict[tuple, Image.Image] = {}
_done: Dict[tuple, object] = {}
_colors: Dict[tuple, Tuple[str, str]] = {}


def _remember(store: dict, key, value):
    if len(store) >= KEEP:
        store.pop(next(iter(store)), None)
    store[key] = value
    return value


# ── Bilder rechnen (nur Pillow, läuft im Hintergrund) ──
def art(code: str, folder: str = card_images.FOLDER) -> Optional[Image.Image]:
    """Das Bild einer Karte ohne Rahmen und Text, None ohne gespeicherte Karte."""
    path = card_images.image_path(code, folder)
    if (path, code in PENDULUM) in _arts:
        return _arts[path, code in PENDULUM]
    try:
        with Image.open(path) as card:
            box = ART_PENDULUM if code in PENDULUM else ART
            picture = card.convert("RGB").crop(tuple(round(v * card.size[i % 2]) for i, v in enumerate(box)))
    except (OSError, ValueError):
        return None
    return _remember(_arts, (path, code in PENDULUM), picture)


def fitted(code: str, size: Tuple[int, int], folder: str = card_images.FOLDER) -> Optional[Image.Image]:
    """Kartenbild, das `size` ganz füllt; beschnitten wird mehr unten (Gesichter sind meist oben)."""
    picture = art(code, folder)
    return picture and ImageOps.fit(picture, size, Image.LANCZOS, centering=(.5, .2))


def deck_color(codes: Sequence[str], folder: str = card_images.FOLDER) -> Tuple[str, str]:
    """(hell, dunkel): der Farbton, der diese Bilder von anderen Karten unterscheidet; die erste Karte zählt mehr."""
    if glow.PINK:
        return glow.PINK
    key = (folder, *codes)
    if key in _colors:
        return _colors[key]
    pictures = [p for p in (art(c, folder) for c in codes) if p is not None]
    if not pictures:
        return NEUTRAL
    shares = [0.0] * 24
    for picture, weight in zip(pictures, (1, .7, .5)):
        bins = [0.0] * 24
        for red, green, blue in zip(*[iter(picture.resize((28, 28)).tobytes())] * 3):
            hue, light, strength = colorsys.rgb_to_hls(red / 255, green / 255, blue / 255)
            if .15 < light < .9 and strength > .25:
                bins[int(hue * 24) % 24] += strength
        total = sum(bins) or 1
        shares = [s + b / total * weight for s, b in zip(shares, bins)]
    best = max((k for k in range(24) if k not in TAKEN), key=lambda k: shares[k] * (shares[k] / (USUAL[k] + .02)) ** .7)
    if not shares[best]:
        return NEUTRAL

    def shade(light: float, strength: float) -> str:
        return "#" + "".join(f"{round(c * 255):02x}" for c in colorsys.hls_to_rgb((best + .5) / 24, light, strength))
    colors = shade(.68, .62), shade(.23, .42)
    return _remember(_colors, key, colors) if len(pictures) == len(codes) else colors


def _slanted(size: Tuple[int, int], points: Sequence[Tuple[float, float]]) -> Image.Image:
    """Weiches Vieleck als Maske."""
    mask = Image.new("L", (size[0] * 4, size[1] * 4))
    ImageDraw.Draw(mask).polygon([(x * 4, y * 4) for x, y in points], fill=255)
    return mask.resize(size, Image.LANCZOS)


@lru_cache(maxsize=16)
def _ramp(width: int, start: float, end: float) -> Image.Image:
    """Eine Zeile von durchsichtig (bis start) nach voll (ab end)."""
    row = Image.new("L", (width, 1))
    row.putdata([round(255 * min(1, max(0, (x - start) / max(1, end - start)))) for x in range(width)])
    return row


def strips(codes: Sequence[str], size: Tuple[int, int], strip: int, slant: float, fade: Tuple[float, float],
           folder: str = card_images.FOLDER) -> Image.Image:
    """Kartenbilder als schräge Streifen (RGBA), rechtsbündig; nach links laufen sie ins Durchsichtige aus."""
    width, height = size
    band = Image.new("RGBA", size)
    pictures = [p for p in (fitted(c, (strip, height), folder) for c in codes) if p is not None]
    step = strip - round(slant * .75)  # schmaler Spalt zwischen zwei Streifen
    for i, picture in enumerate(reversed(pictures)):
        shape = _slanted((strip, height), [(slant, 0), (strip, 0), (strip if i == 0 else strip - slant, height),
                                           (0, height)])
        band.paste(picture, (width - strip - i * step, 0), shape)
    clear = _ramp(width, width * fade[0], width * fade[1]).resize(size)
    band.putalpha(ImageChops.multiply(band.getchannel("A"), clear))
    return band


def calm(picture: Image.Image) -> Image.Image:
    """Dieselben Streifen ruhiger: etwas dunkler und weniger bunt."""
    alpha = picture.getchannel("A")
    result = ImageEnhance.Brightness(ImageEnhance.Color(picture.convert("RGB")).enhance(.75)).enhance(.82)
    result.putalpha(alpha)
    return result


def gray(picture: Image.Image, light: float = .5, color: float = 0.0) -> Image.Image:
    """Ohne Farbe und dunkel (noch nicht importiert, verlorenes Match)."""
    result = ImageEnhance.Brightness(ImageEnhance.Color(picture.convert("RGB")).enhance(color)).enhance(light)
    if picture.mode == "RGBA":
        result.putalpha(picture.getchannel("A"))
    return result


def gradient(size: Tuple[int, int], start: str, end: str, vertical: bool = True) -> Image.Image:
    line = Image.new("L", (1, 256))
    line.putdata(range(256))
    mask = (line if vertical else line.rotate(90, expand=True)).resize(size)
    return Image.composite(Image.new("RGB", size, end), Image.new("RGB", size, start), mask)


class Look(NamedTuple):
    """Was ein Kopf zeigt (Maße bei 1080p). height: Höhe des ganzen Bildes, auch wenn sich Kopf und Ansicht es
    teilen (Banner.top)."""
    codes: Tuple[str, ...] = ()
    height: int = 43
    pictures: bool = True                 # False: nur die Farbe des Decks
    band: int = 300
    strip: int = 118
    fade: Tuple[float, float] = (0.0, .48)
    shade: int = 0                        # so weit läuft das Bild unten in den Hintergrund aus
    ground: Optional[Tuple[str, str]] = None  # eigener Verlauf statt der Deckfarbe
    vertical: bool = True
    foil: bool = False                    # Folienglanz auf den Bildern (das gewählte Deck)


def paint(look: Look, width: int, scale: float, folder: str = card_images.FOLDER) -> tuple:
    """(Bild, (helle, dunkle Deckfarbe), linke Kante der Streifen)"""
    colors = deck_color(look.codes, folder)
    height, band = int(look.height * scale), min(width, int(look.band * scale))
    if glow.ON and not look.ground:  # Licht hinter der linken Kante der Streifen, ohne Streifen rechts außerhalb
        x = width - band * (1 - sum(look.fade) / 2) if look.pictures and look.codes else width * 1.04
        near = max(46 * scale, height * .42)
        image = glow.spots((width, height), colors[0], BG, (
            (x, height * .3, width * .16, near, .86), (x - width * .1, 0, width * .42, near * 1.4, .4))).copy()
    else:
        image = gradient((width, height), *(look.ground or (colors[1], BG)), look.vertical)
    edge = width
    if look.pictures and look.codes:
        row = strips(look.codes, (band, height), int(look.strip * scale), 24 * scale, look.fade, folder)
        image.paste(row, (width - band, 0), row)
        edge = width - band + int(band * (look.fade[0] + .25 * (look.fade[1] - look.fade[0])))
    if look.shade:
        shade = min(height, int(look.shade * scale))
        line = _ramp(shade, 0, shade).rotate(270, expand=True).resize((width, shade))
        image.paste(Image.new("RGB", (width, shade), BG), (0, height - shade), line)
    return image, colors, edge


def foil_frames(image: Image.Image, look: Look, scale: float,
                folder: str = card_images.FOLDER) -> Optional[Tuple[int, Image.Image, foil.Frames]]:
    """Folienglanz zum Ergebnis von paint(): (linke Kante, Ausschnitt ohne Glanz, Lichtstände), None ohne Bilder."""
    (width, height), band = image.size, min(image.width, int(look.band * scale))
    mask = strips(look.codes, (band, height), int(look.strip * scale), 24 * scale, look.fade, folder).getchannel("A")
    if look.shade:
        shade = min(height, int(look.shade * scale))
        line = _ramp(shade, 0, shade).rotate(270, expand=True).resize((band, shade))
        mask.paste(0, (0, height - shade), line)
    box = mask.getbbox()
    if box is None:
        return None
    left = width - band + box[0]
    mask = mask.crop((box[0], 0, band, height))
    plain = image.crop((left, 0, width, height))
    return left, plain, foil.Frames(plain, scale, lambda shiny: Image.composite(shiny, plain, mask))


# ── Hintergrund-Rechner ──
def _work(jobs: "queue.Queue", out: "queue.Queue", folder: str, loads: bool) -> None:
    """Thread des Painter (kein Verweis auf Fenster): erst alles mit vorhandenen Karten, dann fehlende laden."""
    late: List[tuple] = []

    def make(job) -> None:
        key, codes, function, deliver = job
        try:
            result = function()
        except Exception as e:  # beschädigtes Bild o. Ä.: die Ansicht bleibt ohne Bild benutzbar
            dlog(f"[ARTWORK] {type(e).__name__}: {e}")
            return
        if all(os.path.exists(card_images.image_path(c, folder)) for c in codes):
            if key is not None:
                _remember(_done, key, result)
        else:
            late.append(job)
        out.put((deliver, result))

    while True:
        try:
            job = jobs.get_nowait()
        except queue.Empty:
            break
        make(job)
    again, late = late, []
    if again and loads and card_images.download({c for job in again for c in job[1]}, folder=folder):
        for job in again:
            make(job)
    out.put(None)


class Painter:
    """Rechnet Bilder nebenher; deliver(Ergebnis) läuft im Tk-Thread (sofort, wenn das Bild schon fertig ist). Ist es ein
    Generator, geht er stückweise weiter: Viele Bilder auf einmal hielten sonst laufende Bewegungen an.
    loads=False: Fehlende Karten lädt jemand anderes."""

    POLL_MS = 5  # läuft nur, solange gerechnet wird

    def __init__(self, widget: tk.Misc, folder: str = card_images.FOLDER, loads: bool = True):
        self.widget, self.folder, self.loads = widget, folder, loads
        self._jobs: "queue.Queue" = queue.Queue()
        self._out: "queue.Queue" = queue.Queue()
        self._running = 0
        self._steps = None  # angefangene Lieferung
        self._job = None
        self._start = None

    def want(self, key: Optional[tuple], codes: Sequence[str], make: Callable[[], object],
             deliver: Callable[[object], Optional[Iterator]], later: bool = False) -> None:
        """later: nicht dringend (außerhalb des Fensters) – auch ein fertiges Bild kommt erst nach und nach.
        key None: nicht aufheben (große Ergebnisse)."""
        key = key and (self.folder, *key)
        if key in _done:
            if later:
                self._out.put((deliver, _done[key]))
                self._listen()
            else:
                for _ in deliver(_done[key]) or ():
                    pass
            return
        self._jobs.put((key, codes, make, deliver))
        if self._start is None:  # alles, was gleich noch kommt, erledigt derselbe Thread
            self._start = self.widget.after_idle(self._launch)

    def _launch(self) -> None:
        self._start = None
        self._running += 1
        threading.Thread(target=_work, args=(self._jobs, self._out, self.folder, self.loads), daemon=True,
                         name="artwork").start()
        self._listen()

    def _listen(self) -> None:
        if self._job is None:
            self._job = self.widget.after(self.POLL_MS, self._poll)

    def _poll(self) -> None:
        self._job = None
        until = time.perf_counter() + (.001 if motion.running(self.widget) else .006)  # auf mehrere Takte verteilen
        while (self._steps is not None or not self._out.empty()) and time.perf_counter() < until:
            if self._steps is not None:
                if next(self._steps, self) is self:
                    self._steps = None
                continue
            item = self._out.get()
            if item is None:
                self._running -= 1
            else:
                self._steps = item[0](item[1])
        if self._running or self._steps is not None or not self._out.empty():
            self._job = self.widget.after(self.POLL_MS, self._poll)

    def close(self) -> None:
        for job in (self._job, self._start):
            if job is not None:
                self.widget.after_cancel(job)
        self._job = self._start = None


def luminance(picture: Image.Image) -> np.ndarray:
    """Relative Helligkeit je Pixel (WCAG)."""
    c = np.asarray(picture.convert("RGB"), np.float32) / 255
    return np.where(c <= .04045, c / 12.92, ((c + .055) / 1.055) ** 2.4) @ np.array([.2126, .7152, .0722], np.float32)


def _rgba(color: str, alpha: int) -> tuple:
    return (*(int(color[i:i + 2], 16) for i in (1, 3, 5)), alpha)


# ── Zeichenfläche mit Bild ──
class BannerText:
    """Text auf einem Banner, zu bedienen wie ein tk.Label (config/cget mit text, fg, textvariable, wraplength)."""

    def __init__(self, banner: "Banner", x: int, y: int, text_font: tuple, fg: str = TEXT, anchor: str = "nw"):
        self.banner, self.anchor = banner, anchor
        self.plate = banner.create_image(0, 0, anchor="nw", state=tk.HIDDEN)
        self.item = banner.create_text(x, y, text="", font=text_font, fill=fg, anchor=anchor)
        self._values = {"text": "", "fg": fg, "font": text_font, "wraplength": 0}
        self._variable = self._trace = self._photo = self._tip = self._tip_job = None
        banner.texts.append(self)
        banner.bind("<Destroy>", lambda e: self._unwatch(), add="+")  # sonst hielte Tcl Banner und Ansicht fest

    def config(self, **values) -> None:
        if "textvariable" in values:
            self._unwatch()
            self._variable = values.pop("textvariable") or None
            if self._variable is not None:
                self._trace = self._variable.trace_add("write", lambda *_: self._refresh())
        self._values.update(values)
        self._refresh()

    configure = config

    def _unwatch(self) -> None:
        if self._variable is not None:
            self._variable.trace_remove("write", self._trace)
            self._variable = None

    def __getattr__(self, name: str):
        """Alles, was nur ein Fenster kann (motion fragt danach), beantwortet die Zeichenfläche."""
        if name == "banner":
            raise AttributeError(name)
        return getattr(self.banner, name)

    def cget(self, name: str):
        return self._variable.get() if name == "text" and self._variable is not None else self._values[name]

    def move(self, x: int, y: int) -> None:
        self.banner.coords(self.item, x, y)
        self._refresh()

    def show(self, on: bool) -> None:
        self.banner.itemconfigure(self.item, state=tk.NORMAL if on else tk.HIDDEN)
        self._refresh()

    def right(self) -> int:
        """Rechte Kante (für einen Text daneben)."""
        box = self.banner.bbox(self.item) if self.cget("text") else None
        return box[2] if box else round(self.banner.coords(self.item)[0])

    def tip(self, text: Callable[[], str]) -> None:
        """Erklärung nach kurzem Verweilen auf dem Text."""
        def hide(_event=None) -> None:
            if self._tip_job is not None:
                self.banner.after_cancel(self._tip_job)
                self._tip_job = None
            if self._tip is not None:
                self._tip.destroy()
                self._tip = None

        def show() -> None:
            self._tip_job = None
            if text():
                box = self.banner.bbox(self.item)
                self._tip = show_tip(self.banner, text(), self.banner.winfo_rootx() + box[0],
                                     self.banner.winfo_rooty() + box[3] + int(5 * self.banner.s), self.banner.s)

        def enter(_event) -> None:
            hide()
            self._tip_job = self.banner.after(250, show)
        self.banner.tag_bind(self.item, "<Enter>", enter)
        self.banner.tag_bind(self.item, "<Leave>", hide)
        self.banner.bind("<Destroy>", hide, add="+")

    def _refresh(self) -> None:
        try:
            self.banner.itemconfigure(self.item, text=self.cget("text"), fill=self._values["fg"],
                                      width=self._values["wraplength"], font=self._values["font"])
            self.on_picture()
        except tk.TclError:  # Variable überlebt die Ansicht
            pass

    def on_picture(self) -> None:
        """Reicht der Text über die Kartenbilder oder (leuchtende Paletten) auf zu hellen Grund, kommt eine dunkle
        Fläche dahinter."""
        box = self.banner.bbox(self.item)
        hidden = self.banner.itemcget(self.item, "state") == tk.HIDDEN
        if hidden or not self.cget("text") or not box or (box[2] <= self.banner.edge and not self._glares(box)):
            self.banner.itemconfigure(self.plate, state=tk.HIDDEN)
            return
        pad = int(5 * self.banner.s)
        size = box[2] - box[0] + 2 * pad, box[3] - box[1] + 2
        if self._photo is None or (self._photo.width(), self._photo.height()) != size:
            plate = Image.new("RGBA", size)
            ImageDraw.Draw(plate).rounded_rectangle([0, 0, size[0] - 1, size[1] - 1], int(4 * self.banner.s),
                                                    fill=_rgba(BG, 228) if glow.ON else (23, 24, 26, 205))
            self._photo = ImageTk.PhotoImage(plate, master=self.banner)
        self.banner.itemconfigure(self.plate, image=self._photo, state=tk.NORMAL)
        self.banner.coords(self.plate, box[0] - pad, box[1] - 1)

    def _glares(self, box: tuple) -> bool:
        """An irgendeiner Stelle zu wenig Kontrast (4,5:1, kräftige Schrift 3:1)? Nur die leuchtenden Paletten haben
        helle Kerne."""
        picture = self.banner.picture
        if not glow.ON or picture is None:
            return False
        behind = picture.crop((max(0, box[0]), max(0, box[1]), min(picture.width, box[2]), min(picture.height, box[3])))
        if not behind.width or not behind.height:
            return False
        ink = luminance(Image.new("RGB", (1, 1), self._values["fg"]))[0, 0]
        return (ink + .05) / (luminance(behind).max() + .05) < (3 if self._values["font"][0] == FONT_STRONG else 4.5)


class Banner(tk.Canvas):
    """Zeichenfläche mit Deckbild. Kopf und Ansicht können sich ein Bild teilen: top = ab dieser Höhe des Bildes
    (1080p); der `twin` zeigt immer dasselbe Look."""

    def __init__(self, master: tk.Misc, scale: float, height: int, top: int = 0, width: int = 0,
                 folder: str = card_images.FOLDER, on_colors: Optional[Callable[[Tuple[str, str]], None]] = None,
                 loads: bool = True):
        super().__init__(master, bg=BG, highlightthickness=0, bd=0, height=int(height * scale), width=width or 1)
        self.s, self.top, self.on_colors, self.folder = scale, int(top * scale), on_colors, folder
        self.look: Optional[Look] = None
        self.twin: Optional[Banner] = None
        self.lead: Optional[Banner] = None          # wessen twin diese Fläche ist
        self.shine: Optional[foil.Shine] = None     # Folienglanz (beim twin führt ihn der lead)
        self._shine_left = 0
        self._shine_photo = self._shine_for = None  # _shine_for: Bild, zu dem gerade ein Glanz entsteht
        self.colors = NEUTRAL
        self.picture: Optional[Image.Image] = None  # der gezeigte Ausschnitt
        self.edge = width or 10 ** 6                # ab hier liegen Kartenbilder unter dem Text
        self.texts: List[BannerText] = []
        self._widgets: List[tuple] = []
        self._photo = self._wipe = None
        self._width = width
        self._item = self.create_image(0, 0, anchor="nw")
        self._shine_item = self.create_image(0, 0, anchor="nw", state=tk.HIDDEN)
        self.painter = Painter(self, folder, loads)
        self.bind("<Configure>", self._on_configure, add="+")
        self.bind("<Destroy>", lambda e: (self._stop_shine(), self.painter.close()), add="+")
        self.bind("<Motion>", self._on_motion, add="+")
        self.bind("<Leave>", self._on_leave, add="+")

    def join(self, head: "Banner") -> None:
        """Den Kopf darüber ab jetzt mitführen."""
        self.twin, head.lead = head, self
        if self.look is not None:
            head.show(self.look)

    def show(self, look: Look) -> None:
        if look != self.look:
            self.look = look
            self._request(animate=True)

    def reload(self) -> None:
        """Noch einmal zeichnen: Inzwischen sind Kartenbilder dazugekommen."""
        self._request(animate=True)

    def _on_configure(self, event) -> None:
        if event.width != self._width:
            self._width = event.width
            self._request(animate=False)

    def _request(self, animate: bool) -> None:
        look, width, scale, folder = self.look, self._width, self.s, self.folder
        if look is None or width <= 1:
            return
        self.painter.want(("banner", look, width, scale), look.codes, lambda: paint(look, width, scale, folder),
                          lambda result: self._deliver(look, width, result, animate))

    def _deliver(self, look: Look, width: int, result: tuple, animate: bool) -> None:
        if look != self.look or width != self._width:
            return  # inzwischen überholt
        if self.twin is not None and self.twin.winfo_exists():  # dasselbe Bild, nur einmal gerechnet
            self.twin.look, self.twin._width = look, width
            self.twin._deliver(look, width, result, animate)
        image, self.colors, self.edge = result
        height = int(self.cget("height"))
        if image.height < self.top + height:  # Ansicht reicht tiefer als das Bild
            full = Image.new("RGB", (image.width, self.top + height), BG)
            full.paste(image)
            image = full
        self._stop_shine()
        self._change(image.crop((0, self.top, image.width, self.top + height)), animate)
        if self.on_colors is not None:
            self.on_colors(self.colors)
        lead = self._leading()
        if lead is None:
            if look.foil and look.codes:
                self._want_shine(look, result[0], animate)
        elif lead.shine is not None and lead.look == look:
            self._show_shine(lead._shine_left, lead.shine.image)

    # ── Folienglanz ──
    def _leading(self) -> Optional["Banner"]:
        """Die Ansicht, deren Bild diese Fläche gerade mitzeigt."""
        lead = self.lead
        return lead if lead is not None and lead.winfo_exists() and lead.twin is self else None

    def _want_shine(self, look: Look, image: Image.Image, animate: bool) -> None:
        """Das Licht folgt dem hereinwischenden Bild: Nach einem Drittel der Zeit liegen die Kartenbilder schon frei."""
        scale, folder = self.s, self.folder
        start, self._shine_for = time.perf_counter() + (WIPE_MS / 3000 if animate and motion.enabled() else 0), image

        def deliver(result: Optional[tuple]) -> None:
            if result is None:
                return
            if self._shine_for is not image or self._leading() is not None:  # inzwischen überholt
                result[2].stop()
                return
            self._stop_shine()
            self._shine_left, plain, pictures = result
            self.shine = foil.Shine(self, plain, pictures, self._light,
                                    max(0, round((start - time.perf_counter()) * 1000)))
        self.painter.want(None, (), lambda: foil_frames(image, look, scale, folder), deliver)

    def _light(self, picture: Image.Image) -> None:
        self._show_shine(self._shine_left, picture)
        if self.twin is not None and self.twin.winfo_exists() and self.twin.look == self.look:
            self.twin._show_shine(self._shine_left, picture)

    def _show_shine(self, left: int, picture: Image.Image) -> None:
        part = picture.crop((0, self.top, picture.width, min(picture.height, self.top + int(self.cget("height")))))
        if self._shine_photo is None or (self._shine_photo.width(), self._shine_photo.height()) != part.size:
            self._shine_photo = ImageTk.PhotoImage(part, master=self)
        else:
            self._shine_photo.paste(part)
        self.itemconfigure(self._shine_item, image=self._shine_photo, state=tk.NORMAL)
        self.coords(self._shine_item, left, 0)

    def _stop_shine(self) -> None:
        self._shine_for = None
        if self.shine is not None:
            self.shine.stop()
            self.shine = None

    def _on_motion(self, event) -> None:
        owner = self._leading() or self
        if owner.shine is not None:
            owner.shine.follow(event.x - owner._shine_left, event.y + self.top)

    def _on_leave(self, _event) -> None:
        owner = self._leading() or self
        if owner.shine is not None:
            owner.shine.rest()

    def _change(self, new: Image.Image, animate: bool) -> None:
        """Das neue Bild wischt schräg von rechts herein."""
        old = self.picture if self.picture is not None and self.picture.size == new.size else Image.new(
            "RGB", new.size, BG)
        if self.itemcget(self._shine_item, "state") != tk.HIDDEN:  # der Glanz wischt mit dem alten Bild hinaus
            if old is self.picture:
                old = old.copy()
                old.paste(ImageTk.getimage(self._shine_photo).convert("RGB"),
                          tuple(int(v) for v in self.coords(self._shine_item)))
                self._photo.paste(old)
            self.itemconfigure(self._shine_item, state=tk.HIDDEN)
        self.picture = new
        if self._photo is None or (self._photo.width(), self._photo.height()) != new.size:
            self._photo = ImageTk.PhotoImage(old, master=self)
            self.itemconfigure(self._item, image=self._photo)
        if self._wipe is not None:
            self._wipe.cancel()
        self.settle()
        for text in self.texts:
            text.on_picture()
        width, soft = new.width, int(160 * self.s)
        ramp = _ramp(2 * width + soft, width, width + soft).resize((2 * width + soft, new.height)) if animate else None

        def step(q: float) -> None:
            if q >= 1 or ramp is None:
                self._photo.paste(new)
                return
            x = round((width + soft) * q)
            self._photo.paste(Image.composite(new, old, ramp.crop((x, 0, x + width, new.height))))
        self._wipe = motion.tween(self, WIPE_MS if animate else 0, step)

    # ── Texte und Knöpfe ──
    def text(self, x: float, y: float, size: int = SIZE_TEXT, bold: bool = False, fg: str = TEXT,
             anchor: str = "nw") -> BannerText:
        return BannerText(self, int(x * self.s), int(y * self.s), font(size, self.s, bold), fg, anchor)

    def put(self, widget: tk.Widget, x: float, y: float, right: bool = False) -> None:
        """Knopf o. Ä. auf das Bild setzen; right: x zählt vom rechten Rand."""
        if right:
            widget.place(relx=1, x=-int(x * self.s), y=int(y * self.s), anchor="ne")
        else:
            widget.place(x=int(x * self.s), y=int(y * self.s))
        self._widgets = [w for w in self._widgets if w[0] is not widget]
        self._widgets.append((widget, int(x * self.s), int(y * self.s), right))
        self.settle()

    def color_at(self, left: int, top: int, right: int, bottom: int) -> str:
        """Mittlere Farbe des Bildes in diesem Bereich."""
        if self.picture is None:
            return BG
        box = max(0, left), max(0, top), min(self.picture.width, right), min(self.picture.height, bottom)
        if box[2] <= box[0] or box[3] <= box[1]:
            return BG
        return "#%02x%02x%02x" % self.picture.crop(box).resize((1, 1), Image.BOX).getpixel((0, 0))

    def settle(self) -> None:
        """Die runden Ecken der Knöpfe an das Bild dahinter anpassen."""
        for widget, x, y, right in list(self._widgets):
            if not widget.winfo_exists():
                self._widgets = [w for w in self._widgets if w[0] is not widget]
                continue
            width, height = widget.winfo_reqwidth(), widget.winfo_reqheight()
            left = (self._width - x - width) if right else x
            for child in [widget, *widget.winfo_children()] if type(widget) is tk.Frame else [widget]:
                color = self.color_at(left, y, left + width, y + height)
                if hasattr(child, "set_background"):
                    child.set_background(color)
                else:
                    child.config(bg=color)


# ── Licht und Embleme ──
def sweep(canvas: tk.Canvas, ms: int = SWEEP_MS, again: Callable[[], bool] = lambda: False,
          above: Optional[object] = None):
    """Schräger Lichtstreifen von links nach rechts; again() am Ende = noch ein Durchlauf. Returns: Tween."""
    canvas.delete("sweep")
    if not motion.enabled():
        return None
    height, wide = max(2, int(canvas.cget("height"))), int(max(90, 46 + int(canvas.cget("height"))))
    light = Image.new("L", (wide, height))
    lean = height * .45
    ImageDraw.Draw(light).polygon([(wide * .35 + lean / 2, 0), (wide * .65 + lean / 2, 0),
                                   (wide * .65 - lean / 2, height), (wide * .35 - lean / 2, height)], fill=78)
    stripe = Image.new("RGBA", light.size, "white")
    stripe.putalpha(light.filter(ImageFilter.GaussianBlur(wide * .07)))
    canvas._sweep_photo = ImageTk.PhotoImage(stripe, master=canvas)
    item = canvas.create_image(-wide, 0, image=canvas._sweep_photo, anchor="nw", tags="sweep")
    if above is not None:
        canvas.tag_raise(item, above)
    width, at = max(canvas.winfo_width(), int(canvas.cget("width"))), [-wide]

    def step(q: float) -> None:
        x = round(-wide + (width + wide) * (1 - (1 - q) ** (1 / 3)))  # tween bremst ab, das Licht nicht
        if x != at[0]:
            at[0] = x
            canvas.coords(item, x, 0)

    def done() -> None:
        canvas.delete(item)
        if again():
            canvas._sweep = sweep(canvas, ms, again, above)
    canvas._sweep = motion.tween(canvas, ms, step, done)
    return canvas._sweep


def stop_sweep(canvas: tk.Canvas) -> None:
    move = getattr(canvas, "_sweep", None)
    if move is not None:
        move.cancel()
    canvas._sweep = None
    canvas.delete("sweep")


# Zeichen → (Fläche, Rand, Zeichen)
EMBLEMS = {"good": ("#24382a", "#55905f", GOOD), "warning": ("#3a3222", "#8a713c", WARN),
           "bell": ("#3a3222", "#8a713c", WARN), "error": ("#3d2725", "#94554e", BAD),
           "question": (PANEL, EDGE, TEXT), "info": (PANEL, EDGE, TEXT)}


def emblem(kind: str, size: int, drawn: float = 1.0, angle: float = 0.0) -> Image.Image:
    """Rundes Zeichen (RGBA): good = Haken (drawn: so weit gezeichnet), bell = Glocke (angle: Ausschlag in Grad),
    warning/error = !, question = ?, info = i."""
    fill, edge, ink = EMBLEMS[kind]
    big = 96  # Zeichenraster: 24 Einheiten zu 4 Pixeln
    image = Image.new("RGBA", (big, big))
    draw = ImageDraw.Draw(image)
    draw.ellipse([1, 1, big - 2, big - 2], fill=fill, outline=edge, width=5)
    if kind == "good":
        points, left = [(26, 50), (42, 65), (70, 34)], drawn
        lengths = [21.9, 41.8]
        for start, end, length in zip(points, points[1:], lengths):
            part = min(1.0, max(0.0, left * sum(lengths) / length))
            if part <= 0:
                break
            stop = tuple(a + (b - a) * part for a, b in zip(start, end))
            draw.line([start, stop], fill=ink, width=9)
            for x, y in (start, stop):
                draw.ellipse([x - 4.5, y - 4.5, x + 4.5, y + 4.5], fill=ink)
            left -= length / sum(lengths)
    elif kind == "bell":
        bell = Image.new("RGBA", image.size)
        pen = ImageDraw.Draw(bell)
        pen.pieslice([31, 24, 65, 58], 180, 360, fill=ink)
        pen.polygon([(31, 41), (65, 41), (67, 58), (73, 65), (23, 65), (29, 58)], fill=ink)
        pen.ellipse([42, 63, 54, 75], fill=ink)
        pen.ellipse([44, 19, 52, 27], fill=ink)
        image.alpha_composite(bell.rotate(angle, Image.BICUBIC, center=(48, 22)))
    elif kind in ("warning", "error", "info"):
        dot, bar = ((43, 65, 53, 75), (43.5, 22, 52.5, 57)) if kind != "info" else ((43, 21, 53, 31), (43.5, 39, 52.5, 74))
        draw.ellipse(dot, fill=ink)
        draw.rounded_rectangle(bar, 4, fill=ink)
    else:
        draw.arc([33, 21, 63, 51], 180, 90, fill=ink, width=9)
        draw.line([(48, 47), (48, 58)], fill=ink, width=9)
        draw.ellipse([43, 65, 53, 75], fill=ink)
    return image.resize((size, size), Image.LANCZOS)


class Emblem:
    """Ein Emblem auf einer Zeichenfläche: der Haken zeichnet sich einmal, die Glocke läutet zweimal, dann Ruhe."""

    def __init__(self, canvas: tk.Canvas, x: int, y: int, size: int):
        self.canvas, self.size, self.kind = canvas, size, None
        self.item = canvas.create_image(x, y, anchor="nw", state=tk.HIDDEN)
        self._photo = self._tween = None

    def show(self, kind: Optional[str], animate: bool = True) -> None:
        if kind == self.kind:
            return
        self.kind = kind
        if self._tween is not None:
            self._tween.cancel()
        self.canvas.itemconfigure(self.item, state=tk.NORMAL if kind else tk.HIDDEN)
        if kind is None:
            return
        last = [None]

        def step(q: float) -> None:
            even = 1 - (1 - q) ** (1 / 3)
            state = {"good": (q, 0),
                     "bell": (1, round(15 * _swing(even)) if q < 1 else 0)}.get(kind, (1, 0))
            if state != last[0]:
                last[0] = state
                self._photo = ImageTk.PhotoImage(emblem(kind, self.size, *state), master=self.canvas)
                self.canvas.itemconfigure(self.item, image=self._photo)
        moves = {"good": EMBLEM_MS, "bell": RING_MS} if animate else {}
        self._tween = motion.tween(self.canvas, moves.get(kind, 0), step)


def _swing(q: float) -> float:
    """Zweimal hin und her, abklingend."""
    from math import pi, sin
    return sin(q * 4 * pi) * (1 - q)


def shorten(text: str, width: int, measure: Callable[[str], int]) -> str:
    """Text auf eine Breite kürzen („…“)."""
    if measure(text) <= width:
        return text
    while text and measure(text + "…") > width:
        text = text[:-1]
    return text.rstrip() + "…" if text else ""


def small(scale: float) -> tuple:
    return font(SIZE_SMALL, scale)
