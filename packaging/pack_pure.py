"""Moves pure-Python packages of the runtime into one zip that Python imports from.

The installer writes every file one by one, and the Claude library alone is thousands of small
files. Only packages listed here are packed: each was checked to hold nothing but Python code and to
look up no files beside itself. Their .dist-info folders stay on disk for importlib.metadata.

Usage: python -I -B pack_pure.py <runtime folder> <package> [<package> ...]
"""

import py_compile
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ZIP_NAME = "pure-packages.zip"


def main(runtime: Path, packages: list[str]) -> int:
    windows = sys.platform == "win32"
    site = runtime / ("Lib" if windows else "lib/python3.14") / "site-packages"
    archive = site / ZIP_NAME
    scratch = runtime.parent / "pure-pyc"
    if scratch.exists():
        shutil.rmtree(scratch)
    count = 0
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in packages:
            root = site / name
            if not root.is_dir():
                print(f"not in the runtime: {name}")
                return 1
            for path in sorted(root.rglob("*")):
                if "__pycache__" in path.parts:
                    continue
                if path.is_dir():
                    # zipimport finds a folder without __init__.py (a namespace package) only by its entry.
                    zf.writestr(path.relative_to(site).as_posix() + "/", b"")
                    continue
                rel = path.relative_to(site).as_posix()
                zf.write(path, rel)
                count += 1
                if path.suffix == ".py":
                    # zipimport reads a .pyc beside its .py, not one in __pycache__.
                    pyc = scratch / (rel + "c")
                    pyc.parent.mkdir(parents=True, exist_ok=True)
                    py_compile.compile(
                        str(path),
                        str(pyc),
                        dfile=rel,
                        doraise=True,
                        invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH,
                    )
                    zf.write(pyc, rel + "c")
                    count += 1
    for name in packages:
        shutil.rmtree(site / name)
    shutil.rmtree(scratch)
    # A .pth line is a path relative to site-packages, added to sys.path when Python starts.
    (site / "pure-packages.pth").write_text(ZIP_NAME + "\n", encoding="ascii")
    size = archive.stat().st_size // 1024
    print(f"{len(packages)} packages, {count} files packed into {archive.name} ({size} KB)")
    # A fresh interpreter, as the app starts it, must import every package and all its modules from the zip.
    check = (
        "import importlib, pkgutil, sys\n"
        "for name in sys.argv[1:]:\n"
        "    package = importlib.import_module(name)\n"
        "    assert '.zip' in package.__file__, f'{name} not imported from the zip'\n"
        "    for module in pkgutil.walk_packages(package.__path__, name + '.'):\n"
        "        try:\n"
        "            importlib.import_module(module.name)\n"
        "        except ImportError as exc:\n"
        "            # Optional extras the app does not install, such as boto3, are fine to miss.\n"
        "            if (exc.name or '').split('.')[0] in sys.argv[1:]:\n"
        "                raise\n"
    )
    python = runtime / ("python.exe" if windows else "bin/python3")
    result = subprocess.run([str(python), "-I", "-B", "-c", check, *packages], check=False)
    if result.returncode != 0:
        print("the packed packages do not import")
        return 1
    print("    every packed module imports from the zip")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), sys.argv[2:]))
