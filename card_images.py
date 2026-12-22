"""
Kartenbilder (klein) für die Anzeige, z.B. im Staples-Fenster.

Einmal von YGOPRODeck geladen und neben dem Programm gespeichert (card_images/<Passcode>.jpg) – YGOPRODeck bittet
darum, Bilder lokal zu speichern statt sie immer wieder abzurufen. Danach geht alles offline.
"""

import os
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Iterable, Optional, Tuple

from PIL import Image, ImageTk
from lazy_requests import requests

from app_paths import DATA_DIR

FOLDER = os.path.join(DATA_DIR, "card_images")
IMAGE_URL = "https://images.ygoprodeck.com/images/cards_small/{id}.jpg"
TIMEOUT = 20
PAUSE = 0.05   # nach jedem Download (die Seite freundlich behandeln)
PARALLEL = 4   # Bilder gleichzeitig
JPEG_START = bytes([0xFF, 0xD8])


READY_MAX = 800  # verkleinerte Bilder im Speicher (6–35 KB je Bild, zusammen höchstens rund 25 MB)
_ready: Dict[tuple, object] = {}  # (Pfad, Größe) → verkleinertes Bild, für alle Ansichten gemeinsam


def image_path(passcode: str, folder: str = FOLDER) -> str:
    return os.path.join(folder, f"{passcode}.jpg")


def card_back_path(folder: str = FOLDER) -> str:
    return os.path.join(folder, "back.jpg")


def ensure_card_back(folder: str = FOLDER) -> Optional[str]:
    path = card_back_path(folder)
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return path
    try:
        os.makedirs(folder, exist_ok=True)
        resp = requests.get("https://images.ygoprodeck.com/images/cards/back.jpg", timeout=10)
        if resp.status_code == 200 and resp.content[:2] == JPEG_START:
            tmp = path + f".{threading.get_ident()}.part"
            try:
                with open(tmp, "wb") as f:
                    f.write(resp.content)
                os.replace(tmp, path)
                return path
            finally:
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
    except Exception:
        pass
    return None


def download(passcodes: Iterable[str], session=None, folder: str = FOLDER) -> int:
    """Fehlende Bilder laden (unbekannte/offline werden übersprungen). Returns: Anzahl neu geladener Bilder."""
    todo = [p for p in dict.fromkeys(str(p) for p in passcodes if p)
            if p.isdigit() and not os.path.exists(image_path(p, folder))]
    if not todo:
        return 0
    os.makedirs(folder, exist_ok=True)
    own = session is None
    session = session or requests.Session()  # eine Verbindung für alle Bilder (statt je Bild neu aufbauen)

    def load(passcode: str) -> bool:
        try:
            resp = session.get(IMAGE_URL.format(id=passcode), timeout=TIMEOUT)
        except Exception:
            return False
        if resp.status_code != 200 or resp.content[:2] != JPEG_START:  # wirklich ein JPEG?
            return False
        tmp = image_path(passcode, folder) + f".{threading.get_ident()}.part"
        try:
            with open(tmp, "wb") as f:
                f.write(resp.content)
            os.replace(tmp, image_path(passcode, folder))
        except OSError:  # Platte voll o. Ä.: kein halbes Bild liegen lassen
            try:
                os.remove(tmp)
            except OSError:
                pass
            return False
        time.sleep(PAUSE)
        return True

    try:
        with ThreadPoolExecutor(max_workers=min(PARALLEL, len(todo))) as pool:
            return sum(pool.map(load, todo))
    finally:
        if own:
            session.close()


def load_resized(passcode: str, size: Tuple[int, int], folder: str = FOLDER):
    """Gespeichertes Bild verkleinert (PIL) oder None. Nicht verändern: Das Bild bleibt für die nächste Ansicht."""
    ready = ready_image(passcode, size, folder)
    if ready is not None:
        return ready
    path = image_path(passcode, folder)
    try:
        with Image.open(path) as image:
            image.draft("RGB", (size[0] * 2, size[1] * 2))  # JPEG gleich kleiner entpacken, wo es ohne Verlust reicht
            resized = image.convert("RGB").resize(size, Image.LANCZOS)
    except (OSError, ValueError):
        return None
    if len(_ready) >= READY_MAX:
        _ready.clear()
    _ready[path, tuple(size)] = resized
    return resized


def ready_image(passcode: str, size: Tuple[int, int], folder: str = FOLDER):
    """Schon einmal verkleinertes Bild (PIL) oder None – ohne Zugriff auf die Platte."""
    return _ready.get((image_path(passcode, folder), tuple(size)))


