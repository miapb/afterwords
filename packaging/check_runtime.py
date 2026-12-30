"""Checks the bundled runtime: no left-out package, every library it imports found, and where the size goes.

    runtime/python.exe -I -B check_runtime.py <runtime folder>    (runtime/bin/python3 on Linux)

Exits 1 when a left-out package is in the tree or a binary imports a Visual C++ runtime DLL that is
neither bundled next to it nor next to python.exe (a clean Windows may not have it). On Linux it exits 1
when a binary needs a library that is neither in the tree nor on every desktop, or a newer glibc than
the oldest supported system has.
"""

import os
import re
import struct
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

FORBIDDEN = ("av", "ctranslate2", "faster_whisper", "torch", "torchaudio", "pyannote", "claude_agent_sdk")
FORBIDDEN_FILES = ("claude.exe", "claude")
# Tcl/Tk, which the build removes; the file names change with its version.
TCL_TK = re.compile(r"^(_tkinter\..*|(lib)?(tcl|tk)\d.*\.(dll|so)|libtommath\.dll)$", re.IGNORECASE)
# Installed by the Visual C++ Redistributable, not by Windows itself.
VC_REDIST = ("msvcp140", "vcruntime140", "concrt140", "vcomp140", "vccorlib140", "mfc140")
BINARY = {".dll", ".pyd", ".exe"}
# Part of glibc or the compiler runtime, which every Linux desktop has.
LINUX_SYSTEM = re.compile(r"^(ld-linux-x86-64|lib(c|m|mvec|dl|rt|pthread|util|gcc_s|stdc\+\+))\.so\.\d+$")
# Comes with the graphics driver. Without it OpenVINO leaves the GPU out and uses the processor.
LINUX_OPTIONAL = {"libOpenCL.so.1"}
# For llama.cpp alone. Vulkan comes with the graphics driver, and without it the processor does the work. Its
# parts for the processors need the OpenMP library of GCC, which nearly every desktop has.
LINUX_LLAMA = {"libvulkan.so.1", "libgomp.so.1"}
# Ubuntu 24.04, which the release is built on: the app does not start on anything older.
LINUX_NEWEST = {"GLIBC": (2, 39), "GLIBCXX": (3, 4, 33)}
WINDOWS = sys.platform == "win32"
SYSTEM32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"


def rva_to_offset(sections: list[tuple[int, int, int, int]], rva: int) -> int | None:
    for virtual_address, virtual_size, raw_pointer, raw_size in sections:
        if virtual_address <= rva < virtual_address + max(virtual_size, raw_size):
            return rva - virtual_address + raw_pointer
    return None


def read_cstring(data: bytes, offset: int) -> str:
    end = data.find(b"\0", offset)
    return data[offset:end].decode("ascii", "replace")


def imports(path: Path) -> set[str]:
    """Names of the DLLs a PE file imports, normal and delay-loaded."""
    data = path.read_bytes()
    if data[:2] != b"MZ":
        return set()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        return set()
    sections_count, optional_size = struct.unpack_from("<H12xH", data, pe + 6)
    optional = pe + 24
    magic = struct.unpack_from("<H", data, optional)[0]
    directories = optional + (112 if magic == 0x20B else 96)
    sections = []
    table = optional + optional_size
    for i in range(sections_count):
        vsize, vaddr, rsize, rptr = struct.unpack_from("<IIII", data, table + i * 40 + 8)
        sections.append((vaddr, vsize, rptr, rsize))
    names: set[str] = set()
    for index, size, name_at in ((1, 20, 12), (13, 32, 4)):
        rva = struct.unpack_from("<I", data, directories + index * 8)[0]
        offset = rva_to_offset(sections, rva) if rva else None
        while offset is not None and offset + size <= len(data):
            entry = data[offset:offset + size]
            if not any(entry):
                break
            name_rva = struct.unpack_from("<I", entry, name_at)[0]
            name_offset = rva_to_offset(sections, name_rva)
            if name_offset is not None:
                names.add(read_cstring(data, name_offset).lower())
            offset += size
    return names


def folder_sizes(root: Path) -> dict[Path, int]:
    sizes: dict[Path, int] = defaultdict(int)
    for path in root.rglob("*"):
        if path.is_file():
            sizes[path.relative_to(root).parts[0]] += path.stat().st_size
    return sizes


