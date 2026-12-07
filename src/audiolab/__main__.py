import sys
from pathlib import Path


def _argument_value(prefix: str) -> Path | None:
    for argument in sys.argv:
        if argument.startswith(prefix + "="):
            value = argument.split("=", 1)[1].strip()
            if value:
                return Path(value)
    return None


def _has_flag(name: str) -> bool:
    return name in sys.argv or any(a.startswith(name + "=") for a in sys.argv)


if __name__ == "__main__":
    if _has_flag("--self-check"):
        from audiolab.services.self_check import write_self_check

        report = write_self_check(_argument_value("--self-check"))
        try:
            print(report)
        except (AttributeError, OSError):
            pass
    elif _has_flag("--measure"):
        from audiolab.services.headless_measure import (
            default_measure_report_path,
            run_measurement,
        )

        report = run_measurement(_argument_value("--measure") or default_measure_report_path())
        try:
            print(report)
        except (AttributeError, OSError):
            pass
    else:
        from audiolab.ui.main_window import main

        main()
