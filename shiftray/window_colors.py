"""Main window, part: the colors of the laptop screen (the list in the Screen block), and the window
that makes a color profile of one's own.

A mixin: its methods run as MainWindow methods (self is the main window). Settings: color_profiles
(id -> name and values), color_mode (the choice, without previews), colors_before (KDE's own profile).
"""
from PySide6 import QtCore, QtWidgets

from . import backend as hw
from . import widgets as w
from .i18n import tr

NEW = "new"          # the list's last line
PREVIEW = "preview"  # what the editor shows on the screen before Save
NEUTRAL = {"brightness": 0, "contrast": 0, "saturation": 100, "warmth": 0, "red": 100, "green": 100, "blue": 100}
# key, label, minimum, maximum
VALUES = [("brightness", tr("Brightness"), -50, 50), ("contrast", tr("Contrast"), -50, 50),
          ("saturation", tr("Saturation"), 60, 200), ("warmth", tr("Warmth"), -100, 100),
          ("red", tr("Red"), 50, 100), ("green", tr("Green"), 50, 100), ("blue", tr("Blue"), 50, 100)]


def labels():
    return {"default": tr("Default"), "accurate": tr("Accurate (ASUS)"), "racing": tr("Racing"),
            "scenery": tr("Scenery"), "rts": "RTS/RPG", "fps": "FPS", "cinema": tr("Cinema"), "vivid": tr("Vivid"),
            "eyecare": tr("Eyecare"), "vividplus": tr("Vivid") + "+"}


