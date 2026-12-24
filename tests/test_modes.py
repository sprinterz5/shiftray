"""Mode changes run one at a time and in order (ui.MainWindow.change_mode)."""
import types
import unittest

from shiftray import ui


class Order(unittest.TestCase):
    def setUp(self):
        self.ran, self.pending, self.finished = [], [], []
        w = self.w = types.SimpleNamespace(mode_jobs=[], mode_running=False, mode_busy=False)
        w.bg = lambda fn, then: self.pending.append((fn, then))
        w.report = lambda result, what: self.finished.append(result)
        w.refresh_fast = w.modes_changed = lambda: None
        for name in ("change_mode", "next_mode_change", "mode_done"):
            setattr(w, name, types.MethodType(getattr(ui.MainWindow, name), w))

    def job(self, name):
        return lambda: (self.ran.append(name), (True, name))[1]

    def finish(self):
        while self.pending:
            self.assertEqual(len(self.pending), 1)  # never two at once
            fn, then = self.pending.pop()
            then(fn())

    def test_the_last_click_wins_and_a_charger_change_is_kept(self):
        for name, click in (("turbo", True), ("silent", True), ("charger", False), ("turbo2", True), ("balanced", True)):
            self.w.change_mode(self.job(name), click)
        self.assertTrue(self.w.mode_busy)
        self.finish()
        self.assertEqual(self.ran, ["turbo", "charger", "balanced"])
        self.assertEqual((self.finished, self.w.mode_busy), ([(True, "balanced")], False))

    def test_a_failed_one_does_not_block_the_next(self):
        self.w.change_mode(lambda: 1 / 0)
        self.w.change_mode(self.job("quiet"))
        with self.assertLogs("shiftray", "ERROR"):
            self.finish()
        self.assertEqual((self.ran, self.w.mode_busy), (["quiet"], False))
