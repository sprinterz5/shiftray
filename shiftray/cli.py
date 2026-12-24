"""Commands for the terminal, scripts and shortcuts: shiftray --mode turbo, --gpu eco, --limit 80, --status.

The running app does the work, each command through the same path as its button, so the window, the
tray and the remembered mode stay right. They go over the socket that keeps the app single-instance:
one JSON line there, one back. This side needs no Qt, so a command is quick.
"""
import json
import os
import socket
import sys
import tempfile

APP = __package__
COMMANDS = ("--mode", "--gpu", "--limit", "--status", "--help", "-h", "--version")
MODES = {"silent": "quiet", "quiet": "quiet", "balanced": "balanced", "turbo": "performance",
         "performance": "performance"}
MODE_NAMES = {"quiet": "Silent", "balanced": "Balanced", "performance": "Turbo"}
GPUS = {"eco": "Integrated", "standard": "Hybrid", "ultimate": "AsusMuxDgpu", "optimized": "auto"}
GPU_NAMES = {v: k.capitalize() for k, v in GPUS.items()}

HELP = """Usage: shiftray [option]

Without options: opens the window (or brings the running one up).

  --mode NAME      silent, balanced, turbo, or the name of a custom mode
  --gpu NAME       eco, standard, optimized or ultimate
  --limit PERCENT  battery charge limit, in the steps of the slider
  --status         the current mode, GPU mode, charge limit and power source
  --minimized      start in the tray
  --debug          verbose log
  --version, --help

--mode, --gpu, --limit and --status need Shiftray running. What needs a decision (a reboot for
Ultimate, programs to close for Eco) is asked in its window.
Exit code: 0 done or handed to the app, 1 refused or not running, 2 wrong option."""


class Usage(Exception):
    pass


def parse(args):
    """The request in the arguments, or None when they are not commands (the app starts then)."""
    if not any(a.split("=", 1)[0] in COMMANDS for a in args):
        return None
    request, rest = {}, list(args)
    while rest:
        name, eq, value = rest.pop(0).partition("=")
        if name in ("--help", "-h", "--version", "--status"):
            if eq:
                raise Usage(f"{name} takes no value")
            request[name.strip("-")] = True
        elif name in ("--mode", "--gpu", "--limit"):
            if not eq:
                if not rest or rest[0].startswith("--"):
                    raise Usage(f"{name} needs a value")
                value = rest.pop(0)
            request[name[2:]] = value.strip()
        else:
            raise Usage(f"unknown option: {name}")
    if "gpu" in request and request["gpu"].lower() not in GPUS:
        raise Usage(f"unknown GPU mode: {request['gpu']} ({', '.join(GPUS)})")
    if "limit" in request:
        try:
            request["limit"] = int(request["limit"].rstrip("%"))
        except ValueError:
            raise Usage("--limit needs a number") from None
        if not 0 < request["limit"] <= 100:
            raise Usage("--limit needs a number up to 100")
    return request


def send(request, path=None, timeout=5):
    """The running app's answer; ConnectionError when none runs, ValueError when it knows no commands."""
    path = path or os.path.join(tempfile.gettempdir(), f"{APP}-{os.getuid()}")
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(timeout)
        try:
            s.connect(path)
        except OSError as e:
            raise ConnectionError(str(e)) from None
        s.sendall(json.dumps(request).encode() + b"\n")
        data = b""
        while not data.endswith(b"\n"):
            part = s.recv(4096)
            if not part:
                break
            data += part
    return json.loads(data)


def run(args):
    """Exit code of a command, or None when the app itself should start."""
    try:
        request = parse(args)
    except Usage as e:
        print(f"shiftray: {e}\nTry: shiftray --help", file=sys.stderr)
        return 2
    if request is None:
        return None
    if "help" in request or "h" in request:
        print(HELP)
        return 0
    if "version" in request:
        from .config import VERSION
        print(f"Shiftray {VERSION}")
        return 0
    try:
        answer = send(request)
    except ConnectionError:
        print("shiftray: Shiftray is not running", file=sys.stderr)
        return 1
    except (OSError, ValueError):
        print("shiftray: no answer from the running Shiftray; after an update, quit it and start it again",
              file=sys.stderr)
        return 1
    if answer.get("text"):
        print(answer["text"])
    if answer.get("error"):
        print(f"shiftray: {answer['error']}", file=sys.stderr)
        return 1
    return 0


# -- the running app's side ---------------------------------------------------------------------
def find_mode(cfg, name):
    """The key on_profile takes: a base mode, or a custom mode's id by its name."""
    low = name.lower()
    custom = next((m["id"] for m in cfg.get("custom_modes", []) if m["name"].lower() == low), None)
    return custom or MODES.get(low)


def status(win):
    custom = next((m["name"] for m in win.cfg.get("custom_modes", []) if m["id"] == win.cfg.get("active_mode")), None)
    lines = [f"mode: {custom or MODE_NAMES.get(win.last_profile, 'unknown')}"]
    if win.gpu_buttons:
        gpu = GPU_NAMES.get(win.gpu_current, "unknown")
        lines.append(f"gpu: {gpu}" + (" (Optimized)" if win.cfg.get("gpu_auto") else ""))
    lines += [f"limit: {win.slider.value}%", f"power: {'charger' if win.last_ac else 'battery'}"]
    return "\n".join(lines)


def handle(win, request):
    """(answer, what to do after it is sent). Everything is checked before anything is changed."""
    todo = []
    if "mode" in request:
        key = find_mode(win.cfg, str(request["mode"]))
        if not key:
            names = ["silent", "balanced", "turbo"] + [m["name"] for m in win.cfg.get("custom_modes", [])]
            return {"error": f"unknown mode: {request['mode']} ({', '.join(names)})"}, []
        if win.mode_busy:
            return {"error": "the mode is being changed already"}, []
        todo.append(lambda: win.on_profile(key))
    if "gpu" in request:
        gpu = GPUS.get(str(request["gpu"]).lower())
        if not win.gpu_buttons:
            return {"error": "no GPU modes on this laptop"}, []
        if gpu != "auto" and gpu not in win.gpu_buttons:
            return {"error": f"this laptop has no {request['gpu']} GPU mode"}, []
        if win.gpu_busy:
            return {"error": "the GPU mode is being changed already"}, []
        todo.append(win.on_optimized if gpu == "auto" else lambda: win.on_gpu(gpu))
    if "limit" in request:
        percent = int(request["limit"])
        if percent < win.slider.min:
            return {"error": f"the charge limit starts at {win.slider.min}%"}, []

        def limit():
            win.slider.set_value(percent, emit=True)  # snaps to what the slider allows
            win.on_limit(win.slider.value)
        todo.append(limit)
    return {"text": status(win)} if request.get("status") else {}, todo
