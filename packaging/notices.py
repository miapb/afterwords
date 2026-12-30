"""Writes THIRD_PARTY_NOTICES.txt for the bundled runtime and refuses a tree with a GPL package.

Run with the bundled interpreter, so the metadata read is that of the tree being shipped:
    runtime/python.exe -I -B notices.py <runtime folder> <output file> [<VC++ runtime version>] [<ui folder>]
    runtime/bin/python3 on Linux, with an empty VC++ runtime version

With the ui folder, the Rust crates and npm packages compiled into the desktop app are added (needs cargo).
"""

import json
import re
import subprocess
import sys
from importlib import metadata
from pathlib import Path

LICENCE_NAME = re.compile(r"^(licen[cs]e|copying|notice|copyright|third[-_]party[-_]programs)", re.IGNORECASE)
GPL = re.compile(r"\b(A?GPL|GNU (Affero )?General Public License)\b")
LGPL = re.compile(r"\b(LGPL|GNU (Library|Lesser) General Public License)\b")
CLASSIFIER = "License :: "
NOT_TEXT = {".py", ".pyc", ".pyd", ".dll", ".so"}
WINDOWS = sys.platform == "win32"
SITE = "Lib/site-packages" if WINDOWS else "lib/python3.14/site-packages"
PYTHON_LICENCE = "LICENSE.txt" if WINDOWS else "lib/python3.14/LICENSE.txt"
TARGET = "x86_64-pc-windows-msvc" if WINDOWS else "x86_64-unknown-linux-gnu"
ONNXRUNTIME = "onnxruntime.dll" if WINDOWS else "libonnxruntime.so"
APP = "afterwords.exe" if WINDOWS else "afterwords"

# Built into python-build-standalone's runtime; their texts are published at these addresses.
RUNTIME_LIBRARIES = [
    ("OpenSSL 3", "Apache-2.0", "https://www.openssl.org/source/license.html"),
    ("libffi", "MIT", "https://github.com/libffi/libffi/blob/master/LICENSE"),
    ("SQLite", "Public domain", "https://www.sqlite.org/copyright.html"),
    ("zlib", "Zlib", "https://zlib.net/zlib_license.html"),
    ("XZ Utils (liblzma)", "0BSD", "https://github.com/tukaani-project/xz/blob/master/COPYING"),
    ("mpdecimal", "BSD-2-Clause", "https://www.bytereef.org/mpdecimal/"),
    ("Expat", "MIT", "https://github.com/libexpat/libexpat/blob/master/expat/COPYING"),
    ("Zstandard", "BSD-3-Clause", "text below"),
    ("bzip2", "bzip2-1.0.6", "included in the Python licence below"),
]
if not WINDOWS:
    RUNTIME_LIBRARIES += [
        ("libedit", "BSD-3-Clause", "https://www.thrysoee.dk/editline/"),
        ("ncurses", "X11", "https://invisible-island.net/ncurses/ncurses-license.html"),
        ("libuuid", "BSD-3-Clause", "https://github.com/util-linux/util-linux/blob/master/libuuid/COPYING"),
    ]


def licence_of(dist: metadata.Distribution) -> str:
    meta = dist.metadata
    expression = meta.get("License-Expression")
    if expression:
        return expression.strip()
    classifiers = [c[len(CLASSIFIER):].split(" :: ")[-1] for c in meta.get_all("Classifier") or []
                   if c.startswith(CLASSIFIER)]
    text = (meta.get("License") or "").strip()
    if text and len(text) <= 80 and "\n" not in text:
        return text
    if classifiers:
        return " / ".join(classifiers)
    return "see the licence text" if text else "UNKNOWN"


def licence_files(dist: metadata.Distribution, site: Path) -> list[Path]:
    found = []
    for item in dist.files or []:
        path = Path(dist.locate_file(item))
        if LICENCE_NAME.match(path.name) and path.is_file() and path.suffix not in NOT_TEXT:
            found.append(path)
    return sorted(set(found), key=lambda p: p.relative_to(site).as_posix().lower())


def folder_licence_files(folder: Path) -> list[Path]:
    found = [p for p in folder.iterdir() if p.is_file() and LICENCE_NAME.match(p.name)]
    return sorted(p for p in found if p.suffix not in NOT_TEXT)


