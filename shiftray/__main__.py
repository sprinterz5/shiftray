import sys

from . import cli

CODE = cli.run(sys.argv[1:])  # --mode turbo, --status...: answered by the running app
if CODE is not None:
    sys.exit(CODE)

from . import migrate  # noqa: E402

MIGRATED = migrate.run()  # before anything reads the settings

if "--kbd-idle" in sys.argv:  # run by swayidle; must not start the GUI
    from .backend import kbd_idle
    kbd_idle(sys.argv[sys.argv.index("--kbd-idle") + 1])
    sys.exit(0)

from .ui import main  # noqa: E402

main()
