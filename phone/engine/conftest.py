"""Lets the PC service's own tests run inside a test app on a phone's system, where the service is not
installed. Prints one line for each kind of failure at the end, because the log is all that comes back."""

import os
import sys
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
# What is on this computer by itself, such as soundfile's own library, must not hide what a phone lacks.
for folder in ("shim", "src", "tests"):
    sys.path.insert(0, str(HERE / folder))
os.environ.setdefault("HOME", tempfile.gettempdir())

failed: Counter[tuple[str, str]] = Counter()


def pytest_report_header():
    import sqlite3

    return f"python {sys.version.split()[0]} {sys.platform} sqlite {sqlite3.sqlite_version}"


def pytest_runtest_logreport(report):
    if report.failed:
        crash = getattr(report.longrepr, "reprcrash", None)
        why = (crash.message if crash else str(report.longrepr))[:160]
        failed[(report.nodeid.split("[")[0], why.replace("\n", " "))] += 1


def pytest_collectreport(report):
    if report.failed:
        failed[(report.nodeid, str(report.longrepr)[-300:].replace("\n", " "))] += 1


def pytest_terminal_summary(terminalreporter):
    for (where, why), count in sorted(failed.items()):
        terminalreporter.write_line(f"FAILED {count}x {where}: {why}")
