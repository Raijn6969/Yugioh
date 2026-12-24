"""Overlay nur im Deck-Editor: Erkennung über die Überschrift "Main Deck" mit möglichst wenig Texterkennung."""

import unittest
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw

import editor_watch


def header(text: str, shade: int = 30) -> Image.Image:
    image = Image.new("RGB", (200, 50), (shade, shade, shade))
    ImageDraw.Draw(image).text((10, 15), text, fill=(240, 240, 240))
    return image


class EditorDetectorTest(unittest.TestCase):
    def setUp(self):
        self.now = [100.0]
        self.answers = []   # nächste Ergebnisse der Texterkennung
        self.reads = 0

        def read_text():
            self.reads += 1
            return self.answers.pop(0)

        self.detector = editor_watch.EditorDetector(read_text, clock=lambda: self.now[0])

    def tick(self, image, seconds=0.4):
        self.now[0] += seconds
        return self.detector.update(image)

    def test_editor_is_read_once_then_recognised_by_image(self):
        self.answers = [True]
        self.assertFalse(self.detector.visible)  # Spiel gerade erst vorne: Overlay nicht kurz aufblitzen lassen
        self.assertFalse(self.tick(header("Main Deck")))  # neues Bild: erst sehen, ob es stillsteht (Overlay noch aus)
        self.assertTrue(self.tick(header("Main Deck")))
        for _ in range(20):
            self.assertTrue(self.tick(header("Main Deck")))
        self.assertEqual(self.reads, 1)  # danach nur noch Bildvergleich

    def test_leaving_the_editor_hides_after_two_checks(self):
        self.answers = [True, False]
        self.tick(header("Main Deck"))
        self.tick(header("Main Deck"))
        self.tick(header("Duel Pass", shade=90), seconds=1.0)  # neues Bild, noch nicht gelesen
        self.assertTrue(self.detector.visible)  # neues Bild zählt schon als erstes "nein"
        self.assertFalse(self.tick(header("Duel Pass", shade=90)))  # gelesen → bestätigt, 2 Prüfungen wie vor B15
        self.assertEqual(self.reads, 2)
        self.assertTrue(self.tick(header("Main Deck")))  # zurück im Editor → sofort wieder da, ohne Lesen
        self.assertEqual(self.reads, 2)

    def test_leaving_the_editor_to_a_still_menu_hides_within_a_second(self):
        self.answers = [True, False]
        self.tick(header("Main Deck"), seconds=2.0)
        self.tick(header("Main Deck"), seconds=2.0)
        self.tick(header("Main Deck"), seconds=2.0)  # lange her, dass zuletzt gelesen wurde
        start = self.now[0]
        self.now[0] += 0.4
        while self.detector.update(header("Menü", shade=90)) is not False:
            self.now[0] += 0.4
            self.assertLessEqual(self.now[0] - start, 1.0)

    def test_start_outside_the_editor_hides_at_once(self):
        self.answers = [False]
        self.tick(header("Home"))
        self.assertFalse(self.tick(header("Home")))

    def test_moving_image_is_never_read_but_counts_as_no_editor(self):
        self.answers = [True] * 10
        for i in range(30):  # Duell: jedes Bild anders
            self.tick(header("Duel", shade=8 * (i % 30)), seconds=0.4)
        self.assertEqual(self.reads, 0)
        self.assertFalse(self.detector.visible)

    def test_still_image_is_read_exactly_once(self):
        self.answers = [False]
        for _ in range(10):
            self.tick(header("Home"), seconds=0.4)
        self.assertEqual(self.reads, 1)

    def test_text_recognition_is_throttled_for_screens_that_keep_changing_and_stopping(self):
        self.answers = [False] * 10
        for i in range(10):  # je zwei gleiche Bilder hintereinander, dann ein neues
            self.tick(header("Home", shade=20 * (i // 2)), seconds=0.4)
        self.assertLessEqual(self.reads, 3)  # 4 s → höchstens etwa einmal pro Sekunde

    def test_not_checkable_means_show(self):
        self.answers = [False]
        self.tick(header("Home"))
        self.tick(header("Home"))
        self.assertIsNone(self.tick(None))  # z.B. Master Duel nicht im 16:9-Format

    def test_only_repeated_ocr_failures_mean_not_checkable(self):
        self.answers = [True]
        self.tick(header("Main Deck"))
        self.tick(header("Main Deck"))

        def broken():
            raise OSError("Tesseract fehlt")
        self.detector.read_text = broken
        with mock.patch.object(editor_watch, "dlog_changed") as log:
            self.tick(header("Neu", shade=200), seconds=2)
            self.assertTrue(self.tick(header("Neu", shade=200), seconds=2))   # erste Lesung gescheitert
            self.assertTrue(self.tick(header("Neu", shade=200), seconds=2))   # zweite
            self.assertIsNone(self.tick(header("Neu", shade=200), seconds=2))  # dritte: nicht prüfbar
        self.assertIn("Tesseract fehlt", log.call_args.args[1])


def duel_menu(scale=1.0, edge=(205, 253, 4), tile=31):
    """Rechter Teil des Duell-Menüs: durchscheinende Deck-Fläche, darunter der Knopf mit leuchtender Kante."""
    image = Image.new("RGB", (700, 500), (8, 3, 16))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((100, 100, 559, 295), 14, fill=(8 + tile, 3 + tile, 16 + tile))
    draw.rectangle((115, 328, 560, 420), fill=(139, 147, 4))
    draw.rectangle((124, 328, 545, 329), fill=edge)
    draw.rectangle((20, 250, 22, 400), fill=edge)  # Rand einer Rang-Kachel links daneben
    return np.asarray(image.resize((round(700 * scale), round(500 * scale)), Image.BILINEAR))


class DeckTileTest(unittest.TestCase):
    def test_found_at_every_window_size(self):
        for scale in (1600 / 1920, 1.0, 2560 / 1920):
            box = editor_watch.deck_tile(duel_menu(scale), scale)
            for value, expected in zip(box, (100, 100, 560, 296)):
                self.assertAlmostEqual(value, expected * scale, delta=2)

    def test_position_on_the_screen_in_window_mode(self):
        scale = 1600 / 1920
        shot = np.zeros((900, 1600, 4), "uint8")
        shot[300:300 + round(500 * scale), 900:900 + round(700 * scale), :3] = duel_menu(scale)[..., ::-1]  # BGRA
        frame = editor_watch.md_layout.Frame(160, 90, 1600, 900)
        x1, y1, x2, _ = editor_watch.EditorWatcher._look_for_tile(mock.Mock(grab=lambda region: shot), frame)
        for value, expected in ((x1, 160 + 900 + 83), (y1, 90 + 300 + 83), (x2, 160 + 900 + 467)):
            self.assertAlmostEqual(value, expected, delta=2)

    def test_other_screens_do_not_count(self):
        self.assertIsNone(editor_watch.deck_tile(duel_menu(edge=(139, 147, 4)), 1.0))  # abgedunkelt: Gegnersuche
        self.assertIsNone(editor_watch.deck_tile(duel_menu(tile=0), 1.0))              # Knopf ohne Deck darüber
        self.assertIsNone(editor_watch.deck_tile(np.full((500, 700, 3), (205, 253, 4), "uint8"), 1.0))


class GraceAfterFocusTest(unittest.TestCase):
    def test_transition_image_after_switching_back_is_ignored(self):
        watcher = editor_watch.EditorWatcher("tesseract")
        answers = [True, False]
        watcher.detector = editor_watch.EditorDetector(lambda: answers.pop(0), clock=lambda: now)
        now = 100.0
        watcher.md_front = True
        self.assertTrue(watcher._should_check(now))  # noch nichts zu sehen, was flackern könnte: sofort prüfen
        watcher.detector.update(header("Main Deck"))
        self.assertTrue(watcher.detector.update(header("Main Deck")))
        watcher.md_front = False                       # Alt-Tab weg
        self.assertFalse(watcher._should_check(now + 60))
        now += 60
        watcher.md_front = True                        # zurück: Spiel zeichnet noch schwarz
        for _ in range(3):
            now += editor_watch.CHECK_INTERVAL
            if watcher._should_check(now):             # (so wie _run) nur dann das Bild prüfen
                watcher.detector.update(header("", shade=0))
        self.assertEqual(answers, [False])             # Übergangsbild wurde nicht gelesen
        self.assertTrue(watcher.visible)               # alter Wert bleibt, kein Ausblenden
        now += editor_watch.GRACE_AFTER_FOCUS
        self.assertTrue(watcher._should_check(now))    # danach normal
        watcher.paused = True
        self.assertFalse(watcher._should_check(now))

    def test_checks_faster_only_until_the_editor_is_found_or_the_game_was_in_front_for_a_while(self):
        watcher = editor_watch.EditorWatcher("tesseract")
        with mock.patch.object(editor_watch.time, "monotonic", side_effect=lambda: now):
            now = 100.0
            self.assertTrue(watcher.fast)              # Spiel noch nicht vorne
            watcher.detector = editor_watch.EditorDetector(lambda: True)
            watcher.md_front = True
            watcher._should_check(now)
            self.assertTrue(watcher.fast)
            watcher.detector.visible = True
            self.assertFalse(watcher.fast)
            watcher.detector.visible = False
            now += editor_watch.FAST_TIME
            self.assertFalse(watcher.fast)             # z. B. Duell: nicht dauernd schneller prüfen


class ShouldShowTest(unittest.TestCase):
    def decide(self, own, md, editor, running=False, updating=False, covered=False, hidden_by_x=False, fake=None,
               duel=False):
        fake = fake or type("App", (), {})()
        fake.is_running = running
        fake.updates = type("U", (), {"running": updating})()
        fake._hidden_by_x = hidden_by_x
        fake.editor_watch = type("W", (), {"visible": editor})()
        fake.match_watch = type("M", (), {"editor_covered": covered, "in_duel": duel})()
        import Overlay
        return Overlay.MasterDuelImporter._should_show(fake, own, md)

    def test_rules(self):
        self.assertTrue(self.decide(own=False, md=True, editor=True))
        self.assertFalse(self.decide(own=False, md=True, editor=False))   # Master Duel, aber nicht im Editor
        self.assertFalse(self.decide(own=False, md=False, editor=True))   # anderes Programm vorne
        self.assertTrue(self.decide(own=False, md=True, editor=None))     # unbekannt → zeigen
        self.assertTrue(self.decide(own=False, md=True, editor=False, running=True))  # Import läuft
        self.assertTrue(self.decide(own=True, md=False, editor=False))    # Importer selbst angeklickt
        self.assertFalse(self.decide(own=False, md=True, editor=True, covered=True))  # Kartenansicht über dem Editor
        self.assertTrue(self.decide(own=False, md=True, editor=True, covered=True, running=True))
        # Update lädt: Fortschritt zeigen
        self.assertTrue(self.decide(own=False, md=False, editor=False, updating=True))

    def test_unknown_editor_stays_hidden_during_a_duel(self):
        self.assertFalse(self.decide(own=False, md=True, editor=None, duel=True))
        self.assertTrue(self.decide(own=False, md=True, editor=None, duel=True, running=True))
        self.assertTrue(self.decide(own=True, md=False, editor=None, duel=True))
        self.assertTrue(self.decide(own=False, md=True, editor=True, duel=True))  # Side-Deck im Match

    def test_hidden_by_x_survives_a_card_view_but_not_leaving_the_editor(self):
        app = type("App", (), {})()
        self.assertFalse(self.decide(own=False, md=True, editor=True, covered=True, hidden_by_x=True, fake=app))
        self.assertTrue(app._hidden_by_x)    # Kartenansicht ist keine Pause: nach dem Schließen weiter versteckt
        self.assertFalse(self.decide(own=False, md=True, editor=False, hidden_by_x=True, fake=app))
        self.assertFalse(app._hidden_by_x)   # Editor verlassen: danach wieder sichtbar


if __name__ == "__main__":
    unittest.main()
