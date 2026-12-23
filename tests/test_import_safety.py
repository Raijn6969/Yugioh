"""Import meldet ehrlich, was nicht geklappt oder nicht geprüft ist, und klickt nicht ins Blaue."""

import unittest
from collections import Counter
from unittest import mock

from PIL import Image, ImageDraw

import deck_export
import import_engine as ie
import md_layout
import utils
from tests.fakes import make_core
from tests.test_export import BACKGROUND, FakeScreen
from window_automation import UserInterrupt

FRAME = md_layout.Frame(0, 0, 1920, 1080)


def finished_core(**attributes):
    """Core, dessen finish_callback in core.result landet."""
    core = make_core()
    core.result = {}
    core.finish_callback = lambda **kwargs: core.result.update(kwargs)
    for name, value in attributes.items():
        setattr(core, name, value)
    return core


def screen_with_card(x, y):
    image = Image.new("RGB", (1920, 1080), BACKGROUND)
    ImageDraw.Draw(image).rectangle((x - 30, y - 45, x + 30, y + 45), fill=(200, 150, 90))
    return image


class MissingNamesTest(unittest.TestCase):
    def fetch(self, request):
        with mock.patch.object(utils, "_card_cache", {}), mock.patch.object(utils, "_save_cache"), \
                mock.patch.object(utils, "_request_cards", side_effect=request), mock.patch.object(utils.time, "sleep"):
            return utils.fetch_card_names(["1", "2"], strict=True)

    def test_strict_raises_only_when_api_is_unreachable(self):
        with self.assertRaisesRegex(RuntimeError, "Für 2 Karten fehlt der Name"):
            self.fetch(OSError("kein Netz"))
        self.assertEqual(self.fetch(lambda ids, lang: {"1": ("A", "")}), {"1": "A"})

    def test_no_known_card_aborts_before_clicking(self):
        core = finished_core(preset_ids=["1"], _preflight=lambda: None)
        with mock.patch.object(ie, "fetch_card_names", return_value={}):
            self.assertIsNone(core._prepare_import())
        self.assertFalse(core.result["success"])

    def test_unknown_card_is_reported_although_the_check_is_clean(self):
        core = finished_core(preset_ids=["1", "9"])
        core._finish_import([], Counter(["1", "9"]), {"1": "Karte"}, [], 0.0)
        self.assertEqual((core.result["has_errors"], core.result["failed_cards"]),
                         (True, ["Unbekannte ID 9 (1x fehlend)"]))


class UncheckedDeckTest(unittest.TestCase):
    def finish(self, resume):
        core = finished_core(preset_ids=["1"], resume=resume)
        done = [{"expected_clean": "karte", "amount": 1, "is_fallback": False}]
        core._finish_import(None, Counter(["1"]), {"1": "Karte"}, done, 0.0)
        return core.result

    def test_note_always_error_only_for_swap_and_resume(self):
        normal, swap = self.finish(None), self.finish({"done": {"1": 1}})
        self.assertIn("nicht kontrolliert", normal["notes"][0])
        self.assertFalse(normal["has_errors"])
        self.assertTrue(swap["has_errors"] and swap["failed_cards"])


class AbortTest(unittest.TestCase):
    def test_side_swap_abort_promises_no_resume(self):
        core = finished_core(preset_ids=["1"], _progress={"1": 1})
        core._run_import = mock.Mock(side_effect=RuntimeError("Stopp"))
        with mock.patch.object(ie, "pyperclip"):
            core.execute_import()
        self.assertEqual(core.result["message"], "Stopp")

    def test_parking_does_not_swallow_a_mouse_abort(self):
        automator = mock.Mock()
        automator.check_user_interruption.side_effect = UserInterrupt("bewegt")
        with mock.patch("win_api.set_cursor_pos") as park, self.assertRaises(UserInterrupt):
            make_core()._park_cursor(automator, FRAME)
        park.assert_not_called()


class FallbackCountingTest(unittest.TestCase):
    def test_counting_pauses_with_memory_and_returns_after_fallback(self):
        core = make_core()
        core.card_types = {"1": "Trap Card"}
        core.deck_counter = mock.Mock(value=0)
        core.deck_counter.read.return_value = 7  # im Speicher-Modus nicht mitgezählt
        core.deck_counter.wait_for.return_value = 8
        core.memory = mock.Mock()
        core._verify_insert(mock.Mock(), 0, 0, 1, "Karte", "1", stalled=False)
        core.deck_counter.wait_for.assert_not_called()
        core._memory_failed(OSError("weg"))
        self.assertFalse(core._verify_insert(mock.Mock(), 0, 0, 1, "Karte", "1", stalled=False))
        self.assertTrue(core._insert_confirmed)

    def test_setup_memory_keeps_card_types(self):
        core = make_core()
        core.card_types = {"1": "Trap Card"}
        stats = mock.Mock()
        stats.return_value.konami_ids.return_value = {}
        stats.return_value.konami_names.return_value = {}
        stats.return_value.konami_passcodes.return_value = {}
        with mock.patch("card_stats.CardStatsDB", stats), mock.patch("md_memory.shared"):
            core._setup_memory([], {})
        self.assertIsNotNone(core.memory)
        self.assertEqual(core.card_types, {"1": "Trap Card"})


class FullRowTest(unittest.TestCase):
    def check(self, count, card_at):
        x, y = card_at
        shot = screen_with_card(x, y).crop(md_layout.DECK_PANEL)
        zones = [("Main", md_layout.deck_slot_positions(count, md_layout.MAIN_FIRST_CARD[1], 5), 10)]
        mask = deck_export.background_mask(shot)
        return deck_export.check_layout(mask, FRAME, zones)

    def test_card_after_a_full_row_or_in_an_empty_deck(self):
        second_row = (543, int(267 + md_layout.ROW_PITCH))
        self.assertIn("mehr Karten", self.check(0, (543, 267)))
        zones = [("Main", md_layout.deck_slot_positions(10, 267, 5), 10)]
        image = screen_with_card(*second_row)
        draw = ImageDraw.Draw(image)
        for x, y in zones[0][1]:
            draw.rectangle((x - 30, y - 45, x + 30, y + 45), fill=(200, 150, 90))
        mask = deck_export.background_mask(image.crop(md_layout.DECK_PANEL))
        self.assertIn("mehr Karten", deck_export.check_layout(mask, FRAME, zones))


class EmptyExtraDeckTest(unittest.TestCase):
    def counter(self, image, memory=None):
        core = make_core()
        core.config = {"DECK_COUNT": [741, 192]}
        core.memory = memory
        automator = mock.Mock(scale_x=1.0, scale_y=1.0)
        with mock.patch("import_check.DeckCounter") as counter, mock.patch.object(md_layout, "md_frame",
                                                                                 return_value=FRAME):
            counter.return_value.read.return_value = 2
            return core._init_extra_counter(FakeScreen(image), automator, expect_empty=True)

    def test_wrong_reading_with_empty_extra_deck_counts_as_zero(self):
        blank = Image.new("RGB", (1920, 1080), BACKGROUND)
        self.assertEqual(self.counter(blank).value, 0)
        self.assertIsNone(self.counter(screen_with_card(543, 845)))
        memory = mock.Mock()
        memory.deck.return_value = ([], [])
        self.assertEqual(self.counter(screen_with_card(543, 845), memory).value, 0)


if __name__ == "__main__":
    unittest.main()
