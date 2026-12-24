"""NVIDIA clock offsets (G-Helper's "Core / Memory Clock Offset").

The driver takes them from root only, so a tiny root program does it (assets/gpu-clocks, fixed
limits), and a polkit rule lets this user run it without a password while logged in at the laptop.
The offsets live in the driver: a reboot clears them.
"""
import json
import os

from .common import run, _read

HELPER = "/usr/local/libexec/shiftray-gpu-clocks"
CLOCKS_RULE = "/etc/polkit-1/rules.d/49-shiftray-gpu-clocks.rules"
SOURCE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets", "gpu-clocks")
CORE_RANGE, MEMORY_RANGE = (-250, 250), (-500, 500)  # MHz, G-Helper's; the root program has them too
BOOT_ID = "/proc/sys/kernel/random/boot_id"


def clocks_possible():
    """An NVIDIA driver that knows clock offsets (555+). Read from /proc: does not wake the GPU."""
    try:
        with open("/proc/driver/nvidia/version") as f:
            words = f.readline().split()
    except OSError:
        return False
    version = next((w for w in words if w[:3].isdigit() and "." in w), "0")
    return int(version.split(".")[0]) >= 555


def clocks_allowed():
    """The root program is installed, and is this version of it."""
    mine, theirs = _read(SOURCE), _read(HELPER)
    return bool(mine) and mine == theirs and os.access(HELPER, os.X_OK)


def clocks_access_script():
    """Root lines: the program, and the rule for the logged-in user."""
    with open(SOURCE) as f:
        source = f.read()
    return ("u=$(id -nu \"${PKEXEC_UID:-0}\") && install -d -m 755 /usr/local/libexec && "
            "[ -d /etc/polkit-1/rules.d ] || exit 1\n"
            f"cat > {CLOCKS_RULE} <<SHIFTRAY_RULE || exit 1\n"
            "// Shiftray: NVIDIA clock offsets without a password, for one user at the laptop itself\n"
            "polkit.addRule(function(action, subject) {\n"
            '    if (action.id == "org.freedesktop.policykit.exec" &&\n'
            f'        action.lookup("program") == "{HELPER}" &&\n'
            '        subject.user == "$u" && subject.active && subject.local) {\n'
            "        return polkit.Result.YES;\n"
            "    }\n"
            "});\n"
            "SHIFTRAY_RULE\n"
            f"chmod 644 {CLOCKS_RULE} || exit 1\n"
            f"cat > {HELPER}.new <<'SHIFTRAY_HELPER' || exit 1\n{source.rstrip()}\nSHIFTRAY_HELPER\n"
            f"chmod 755 {HELPER}.new && mv -f {HELPER}.new {HELPER} || exit 1\n")


CLOCKS_UNDO = (f"{{ [ ! -x {HELPER} ] || timeout 10 {HELPER} 0 0 || true; }} && "
               f"rm -f {HELPER} {CLOCKS_RULE}")


def set_clocks(core, memory):
    """In MHz. The driver counts memory in transfer rate, twice the clock."""
    return run("pkexec", HELPER, str(int(core)), str(int(memory) * 2), timeout=20)


# -- did the last session with offsets end well? ------------------------------------------------
def mark_clocks(path, quit_well=False):
    """On disk before the offsets are set: a hang right after must leave it behind."""
    data = {"boot": _read(BOOT_ID), "session": os.environ.get("XDG_SESSION_ID"), "quit": quit_well}
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(data, f)
            f.flush()
            os.fsync(f.fileno())
    except OSError:
        return False
    return True


def boot_ended_well(boot):
    """The journal of a boot that shut down ends with "Journal stopped"; one that hung does not."""
    ok, out = run("journalctl", "-b", boot.replace("-", ""), "-o", "cat", "-n", "1", "--no-pager", timeout=10)
    return ok and out.strip().endswith("Journal stopped")


def clocks_history(path):
    """What the mark says: None (nothing was set), "crash", or "kept" / "gone": the last run ended
    well and its offsets are still in the driver (same boot) or not."""
    raw = _read(path)
    if raw is None:
        return None
    try:
        data = json.loads(raw)
        boot, session, quit_well = data["boot"], data["session"], data["quit"]
    except (ValueError, KeyError, TypeError):
        return "crash"  # half-written: the laptop died while writing it
    if boot != _read(BOOT_ID):
        return "gone" if quit_well or boot_ended_well(boot or "-") else "crash"
    # the app died while the desktop went on; a logout just ends it
    return "crash" if not quit_well and session == os.environ.get("XDG_SESSION_ID") else "kept"
