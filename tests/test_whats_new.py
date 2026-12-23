"""Fenster „Das ist neu“: erscheint einmal nach einem Update, nie nach der ersten Installation."""

import tkinter as tk
import unittest
from unittest import mock

import whats_new
from app_paths import APP_VERSION


class WhatsNewTest(unittest.TestCase):
    def test_only_once_after_an_update(self):
        with mock.patch.object(whats_new, "VERSION", APP_VERSION):
            self.assertTrue(whats_new.is_due({"READ_METHOD": "ocr"}))                  # kannte den Schlüssel noch nicht
            self.assertTrue(whats_new.is_due({"READ_METHOD": "ocr", "SEEN_VERSION": "9.0"}))
            self.assertFalse(whats_new.is_due({"READ_METHOD": "ocr", "SEEN_VERSION": APP_VERSION}))
            self.assertFalse(whats_new.is_due({}))                                     # erste Installation
        with mock.patch.object(whats_new, "VERSION", "0.1"):  # Text einer anderen Version
            self.assertFalse(whats_new.is_due({"READ_METHOD": "ocr"}))

    def test_text_belongs_to_this_or_the_next_release(self):
        def number(version):
            return tuple(int(part) for part in version.split("."))
        self.assertGreaterEqual(number(whats_new.VERSION), number(APP_VERSION))
        self.assertTrue(all(kind in whats_new.KINDS for kind, _, _ in whats_new.NEWS))

    def test_window_lists_everything_and_closes_on_ok(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        win = whats_new.show(root, ())
        root.update()
        texts = [w.cget("text") for w in win.body.winfo_children()]
        for entry in whats_new.NEWS:
            self.assertTrue(set(entry) <= set(texts))
        win.ok_button.invoke()
        self.assertFalse(win.winfo_exists())


if __name__ == "__main__":
    unittest.main()