class ColorsMixin:
    def build_colors(self):
        self.colors_row = QtWidgets.QWidget()
        self.colors_modes = hw.color_modes()  # none outside KDE on Wayland
        self.colors_now = None      # as KWin has it; PREVIEW while the editor shows its values
        self.colors_job = None      # (mode, values) being set
        self.colors_next = None     # the newest one asked for meanwhile
        self.color_editor = None
        row = QtWidgets.QHBoxLayout(self.colors_row)
        row.setContentsMargins(5, 4, 3, 2)
        row.setSpacing(8)
        row.addWidget(QtWidgets.QLabel(tr("Screen colors")))
        self.colors = w.RComboBox()
        self.colors.setFixedHeight(24)
        self.colors.setToolTip(tr(
            "The laptop's own screen only. Accurate uses ASUS's calibration for this panel, downloaded from "
            "ASUS when first chosen. Vivid+ is this app's own, with more color. The other modes use the same "
            "color curves as ASUS GameVisual. Default brings back what KDE had."))
        self.colors.activated.connect(self.on_colors)
        row.addWidget(self.colors, 1)
        self.colors_edit = w.IconButton("pencil", size=24)
        self.colors_edit.setToolTip(tr("Edit this color profile"))
        self.colors_edit.clicked.connect(lambda: self.open_color_editor(self.colors_now))
        row.addWidget(self.colors_edit)
        self.colors_row.hide()  # place_colors puts it into the layout
        if self.colors_modes:
            self.bg(hw.color_mode, then=self.colors_found)

    def place_colors(self, situations):
        """Under the screen buttons, above their tip line; at the end of the tiles with Situations on."""
        if situations:
            self.sit_panel.layout().addWidget(self.colors_row)
        else:
            lay = self.screen_panel.layout()
            lay.insertWidget(lay.indexOf(self.screen_tip), self.colors_row)
        self.colors_row.setVisible(self.colors_now is not None)

    def color_profiles(self):
        return self.cfg.setdefault("color_profiles", {})

    def fill_colors(self):
        self.colors.clear()
        for mode in self.colors_modes:
            self.colors.addItem(labels()[mode], mode)
        for key, profile in self.color_profiles().items():
            self.colors.addItem(profile["name"], key)
        self.colors.insertSeparator(self.colors.count())
        self.colors.addItem(tr("New color profile…"), NEW)
        shown = self.cfg.get("color_mode", "default") if self.colors_now == PREVIEW else self.colors_now
        self.colors.setCurrentIndex(max(0, self.colors.findData(shown)))
        self.colors_edit.setVisible(shown in self.color_profiles())

    def colors_found(self, mode):
        """What KWin has at start."""
        if mode is None:
            return
        self.colors_now = mode
        if mode == PREVIEW:  # the app ended while the editor was open
            self.set_colors(self.cfg.get("color_mode", "default"))
        else:
            self.cfg["color_mode"] = mode
        self.fill_colors()
        self.colors_row.show()
        QtCore.QTimer.singleShot(0, lambda: self.setFixedHeight(self.root_layout.sizeHint().height()))

    def on_colors(self, _index):
        mode = self.colors.currentData()
        if mode == NEW:
            self.fill_colors()  # the list goes back to what is on
            self.open_color_editor(None)
            return
        if self.color_editor and self.color_editor.isVisible():
            self.color_editor.leave()
        self.set_colors(mode)

    def set_colors(self, mode, values=None):
        """One at a time: of those asked for meanwhile only the newest is set."""
        values = values or self.color_profiles().get(mode)
        if self.colors_job:
            self.colors_next = (mode, values)
            return
        self.colors_job = (mode, values)
        if mode != PREVIEW:
            self.colors.setEnabled(False)  # the first Accurate waits for the download
        self.bg(self.change_colors, mode, self.cfg.get("colors_before"), values, then=self.colors_done)

    @staticmethod
    def change_colors(mode, before, values):
        try:
            result = hw.set_color_mode(mode, before, hw.user_look(values) if values else None)
        except Exception as err:  # noqa: BLE001 - shown to the user, and the list must not stay disabled
            result = False, str(err), before
        return result, hw.color_mode()

    def colors_done(self, done):
        (ok, error, before), now = done
        (mode, _), self.colors_job = self.colors_job, None
        self.cfg["colors_before"] = before
        self.colors_now = now
        if ok and mode != PREVIEW:
            self.cfg["color_mode"] = mode
        self.save()
        if self.colors_next:
            (following, values), self.colors_next = self.colors_next, None
            self.set_colors(following, values)
        else:
            self.colors.setEnabled(True)
            self.fill_colors()
        why = {"hdr": tr("HDR is on, and these colors work without it. Turn HDR off in KDE's display settings first."),
               "none": tr("ASUS has no profile for this laptop's panel."),
               "damaged": tr("The profile from ASUS arrived damaged. Try again later.")}
        if mode == PREVIEW and self.color_editor:
            self.color_editor.show_error("" if ok else why.get(error, error))
        else:
            self.report_plain((ok, why.get(error, error)), tr("Screen colors"))

    def stop_color_preview(self):
        """The app quits with the editor open: the chosen colors come back (the event loop is gone)."""
        if self.colors_now == PREVIEW:
            mode = self.cfg.get("color_mode", "default")
            (_, _, self.cfg["colors_before"]), _ = self.change_colors(
                mode, self.cfg.get("colors_before"), self.color_profiles().get(mode))
            self.save()

    def open_color_editor(self, key):
        if self.color_editor is None:
            self.color_editor = ColorWindow(self)
        self.color_editor.load(key if key in self.color_profiles() else None)
        self.color_editor.show()
        self.color_editor.raise_()
        self.color_editor.activateWindow()

    def save_color_profile(self, key, name, values):
        profiles = self.color_profiles()
        if key not in profiles:
            key = "user" + str(1 + max((int(k[4:]) for k in profiles), default=0))
        profiles[key] = {"name": name, **values}
        self.save()
        self.set_colors(key)

    def delete_color_profile(self, key):
        self.color_profiles().pop(key, None)
        if self.cfg.get("color_mode") == key:
            self.cfg["color_mode"] = "default"
        self.save()
        self.set_colors(self.cfg.get("color_mode", "default"))
        self.bg(hw.remove_color_files, key)


