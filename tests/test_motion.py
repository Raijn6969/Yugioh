import threading
import time
import tkinter as tk
import unittest
from collections import deque
from unittest import mock

import motion
import deck_wall
from PIL import Image
from deck_wall import CardWall, WallCard
from Overlay import MasterDuelImporter
from window_style import BAD, INFO, WARN
from ui_parts import Strip


class FrameTimingTest(unittest.TestCase):
    def next_delay(self, hz, late_ms, work_ms):
        root = mock.Mock()
        clock = motion._Clock(root)
        clock.due = 10.0
        move = mock.Mock(start=9.0)
        clock.running[move] = None
        start = clock.due + late_ms / 1000
        with mock.patch.object(motion, "_rate", str(hz)), \
                mock.patch.object(motion.time, "perf_counter", side_effect=[start, start + work_ms / 1000]):
            clock.tick()
        move._frame.assert_called_once_with(start)
        root.after.assert_called_once()
        return root.after.call_args.args[0]

    def test_late_timer_does_not_trigger_a_burst(self):
        for hz in (60, 90, 120, 144):
            for delay in (10, 25, 47, 71):
                with self.subTest(hz=hz, delay=delay):
                    self.assertEqual(self.next_delay(hz, delay, 1), round(1000 / hz - 1))

    def test_small_jitter_is_compensated(self):
        self.assertEqual(self.next_delay(60, 1, 2), 14)
        self.assertEqual(self.next_delay(120, 1, 2), 5)

    def test_auto_follows_the_screen_up_to_144(self):
        for hz, expected in ((60, 60), (144, 144), (240, 144)):
            with self.subTest(hz=hz), mock.patch.object(motion, "win32api", create=True) as api:
                api.error = OSError
                api.EnumDisplaySettings.return_value.DisplayFrequency = hz
                self.assertEqual(motion._auto_hz(mock.Mock()), expected)

    def test_overrun_leaves_time_for_canvas_redraw(self):
        self.assertGreaterEqual(self.next_delay(60, 0, 30), 3)


class MotionTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(motion.set_enabled, motion.enabled())
        motion.set_enabled(True)
        self.addCleanup(self.root.destroy)

    def test_one_timer_and_cleanup_on_cancel(self):
        moves = [motion.tween(self.root, 300, lambda q: None) for _ in range(45)]
        clock = self.root._motion_clock
        self.assertEqual(len(self.root.tk.call("after", "info")), 1)
        for move in moves:
            move.cancel()
        self.assertFalse(clock.running)
        self.assertFalse(clock.precise)
        self.assertIsNone(clock.job)

    def test_first_motion_waits_for_the_layout_and_then_runs_in_full(self):
        shown = []
        move = motion.tween(self.root, 200, shown.append)
        self.root.after(1, lambda: time.sleep(.06))  # die Ansicht baut sich noch auf
        end = time.perf_counter() + 2
        while not shown and time.perf_counter() < end:
            self.assertFalse(motion.running(self.root))
            self.root.update()
        self.assertTrue(motion.running(self.root))
        self.assertLess(shown[0], .3)  # nicht mittendrin eingestiegen
        move.cancel()
        self.assertFalse(motion.running(self.root))

    def test_destroy_stops_timer(self):
        root = tk.Tk()
        root.withdraw()
        move = motion.tween(root, 300, lambda q: None)
        root.destroy()
        self.assertFalse(move.active)
        self.assertFalse(move.clock.precise)

    def test_disable_finishes_pending_steps_even_when_immediately_reenabled(self):
        seen = []
        tween = motion.tween(self.root, 300, seen.append, lambda: seen.append("done"), delay=500)
        frame = motion.Frame(self.root, lambda: seen.append("replay"))
        motion.set_enabled(False)
        motion.set_enabled(True)
        self.assertFalse(tween.active)
        self.assertEqual(seen, [1.0, "done"])
        self.assertTrue(frame.active)
        frame.cancel()

    def test_role_change_during_focus_keeps_new_brightness(self):
        wall = CardWall(self.root, 1, lambda key: None)
        self.addCleanup(wall.close)
        card = WallCard("?a", "A", 1, "", None, "")
        wall.set_cards([card])
        wall.focus("starter")
        wall._focus_move._frame(wall._focus_move.start + .05)
        wall.update_card(card._replace(role="starter"))
        wall._focus_move._finish()
        self.assertEqual(wall.item("?a").dim, 0)

    def test_spot_follows_sort_and_resize(self):
        wall = CardWall(self.root, 1, lambda key: None)
        self.addCleanup(wall.close)
        wall.set_cards([WallCard("?a", "A", 1, "", None, ""), WallCard("?b", "B", 1, "", "starter", "")])
        wall.highlight("?b")
        wall.set_order(False)
        item = wall.item("?b")
        item.move._finish()
        self.assertEqual(wall.canvas.coords("spot")[0], item.x)
        wall._on_configure(mock.Mock(width=600))
        self.assertEqual(wall.canvas.coords("spot")[0], item.x)

    def test_replacing_strip_stops_old_slide(self):
        strip = Strip(self.root)
        strip.content()
        strip.content(slide=False)
        self.assertFalse(self.root._motion_clock.running)

    def test_art_yields_and_prepares_every_level(self):
        wall = CardWall(self.root, 1, lambda key: None)
        self.addCleanup(wall.close)
        wall.set_cards([WallCard("?a", "A", 1, "", None, "")])
        image = Image.new("RGB", wall.size, "red")
        wall._queue.put((("?a", wall.size), image))
        deck_wall._prepare([], wall._queue, wall._stop, [("?a", wall.size, image)])
        with mock.patch.object(deck_wall, "ART_BUDGET", 0):
            wall.poll()
        self.assertIsNotNone(wall._art_job)
        self.assertEqual(wall._queue.qsize(), deck_wall.DIM_STEPS)
        while wall._art_job:
            self.root.tk.dooneevent(0)
        for level in range(deck_wall.DIM_STEPS + 1):
            self.assertIn(("?a", wall.size, level), wall._photos)
        wall.set_cards([])
        self.assertFalse(any(key == "?a" for key, _, _ in wall._photos))

    def test_cancel_during_step_and_start_next(self):
        seen = []

        def step(q):
            first.cancel()
            second.cancel()
            motion.Frame(self.root, lambda: seen.append("next"))

        first = motion.tween(self.root, 300, step)
        second = motion.tween(self.root, 300, seen.append)
        while self.root._motion_clock.running:
            self.root.tk.dooneevent(0)
        self.assertEqual(seen, ["next"])

    def test_wall_reversal_preserves_positions_and_focus(self):
        wall = CardWall(self.root, 1, lambda key: None)
        self.addCleanup(wall.close)
        wall.set_cards([WallCard("?a", "A", 3, "", None, ""), WallCard("?b", "B", 1, "", "starter", "")])
        a = wall.items[0]
        ids = a.images + [a.count_id, a.chance_id, a.tag_id, a.tag_text]
        initial = [wall.canvas.coords(i) for i in ids]
        wall.set_order(False)
        wall.focus("starter")
        wall.select("?a")
        for move in (a.move, wall._focus_move, a.lifting):
            move._frame(move.start + .1)
        self.assertNotEqual(initial, [wall.canvas.coords(i) for i in ids])
        wall.focus(None)
        wall.select(None)
        wall.set_order(True)
        motion.set_enabled(False)
        while self.root._motion_clock.running:
            self.root.tk.dooneevent(0)
        self.assertEqual(a.dim, 0)
        self.assertEqual(initial, [wall.canvas.coords(i) for i in ids])


class QueueTest(unittest.TestCase):
    def test_warning_and_error_are_not_replaced_by_progress(self):
        app = MasterDuelImporter.__new__(MasterDuelImporter)
        app._ui_queue, app._ui_lock = deque(), threading.Lock()
        for text, color in [("A", WARN), ("B", BAD), ("Scan 1/5", INFO), ("Scan 2/5", INFO)]:
            app._run_on_ui(app.update_status, text, color)
        self.assertEqual([args[0] for _, args in app._ui_queue], ["A", "B", "Scan 2/5"])

    def test_coalesce_progress_only_within_one_operation_and_yield(self):
        app = MasterDuelImporter.__new__(MasterDuelImporter)
        app._ui_queue, app._ui_lock = deque(), threading.Lock()
        app._after_ids, app.root = {}, mock.Mock()
        app._closing = app.is_running = False
        seen = []
        app.update_status = lambda text, color: seen.append(text)
        app._run_on_ui(app.update_status, "-> 1", INFO)
        app._run_on_ui(app.update_status, "-> 2", INFO)
        app._run_on_ui(lambda: seen.append("done"))
        app._run_on_ui(app.update_status, "-> 3", INFO)
        with mock.patch("Overlay.time.perf_counter", side_effect=[0, .003]):
            app._process_ui_queue()
        self.assertEqual(seen, ["-> 2"])
        self.assertEqual(app.root.after.call_args.args[0], 2)
        app._process_ui_queue()
        self.assertEqual(seen, ["-> 2", "done", "-> 3"])