def check_windows(runtime: Path) -> bool:
    ok = True
    binaries = [p for p in runtime.rglob("*") if p.suffix.lower() in BINARY and p.is_file()]
    bundled = defaultdict(list)
    for p in binaries:
        bundled[p.name.lower()].append(p)
    needs_redist: dict[str, list[str]] = defaultdict(list)
    from_system: set[str] = set()
    unresolved: dict[str, list[str]] = defaultdict(list)
    for binary in binaries:
        for dll in imports(binary):
            if dll.startswith(("api-ms-win-", "ext-ms-")):
                continue
            where = binary.relative_to(runtime).as_posix()
            # llama-server is a program of its own, for which Windows does not look in python.exe's folder.
            beside = [binary.parent] if binary.parent == runtime / "llama" else [binary.parent, runtime]
            if any((folder / dll).is_file() for folder in beside):
                continue
            if dll.startswith(VC_REDIST) and "-" not in dll:
                # Found elsewhere in the tree only works if that copy happens to be loaded first.
                needs_redist[dll].append(where)
            elif dll in bundled:
                continue
            elif (SYSTEM32 / dll).is_file():
                from_system.add(dll)
            else:
                unresolved[dll].append(where)

    print(f"{len(binaries)} binaries scanned")
    print("Windows DLLs used: " + ", ".join(sorted(from_system)))
    for dll, users in sorted(needs_redist.items()):
        elsewhere = ", ".join(p.relative_to(runtime).as_posix() for p in bundled.get(dll, [])) or "nowhere"
        print(f"NOT BESIDE {dll} (Visual C++ runtime; in the tree: {elsewhere}), imported by {len(users)}: "
              + ", ".join(users[:6]))
        ok = False
    for dll, users in sorted(unresolved.items()):
        print(f"not found anywhere: {dll}, imported by {', '.join(users[:4])}")
    return ok

def check_linux(runtime: Path) -> bool:
    ok = True
    binaries = []
    for path in runtime.rglob("*"):
        if path.is_file() and not path.is_symlink():
            with path.open("rb") as f:
                if f.read(4) == b"\x7fELF":
                    binaries.append(path)
    bundled = {p.name for p in runtime.rglob("*.so*")}
    from_system: set[str] = set()
    missing: dict[str, list[str]] = defaultdict(list)
    newest = dict.fromkeys(LINUX_NEWEST, (0,))
    for binary in binaries:
        where = binary.relative_to(runtime).as_posix()
        # -W keeps long names whole.
        read = subprocess.run(
            ["readelf", "-W", "-d", "-V", str(binary)],
            capture_output=True, check=True, text=True, env={**os.environ, "LC_ALL": "C"},
        ).stdout
        for name in re.findall(r"\(NEEDED\)\s+Shared library: \[(.+?)\]", read):
            if name in bundled:
                continue
            if LINUX_SYSTEM.match(name) or name in LINUX_OPTIONAL or (
                binary.parent == runtime / "llama" and name in LINUX_LLAMA
            ):
                from_system.add(name)
            else:
                missing[name].append(where)
        for kind, number in re.findall(r"Name: (GLIBC|GLIBCXX)_([\d.]+)", read):
            version = tuple(int(n) for n in number.split("."))
            newest[kind] = max(newest[kind], version)
            if version > LINUX_NEWEST[kind]:
                print(f"TOO NEW {kind} {number}, needed by {where}")
                ok = False
    print(f"{len(binaries)} binaries scanned")
    print("System libraries used: " + ", ".join(sorted(from_system)))
    print("Newest needed: " + ", ".join(f"{k} {'.'.join(map(str, v))}" for k, v in newest.items()))
    for name, users in sorted(missing.items()):
        print(f"NOT BUNDLED {name}, needed by {len(users)}: " + ", ".join(users[:6]))
        ok = False
    return ok


def main(runtime: Path) -> int:
    site = runtime / ("Lib/site-packages" if WINDOWS else "lib/python3.14/site-packages")
    failed = False
    present = [name for name in FORBIDDEN if (site / name).exists()]
    files = [p for p in runtime.rglob("*") if p.name.lower() in FORBIDDEN_FILES or TCL_TK.match(p.name)]
    if present or files:
        print(f"Left-out parts found: {present + [str(p) for p in files]}", file=sys.stderr)
        failed = True

    if not (check_windows(runtime) if WINDOWS else check_linux(runtime)):
        failed = True

    sizes = sorted(folder_sizes(site).items(), key=lambda kv: kv[1], reverse=True)
    total = sum(p.stat().st_size for p in runtime.rglob("*") if p.is_file())
    print(f"runtime: {total / 1e6:.1f} MB, site-packages: {sum(s for _, s in sizes) / 1e6:.1f} MB")
    for name, size in sizes[:10]:
        print(f"  {size / 1e6:8.1f} MB  {name}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
