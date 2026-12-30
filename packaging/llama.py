"""Puts the program for the summary model on this PC, llama.cpp, into the runtime folder.

    runtime/python.exe -I -B llama.py <source.tar.gz> <release archive> <build folder> <runtime folder>

The server is built from the source, because the one in the release holds a web page with a logo that may not be used
commercially, and AfterWords has no use for it. The parts for each kind of processor and for the graphics chip come
from the release of the same version: they need compilers of their own, and hold nothing of the page. Needs CMake.
"""

import os
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

WINDOWS = sys.platform == "win32"
# It picks one when it starts.
PROCESSORS = ("x64", "sse42", "sandybridge", "ivybridge", "piledriver", "haswell", "alderlake", "skylakex", "cannonlake",
              "cascadelake", "cooperlake", "icelake", "zen4", "sapphirerapids")
if WINDOWS:
    BUILT = ("llama-server.exe", "llama-server-impl.dll", "llama-common.dll", "llama.dll", "mtmd.dll", "ggml.dll",
             "ggml-base.dll")
    RELEASED = ("libomp.dll", "ggml-vulkan.dll", *(f"ggml-cpu-{p}.dll" for p in PROCESSORS))
else:
    BUILT = ("llama-server", "libllama-server-impl.so", "libllama-common.so.1", "libllama.so.1", "libmtmd.so.1",
             "libggml.so.1", "libggml-base.so.1")
    RELEASED = ("libggml-vulkan.so", *(f"libggml-cpu-{p}.so" for p in PROCESSORS))
# A clean Windows lacks these, and a program looks for them beside itself.
VISUAL_CPP = ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll")
OPTIONS = (
    "-DCMAKE_BUILD_TYPE=Release", "-DBUILD_SHARED_LIBS=ON", "-DLLAMA_BUILD_IS_DEV=OFF",
    # The page: neither built nor downloaded.
    "-DLLAMA_BUILD_UI=OFF", "-DLLAMA_USE_PREBUILT_UI=OFF",
    # It listens on this PC only and downloads nothing.
    "-DLLAMA_OPENSSL=OFF",
    "-DLLAMA_BUILD_TESTS=OFF", "-DLLAMA_BUILD_EXAMPLES=OFF", "-DLLAMA_BUILD_APP=OFF",
    # The processor's part is in the release.
    "-DGGML_BACKEND_DL=ON", "-DGGML_NATIVE=OFF", "-DGGML_CPU=OFF",
    # Only for making models. With it, the Windows build needs one more Visual C++ file.
    "-DGGML_OPENMP=OFF",
    "-DCMAKE_INSTALL_RPATH=$ORIGIN", "-DCMAKE_BUILD_WITH_INSTALL_RPATH=ON",
)
# A name of a file of the page, which is in the program when the page is.
PAGE = b"_app/immutable"


def cmake(*args: str | Path, env: dict[str, str] | None = None) -> None:
    """Quiet, unless it fails."""
    ran = subprocess.run(
        ["cmake", *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", env=env,
        check=False,
    )
    if ran.returncode:
        sys.exit(f"{ran.stdout[-20_000:]}\ncmake ended with {ran.returncode}")


def build(source: Path, version: str, folder: Path) -> Path:
    """The folder with the programs. A second build uses what the first one made."""
    unpacked = folder / f"llama.cpp-{version}"
    if not unpacked.is_dir():
        shutil.rmtree(folder / "part", ignore_errors=True)
        with tarfile.open(source, "r:gz") as files:
            files.extractall(folder / "part", filter="data")
        (folder / "part" / unpacked.name).rename(unpacked)
    made = folder / f"build-{version}"
    # Without this, the files name the folder they were built in, which can hold somebody's user name.
    flag = f'/d1trimfile:"{unpacked}"' if WINDOWS else f'-ffile-prefix-map="{unpacked}"=llama.cpp'
    # Without a commit it would take the one of AfterWords.
    own = [f"-DLLAMA_BUILD_NUMBER={version[1:]}", f"-DLLAMA_BUILD_COMMIT={version}", *(["-A", "x64"] if WINDOWS else [])]
    cmake("-S", unpacked, "-B", made, *OPTIONS, *own, env={**os.environ, "CFLAGS": flag, "CXXFLAGS": flag})
    cmake("--build", made, "--config", "Release", "--target", "llama-server", "--parallel", str(os.cpu_count()))
    return made / "bin" / "Release" if WINDOWS else made / "bin"


def unpack(archive: Path, folder: Path) -> None:
    if WINDOWS:
        with zipfile.ZipFile(archive) as files:
            for name in RELEASED:
                (folder / name).write_bytes(files.read(name))
        return
    with tarfile.open(archive, "r:gz") as files:
        members = {PurePosixPath(m.name).name: m for m in files.getmembers() if m.isfile()}
        for name in RELEASED:
            (folder / name).write_bytes(files.extractfile(members[name]).read())


def main(source: Path, archive: Path, work: Path, runtime: Path) -> int:
    version = re.match(r"llama-(b\d+)-", archive.name)
    if not version or version[1] not in source.name:
        print(f"not the same version: {source.name} and {archive.name}", file=sys.stderr)
        return 1
    work.mkdir(parents=True, exist_ok=True)
    made = build(source, version[1], work)
    # Where meetingnotes/engines/local.py looks.
    folder = runtime / "llama"
    folder.mkdir()
    for name in BUILT:
        # A link such as libllama.so.1 becomes the file itself.
        shutil.copy2(made / name, folder / name)
    try:
        unpack(archive, folder)
    except KeyError as exc:
        print(f"not in the archive: {exc}", file=sys.stderr)
        return 1
    if WINDOWS:
        for name in VISUAL_CPP:
            shutil.copy2(runtime / name, folder)
    for file in folder.iterdir():
        content = file.read_bytes()
        if PAGE in content:
            print(f"{file.name} holds the web page of llama.cpp", file=sys.stderr)
            return 1
        if file.name in BUILT and os.fsencode(work) in content:
            print(f"{file.name} holds the name of the build folder", file=sys.stderr)
            return 1
    # For the notices.
    (folder / "version.txt").write_text(f"{version[1]}\n", encoding="ascii")
    size = sum(p.stat().st_size for p in folder.iterdir())
    print(f"    llama.cpp {version[1]}: {len(list(folder.iterdir()))} files, {size / 2**20:.0f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main(*(Path(arg) for arg in sys.argv[1:5])))
