"""Runs the PC service's own tests where this runs: inside a test app on a phone's system.
Prints one line for each kind of failure, because the log is all that comes back."""

import os
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    # What is on this computer by itself, such as soundfile's own library, must not hide what a phone lacks.
    for folder in ("shim", "src", "tests"):
        sys.path.insert(0, str(HERE / folder))
    os.environ.setdefault("HOME", tempfile.gettempdir())
    import sqlite3

    print("python", sys.version.split()[0], sys.platform, "sqlite", sqlite3.sqlite_version, flush=True)
    import pytest

    class Report:
        failed: Counter = Counter()

        def pytest_runtest_logreport(self, report):
            if report.failed:
                where = report.nodeid.split("[")[0]
                crash = getattr(report.longrepr, "reprcrash", None)
                self.failed[
                    (where, (crash.message if crash else str(report.longrepr))[:160].replace("\n", " "))
                ] += 1

        def pytest_collectreport(self, report):
            if report.failed:
                self.failed[(report.nodeid, str(report.longrepr)[-300:].replace("\n", " "))] += 1

    report, start = Report(), time.monotonic()
    options = ["-q", "--continue-on-collection-errors", "--no-header", "--tb=no", "-p", "no:cacheprovider"]
    code = pytest.main([*options, *(sys.argv[1:] or [str(HERE / "tests")])], [report])
    print(f"took {time.monotonic() - start:.0f} s")
    for (where, why), count in sorted(report.failed.items()):
        print(f"FAILED {count}x {where}: {why}")
    return int(code)


if __name__ == "__main__":
    sys.exit(main())
