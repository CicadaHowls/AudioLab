import sys
from pathlib import Path


def _self_check_target() -> Path | None:
    for argument in sys.argv:
        if argument.startswith("--self-check="):
            value = argument.split("=", 1)[1].strip()
            if value:
                return Path(value)
    return None


if __name__ == "__main__":
    if "--self-check" in sys.argv or any(a.startswith("--self-check=") for a in sys.argv):
        from audiolab.services.self_check import write_self_check

        report = write_self_check(_self_check_target())
        try:
            print(report)
        except (AttributeError, OSError):
            pass
    else:
        from audiolab.ui.main_window import main

        main()
