"""NVIDIA clock offsets: when they are set, what a hang leaves behind, and the root program's limits."""
import importlib.machinery
import json
import os
import subprocess
import tempfile
import types
import unittest
from unittest import mock

from shiftray import backend as hw
from shiftray import window_clocks as wc
from shiftray.backend import clocks


class Window(wc.ClocksMixin):
    def __init__(self, **cfg):
        self.cfg = {"gpu_clocks_on": True, "gpu_clocks": {"performance": [100, 200]}, **cfg}
        self.last_profile, self.gpu_current, self.fans = "balanced", "Hybrid", None
        self.notes, self.errors = [], []

    def save(self):
        pass

    def bg(self, fn, then):
        then(fn())

    def report(self, result, what):
        self.errors.append(result)

    def notify(self, icon, body, action, then):
        self.notes.append(then)


class Base(unittest.TestCase):
    def setUp(self):
        self.mark = os.path.join(tempfile.mkdtemp(), "mark.json")
        self.sent, self.power, self.answer = [], "active", (True, "")
        for target, name, value in (
                (wc, "CLOCKS_MARK", self.mark), (hw, "clocks_allowed", lambda: True),
                (hw, "dgpu_power", lambda: self.power),
                (hw, "set_clocks", lambda *v: (self.sent.append((v, os.path.exists(self.mark))), self.answer)[1])):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)


class Apply(Base):
    def test_follows_the_mode_and_sets_once(self):
        w = Window()
        w.apply_clocks()
        self.assertEqual(self.sent, [])  # nothing chosen for Balanced
        w.last_profile = "performance"
        w.apply_clocks()
        w.apply_clocks()
        self.assertEqual(self.sent, [((100, 200), True)])  # the mark was on disk before
        w.last_profile = "quiet"
        w.apply_clocks()
        self.assertEqual(self.sent[-1][0], (0, 0))
        self.assertFalse(os.path.exists(self.mark))

    def test_a_sleeping_or_hidden_gpu_is_left_alone(self):
        w = Window()
        w.last_profile, self.power = "performance", "suspended"
        w.apply_clocks()
        self.power, w.gpu_current = "active", "Integrated"
        w.apply_clocks()
        self.assertEqual(self.sent, [])
        w.gpu_current = "Hybrid"
        w.apply_clocks()
        self.assertEqual(len(self.sent), 1)

    def test_off_puts_them_back(self):
        w = Window()
        w.last_profile = "performance"
        w.apply_clocks()
        w.set_clocks_on(False)
        self.assertEqual(self.sent[-1][0], (0, 0))
        w.keep_clocks("performance", 50, 0)  # stored, not applied
        self.assertEqual((len(self.sent), w.cfg["gpu_clocks"]["performance"]), (2, [50, 0]))

    def test_the_old_modes_offsets_do_not_wait_for_the_gpu_to_wake(self):
        w = Window(gpu_clocks={"performance": [100, 200], "quiet": [-50, 0]})
        w.last_profile = "performance"
        w.apply_clocks()
        self.power, w.last_profile = "suspended", "balanced"
        w.apply_clocks()
        self.assertEqual(self.sent[-1][0], (0, 0))
        w.last_profile = "quiet"
        w.apply_clocks()
        self.assertEqual(len(self.sent), 2)  # nothing old in the card: new ones wait

    def test_quit_while_a_change_is_on_its_way(self):
        w, jobs = Window(), []
        w.last_profile = "performance"
        w.bg = lambda fn, then: jobs.append((fn, then))
        w.apply_clocks()
        w.stop_clocks()
        jobs[0][1](jobs[0][0]())
        self.assertEqual([v for v, _ in self.sent], [(0, 0)])

    def test_the_window_can_be_ahead_of_the_main_one(self):
        w = Window()
        w.last_profile = "performance"
        w.keep_clocks("balanced", 10, 0)
        self.assertEqual(w.cfg["gpu_clocks"], {"performance": [100, 200], "balanced": [10, 0]})

    def test_an_error_is_told_once(self):
        self.answer = (False, "no")
        w = Window()
        w.last_profile = "performance"
        w.apply_clocks()
        w.apply_clocks()
        self.assertEqual((len(self.sent), len(w.errors)), (1, 1))
        self.assertNotIn("gpu_clocks_on", w.cfg)

    def test_quit(self):
        w = Window()
        w.last_profile = "performance"
        w.apply_clocks()
        w.stop_clocks()
        self.assertEqual(self.sent[-1][0], (0, 0))
        self.assertFalse(os.path.exists(self.mark))


class AfterACrash(Base):
    def start(self, ended_well=False, **mark):
        data = {"boot": "old", "session": "2", "quit": False, **mark}
        with open(self.mark, "w") as f:
            json.dump(data, f)
        w = Window()
        w.last_profile = "performance"
        with mock.patch.object(clocks, "boot_ended_well", return_value=ended_well), \
                mock.patch.dict(os.environ, XDG_SESSION_ID="2"):
            w.start_clocks()
        return w

    def test_after_a_hang_they_stay_off_until_turned_on(self):
        w = self.start()
        w.apply_clocks()
        self.assertEqual((self.sent, len(w.notes)), ([((0, 0), True)], 1))
        w.notes[0]()
        self.assertEqual(self.sent[-1][0], (100, 200))

    def test_a_normal_shutdown_keeps_them(self):
        w = self.start(ended_well=True)
        w.apply_clocks()
        self.assertEqual((self.sent[-1][0], w.notes), ((100, 200), []))

    def test_the_app_died_in_this_session(self):
        boot = clocks._read(clocks.BOOT_ID)
        self.assertEqual(len(self.start(boot=boot).notes), 1)
        self.assertEqual(self.start(boot=boot, session="1").notes, [])  # a logout ended it
        self.assertEqual(self.start(boot=boot, quit=True).notes, [])

    def test_half_written_mark(self):
        with open(self.mark, "w") as f:
            f.write('{"boot"')
        self.assertEqual(clocks.clocks_history(self.mark), "crash")


class RootProgram(unittest.TestCase):
    def test_refuses_everything_but_two_small_numbers(self):
        loader = importlib.machinery.SourceFileLoader("gpu_clocks", clocks.SOURCE)
        module = types.ModuleType("gpu_clocks")
        with mock.patch("sys.dont_write_bytecode", True):
            loader.exec_module(module)
        with mock.patch.object(module.C, "CDLL", side_effect=AssertionError("reached the driver")):
            for args in ([], ["1"], ["1", "2", "3"], ["251", "0"], ["0", "-1001"], ["+5", "0"], ["1e2", "0"],
                         ["5\n", "0"], ["٣", "0"], ["--help", "0"]):
                self.assertTrue(module.main(args), args)
        self.assertEqual(module.LIMITS, (hw.CORE_RANGE, tuple(2 * v for v in hw.MEMORY_RANGE)))

    def test_memory_goes_out_in_transfer_rate(self):
        with mock.patch.object(clocks, "run", return_value=(True, "")) as run:
            clocks.set_clocks(50, 100)
        self.assertEqual(run.call_args[0], ("pkexec", clocks.HELPER, "50", "200"))

    def test_the_install_script_is_valid_shell(self):
        script = clocks.clocks_access_script()
        for text in (script, clocks.CLOCKS_UNDO):
            self.assertEqual(subprocess.run(["sh", "-n"], input=text, text=True).returncode, 0)
        self.assertIn("subject.active && subject.local", script)