class PhotoCache:
    """Geladene Bilder für Tk (in einer Größe); hält die Referenzen, sonst räumt Python sie weg."""

    def __init__(self, master, size: Tuple[int, int], folder: str = FOLDER):
        self.master, self.size, self.folder = master, size, folder
        self._photos: Dict[str, object] = {}
        self._prepared: Dict[str, object] = {}  # schon verkleinert (im Hintergrund), noch kein PhotoImage
        self.lazy = False  # True: nie selbst von der Platte lesen, ein PictureLoader liefert die Bilder

    def get(self, passcode: Optional[str]):
        """PhotoImage oder None (kein Bild vorhanden)."""
        if not passcode:
            return None
        if passcode not in self._photos:
            resized = self._prepared.pop(passcode, None) or self._load(passcode)
            self._photos[passcode] = ImageTk.PhotoImage(resized, master=self.master) if resized else None
        return self._photos[passcode]

    def prepare(self, passcodes) -> None:
        """Bilder schon laden und verkleinern (darf im Hintergrund laufen) – get() ist danach schnell."""
        for passcode in passcodes:
            if passcode and passcode not in self._photos and passcode not in self._prepared:
                resized = self._load(passcode)
                if resized is not None:
                    self._prepared[passcode] = resized

    def _load(self, passcode: str):
        return None if self.lazy else load_resized(passcode, self.size, self.folder)

    def accept(self, passcode: str, image) -> None:
        """Fertig verkleinertes Bild übernehmen (vom PictureLoader)."""
        self._photos.pop(passcode, None)
        self._prepared[passcode] = image

    def forget_missing(self) -> bool:
        """Bilder, die noch fehlten, beim nächsten get() erneut von der Platte lesen (inzwischen geladen).
        Returns: Fehlte überhaupt eins? Sonst muss nichts neu gezeichnet werden."""
        found = {k: v for k, v in self._photos.items() if v is not None}
        missed = len(found) < len(self._photos)
        self._photos = found
        return missed

    def missing(self, passcodes) -> list:
        """Passcodes ohne gespeichertes Bild."""
        return [p for p in passcodes if p and not os.path.exists(image_path(p, self.folder))]


def _fetch(passcodes: list, sizes: list, folder: str, out: "queue.Queue") -> None:
    """Hintergrund-Thread des PictureLoader (nur PIL, kein Verweis auf Fenster): erst die gespeicherten Bilder, dann
    die fehlenden aus dem Internet."""
    def deliver(codes) -> list:
        absent = []
        for code in codes:
            images = [load_resized(code, size, folder) for size in sizes]
            if images[0] is None:
                absent.append(code)
            else:
                out.put((code, images))
        return absent

    try:
        missing = deliver(passcodes)
        if missing and download(missing, folder=folder):
            deliver(missing)
    finally:
        out.put(None)


class PictureLoader:
    """Lädt und verkleinert Bilder im Hintergrund für einen oder mehrere PhotoCaches (die lesen dann nie selbst von
    der Platte). on_ready() läuft im Tk-Thread, sobald neue Bilder da sind."""

    POLL_MS = 15
    DRAW_MS = 120  # höchstens so oft on_ready, solange noch Bilder kommen (jedes Mal wird neu gezeichnet)

    def __init__(self, widget, caches: list, on_ready):
        self.widget, self.caches, self.on_ready = widget, caches, on_ready
        self._out: "queue.Queue" = queue.Queue()
        self._asked: set = set()
        self._running = 0
        self._job = None
        self._fresh = False
        self._drawn = 0.0
        for cache in caches:
            cache.lazy = True

    def want(self, passcodes: Iterable[Optional[str]]) -> None:
        """Diese Bilder besorgen (schon verlangte werden übersprungen). Vor dem Zeichnen aufrufen."""
        todo = [p for p in dict.fromkeys(passcodes) if p and p not in self._asked]
        if not todo:
            return
        self._asked.update(todo)
        for code in list(todo):  # in einer anderen Ansicht schon gezeigt: sofort da, ohne zweites Zeichnen
            images = [ready_image(code, cache.size, cache.folder) for cache in self.caches]
            if None not in images:
                todo.remove(code)
                for cache, image in zip(self.caches, images):
                    cache.accept(code, image)
        if not todo:
            return
        self._running += 1
        threading.Thread(target=_fetch, daemon=True, args=(
            todo, [cache.size for cache in self.caches], self.caches[0].folder, self._out)).start()
        if self._job is None:
            self._job = self.widget.after(self.POLL_MS, self._poll)

    def _poll(self) -> None:
        self._job = None
        while not self._out.empty():
            item = self._out.get()
            if item is None:
                self._running -= 1
                continue
            for cache, image in zip(self.caches, item[1]):
                cache.accept(item[0], image)
            self._fresh = True
        if self._running:
            self._job = self.widget.after(self.POLL_MS, self._poll)
        if self._fresh and (not self._running or time.monotonic() - self._drawn > self.DRAW_MS / 1000):
            self._fresh = False
            self.on_ready()
            self._drawn = time.monotonic()

    def close(self) -> None:
        if self._job is not None:
            self.widget.after_cancel(self._job)
            self._job = None
