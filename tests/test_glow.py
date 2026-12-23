"""Farbpaletten: Auswahl aus den Einstellungen, Lesbarkeit und die leuchtenden Flächen."""
import importlib.util
import json
import os
import tempfile
import tkinter as tk
import unittest
from unittest import mock

import app_paths
import glow
import window_style


def load_style(config=None, env=""):
    """window_style frisch laden, wie beim Programmstart."""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "md_config.json")
        if config is not None:
            with open(path, "w", encoding="utf-8") as f:
                f.write(config if isinstance(config, str) else json.dumps(config))
        with mock.patch.object(app_paths, "CONFIG_FILE", path), mock.patch.dict(os.environ, {"MD_COLORS": env}):
            spec = importlib.util.spec_from_file_location("style_under_test", window_style.__file__)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
    return module


def contrast(a, b):
    def light(color):
        parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        parts = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in parts]
        return .2126 * parts[0] + .7152 * parts[1] + .0722 * parts[2]
    high, low = sorted((light(a), light(b)), reverse=True)
    return (high + .05) / (low + .05)


class PaletteTest(unittest.TestCase):
    def test_choice_comes_from_the_settings_and_falls_back_to_standard(self):
        self.assertEqual(load_style({"COLORS": "glut"}).COLORS, "glut")
        self.assertEqual(load_style({"COLORS": "plasma"}).BG, "#14040d")
        for config in (None, {}, {"COLORS": "lila"}, {"COLORS": ["glut"]}, "{kaputt", "[]"):
            self.assertEqual(load_style(config).COLORS, "standard", config)
        self.assertEqual(load_style({"COLORS": "glut"}, env="plasma").COLORS, "plasma")

    def test_text_and_borders_stay_readable(self):
        for name in window_style.COLOR_NAMES:
            style = load_style(env=name)
            for ground in (style.BG, style.RAIL, style.PANEL):
                for color in (style.TEXT, style.MUTED, style.GOOD, style.HAND, style.BAD, style.WARN):
                    self.assertGreaterEqual(contrast(color, ground), 4.5, (name, color, ground))
                self.assertGreaterEqual(contrast(style.EDGE, ground), 3, (name, ground))
            fill, ink, _, hover = style.ROLES["primary"]
            self.assertGreaterEqual(min(contrast(ink, fill), contrast(ink, hover)), 4.5, name)


class GlowTest(unittest.TestCase):
    def test_light_is_strong_in_the_middle_and_ends_in_the_ground(self):
        image = glow.spots((200, 60), "#e0b050", "#151117", ((100, 30, 20, 20, .9),))
        self.assertGreater(sum(image.getpixel((100, 30))), 350)
        self.assertTrue(all(abs(a - b) <= 3 for a, b in zip(image.getpixel((0, 0)), (0x15, 0x11, 0x17))))

    def test_all_places_draw_with_glow(self):
        from options_view import OptionsView
        from ui_parts import Meter
        from winrate_parts import TrendChart
        import artwork
        root = tk.Tk()
        self.addCleanup(root.destroy)
        errors = []
        root.report_callback_exception = lambda *e: errors.append(e)
        with mock.patch.object(glow, "ON", True):
            image, _, _ = artwork.paint(artwork.Look((), 60), 300, 1.0)
            self.assertEqual(image.size, (300, 60))
            meter = Meter(root, width=100)
            meter.tint = "#e0b050"
            meter.pack()
            chart = TrendChart(root, 1.0)
            chart.pack(fill=tk.X)
            view = OptionsView()
            view.add_section("Programm")
            view.add_buttons([("Los", lambda: None, "\uE721")])
            view.open(root)
            view.win.pack(fill=tk.BOTH, expand=True)
            root.geometry("400x300")
            root.update()
            meter.set(.5)
            chart.show([(None, rate) for rate in (.4, .6, .55)], animate=False)
            view.set_light("#40c0c0")
            root.update()
            self.assertTrue(meter.find_withtag("light"))
            self.assertIsNotNone(chart._glow)
            self.assertIsNotNone(view.buttons["Los"]._glow)
            view.close()
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
