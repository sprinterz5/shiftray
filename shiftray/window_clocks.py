"""Main window, part: NVIDIA clock offsets per mode (Fans and Power → GPU), G-Helper's Core / Memory
Clock Offset.

A mixin: its methods run as MainWindow methods (self is the main window).

cfg["gpu_clocks_on"]: the "Apply Clock Offsets" box, off by default.
cfg["gpu_clocks"]: {mode: [core MHz, memory MHz]}, only what is not zero.
The driver keeps the offsets while the dGPU sleeps, so they are set only when something changes and
the GPU is awake anyway. A mark on disk stays while offsets are set: found after a hang or a crash,
the box goes off until the user turns it on again.
"""
import os

from . import backend as hw
from .config import CONFIG_DIR
from .i18n import tr
from .log import log

CLOCKS_MARK = os.path.join(CONFIG_DIR, "gpu-clocks-set.json")
NONE = (0, 0)


class ClocksMixin:
    clocks_set = NONE     # what the driver has now; None: not known (an earlier run, or after sleep)
    clocks_busy = False

    def start_clocks(self):
        """Once at start, before anything is set."""
        past = hw.clocks_history(CLOCKS_MARK)
        if past is None:
            return
        log.info(f"GPU clock offsets of the last run: {past}")
        self.clocks_set = NONE if past == "gone" else None
        if past == "crash" and self.cfg.pop("gpu_clocks_on", None):
            self.save()
            self.notify("dialog-warning", tr("The laptop or Shiftray did not close normally while GPU clock offsets "
                                             "were on, so they are off now. If games crash, use smaller ones."),
                        tr("Turn on"), lambda: self.set_clocks_on(True))
        if past == "gone":
            self.forget_clocks_mark()

    @staticmethod
    def forget_clocks_mark():
        try:
            os.remove(CLOCKS_MARK)
        except OSError:
            pass

    def clocks_key(self):
        return self.cfg.get("active_mode") or self.last_profile

    def clocks_of_mode(self):
        """The offsets chosen for the current mode, applied or not."""
        core, memory = self.cfg.get("gpu_clocks", {}).get(self.clocks_key(), NONE)
        return core, memory

    def keep_clocks(self, core, memory):
        clocks = self.cfg.setdefault("gpu_clocks", {})
        if core or memory:
            clocks[self.clocks_key()] = [core, memory]
        else:
            clocks.pop(self.clocks_key(), None)
        self.save()
        self.apply_clocks()

    def set_clocks_on(self, on):
        if on:
            self.cfg["gpu_clocks_on"] = True
        else:
            self.cfg.pop("gpu_clocks_on", None)
        self.save()
        self.apply_clocks()
        if self.fans is not None:
            self.fans.show_clocks()

    def apply_clocks(self):
        """On every fast refresh, like apply_boost: nothing to do costs nothing."""
        on = self.cfg.get("gpu_clocks_on")
        if self.clocks_busy or (not on and self.clocks_set == NONE):
            return
        want = self.clocks_of_mode() if on else NONE
        if want == self.clocks_set:
            return
        # asleep it runs nothing, and setting them would wake it; Eco hides it from programs
        if self.gpu_current == "Integrated" or hw.dgpu_power() != "active":
            return
        if not hw.clocks_allowed():  # undone in System changes (that also put them back to zero)
            self.cfg.pop("gpu_clocks_on", None)
            self.save()
            self.clocks_set = NONE
            self.forget_clocks_mark()
            return
        self.clocks_busy = True

        def job():
            if want != NONE and not hw.mark_clocks(CLOCKS_MARK):
                return False, "could not write the settings folder"
            return hw.set_clocks(*want)

        def done(result):
            self.clocks_busy = False
            if result[0]:
                log.info(f"GPU clock offsets -> core {want[0]}, memory {want[1]} MHz")
                self.clocks_set = want
                if want == NONE:
                    self.forget_clocks_mark()
                return
            self.clocks_set = NONE  # the root program takes back both when one fails
            self.forget_clocks_mark()
            self.cfg.pop("gpu_clocks_on", None)  # once is enough: not again every 2 seconds
            self.save()
            self.report(result, tr("Clock offsets"))
            if self.fans is not None:
                self.fans.show_clocks()
        self.bg(job, then=done)

    def stop_clocks(self):
        """Quitting: nobody would follow the mode any more, so the card gets its own clocks back."""
        if self.clocks_set == NONE:
            return
        if self.gpu_current != "Integrated" and hw.clocks_allowed() and hw.set_clocks(*NONE)[0]:
            self.forget_clocks_mark()
        else:
            hw.mark_clocks(CLOCKS_MARK, quit_well=True)