def shell_crates(manifest: Path) -> list[tuple[str, str, str, Path]]:
    """The Rust crates compiled into the desktop app: normal dependencies, without build-time macros."""
    found = subprocess.run(
        ["cargo", "metadata", "--format-version", "1", "--locked", "--manifest-path", str(manifest),
         "--filter-platform", TARGET],
        capture_output=True, check=True, encoding="utf-8",
    )
    data = json.loads(found.stdout)
    packages = {p["id"]: p for p in data["packages"]}
    nodes = {n["id"]: n for n in data["resolve"]["nodes"]}
    root = data["resolve"]["root"]
    seen, todo = set(), [root]
    while todo:
        current = todo.pop()
        if current in seen:
            continue
        seen.add(current)
        for dep in nodes[current]["deps"]:
            macro = any(t["kind"] == ["proc-macro"] for t in packages[dep["pkg"]]["targets"])
            if not macro and any(k["kind"] is None for k in dep["dep_kinds"]):
                todo.append(dep["pkg"])
    seen.discard(root)
    rows = []
    for pid in seen:
        p = packages[pid]
        licence = p["license"] or "see the licence text"
        rows.append((p["name"], p["version"], licence, Path(p["manifest_path"]).parent))
    return sorted(rows, key=lambda r: (r[0].lower(), r[1]))


def ui_packages(ui: Path) -> list[tuple[str, str, str, Path]]:
    """The npm packages the interface bundle is built from; type-only packages ship nothing."""
    lock = json.loads((ui / "package-lock.json").read_text(encoding="utf-8"))
    rows = []
    for key, p in lock["packages"].items():
        if not key or p.get("dev") or p.get("devOptional"):
            continue
        name = key.rsplit("node_modules/", 1)[-1]
        folder = ui / key
        if name.startswith("@types/") or not folder.is_dir():
            continue
        rows.append((name, p.get("version", ""), p.get("license") or "see the licence text", folder))
    return sorted(rows, key=lambda r: (r[0].lower(), r[1]))


def classify(licence: str) -> str | None:
    if LGPL.search(licence):
        return "LGPL"
    if GPL.search(licence) and " OR " not in licence:
        return "GPL"
    if licence == "UNKNOWN":
        return "UNKNOWN"
    return None