class ColorWindow(QtWidgets.QWidget):
    """A profile of one's own. The screen shows it while it changes; closing without Save brings the
    chosen colors back."""

    def __init__(self, main):
        super().__init__(main, QtCore.Qt.Window)
        self.main = main
        self.key = None        # the profile being edited, None for a new one
        self.previewed = False  # the screen shows these values, not the choice
        self.setObjectName("root")
        self.setAttribute(QtCore.Qt.WA_StyledBackground)
        self.setWindowTitle(tr("Color profile"))
        self.setFixedWidth(400)
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)
        root.addWidget(w.Header("palette", tr("Color profile"), height=22))
        self.name = QtWidgets.QLineEdit()
        self.name.setMaxLength(24)
        self.name.setFixedHeight(26)
        self.name.setPlaceholderText(tr("Name"))
        self.name.returnPressed.connect(self.on_save)
        root.addWidget(self.name)
        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        self.sliders, self.numbers = {}, {}
        colours = {"red": w.TURBO, "green": w.ECO}
        for i, (key, label, low, high) in enumerate(VALUES):
            slider = w.Slider(low, high, 1)
            slider.accent = colours.get(key, w.STANDARD)
            slider.setAccessibleName(label)
            slider.valueChanged.connect(self.on_change)
            number = QtWidgets.QLabel()
            number.setFixedWidth(40)
            number.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            grid.addWidget(QtWidgets.QLabel(label), i, 0)
            grid.addWidget(slider, i, 1)
            grid.addWidget(number, i, 2)
            self.sliders[key], self.numbers[key] = slider, number
        root.addLayout(grid)
        self.tip = QtWidgets.QLabel()
        self.tip.setObjectName("tip")
        self.tip.setWordWrap(True)
        self.tip.setMinimumHeight(34)
        self.tip.setAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop)
        root.addWidget(self.tip)
        row = QtWidgets.QHBoxLayout()
        self.delete = self.button(tr("Delete"), self.on_delete)
        row.addWidget(self.delete)
        row.addWidget(self.button(tr("Reset"), self.on_reset))
        row.addStretch()
        row.addWidget(self.button(tr("Cancel"), self.close))
        save = self.button(tr("Save"), self.on_save)
        save.accent = w.STANDARD
        save.set_activated(True)
        row.addWidget(save)
        root.addLayout(row)
        # a drag sends dozens of values: the screen follows a few times a second
        self.timer = QtCore.QTimer(self, interval=150, singleShot=True, timeout=self.preview)
        self.show_error("")

    @staticmethod
    def button(text, action):
        b = w.RButton(text, secondary=True, radius=2)
        b.setFixedSize(max(80, b.fontMetrics().horizontalAdvance(text) + 24), 28)
        b.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)
        b.clicked.connect(lambda: action())
        return b

    def values(self):
        return {key: slider.value for key, slider in self.sliders.items()}

    def set_values(self, values):
        for key, slider in self.sliders.items():
            slider.set_value(values.get(key, NEUTRAL[key]))
        self.show_numbers()

    def show_numbers(self):
        for key, slider in self.sliders.items():
            self.numbers[key].setText(f"{slider.value:+d}" if NEUTRAL[key] == 0 and slider.value else str(slider.value))

    def load(self, key):
        self.timer.stop()
        self.key = key
        profiles = self.main.color_profiles()
        used = {p["name"] for p in profiles.values()}
        name, n = tr("My colors"), 2
        while name in used:
            name, n = f"{tr('My colors')} {n}", n + 1
        self.name.setText(profiles[key]["name"] if key else name)
        self.set_values(profiles[key] if key else NEUTRAL)
        self.delete.setVisible(bool(key))
        self.show_error("")
        if self.isVisible():  # already open for another profile
            self.preview()

    def show_error(self, text):
        self.tip.setText(text or tr("The screen shows the changes at once. They stay only after Save."))

    def on_change(self, _value):
        self.show_numbers()
        if not self.timer.isActive():  # not restarted: the screen follows during the drag, not after it
            self.timer.start()

    def on_reset(self):
        self.set_values(NEUTRAL)
        self.preview()

    def preview(self):
        self.timer.stop()
        self.previewed = True
        self.main.set_colors(PREVIEW, self.values())

    def leave(self):
        """Closes without touching the screen: what comes next is set by the caller."""
        self.timer.stop()
        self.previewed = False
        self.close()

    def on_save(self):
        name, values = self.name.text().strip() or tr("My colors"), self.values()
        self.leave()
        self.main.save_color_profile(self.key, name, values)

    def on_delete(self):
        text = tr("Delete the color profile \"{name}\"?", name=self.main.color_profiles()[self.key]["name"])
        if QtWidgets.QMessageBox.question(self, tr("Color profile"), text) == QtWidgets.QMessageBox.Yes:
            self.leave()
            self.main.delete_color_profile(self.key)

    def showEvent(self, event):
        super().showEvent(event)
        if not event.spontaneous():
            self.preview()

    def hideEvent(self, event):
        """Closed, or hidden together with the main window."""
        super().hideEvent(event)
        if event.spontaneous():
            return
        self.timer.stop()
        if self.previewed:
            self.previewed = False
            self.main.set_colors(self.main.cfg.get("color_mode", "default"))
