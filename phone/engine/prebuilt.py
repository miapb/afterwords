"""Stands in for maturin inside cibuildwheel's iPhone environment. There, pip picks the maturin that is made
for the iPhone, which can't run on the Mac that builds. So the package is built before, and only handed over
here."""

import shutil
from pathlib import Path


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    (wheel,) = (Path(__file__).parent / "prebuilt").glob("*.whl")
    shutil.copy(wheel, wheel_directory)
    return wheel.name
