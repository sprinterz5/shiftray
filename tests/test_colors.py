"""Color modes: the profiles built here, ASUS's zip, and what KWin is told."""
import hashlib
import io
import os
import struct
import tempfile
import unittest
import zipfile
from unittest import mock

from shiftray.backend import colors

PANEL = "AE0D1556"
OUTPUT = """Output: 1 eDP-1 some-id
\tHDR: {hdr}
\tICC profile: {path}
\tColor profile source: {source}
Output: 2 HDMI-A-1 other-id
\tHDR: enabled
\tICC profile: /other.icc
\tColor profile source: ICC
"""


def tags(data):
    n = struct.unpack(">I", data[128:132])[0]
    rows = [struct.unpack(">4sII", data[132 + 12 * i:144 + 12 * i]) for i in range(n)]
    return {name: data[start:start + size] for name, start, size in rows}


class Profiles(unittest.TestCase):
    def test_header_and_tags(self):
        data = colors.make_profile("Shiftray vivid", colors.LOOKS["vivid"])
        self.assertEqual(struct.unpack(">I", data[:4])[0], len(data))
        self.assertEqual((data[12:24], data[36:40]), (b"mntrRGB XYZ ", b"acsp"))
        self.assertIn(b"vcgt", tags(data))

    def test_primaries_add_up_to_white(self):
        found = tags(colors.make_profile("x", colors.LOOKS["vivid"]))
        total = [sum(struct.unpack(">3i", found[t][8:20])[i] for t in (b"rXYZ", b"gXYZ", b"bXYZ")) / 65536 for i in range(3)]
        for got, want in zip(total, colors.D50):
            self.assertAlmostEqual(got, want, places=3)

    def test_curves(self):
        def at(mode, value):
            return [round(255 * colors.LOOKS[mode].channel(i, value / 255)) for i in range(3)]
        for name, look in colors.LOOKS.items():
            for i in range(3):
                points = [look.channel(i, x / 255) for x in range(256)]
                self.assertEqual(points, sorted(points), name)
        self.assertEqual((at("vivid", 49), at("vivid", 128), at("vivid", 255)), ([49] * 3, [141] * 3, [255] * 3))
        self.assertEqual((at("racing", 0), at("racing", 255)), ([15] * 3, [255] * 3))
        self.assertEqual((at("rts", 0), at("rts", 255)), ([0, 0, 0], [232, 255, 255]))
        self.assertEqual((at("cinema", 0), at("cinema", 128)), ([20, 20, 31], [128, 128, 138]))

    def kwin_takes(self, look):
        """KWin's Colorimetry::isValid: a gamut not too small, with the white inside."""
        found = tags(colors.make_profile("x", look))
        xyz = [struct.unpack(">3i", found[t][8:20]) for t in (b"rXYZ", b"gXYZ", b"bXYZ")]
        r, g, b = ((v[0] / sum(v), v[1] / sum(v)) for v in xyz)
        white = (colors.D50[0] / sum(colors.D50), colors.D50[1] / sum(colors.D50))
        area = lambda p, q, s: abs((q[0] - p[0]) * (s[1] - p[1]) - (s[0] - p[0]) * (q[1] - p[1])) / 2  # noqa: E731
        whole = area(r, g, b)
        return whole > 0.021 and abs(area(white, g, b) + area(r, white, b) + area(r, g, white) - whole) < 0.001

    def test_user_look(self):
        plain = colors.user_look({})
        self.assertEqual([round(plain.channel(i, 0.3), 6) for i in range(3)], [0.3] * 3)
        for values in ({"brightness": 50, "contrast": 50}, {"brightness": -50, "contrast": -50},
                       {"brightness": 50, "contrast": -50}, {"warmth": 100, "blue": 50}, {"warmth": -100}):
            look = colors.user_look(values)
            for i in range(3):
                points = [look.channel(i, x / 255) for x in range(256)]
                self.assertEqual(points, sorted(points), values)
        for saturation in (0, 60, 100, 160, 200, 900):
            self.assertTrue(self.kwin_takes(colors.user_look({"saturation": saturation})), saturation)
        warm, cold = colors.user_look({"warmth": 100}), colors.user_look({"warmth": -100})
        self.assertLess(warm.channel(2, 1), warm.channel(0, 1))
        self.assertLess(cold.channel(0, 1), cold.channel(2, 1))

    def test_pick(self):
        names = ["ConfigInstaller.xml", f"M_10DE_{PANEL}.icm", f"M_1002_{PANEL}.icm", "M_1002_FFFF0000.icm"]
        self.assertEqual(colors.pick_profile(names, PANEL, "1002"), f"M_1002_{PANEL}.icm")
        self.assertEqual(colors.pick_profile(names, PANEL, "8086"), f"M_10DE_{PANEL}.icm")
        self.assertIsNone(colors.pick_profile(names, "12345678", "1002"))


