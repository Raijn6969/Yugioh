"""Artwork-Stil: Deckfarbe, Bildstreifen, Hintergrund-Rechner und die Hauptleiste (status_bar)."""

import os
import tempfile
import time
import tkinter as tk
import unittest
from unittest import mock

from PIL import Image

import artwork
import foil
import motion
from status_bar import StatusBar
from window_style import GOOD, TEXT, WARN


class ArtworkTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        for name, color in (("1", (30, 190, 200)), ("2", (30, 180, 190)), ("3", (120, 120, 120))):
            self.card(name, color)

    def card(self, name, color):
        Image.new("RGB", (268, 391), color).save(os.path.join(self.folder, name + ".jpg"))

    def tk_root(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        return root

    @staticmethod
    def pump(root, until, seconds=3.0):
        end = time.time() + seconds
        while not until() and time.time() < end:
            root.update()
            time.sleep(0.005)
        return until()

    def test_deck_color_follows_the_pictures(self):
        light, dark = artwork.deck_color(("1", "2"), self.folder)
        red, green, blue = (int(light[i:i + 2], 16) for i in (1, 3, 5))
        self.assertGreater(min(green, blue), red)                                   # türkise Karten → türkises Deck
        self.assertLess(int(dark[1:3], 16), 90)
        self.assertEqual(artwork.deck_color(("3",), self.folder), artwork.NEUTRAL)  # graue Karte hat keine Farbe
        self.assertEqual(artwork.deck_color(("99",), self.folder), artwork.NEUTRAL)

    def test_strips_fade_to_the_left_and_fill_the_right(self):
        band = artwork.strips(("1", "2"), (300, 60), 118, 24, (0, .48), self.folder)
        self.assertEqual((band.size, band.getpixel((0, 30))[3], band.getpixel((299, 30))[3]), ((300, 60), 0, 255))
        self.assertEqual(artwork.strips(("99",), (300, 60), 118, 24, (0, .48), self.folder).getbbox(), None)

    def test_painter_delivers_again_when_a_missing_picture_arrived(self):
        root, results = self.tk_root(), []
        painter = artwork.Painter(root, self.folder)
        self.addCleanup(painter.close)

        def download(codes, folder):
            self.card("7", (200, 30, 30))
            return len(codes)
        with mock.patch.object(artwork.card_images, "download", side_effect=download) as load:
            painter.want(("t", "7"), ["7"], lambda: artwork.art("7", self.folder) is not None, results.append)
            self.assertTrue(self.pump(root, lambda: len(results) == 2))
        self.assertEqual(results, [False, True])
        load.assert_called_once()
        painter.want(("t", "7"), ["7"], self.fail, results.append)  # fertig: sofort und ohne neu zu rechnen
        self.assertEqual(len(results), 3)

    def test_painter_continues_a_long_delivery_piece_by_piece(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        painter, seen = artwork.Painter(root, self.folder), []
        self.addCleanup(painter.close)

        def deliver(count):
            for i in range(count):
                seen.append(i)
                time.sleep(.004)
                yield
        with mock.patch.object(artwork.motion, "running", return_value=True):
            painter.want(None, (), lambda: 4, deliver)
            self.assertTrue(self.pump(root, lambda: seen))
            self.assertLess(len(seen), 4)  # nicht alles in einem Bild
            self.assertTrue(self.pump(root, lambda: len(seen) == 4))

    def test_foil_rests_at_both_ends_and_shines_in_between(self):
        noise = Image.effect_noise((60, 40), 60).convert("RGB")
        pictures = foil.Frames(noise, 1.0, lambda p: p)
        for worker in pictures.workers:
            worker.join(5)
        self.assertEqual([pictures.nearest(i) for i in range(foil.COUNT)], list(range(foil.COUNT)))  # alle fertig
        self.assertIs(pictures[0], pictures[-1])
        self.assertNotEqual(pictures[0].tobytes(), pictures[foil.COUNT // 2].tobytes())
        foil.Frames(Image.new("RGB", (30, 20), (9, 9, 9)), 1.0, lambda p: p).stop()  # ohne helle Stelle: keine Sterne, kein Fehler

    def test_mouse_takes_over_after_the_sweep(self):
        root, noise = self.tk_root(), Image.effect_noise((60, 40), 60).convert("RGB")
        shine = foil.Shine(root, noise, foil.Frames(noise, 1.0, lambda p: p), lambda picture: None)
        self.addCleanup(shine.stop)
        shine.follow(30, 20)  # die Maus bewegt sich schon: Der Durchlauf bricht dafür nicht ab
        self.assertEqual(shine._sweeping, motion.enabled())
        self.assertTrue(self.pump(root, lambda: not shine._sweeping and abs(shine.at - .5) < .02) or not motion.enabled())
        if motion.enabled():
            self.assertTrue(self.pump(root, lambda: not shine._move.active))
            before, shown = shine.at, shine.image.tobytes()
            shine.follow(31, 20)  # schon ein Pixel weiter bewegt das Licht, ohne auf den nächsten Takt zu warten
            self.assertGreater(shine.at, before)
            self.assertNotEqual(shine.image.tobytes(), shown)
        shine.rest()
        self.assertTrue(self.pump(root, lambda: shine.at in (0, 1)))

    def test_selected_deck_shines_in_view_and_head(self):
        root = self.tk_root()
        root.geometry("400x130")
        head, view = (artwork.Banner(root, 1.0, h, top=t, width=400, folder=self.folder, loads=False)
                      for h, t in ((43, 0), (80, 43)))
        head.pack(fill=tk.X)
        view.pack(fill=tk.X)
        view.show(artwork.Look(("1", "2"), 123, foil=True))
        view.join(head)
        self.assertTrue(self.pump(root, lambda: view.shine is not None))
        self.assertTrue(self.pump(root, lambda: view.shine.at == 1))
        self.assertIsNone(head.shine)                                         # nur einer rechnet und führt das Licht
        self.assertEqual(head.itemcget(head._shine_item, "state"), "normal")
        head.event_generate("<Motion>", x=350, y=20)
        self.assertTrue(self.pump(root, lambda: .3 < view.shine.at < .9) or not motion.enabled())
        head.event_generate("<Leave>")
        self.assertTrue(self.pump(root, lambda: view.shine.at in (0, 1)))
        view.show(artwork.Look(("3",), 123))                                  # ohne foil: der Glanz geht mit dem alten Bild
        self.assertTrue(self.pump(root, lambda: view.shine is None))
        self.assertEqual(view.itemcget(view._shine_item, "state"), "hidden")

    def test_text_on_a_glowing_core_gets_a_plate(self):
        root = self.tk_root()
        root.geometry("400x43")
        banner = artwork.Banner(root, 1.0, 43, width=400, folder=self.folder, loads=False)
        banner.picture = Image.new("RGB", (400, 43), (69, 208, 236))  # heller Kern, noch ohne Kartenbilder darunter
        label = banner.text(10, 10, fg="#a6a9b0")
        label.config(text="Winrate 58 %")
        self.assertEqual(banner.itemcget(label.plate, "state"), "hidden")   # Standard bleibt wie bisher
        with mock.patch.object(artwork.glow, "ON", True):
            label.config(text="Winrate 58 %")
            self.assertEqual(banner.itemcget(label.plate, "state"), "normal")
            plate = artwork.ImageTk.getimage(label._photo)
            under = Image.new("RGBA", plate.size, (255, 255, 255, 255))     # schlechtester Grund
            under.alpha_composite(plate)
            behind = artwork.luminance(under)[plate.height // 2, plate.width // 2]
            ink = artwork.luminance(Image.new("RGB", (1, 1), "#a6a9b0"))[0, 0]
            self.assertGreaterEqual((ink + .05) / (behind + .05), 4.5)
            banner.picture = Image.new("RGB", (400, 43), (20, 20, 20))
            label.config(text="Winrate 58 %")
            self.assertEqual(banner.itemcget(label.plate, "state"), "hidden")

    def test_foil_without_animation_computes_only_the_resting_picture(self):
        noise = Image.effect_noise((60, 40), 60).convert("RGB")
        self.addCleanup(motion.set_enabled, motion.enabled())
        motion.set_enabled(False)
        pictures = foil.Frames(noise, 1.0, lambda p: p)
        self.assertEqual(pictures.workers, [])
        self.assertEqual(pictures.nearest(foil.COUNT // 2) % (foil.COUNT - 1), 0)
        shine = foil.Shine(self.tk_root(), noise, pictures, lambda picture: None)
        self.addCleanup(shine.stop)
        motion.set_enabled(True)
        shine.follow(30, 20)                                              # wieder an: jetzt kommt der Rest nach
        for worker in pictures.workers:
            worker.join(5)
        self.assertEqual(pictures.nearest(foil.COUNT // 2), foil.COUNT // 2)

    def test_bar_picture_gets_its_color_with_the_import(self):
        root = self.tk_root()
        with mock.patch.object(artwork.card_images, "FOLDER", self.folder):
            bar = StatusBar(root, 1.0, lambda: None)
        bar.folder = bar.painter.folder = self.folder
        bar.pack(fill=tk.BOTH, expand=True)
        root.geometry("400x68")
        bar.config(height=68)
        bar.show_deck(("1", "2"))
        self.assertTrue(self.pump(root, lambda: bar.picture is not None))
        colored = bar.picture.getpixel((390, 40))
        running = [True]
        bar.begin_import()
        self.assertNotEqual(bar.picture.getpixel((390, 40)), colored)
        bar.progress(.5, lambda: running[0])
        self.assertTrue(self.pump(root, lambda: bar.share == .5))
        self.assertTrue(bar.meter.winfo_manager())
        self.assertEqual(bar.light is not None, motion.enabled())
        bar.progress(.2, lambda: running[0])  # die Kontrolle am Ende zählt neu: das Bild bleibt farbig
        self.pump(root, lambda: False, .4)
        self.assertEqual(bar.share, .5)
        running[0] = False
        bar.end()
        self.assertEqual((bar.picture.getpixel((390, 40)), bar.light, bar.meter.winfo_manager()), (colored, None, ""))

    def test_bar_shows_signs_and_the_reminder(self):
        root = self.tk_root()
        bar = StatusBar(root, 1.0, lambda: None)
        bar.state("Match History öffnen", WARN, "bell", "3 Gegner-Decks fehlen")
        self.assertEqual((bar.emblem.kind, bar.detail.cget("text"), bar.look.pictures and bar.look.codes),
                         ("bell", "3 Gegner-Decks fehlen", ()))
        bar.state("Fertig", GOOD, "good")
        bar.state("Bereit", TEXT, None)
        self.assertEqual((bar.emblem.kind, bar.detail.cget("text"), bar.look.ground), (None, "", None))


if __name__ == "__main__":
    unittest.main()
