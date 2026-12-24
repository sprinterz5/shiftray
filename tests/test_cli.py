"""Terminal commands: what is understood, what the running app does, and the socket between them."""
import json
import os
import socket
import tempfile
import threading
import types
import unittest

from shiftray import cli


class Slider:
    min, value = 40, 80

    def set_value(self, v, emit=False):
        self.value = round(v / 5) * 5


def window(**over):
    done = []
    win = types.SimpleNamespace(
        cfg={"custom_modes": [{"id": "m1", "name": "Night 30W"}]}, last_profile="balanced", last_ac=True,
        gpu_current="Hybrid", gpu_busy=False, mode_busy=False, slider=Slider(), done=done,
        gpu_buttons={"Integrated": 1, "Hybrid": 1, "AsusMuxDgpu": 1},
        on_profile=lambda k: done.append(("mode", k)), on_gpu=lambda k: done.append(("gpu", k)),
        on_optimized=lambda: done.append(("gpu", "auto")), on_limit=lambda v: done.append(("limit", v)))
    win.__dict__.update(over)
    return win


def do(win, *args):
    answer, todo = cli.handle(win, cli.parse(list(args)))
    for step in todo:
        step()
    return answer


class Parse(unittest.TestCase):
    def test_app_options_still_start_the_app(self):
        for args in ([], ["--minimized"], ["--debug"], ["--kbd-idle", "off"]):
            self.assertIsNone(cli.parse(args))

    def test_values(self):
        self.assertEqual(cli.parse(["--mode", "turbo", "--limit=80%"]), {"mode": "turbo", "limit": 80})
        self.assertEqual(cli.parse(["--status"]), {"status": True})

    def test_wrong_ones(self):
        for args in (["--mode"], ["--mode", "--status"], ["--gpu", "fast"], ["--limit", "x"], ["--limit", "0"],
                     ["--limit", "101"], ["--status", "--nope"], ["--status=1"]):
            with self.assertRaises(cli.Usage, msg=args):
                cli.parse(args)


class Handle(unittest.TestCase):
    def test_modes(self):
        win = window()
        for name in ("Turbo", "silent", "night 30w"):
            self.assertEqual(do(win, "--mode", name), {})
        self.assertEqual(win.done, [("mode", "performance"), ("mode", "quiet"), ("mode", "m1")])

    def test_nothing_changes_when_one_part_is_wrong(self):
        for args in (("--mode", "nope", "--limit", "80"), ("--mode", "turbo", "--limit", "20")):
            win = window()
            self.assertIn("error", do(win, *args))
            self.assertEqual(win.done, [])

    def test_gpu(self):
        win = window()
        do(win, "--gpu", "eco")
        do(win, "--gpu", "optimized")
        self.assertEqual(win.done, [("gpu", "Integrated"), ("gpu", "auto")])
        self.assertIn("error", do(window(gpu_buttons={}), "--gpu", "eco"))
        self.assertIn("error", do(window(gpu_buttons={"Hybrid": 1}), "--gpu", "ultimate"))
        self.assertIn("error", do(window(gpu_busy=True), "--gpu", "eco"))

    def test_limit_and_status(self):
        win = window()
        do(win, "--limit", "82")
        self.assertEqual(win.done, [("limit", 80)])
        self.assertEqual(do(win, "--status")["text"], "mode: Balanced\ngpu: Standard\nlimit: 80%\npower: charger")
        win.cfg.update(active_mode="m1", gpu_auto=True)
        self.assertIn("mode: Night 30W\ngpu: Standard (Optimized)", do(win, "--status")["text"])


class Socket(unittest.TestCase):
    def serve(self, reply):
        path = os.path.join(tempfile.mkdtemp(), "s")
        server = socket.socket(socket.AF_UNIX)
        self.addCleanup(server.close)
        server.bind(path)
        server.listen()

        def job():
            conn, _ = server.accept()
            self.got = conn.recv(4096)
            conn.sendall(reply)
            conn.close()
        threading.Thread(target=job, daemon=True).start()
        return path

    def test_round_trip(self):
        path = self.serve(b'{"text": "ok"}\n')
        self.assertEqual(cli.send({"mode": "turbo"}, path), {"text": "ok"})
        self.assertEqual(json.loads(self.got), {"mode": "turbo"})

    def test_an_older_app_says_nothing(self):
        with self.assertRaises(ValueError):
            cli.send({"status": True}, self.serve(b""))

    def test_not_running(self):
        with self.assertRaises(ConnectionError):
            cli.send({"status": True}, os.path.join(tempfile.mkdtemp(), "none"))
