"""Stands in for maturin inside cibuildwheel's iPhone environment. There, pip picks the maturin that is made
for the iPhone, which can't run on the Mac that builds. This starts the Mac's own, with the environment's
Python, which answers as an iPhone would."""

import subprocess
import sys
from pathlib import Path

TARGET = "aarch64-apple-ios-sim"


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    command = ["maturin", "build", "--release", "--target", TARGET, "--interpreter", sys.executable]
    subprocess.run([*command, "--out", wheel_directory], check=True)
    (wheel,) = Path(wheel_directory).glob("*.whl")
    return wheel.name
