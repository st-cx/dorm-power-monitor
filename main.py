"""Desktop and headless entry points for the dorm electricity monitor."""
import sys


def main(argv=None):
    args = sys.argv if argv is None else argv
    if "--silent" in args:
        from app.service import run_silent
        return run_silent()
    from app.main import main as desktop_main
    return desktop_main(args)


if __name__ == "__main__":
    sys.exit(main())
