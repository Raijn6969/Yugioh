"""
Ist in Master Duel gerade der Deck-Editor offen (Menü "Deck" oder im Duell "Edit Deck")?

Das Overlay soll nur dort zu sehen sein. Erkannt wird der Editor wie bei der automatischen Kalibrierung an der
Überschrift "Main Deck" über dem Deck (Texterkennung) – für beide Lesemethoden gleich, ohne Zugriff aufs Spiel.
Damit das im Hintergrund kaum Rechenzeit kostet, merkt sich der Wächter, wie der Ausschnitt aussah
(kleines Graustufen-Abbild): Sieht er aus wie ein schon gelesener, gilt dessen Ergebnis; gelesen wird nur bei
einem neuen Bild, das beim nächsten Prüfen noch genauso aussieht (ein bewegtes Bild – Duell, Animation – wird nicht
gelesen, sondern zählt als "kein Editor"), und höchstens alle OCR_INTERVAL Sekunden. Erst nach NEGATIVE_CONFIRM
Treffern "kein Editor" hintereinander wird ausgeblendet (kurze Störungen lassen das Overlay nicht flackern). Ebenso gilt
der Editor erst nach OCR_FAILURES gescheiterten Lesungen in Folge als nicht prüfbar.
"""

import threading
import time
from typing import Callable, List, Optional, Tuple

import mss
import numpy as np
from PIL import Image

import md_layout
from auto_calibration import deck_editor_visible
from debug_log import dlog_changed

CHECK_INTERVAL = 0.4    # Sekunden zwischen zwei Prüfungen
FAST_INTERVAL = 0.15    # … solange das Overlay noch auf sein erstes Erscheinen wartet, höchstens FAST_TIME lang
FAST_TIME = 5.0
OCR_INTERVAL = 1.0      # höchstens so oft Texterkennung (nur bei neuem Bild)
SIGNATURE_SIZE = (48, 12)
SAME_IMAGE = 6.0        # mittlere Abweichung (0–255), bis zu der zwei Ausschnitte als gleich gelten
CACHE_SIZE = 12
NEGATIVE_CONFIRM = 2
OCR_FAILURES = 3        # so viele gescheiterte Lesungen in Folge bis "nicht prüfbar" (ein Hänger ändert nichts)
# Nach dem Zurückwechseln nicht prüfen: das Spiel zeichnet neu (schwarz/halb) → ein sichtbares Overlay würde flackern
GRACE_AFTER_FOCUS = 1.5


# Duell-Menü (Ranked usw.): Fläche mit dem gewählten Deck, darunter der grüne Duell-Knopf mit leuchtender Oberkante.
# Maße in 1920×1080: Breite der Kante, Fläche relativ zu ihrem linken Ende (x1, y1, x2, y2)
TILE_EDGE = 422
DECK_TILE = (-24, -228, 436, -32)
TILE_CONTRAST = 6       # so viel heller als die Umgebung ist die durchscheinende Fläche mindestens (0–255)


def deck_tile(pixels: np.ndarray, scale: float) -> Optional[Tuple[int, int, int, int]]:
    """Fläche des gewählten Decks im Duell-Menü (x1, y1, x2, y2 im Bild), None = anderer Bildschirm. pixels: RGB."""
    r, g, b = pixels[..., 0], pixels[..., 1], pixels[..., 2]
    edge = (g > 190) & (b < 60) & (r > 130) & (r < 235)
    for y in np.flatnonzero(edge.sum(1) > .9 * TILE_EDGE * scale):
        xs = np.flatnonzero(edge[y])  # links daneben leuchten auf derselben Höhe die Rang-Kacheln: längstes Stück
        xs = max(np.split(xs, np.flatnonzero(np.diff(xs) > 4) + 1), key=len)
        if not .9 * TILE_EDGE * scale <= len(xs) <= 1.1 * TILE_EDGE * scale:
            continue
        x1, y1, x2, y2 = (round(start + v * scale) for start, v in zip((xs[0], y, xs[0], y), DECK_TILE))
        near = max(3, round(5 * scale))  # so weit neben dem Rand wird verglichen
        if min(x1, y1) < near or x2 + near >= pixels.shape[1]:
            continue
        gray = pixels[y1 - near:y2, x1 - near:x2 + near + 1].mean(2)
        side, top = gray[4 * near:-4 * near], gray[:, 6 * near:-6 * near]  # ohne die runden Ecken
        steps = side[:, 2 * near] - side[:, 0], side[:, -1 - 2 * near] - side[:, -1], top[2 * near] - top[0]
        if all(np.median(step) >= TILE_CONTRAST for step in steps):
            return x1, y1, x2, y2
    return None


def header_signature(image: Image.Image) -> bytes:
    return image.convert("L").resize(SIGNATURE_SIZE).tobytes()


def signature_distance(a: bytes, b: bytes) -> float:
    return sum(abs(x - y) for x, y in zip(a, b)) / max(1, len(a))


