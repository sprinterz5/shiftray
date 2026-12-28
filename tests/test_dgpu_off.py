"""The dGPU switched off in the firmware (Eco in Windows): shown as Eco, back with a reboot."""
import types
import unittest
from unittest import mock

from shiftray import ui
from shiftray.backend import gpu


class Backend(unittest.TestCase):
    def setUp(self):
        self.off, self.mux, self.queued = "1", "1", -1
        self.written, self.cardwire = [], []

        def read(path):
            return {"dgpu_disable": self.off, "gpu_mux_mode": self.mux}.get(path.split("/")[-2])
        for name, fake in (("_read", read), ("has_mux", lambda: True), ("cardwire_mode", lambda: "Hybrid"),
                           ("set_cardwire_mode", lambda m: (self.cardwire.append(m), (True, ""))[1]),
                           ("set_armoury", lambda n, v: (self.written.append((n, v)), (True, ""))[1]),
                           ("_bus_get", lambda path, *_: self.queued if path.endswith("dgpu_disable") else -1)):
            p = mock.patch.object(gpu, name, fake)
            p.start()
            self.addCleanup(p.stop)

    def test_it_is_eco_whatever_cardwire_says(self):
        self.assertEqual(gpu.gpu_mode(), "Integrated")
        self.off = "0"
        self.assertEqual(gpu.gpu_mode(), "Hybrid")

    def test_eco_changes_nothing_and_standard_waits_for_a_reboot(self):
        self.assertEqual(gpu.set_gpu_mode("Integrated"), (True, ""))
        self.assertEqual((self.written, self.cardwire), ([], []))
        self.assertEqual(gpu.set_gpu_mode("Hybrid"), (True, "Reboot required"))
        self.assertEqual((self.written, self.cardwire), ([("dgpu_disable", 0)], ["Hybrid"]))

    def test_pending(self):
        self.assertIsNone(gpu.gpu_pending())
        self.queued = 0
        self.assertEqual(gpu.gpu_pending(), "Reboot required")

    def test_on_nothing_else_changes(self):
        self.off = "0"
        gpu.set_gpu_mode("Integrated")
        self.assertEqual((self.written, self.cardwire), ([], ["Integrated"]))


class Window(unittest.TestCase):
    def setUp(self):
        self.switched = []
        w = self.w = types.SimpleNamespace(cfg={}, gpu_current="Integrated", gpu_target=None, gpu_busy=False)
        w.refresh_slow = lambda: None
        w.switch_gpu = lambda mode, **kw: self.switched.append((mode, kw))
        for name in ("on_gpu", "offer_dgpu_on", "apply_gpu_auto"):
            setattr(w, name, types.MethodType(getattr(ui.MainWindow, name), w))
        for name, value in (("dgpu_off", True), ("ac_online", True), ("usb_c_charger", False)):
            p = mock.patch.object(ui.hw, name, lambda value=value: value)
            p.start()
            self.addCleanup(p.stop)

    def choose(self, mode, answer):
        with mock.patch.object(ui.QtWidgets.QMessageBox, "question", return_value=answer) as asked:
            self.w.on_gpu(mode)
        return asked.call_count

    def test_standard_asks_then_reboots(self):
        self.assertEqual(self.choose("Hybrid", ui.QtWidgets.QMessageBox.No), 1)
        self.assertEqual(self.switched, [])
        self.assertEqual(self.choose("Hybrid", ui.QtWidgets.QMessageBox.Yes), 1)
        self.assertEqual(self.switched, [("Hybrid", {"reboot": True})])

    def test_eco_asks_nothing(self):
        self.assertEqual(self.choose("Integrated", ui.QtWidgets.QMessageBox.Yes), 0)
        self.assertEqual(self.switched, [])

    def test_optimized_never_reboots_by_itself(self):
        self.w.apply_gpu_auto()
        self.assertEqual(self.switched, [])
