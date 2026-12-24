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
import threading

from . import backend as hw
from .config import CONFIG_DIR
from .i18n import tr
from .log import log

CLOCKS_MARK = os.path.join(CONFIG_DIR, "gpu-clocks-set.json")
NONE = (0, 0)


class ClocksMixin:
    clocks_set = NONE     # what the driver has now; None: not known (an earlier run, or after sleep)
    clocks_busy = False
    clocks_quit = False
    clocks_lock = threading.Lock()  # one change at a time, and none after the one at quit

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

    def clocks_of_mode(self, key=None):
        """The offsets chosen for a mode (the current one), applied or not."""
        core, memory = self.cfg.get("gpu_clocks", {}).get(key or self.clocks_key(), NONE)
        return core, memory

    def keep_clocks(self, key, core, memory):
        """key: the mode the Fans window shows. After Fn+F5 it can be ahead of clocks_key()."""
        clocks = self.cfg.setdefault("gpu_clocks", {})
        if core or memory:
            clocks[key] = [core, memory]
        else:
            clocks.pop(key, None)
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
        if self.gpu_current == "Integrated":  # Eco hides it from programs, and from this one
            return
        # Asleep it runs nothing, so new offsets wait until it wakes. Those of the mode just left do
        # not: a game would start on them. That wakes the GPU for a few seconds.
        old = self.clocks_set not in (None, NONE) or (self.clocks_set is None and want == NONE)
        if not old and hw.dgpu_power() != "active":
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
            with self.clocks_lock:
                return (False, "") if self.clocks_quit else hw.set_clocks(*want)

        def done(result):
            if self.clocks_quit:
                return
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
        self.clocks_quit = True
        if self.clocks_set == NONE and not self.clocks_busy:
            return
        with self.clocks_lock:  # a change on its way ends first
            if self.gpu_current != "Integrated" and hw.clocks_allowed() and hw.set_clocks(*NONE)[0]:
                self.forget_clocks_mark()
            else:
                hw.mark_clocks(CLOCKS_MARK, quit_well=True)
