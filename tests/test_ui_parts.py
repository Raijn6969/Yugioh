"""Bausteine der Kartenwand: Zeilen, Kartenraster, Umschalter, Bewegung, Bilder im Hintergrund."""
import os
import tempfile
import threading
import time
import tkinter as tk
import types
import unittest
from unittest import mock

from PIL import Image

import card_images
import motion
from card_grid import CardGrid
from card_list import CardRow, Row, clip_lines
from deck_wall import CardWall, WallCard
from history_panel import cover_cards
from hover_card import HoverCard, HoverContent
from ui_parts import Field, Segment
from window_style import BG
from winrate_parts import Hero, chart_range, sum_text


class PureTest(unittest.TestCase):
    def test_clip_lines_wraps_and_ends_with_an_ellipsis(self):
        self.assertEqual(clip_lines("Ash Blossom", 20, 2, len), "Ash Blossom")
        self.assertEqual(clip_lines("Ash Blossom", 8, 2, len), "Ash\nBlossom")
        clipped = clip_lines("Ash Blossom & Joyous Spring", 8, 2, len).split("\n")
        self.assertEqual((len(clipped), clipped[-1][-1]), (2, "…"))
        self.assertTrue(all(len(line) <= 8 for line in clipped), clipped)

    def test_chart_range_ignores_the_jumpy_start(self):
        self.assertEqual(chart_range([1.0, 0.0, 0.5] + [0.6] * 20), (0.4, 0.8))
        self.assertEqual(chart_range([0.0, 1.0]), (0.0, 1.0))

    def test_cover_cards_prefer_the_archetypes_then_copies(self):
        info = mock.Mock
        infos = {"1": info(archetype="", frame="effect"), "2": info(archetype="Ryzeal", frame="effect"),
                 "3": info(archetype="Ryzeal", frame="xyz"), "4": info(archetype="", frame="effect")}
        for cid, name in (("1", "Ash"), ("2", "Ice Ryzeal"), ("3", "Ryzeal Detonator"), ("4", "Droll")):
            infos[cid].name = name
        code = "#main\n1\n4\n4\n4\n2\n#extra\n3\n!side\n"
        self.assertEqual(cover_cards(code, "Ryzeal", infos), ["2", "3", "4"])


class WidgetTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.configure(bg=BG)
        self.addCleanup(self.root.destroy)
        self.photos = card_images.PhotoCache(self.root, (38, 55), tempfile.mkdtemp())

    def pump(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.root.update()
            time.sleep(0.01)

    def test_a_card_of_the_wall_sinks_again_if_the_mouse_leaves_at_once(self):
        """Schnell über die Wand gefahren: Das Anheben ist noch nicht losgelaufen, wenn die Maus schon weg ist."""
        wall = CardWall(self.root, 1.0, lambda key: None, tempfile.mkdtemp())
        self.addCleanup(wall.close)
        wall.set_cards([WallCard("1", "Ash", 3, "33 %", "handtrap", "Ash")])
        item = wall.items[0]
        wall._set_hover(item)
        wall._set_hover(None)
        self.pump(0.3)
        self.assertEqual(item.lift, 0.0)

    def test_wall_loads_the_pictures_of_a_deck_shown_during_a_download(self):
        started, go, folder = [], threading.Event(), tempfile.mkdtemp()

        def download(passcodes, folder):
            started.append(list(passcodes))
            go.wait(5)
            if "2" in passcodes:  # "1" gibt es nicht (oder kein Internet)
                Image.new("RGB", (58, 85), "red").save(os.path.join(folder, "2.jpg"))
        with mock.patch.object(card_images, "download", download):
            wall = CardWall(self.root, 1.0, lambda key: None, folder)
            self.addCleanup(wall.close)
            wall.set_cards([WallCard("1", "Ash", 1, "", None, "Ash")])
            wall.set_cards([WallCard("1", "Ash", 1, "", None, "Ash"), WallCard("2", "Droll", 1, "", None, "Droll")])
            go.set()
            for _ in range(40):
                wall.poll()
                self.pump(0.02)
        self.assertEqual(started, [["1"], ["2"]])  # nachgeholt, danach keine Schleife
        self.assertIn(("2", wall.size), wall._pictures)

    def test_a_new_number_ends_the_running_count(self):
        hero = Hero(self.root, 1.0)
        hero.show(3, 5, "", "")
        self.pump(0.05)
        hero.show(0, 0, "Noch keine Matches", "")
        self.pump(0.5)
        self.assertEqual(hero.value.cget("text"), "–")

    def test_hover_card_shows_a_picture_that_was_loaded_meanwhile(self):
        folder = tempfile.mkdtemp()
        card = HoverCard(self.root, 1.0, folder)
        self.addCleanup(card.destroy)

        def pictures():
            card.show((0, 0, 10, 10), "Ash", lambda: HoverContent("Ash", "", [], picture="1"))
            return [i for i in card.canvas.find_all() if card.canvas.type(i) == "image"]
        self.assertEqual(pictures(), [])
        Image.new("RGB", (58, 85), "red").save(os.path.join(folder, "1.jpg"))
        self.assertEqual(len(pictures()), 1)

    def test_segment_reports_only_a_changed_choice(self):
        calls = []
        segment = Segment(self.root, [("a", "A"), ("b", "B")], "a", calls.append)
        segment.invoke("a")
        segment.invoke("b")
        segment.invoke("b")
        self.pump(0.4)
        self.assertEqual((calls, segment.value), (["b"], "b"))
        self.assertEqual([round(v) for v in segment._mark], list(segment._cells["b"]))  # die Marke ist angekommen

    def test_motion_off_jumps_to_the_end(self):
        self.addCleanup(motion.set_enabled, True)
        motion.set_enabled(False)
        steps = []
        motion.tween(self.root, 300, steps.append)
        self.assertEqual(steps[-1], 1.0)

    def test_grid_tile_updates_and_reports_clicks(self):
        grid, clicks = CardGrid(self.root, self.photos, 1.0, 4), []
        grid.card("Ash", None, left="3×", on_click=lambda: clicks.append("links"),
                  on_right_click=lambda: clicks.append("rechts"))
        grid.finish()
        grid.update(0, badge=("−1", BG))
        self.assertIn("−1", grid.texts())
        grid.click(0)
        grid.click(0, "on_right_click")
        self.assertEqual(clicks, ["links", "rechts"])

    def test_row_button_does_not_trigger_the_row(self):
        calls = []
        row = CardRow(self.root, Row("Titel", mark=("S", "#00ff00"), action=("Replay", lambda: calls.append("Knopf"))),
                      None, 1.0, command=lambda: calls.append("Zeile"), height=34)
        row.draw()
        self.assertIn("S", row.texts())
        row.button.invoke()
        self.assertEqual(calls, ["Knopf"])

    def test_field_hint_disappears_while_typing(self):
        text = tk.StringVar(master=self.root)
        field = Field(self.root, text, "Kartenname", 1.0)
        self.assertEqual(field.hint.winfo_manager(), "place")
        text.set("ash")
        self.assertEqual(field.hint.winfo_manager(), "")

    def test_missing_pictures_are_loaded_in_the_background_once(self):
        folder = tempfile.mkdtemp()
        ready = []

        def download(codes, folder=folder, **_kwargs):
            from PIL import Image
            for code in codes:
                Image.new("RGB", (59, 86), "red").save(os.path.join(folder, os.path.basename(
                    card_images.image_path(code, folder))))
            return len(codes)
        cache = card_images.PhotoCache(self.root, (38, 55), folder)
        with mock.patch.object(card_images, "download", side_effect=download):
            loader = card_images.PictureLoader(self.root, [cache], lambda: ready.append(1))
            self.assertIsNone(cache.get("14558127"))
            loader.want(["14558127"])
            end = time.time() + 5
            while not ready and time.time() < end:
                self.pump(0.02)
            loader.close()
        self.assertTrue(ready)
        self.assertIsNotNone(cache.get("14558127"))
        # die nächste Ansicht hat das Bild sofort: kein Hintergrund-Thread, kein zweites Zeichnen
        again = card_images.PhotoCache(self.root, (38, 55), folder)
        loader = card_images.PictureLoader(self.root, [again], self.fail)
        loader.want(["14558127"])
        self.assertIsNone(loader._job)
        self.assertIsNotNone(again.get("14558127"))


class SumTextTest(unittest.TestCase):
    def test_one_is_singular(self):
        stats = types.SimpleNamespace(wins=11, losses=1, draws=0)
        self.assertEqual(sum_text(stats), "11 Siege, 1 Niederlage")
        stats.wins, stats.losses, stats.draws = 1, 0, 2
        self.assertEqual(sum_text(stats), "1 Sieg, 0 Niederlagen, 2 Remis")


if __name__ == "__main__":
    unittest.main()
