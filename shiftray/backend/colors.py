"""Color modes of the laptop panel on KDE: an ICC profile given to KWin through kscreen-doctor.

ASUS's GameVisual modes (Racing, Cinema, ...) are made by a closed Windows program and their numbers
are not published. The modes here follow what ASUS says each one does, so they are close, not equal:
Vivid boosts saturation; Eyecare takes up to 30% of the blue light; FPS brightens shadows; RTS/RPG has
lusher colors; Racing is made for visibility; Scenery makes grass greener and skies bluer; Cinema
cools and saturates. (asus.com "ASUS Splendid", edgeup.asus.com "DisplayWidget Center")
What ASUS does publish is a calibration profile per model and panel: "accurate", downloaded when it
is first chosen.
"""
import base64
import hashlib
import io
import json
import os
import re
import struct
import urllib.request
import zipfile

from .common import _read, run
from .screen import _kscreen_panel, screen_backend

COLOR_DIR = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "shiftray", "color")
# model -> file name, from G-Helper's ColorProfileHelper.cs (GPL-3.0); each name ends in the zip's MD5
PROFILES_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets", "asus-color-profiles.json")
# ASUS's folder, base64 as in G-Helper, which keeps it away from scrapers that way
PROFILES_URL = base64.b64decode("aHR0cHM6Ly9kbGNkbi1yb2dib3hidTEuYXN1cy5jb20vcHViL0FTVVMvQVBTZXJ2aWNl"
                                "L0dhbWluZy9TWVMvUk9HUy8=").decode()
MAX_ZIP = 20 * 1024 * 1024

D50 = (0.9642, 1.0, 0.8249)
D65 = (0.9505, 1.0, 1.0891)
SRGB_D50 = ((0.4361, 0.2225, 0.0139), (0.3851, 0.7169, 0.0971), (0.1431, 0.0606, 0.7141))


class Look:
    """saturation: 1 = unchanged. shadows: below 1 brightens dark parts. contrast: 0..1, an S curve.
    gains: what is left of red, green and blue."""

    def __init__(self, saturation=1.0, shadows=1.0, contrast=0.0, gains=(1, 1, 1)):
        self.saturation, self.shadows, self.contrast, self.gains = saturation, shadows, contrast, gains

    def curve(self, x):
        x = x ** self.shadows
        return x + self.contrast * (x * x * (3 - 2 * x) - x)


LOOKS = {
    "racing": Look(saturation=1.2, shadows=0.88, contrast=0.25),
    "scenery": Look(saturation=1.45, contrast=0.3, gains=(0.98, 1, 1)),
    "rts": Look(saturation=1.4, shadows=0.95, contrast=0.2),
    "fps": Look(saturation=1.1, shadows=0.75),
    "cinema": Look(saturation=1.3, contrast=0.25, gains=(0.93, 0.97, 1)),
    "vivid": Look(saturation=1.6, contrast=0.15),
    "eyecare": Look(gains=(1, 0.95, 0.7 ** (1 / 2.2))),  # 70% of the blue light, through gamma 2.2
}
COLOR_MODES = ("default", "accurate", *LOOKS)
CURVE_POINTS = 256


def make_profile(name, look):
    """A small ICC v2 display profile: sRGB primaries and gamma 2.2, which is what KWin assumes
    without a profile, so only the look is seen. For more color the panel is said to have less of
    it than sRGB, and KWin makes up for it; curves and gains are the calibration curves (vcgt)."""
    less = 1 - 1 / look.saturation
    s15 = lambda *v: struct.pack(f">{len(v)}i", *(round(x * 65536) for x in v))  # noqa: E731
    xyz = lambda v: b"XYZ \0\0\0\0" + s15(*v)  # noqa: E731
    text = name.encode("ascii") + b"\0"
    curve = b"curv\0\0\0\0" + struct.pack(">IH", 1, round(2.2 * 256)) + b"\0\0"
    tags = {
        b"desc": b"desc\0\0\0\0" + struct.pack(">I", len(text)) + text + bytes(78),
        b"cprt": b"text\0\0\0\0Shiftray, public domain\0",
        b"wtpt": xyz(D65),
        b"rTRC": curve, b"gTRC": curve, b"bTRC": curve,
    }
    for tag, color in zip((b"rXYZ", b"gXYZ", b"bXYZ"), SRGB_D50):  # each moves towards the gray of its own luminance
        tags[tag] = xyz([(1 - less) * c + less * color[1] * w for c, w in zip(color, D50)])
    steps = [look.curve(i / (CURVE_POINTS - 1)) for i in range(CURVE_POINTS)]
    tags[b"vcgt"] = b"vcgt\0\0\0\0" + struct.pack(">I3H", 0, 3, CURVE_POINTS, 2) + b"".join(
        struct.pack(">H", round(65535 * min(1, max(0, y * gain)))) for gain in look.gains for y in steps)
    table, body, start = b"", b"", 128 + 4 + 12 * len(tags)
    for tag, data in tags.items():
        data += bytes(-len(data) % 4)
        table += struct.pack(">4sII", tag, start + len(body), len(data))
        body += data
    header = (struct.pack(">I4sI", start + len(body), b"\0\0\0\0", 0x02100000) + b"mntrRGB XYZ "
              + struct.pack(">6H", 2026, 1, 1, 0, 0, 0) + b"acsp" + bytes(28) + s15(*D50))
    return header.ljust(128, b"\0") + struct.pack(">I", len(tags)) + table + body


def _model():
    """The model as in ASUS's names: 'FA507NV.318' -> 'FA507NV'."""
    return (_read("/sys/class/dmi/id/bios_version") or "").rpartition(".")[0] or _read("/sys/class/dmi/id/board_name") or ""


