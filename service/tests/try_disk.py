"""Temporary: how long making a test database takes, per disk and with one or four at a time."""
import os
import sqlite3
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from meetingnotes.db.connection import connect

real = sqlite3.connect


def no_flush(*args, **kwargs):
    conn = real(*args, **kwargs)
    conn.execute("PRAGMA synchronous = OFF")
    return conn


def make(job):
    folder, quick = job
    sqlite3.connect = no_flush if quick else real
    with tempfile.TemporaryDirectory(dir=folder) as d:
        start = time.perf_counter()
        for n in range(20):
            connect(Path(d) / f"{n}.db").close()
        return (time.perf_counter() - start) / 20


if __name__ == "__main__":
    print("cores", os.cpu_count(), "temp", tempfile.gettempdir())
    folders = [tempfile.gettempdir()] + (["D:/"] if Path("D:/").exists() else [])
    for folder in folders:
        for quick in (False, True):
            for workers in (1, 4):
                with ProcessPoolExecutor(workers) as pool:
                    times = list(pool.map(make, [(folder, quick)] * workers))
                print(folder, "no flush" if quick else "as now", workers, "at a time:",
                      f"{1000 * sum(times) / len(times):.0f} ms a database")
    sys.stdout.flush()
