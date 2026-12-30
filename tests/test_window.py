"""The real main window without hardware: its height fits what it shows, and open it costs nothing."""
import collections
import itertools
import os
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtWidgets  # noqa: E402

from shiftray import ui  # noqa: E402

CONFIG = {"factory_curves": {"x": 1}, "aura_effect": "static", "tray_hint_shown": True}


class Window(ui.MainWindow):
    def __init__(self, *args):
        self.seen = collections.Counter()
        super().__init__(*args)

    def event(self, event):
        self.seen[event.type()] += 1
        return super().event(event)


def spin(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.002)


class MainWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for patch in (mock.patch("shutil.which", return_value=None),  # no command runs
                      mock.patch.object(ui, "save_config"), mock.patch.object(ui.hotkeys, "Hotkeys"),
                      mock.patch.object(ui.hw, "kwin_place_window"), mock.patch.object(ui.hw, "log_mode"),
                      mock.patch.object(ui.hw, "set_kbd_level"),
                      mock.patch.object(ui.MainWindow, "check_monitors"),
                      mock.patch.object(ui.MainWindow, "notify")):
            patch.start()
            self.addCleanup(patch.stop)

    def open(self, tray, **cfg):
        with mock.patch.object(ui, "load_config", return_value=dict(CONFIG, **cfg)):
            window = Window(True)
        self.addCleanup(self.close, window)
        if tray:  # started in the tray, opened later
            spin(0.2)
        window.show()
        spin(0.3)
        return window

    def close(self, window):
        for timer in window.findChildren(QtCore.QTimer):
            timer.stop()
        window.hide()
        window.pool.shutdown(wait=True)
        window.deleteLater()

    def check(self, window):
        window.seen.clear()
        spin(0.2)
        # each LayoutRequest posted the next one: 9000 a second, a whole CPU core (issue #4)
        self.assertLess(window.seen[QtCore.QEvent.LayoutRequest], 10)
        rows = [window.root_layout.itemAt(i).widget() for i in range(window.root_layout.count())]
        for row in (r for r in rows if r.isVisible()):  # nothing squeezed, nothing left over
            need = row.heightForWidth(row.width()) if row.hasHeightForWidth() else row.sizeHint().height()
            self.assertEqual(row.height(), need, row)

    def test_height_fits_and_stays_quiet(self):
        for situations, details, tray in itertools.product((True, False), repeat=3):
            with self.subTest(situations=situations, details=details, tray=tray):
                window = self.open(tray, situations_on=situations, situation_details_open=details)
                self.check(window)

    def test_height_follows_a_line_that_appears(self):
        window = self.open(False)
        before = window.height()
        window.conflict_line.setText("Also running: another tool")
        window.conflict_line.show()  # nobody calls fit_height here: the layout says it
        spin(0.2)
        self.assertGreater(window.height(), before)
        self.check(window)
        window.conflict_line.hide()
        spin(0.2)
        self.assertEqual(window.height(), before)


if __name__ == "__main__":
    unittest.main()