class Kwin(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.state = {"path": "none", "source": "sRGB", "hdr": "incapable"}
        self.calls = []

        def run(*cmd, **_):
            if cmd[1:] == ("-o",):
                return True, OUTPUT.format(**self.state)
            self.calls.append(cmd)
            for arg in cmd[1:]:
                key, value = arg.split(".", 3)[2:]
                self.state["path" if key == "iccprofile" else "source"] = value or "none"
            return True, ""
        for name, value in (("run", run), ("COLOR_DIR", self.dir), ("_kscreen_panel", lambda: ("eDP-1", None, []))):
            patch = mock.patch.object(colors, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_own_profile_comes_back(self):
        self.state.update(path="/home/me/my.panel.icc", source="ICC")
        self.assertEqual(colors.color_mode(), "default")
        ok, _, before = colors.set_color_mode("vivid")
        self.assertTrue(ok)
        self.assertEqual(colors.color_mode(), "vivid")
        ok, _, before = colors.set_color_mode("eyecare", before)
        self.assertEqual(before, {"path": "/home/me/my.panel.icc", "source": "ICC"})
        ok, _, before = colors.set_color_mode("default", before)
        self.assertEqual((ok, before), (True, None))
        self.assertEqual((self.state["path"], self.state["source"]), ("/home/me/my.panel.icc", "ICC"))

    def test_user_profile_replaces_its_old_file(self):
        for saturation in (120, 150):
            ok, _, _ = colors.set_color_mode("user1", None, colors.user_look({"saturation": saturation}))
            self.assertTrue(ok)
            self.assertEqual(colors.color_mode(), "user1")
        colors.set_color_mode("user10", None, colors.user_look({}))
        self.assertEqual(sorted(n.partition("-")[0] for n in os.listdir(self.dir)), ["user1", "user10"])
        self.assertIn(os.path.basename(self.state["path"]), os.listdir(self.dir))

    def test_file_of_an_older_version_is_not_the_users(self):
        self.state.update(path=os.path.join(self.dir, "warm-1.icm"), source="ICC")
        old = {"path": "", "source": "sRGB"}
        self.assertEqual(colors.set_color_mode("vivid", old), (True, "", old))

    def test_hdr_is_left_alone(self):
        self.state["hdr"] = "enabled"
        self.assertEqual(colors.set_color_mode("vivid")[:2], (False, "hdr"))
        self.assertEqual(self.calls, [])

    def accurate(self, files, md5=None):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as z:
            for name, data in files.items():
                z.writestr(name, data)
        data = buffer.getvalue()
        name = f"1-ABC-{md5 or hashlib.md5(data).hexdigest()}.zip"
        with mock.patch.object(colors, "asus_profile_zip", return_value=name), \
                mock.patch.object(colors, "panel_ids", return_value=(PANEL, "1002")), \
                mock.patch.object(colors.urllib.request, "urlopen", return_value=io.BytesIO(data)):
            return colors.set_color_mode("accurate")

    def test_accurate(self):
        self.assertTrue(self.accurate({f"M_1002_{PANEL}.icm": colors.make_profile("x", colors.Look())})[0])
        self.assertEqual(colors.color_mode(), "accurate")

    def test_accurate_refuses(self):
        good = {f"M_1002_{PANEL}.icm": colors.make_profile("x", colors.Look())}
        self.assertEqual(self.accurate(good, md5="0" * 32)[1], "damaged")
        self.assertEqual(self.accurate({"M_1002_FFFF0000.icm": colors.make_profile("x", colors.Look())})[1], "none")
        self.assertEqual((self.calls, os.listdir(self.dir)), ([], []))


if __name__ == "__main__":
    unittest.main()
