"""Puts llama.cpp's server into the bundled runtime: the program that runs the summary model on this PC.

Run with the bundled interpreter, after the Visual C++ runtime is in place:
    runtime/python.exe -I -B llama.py <llama-bNNNN-bin-….zip> <runtime folder>    (.tar.gz and bin/python3 on Linux)

The archive holds many programs; only the server and the libraries it loads are taken. The build has checked
the archive's SHA-256.
"""

import re
import shutil
import sys
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

WINDOWS = sys.platform == "win32"
# The processor's part comes in one library for each kind of processor. It picks one when it starts.
PROCESSORS = ("x64", "sse42", "sandybridge", "ivybridge", "piledriver", "haswell", "alderlake", "skylakex", "cannonlake",
              "cascadelake", "cooperlake", "icelake", "zen4", "sapphirerapids")
WINDOWS_FILES = (
    "llama-server.exe", "llama-server-impl.dll", "llama-common.dll", "llama.dll", "mtmd.dll", "ggml.dll", "ggml-base.dll",
    "libomp.dll", "ggml-vulkan.dll", *(f"ggml-cpu-{p}.dll" for p in PROCESSORS),
)
LINUX_FILES = (
    "llama-server", "libllama-server-impl.so", "libllama-common.so.1", "libllama.so.1", "libmtmd.so.1", "libggml.so.1",
    "libggml-base.so.1", "libggml-vulkan.so", *(f"libggml-cpu-{p}.so" for p in PROCESSORS),
)
PROGRAM = "llama-server.exe" if WINDOWS else "llama-server"
# A clean Windows lacks these, and a program looks for them beside itself.
VISUAL_CPP = ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll")


def from_zip(archive: Path, folder: Path) -> None:
    with zipfile.ZipFile(archive) as files:
        for name in WINDOWS_FILES:
            with files.open(name) as source, (folder / name).open("wb") as out:
                shutil.copyfileobj(source, out)


def from_tar(archive: Path, folder: Path) -> None:
    with tarfile.open(archive, "r:gz") as files:
        members = {PurePosixPath(m.name).name: m for m in files.getmembers() if not m.isdir()}
        for name in LINUX_FILES:
            # extractfile follows a link such as libllama.so.1 to the file itself.
            with files.extractfile(members[name]) as source, (folder / name).open("wb") as out:
                shutil.copyfileobj(source, out)
    (folder / PROGRAM).chmod(0o755)


def main(archive: Path, runtime: Path) -> int:
    version = re.match(r"llama-(b\d+)-", archive.name)
    if not version:
        print(f"no version in the name {archive.name}", file=sys.stderr)
        return 1
    # Where meetingnotes/engines/local.py looks.
    folder = runtime / "llama"
    folder.mkdir()
    try:
        (from_zip if WINDOWS else from_tar)(archive, folder)
    except KeyError as exc:
        print(f"not in the archive: {exc}", file=sys.stderr)
        return 1
    if WINDOWS:
        for name in VISUAL_CPP:
            shutil.copy2(runtime / name, folder)
    # For the notices.
    (folder / "version.txt").write_text(f"{version[1]}\n", encoding="ascii")
    size = sum(p.stat().st_size for p in folder.iterdir())
    print(f"    llama.cpp {version[1]}: {len(list(folder.iterdir()))} files, {size / 2**20:.0f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