def asus_profile_zip():
    try:
        with open(PROFILES_FILE) as f:
            return json.load(f).get(_model())
    except (OSError, ValueError):
        return None


def panel_ids(output):
    """-> (the panel's id as in ASUS's file names, the PCI vendor of the GPU that drives it)."""
    for card in sorted(os.listdir("/sys/class/drm")):
        if re.fullmatch(r"card\d+-" + re.escape(output), card):
            try:
                with open(f"/sys/class/drm/{card}/edid", "rb") as f:
                    edid = f.read(16)
            except OSError:
                continue
            if len(edid) == 16:
                vendor = _read(f"/sys/class/drm/{card.split('-')[0]}/device/vendor") or ""
                return "%04X%04X" % struct.unpack("<HH", edid[8:12]), vendor.replace("0x", "").upper()
    return None, None


def pick_profile(names, panel, gpu):
    """The zip has one file per GPU vendor and panel, FA507NV_1002_AE0D1556.icm; a profile of
    another panel would make the colors worse, so without a match there is none."""
    found = [n for n in names if n.upper().endswith(f"_{panel}.ICM")]
    return next((n for n in found if n.upper().endswith(f"_{gpu}_{panel}.ICM")), found[0] if found else None)


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".part", "wb") as f:
        f.write(data)
    os.replace(path + ".part", path)


def _accurate(output):
    """-> (path or None, error key). Downloaded once per panel."""
    panel, gpu = panel_ids(output)
    zip_name = asus_profile_zip()
    if not panel or not zip_name:
        return None, "none"
    path = os.path.join(COLOR_DIR, f"accurate-{panel}.icm")
    if os.path.exists(path):
        return path, ""
    try:
        req = urllib.request.Request(PROFILES_URL + zip_name, headers={"User-Agent": "shiftray"})
        with urllib.request.urlopen(req, timeout=20) as r:
            data = r.read(MAX_ZIP + 1)
    except OSError as err:
        return None, str(err)
    if hashlib.md5(data, usedforsecurity=False).hexdigest() != zip_name.rpartition("-")[2].partition(".")[0]:
        return None, "damaged"
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            name = pick_profile(z.namelist(), panel, gpu)
            if not name or z.getinfo(name).file_size > MAX_ZIP:
                return None, "none"
            profile = z.read(name)
    except (zipfile.BadZipFile, OSError) as err:
        return None, str(err)
    if profile[36:40] != b"acsp":
        return None, "damaged"
    _write(path, profile)
    return path, ""


def color_modes():
    """The modes this laptop can have; none outside KDE on Wayland."""
    if screen_backend() != "kscreen" or not os.environ.get("WAYLAND_DISPLAY"):
        return ()
    return tuple(m for m in COLOR_MODES if m != "accurate" or asus_profile_zip())


def _color_state(output):
    """KWin's color settings of one output -> {"path", "source", "hdr"}, None when it has none (old Plasma)."""
    ok, out = run("kscreen-doctor", "-o", timeout=5)
    if not ok:
        return None
    for part in re.split(r"(?m)^Output: ", re.sub(r"\x1b\[[0-9;]*m", "", out)):
        if part.split()[1:2] == [output]:
            found = {k: re.search(rf"(?m)^\s*{name}: *(.*?)\s*$", part)
                     for k, name in (("path", "ICC profile"), ("source", "Color profile source"), ("hdr", "HDR"))}
            if not found["path"] or not found["source"]:
                return None
            path = found["path"][1]
            return {"path": "" if path == "none" else path, "source": found["source"][1],
                    "hdr": bool(found["hdr"]) and found["hdr"][1] == "enabled"}
    return None


def _ours(state):
    return state["source"] == "ICC" and os.path.dirname(state["path"]) == COLOR_DIR


def _mode_of(state):
    if _ours(state):
        mode = os.path.basename(state["path"]).partition("-")[0]
        if mode in COLOR_MODES:
            return mode
    return "default"


def color_mode():
    """The mode in use, read from KWin; None when it can't be set here."""
    panel = _kscreen_panel()
    state = _color_state(panel[0]) if panel else None
    return _mode_of(state) if state else None


def set_color_mode(mode, before=None):
    """-> (ok, error key or text, what KWin had before the first mode: kept by the caller and given
    back as `before`, so that Default returns to the user's own profile)."""
    panel = _kscreen_panel()
    state = _color_state(panel[0]) if panel else None
    if not state:
        return False, "internal display not found", before
    output = f"output.{panel[0]}"
    ours = _ours(state)
    if mode == "default":
        if not ours:
            return True, "", None
        old = before or {}
        want = {"path": old.get("path") or "", "source": old.get("source") or "sRGB"}
    else:
        if state["hdr"]:
            return False, "hdr", before
        if mode == "accurate":
            path, error = _accurate(panel[0])
            if not path:
                return False, error, before
        else:
            path = os.path.join(COLOR_DIR, f"{mode}-2.icm")  # a new number when a look changes: KWin keeps the old file
            _write(path, make_profile(f"Shiftray {mode}", LOOKS[mode]))
        if not ours:
            before = {"path": state["path"], "source": state["source"]}
        want = {"path": path, "source": "ICC"}
    ok, out = run("kscreen-doctor", f"{output}.iccprofile.{want['path']}", f"{output}.colorProfileSource.{want['source']}")
    now = _color_state(panel[0])
    if not ok or not now or _mode_of(now) != mode:  # kscreen-doctor says 0 for some failures
        return False, out or "KWin did not take the color profile", before
    return True, "", None if mode == "default" else before