class EditorDetector:
    """Entscheidet aus dem Ausschnitt über dem Deck. Ohne Spiel/Bildschirm testbar (grab/read austauschbar)."""

    def __init__(self, read_text: Callable[[], bool], clock: Callable[[], float] = time.monotonic):
        self.read_text = read_text            # Texterkennung: steht dort "…deck"?
        self.clock = clock
        self.cache: List[Tuple[bytes, bool]] = []
        # False = (noch) kein Editor erkannt → Overlay aus, auch beim ersten Holen des Spiels nach vorne;
        # None = nicht prüfbar (kein 16:9, keine Texterkennung) → Overlay zeigen
        self.visible: Optional[bool] = False
        self._negatives = 0
        self._failures = 0
        self._last_ocr = -OCR_INTERVAL
        self._previous: Optional[bytes] = None  # Abbild der letzten Prüfung (nur wenn es unbekannt war)

    def update(self, image: Optional[Image.Image]) -> Optional[bool]:
        """Neues Bild des Ausschnitts (None = nicht prüfbar, z.B. kein 16:9). Returns: Editor sichtbar?"""
        if image is None:
            self.visible, self._negatives, self._failures, self._previous = None, 0, 0, None
            return None
        signature = header_signature(image)
        known = next((result for sig, result in self.cache if signature_distance(sig, signature) <= SAME_IMAGE),
                     None)
        if known is None:
            previous, self._previous = self._previous, signature
            if previous is None and self.visible is None:
                return None  # allererstes Bild: erst sehen, ob es stillsteht
            if previous is None or signature_distance(previous, signature) > SAME_IMAGE:
                known = False  # neu/bewegt (Duell, Animation): vorläufig kein Editor, aber nicht lesen
            elif self.clock() - self._last_ocr < OCR_INTERVAL:
                return self.visible  # steht still, aber gerade erst gelesen → beim nächsten Mal
            else:
                self._last_ocr, self._previous = self.clock(), None
                try:
                    known = bool(self.read_text())
                except Exception as e:  # Texterkennung hängt oder fehlt
                    dlog_changed("editor-ocr", f"[EDITOR] Texterkennung fehlgeschlagen: {type(e).__name__}: {e}")
                    self._failures += 1
                    self._previous = signature  # dasselbe Bild später noch einmal lesen, nicht als neu zählen
                    if self._failures >= OCR_FAILURES:
                        self.visible, self._negatives = None, 0
                    return self.visible
                self._failures = 0
                self.cache = [(signature, known)] + self.cache[:CACHE_SIZE - 1]
        else:
            self._previous = None
        if known:
            self.visible, self._negatives = True, 0
        else:
            self._negatives += 1
            if self._negatives >= NEGATIVE_CONFIRM or self.visible is None:
                self.visible = False
        return self.visible


class EditorWatcher:
    """
    Hintergrund-Thread: prüft, solange Master Duel vorne ist (md_front) und nichts darüber liegt (paused),
    ob der Deck-Editor zu sehen ist. Beide Schalter setzt das Overlay. Bewusst ohne Verweis aufs Overlay:
    Sonst könnte dessen Tk-Fenster beim Beenden in diesem Thread aufgeräumt werden (Tk-Absturz).
    """

    def __init__(self, tesseract_cmd: str):
        self.tesseract_cmd = tesseract_cmd
        self.md_front = False   # Master Duel ist das Fenster vorne
        self.paused = False     # z.B. Mouseover-Fenster des Deck-Fensters offen (kann über der Überschrift liegen)
        self.find_tile = False  # auch nach dem gewählten Deck im Duell-Menü suchen (für editor_hint)
        self.tile: Optional[Tuple[int, int, int, int]] = None  # … dort liegt es auf dem Bildschirm
        self.detector: Optional[EditorDetector] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._was_front = False
        self._grace_until = 0.0
        self._fast_until = 0.0

    @property
    def visible(self) -> Optional[bool]:
        return self.detector.visible if self.detector else None

    @property
    def fast(self) -> bool:
        """Editor noch nicht erkannt und das Spiel erst seit Kurzem (oder noch nicht) vorne: öfter nachsehen."""
        return self.visible is not True and (not self._was_front or time.monotonic() < self._fast_until)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _should_check(self, now: float) -> bool:
        """Prüfen? Nicht im Hintergrund, nicht pausiert und nicht in der Schonzeit nach dem Zurückwechseln."""
        if not self.md_front:
            self._was_front = False
            return False
        if not self._was_front:
            self._was_front, self._fast_until = True, now + FAST_TIME
            self._grace_until = now if self.visible is False else now + GRACE_AFTER_FOCUS
        return not self.paused and now >= self._grace_until

    def _run(self) -> None:
        with mss.MSS() as sct:  # mss-Instanzen gehören zu ihrem Thread
            state = {"frame": None}

            def read_text() -> bool:
                return deck_editor_visible(sct, state["frame"], self.tesseract_cmd)

            self.detector = EditorDetector(read_text)
            while not self._stop.wait(FAST_INTERVAL if self.fast else CHECK_INTERVAL):
                try:
                    if not self._should_check(time.monotonic()):
                        self.tile = None
                        continue
                    frame = md_layout.md_frame()
                    state["frame"] = frame
                    image = None
                    if frame is not None and frame.is_16_9:
                        shot = sct.grab(frame.region(*md_layout.MAIN_HEADER_REGION))
                        image = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
                    self.detector.update(image)
                    self.tile = self._look_for_tile(sct, frame) if self.find_tile and image is not None else None
                except Exception:  # Fenster gerade zu o.Ä. → beim nächsten Mal
                    self.tile = None

    @staticmethod
    def _look_for_tile(sct, frame: md_layout.Frame) -> Optional[Tuple[int, int, int, int]]:
        shot = np.asarray(sct.grab(frame.region(0, 0, md_layout.REF_W, md_layout.REF_H)))
        box = deck_tile(shot[..., 2::-1], frame.scale_x)
        return box and (box[0] + frame.left, box[1] + frame.top, box[2] + frame.left, box[3] + frame.top)