def main(runtime: Path, out: Path, vc_version: str = "", ui: Path | None = None) -> int:
    site = runtime / SITE
    dists = sorted(metadata.distributions(path=[str(site)]), key=lambda d: d.metadata["Name"].lower())
    rows = []
    texts: list[tuple[str, Path]] = []
    flags: list[str] = []
    for dist in dists:
        name, version = dist.metadata["Name"], dist.version
        if name == "meetingnotes":
            continue
        licence = licence_of(dist)
        rows.append((name, version, licence))
        flag = classify(licence)
        if flag:
            flags.append(f"{flag}: {name} {version} ({licence})")
        for path in licence_files(dist, site):
            texts.append((f"{name} {version}", path))
            body = path.read_text(encoding="utf-8", errors="replace")
            if LGPL.search(body[:4000]) and not flag:
                flags.append(f"LGPL text in {path.relative_to(site).as_posix()} ({name} {version})")

    silero = site / "meetingnotes" / "assets" / "silero_vad_v6.LICENSE.txt"
    speakers = site / "meetingnotes" / "assets" / "nemotron_3_diarization.LICENSE.txt"
    python_licence = runtime / PYTHON_LICENCE
    licenses = Path(__file__).with_name("licenses")
    onnxruntime = licenses / "onnxruntime-LICENSE.txt"
    zstd = licenses / "zstd-LICENSE.txt"
    llama = licenses / "llama.cpp-LICENSE.txt"
    llama_version = runtime / "llama" / "version.txt"
    for required in (silero, speakers, python_licence, onnxruntime, zstd, llama, llama_version):
        if not required.is_file():
            print(f"missing: {required}", file=sys.stderr)
            return 1

    shell: list[tuple[str, list[tuple[str, str, str, Path]]]] = []
    if ui is not None:
        shell = [
            ("Rust crates", shell_crates(ui / "src-tauri" / "Cargo.toml")),
            ("npm packages", ui_packages(ui)),
        ]
        for _, parts in shell:
            for name, version, licence, folder in parts:
                flag = classify(licence)
                if flag:
                    flags.append(f"{flag}: {name} {version} ({licence})")
                for path in folder_licence_files(folder):
                    texts.append((f"{name} {version}", path))

    width = max(len(r[0]) for r in rows)
    lines = [
        "Third-party notices for AfterWords",
        "=" * 37,
        "",
        "AfterWords includes software made by others. Each part keeps its own licence, listed below",
        "with the licence texts. The speech model and the weights of the speaker label models are",
        "downloaded at first use from their own sources and are not part of this installation.",
        "",
        "1. Python runtime",
        "-----------------",
        f"CPython {sys.version.split()[0]}, built by python-build-standalone",
        "(https://github.com/astral-sh/python-build-standalone). Licence: Python Software Foundation",
        "License Version 2 and the other terms in the Python licence text in section 4.",
        "",
        "Libraries built into the runtime:",
    ]
    lines += [f"  {lib:<20} {lic:<14} {where}" for lib, lic, where in RUNTIME_LIBRARIES]
    if vc_version:
        lines += [
            "",
            f"Microsoft Visual C++ runtime {vc_version} (msvcp140*.dll and vcruntime140*.dll next to",
            "python.exe): Microsoft Distributable Code from Visual Studio's VC\\redist folder, distributed",
            "unmodified under the Visual Studio licence terms",
            "(https://learn.microsoft.com/visualstudio/releases/2026/redistribution).",
        ]
    lines += [
        "",
        f"llama.cpp {llama_version.read_text(encoding='ascii').strip()} (runtime/llama), which runs the summary model on this PC:",
        "MIT, https://github.com/ggml-org/llama.cpp. Texts of it and of the parts in it are in the last",
        "section. Its Windows files also hold BoringSSL (Apache-2.0, https://boringssl.googlesource.com/boringssl).",
        "Its own web page, which AfterWords turns off, is made of the npm packages in ui/apps/chat of its source,",
        "each under its own licence. The model, Gemma 4 by Google (Apache-2.0), is not part of this installation.",
    ]
    lines += [
        "",
        "2. Models inside the meetingnotes package",
        "-----------------------------------------",
        "Silero VAD voice detection:",
        "",
        silero.read_text(encoding="utf-8").strip(),
        "",
        "Speaker labels:",
        "",
        speakers.read_text(encoding="utf-8").strip(),
        "",
        "meetingnotes/core/voices.py has code changed from Hugging Face transformers",
        "(https://github.com/huggingface/transformers), Copyright 2026 The HuggingFace Inc. team, under",
        "the Apache License 2.0, whose text is in this file.",
        "",
        "3. Python packages",
        "------------------",
        f"{'Package':<{width}}  {'Version':<12}  Licence (from the package metadata)",
    ]
    lines += [f"{n:<{width}}  {v:<12}  {lic}" for n, v, lic in rows]
    if shell:
        lines += [
            "",
            f"4. The desktop app ({APP})",
            "-----------------------------------",
            "Compiled into the app: the desktop shell's Rust crates and the interface's npm packages,",
            "including the Instrument Sans font (SIL Open Font License 1.1).",
        ]
        for title, parts in shell:
            w = max(len(p[0]) for p in parts)
            lines += ["", f"{title}:", f"{'Name':<{w}}  {'Version':<12}  Licence"]
            lines += [f"{n:<{w}}  {v:<12}  {lic}" for n, v, lic, _ in parts]
    number = 5 if shell else 4
    lines += ["", f"{number}. Licence texts", "----------------"]
    lines += ["", f"== Python (runtime/{PYTHON_LICENCE}) ==", ""]
    lines.append(python_licence.read_text(encoding="utf-8", errors="replace").strip())
    # On Linux the Python licence leaves this library out.
    lines += ["", "== Zstandard (built into Python) ==", "", zstd.read_text(encoding="utf-8").strip()]
    # sherpa-onnx-core ships ONNX Runtime without its licence file.
    lines += ["", f"== ONNX Runtime (sherpa_onnx/lib/{ONNXRUNTIME}) ==", ""]
    lines.append(onnxruntime.read_text(encoding="utf-8").strip())
    lines += ["", "== llama.cpp (runtime/llama) ==", "", llama.read_text(encoding="utf-8").strip()]
    for owner, path in texts:
        shown = path.relative_to(site) if path.is_relative_to(site) else Path(path.parent.name, path.name)
        lines += ["", f"== {owner}: {shown.as_posix()} ==", ""]
        lines.append(path.read_text(encoding="utf-8", errors="replace").strip())
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"{len(rows)} packages, {len(texts)} licence files, {out.stat().st_size // 1024} KB: {out}")
    for flag in flags:
        print(f"  flag {flag}")
    if any(f.startswith("GPL:") for f in flags):
        print("A GPL package is in the tree; the installer must not be built.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    ui_dir = Path(sys.argv[4]) if len(sys.argv) > 4 else None
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:4], ui=ui_dir))
