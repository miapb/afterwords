#!/usr/bin/env bash
# Builds the Linux app: a standalone Python with the service, the desktop shell and the notices, in one
# AppImage. The Windows counterpart is packaging/build.ps1. See packaging/README.md for the prerequisites.
# Everything is written under packaging/out.
#
#   packaging/linux/build.sh [--runtime-only]
#
# --runtime-only stops after the runtime and the notices are staged, without building the shell.
set -euo pipefail

# The same python-build-standalone release as build.ps1. The SHA-256 is the one in its SHA256SUMS.
python_version=3.14.10
python_release=20261201
python_archive="cpython-$python_version+$python_release-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
python_sha256=5fb0ad8fb10728de5e0edc7d70b816263cbeed6760cea9d0bcd9846fd2039589

# What pack.sh makes the file with, and the start program Tauri puts in the image (it downloads that
# without checking it).
appimagetool_url=https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage
appimagetool_sha256=ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0
appimage_runtime_url=https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64
appimage_runtime_sha256=2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d
apprun_sha256=f30140a43a0a59e46db21bdefdf749b9e9f2c6946e92afabbacf98b8ae73fb4f
python_url="https://github.com/astral-sh/python-build-standalone/releases/download/$python_release/${python_archive/+/%2B}"

# The extra audio holds nothing for Linux: the recorder uses the system's libpulse.
extras=(openvino secrets claude-api)

linux="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
here="$(dirname "$linux")"
root="$(dirname "$here")"
service="$root/service"
ui="$root/ui"
out="$here/out"
downloads="$out/downloads"
stage="$out/stage"
runtime="$stage/runtime"
python="$runtime/bin/python3"
site="$runtime/lib/python3.14/site-packages"

step() { echo "==> $*"; }
fail() { echo "$*" >&2; exit 1; }

# download <url> <SHA-256> <file>: once, and only a file with that hash is kept.
download() {
  if [ ! -f "$3" ]; then
    curl --fail --silent --show-error --location --retry 5 --retry-all-errors --output "$3.part" "$1"
    mv "$3.part" "$3"
  fi
  echo "$2  $3" | sha256sum --check --quiet || {
    rm -f "$3"
    fail "The SHA-256 of $1 is wrong. The file was removed."
  }
}

runtime_only=false
case "${1:-}" in
  '') ;;
  --runtime-only) runtime_only=true ;;
  *) fail "Unknown option: $1" ;;
esac
[ "$(uname -sm)" = 'Linux x86_64' ] || fail 'This build is for Linux on x86_64.'
for tool in uv npm cargo curl readelf; do
  command -v "$tool" >/dev/null || fail "$tool is not on PATH (see packaging/README.md)."
done
[ -d "$ui/node_modules" ] || fail "Run 'npm ci' in ui/ first."

step "Python $python_version ($python_release)"
mkdir -p "$downloads"
archive="$downloads/$python_archive"
download "$python_url" "$python_sha256" "$archive"

step 'Unpacking the runtime'
rm -rf "$stage" "$out/unpack"
mkdir -p "$stage" "$out/unpack"
tar -xzf "$archive" -C "$out/unpack"
mv "$out/unpack/python" "$runtime"
rm -rf "$out/unpack"
"$python" -I -c "import sys; assert sys.version.startswith('$python_version'), sys.version"

step 'Building the service wheel'
rm -rf "$out/wheel"
uv build "$service" --wheel --no-config --out-dir "$out/wheel" --require-hashes \
  --build-constraints "$here/build-constraints.txt"

step 'Installing the service and its locked dependencies'
requirements="$out/requirements.txt"
# --locked fails when uv.lock no longer matches pyproject.toml.
uv export --project "$service" --locked --no-config --no-dev --no-emit-project --no-header \
  --format requirements.txt --output-file "$requirements" --quiet "${extras[@]/#/--extra=}"
uv pip install --python "$python" --no-config --break-system-packages --link-mode copy \
  --no-build --require-hashes --strict --requirement "$requirements"
uv pip install --python "$python" --no-config --break-system-packages --link-mode copy \
  --no-deps "$out"/wheel/meetingnotes-*.whl
uv pip check --python "$python" --no-config

step 'Removing what the app does not use'
# Every command but Python itself, pip, the headers, Tcl/Tk, and the shared libpython (bin/python3 has
# Python built in; check_runtime.py stops the build if a package needs the library).
find "$runtime/bin" -mindepth 1 ! -name 'python3' ! -name 'python3.14' -delete
rm -rf "$runtime/include" "$runtime/share" "$runtime"/lib/{pkgconfig,itcl*,tcl*,tk*,thread*,libtcl*,libpython*}
stdlib="$runtime/lib/python3.14"
rm -rf "$stdlib"/{idlelib,tkinter,turtledemo,test,ensurepip} "$stdlib"/config-3.14-*
rm -f "$stdlib"/lib-dynload/_tkinter.*.so
# Berkeley DB, under the Sleepycat licence, which would ask for this app's source on its terms.
rm -f "$stdlib"/lib-dynload/_dbm.*.so
rm -rf "$site"/pip "$site"/pip-*.dist-info
# Test folders of pure helper packages only; openvino and sherpa-onnx are left whole.
for package in "$site"/*/; do
  case "$(basename "$package")" in
    openvino* | sherpa_onnx*) ;;
    *) find "$package" -type d -name tests -prune -exec rm -rf {} + ;;
  esac
done
find "$runtime" -type d -name __pycache__ -prune -exec rm -rf {} +
# Holds the wheel's path on the build PC, user name included.
rm -f "$site"/meetingnotes-*.dist-info/direct_url.json

# The service reads this to word its hints for an installed build (meetingnotes/runtime.py).
echo "Python $python_version+$python_release" > "$runtime/meetingnotes-installed"

step 'Checking the runtime and writing the notices'
"$python" -I -B "$here/notices.py" "$runtime" "$stage/THIRD_PARTY_NOTICES.txt" '' "$ui"
"$python" -I -B "$here/check_runtime.py" "$runtime"

step 'Compiling the bytecode'
# The app runs Python with -B and from a read-only image, so these are the only .pyc files.
"$python" -I -B -m compileall -q -j 0 --invalidation-mode unchecked-hash -s "$runtime" "$runtime/lib"

step 'Packing pure-Python packages into one file'
"$python" -I -B "$here/pack_pure.py" "$runtime" anthropic httpx httpcore h11 starlette
echo "    $(find "$runtime" -type f | wc -l) files, $(du -sh "$runtime" | cut -f1) in the runtime"

if $runtime_only; then exit 0; fi

step 'Building the desktop app'
target="${CARGO_TARGET_DIR:-$ui/src-tauri/target}"
bundle="$target/release/bundle"
# Tauri adds to what an earlier build left there.
rm -rf "$bundle"
# The tools are AppImages too; this way they need no FUSE.
export APPIMAGE_EXTRACT_AND_RUN=1
# Keeps the build PC's user folder and checkout path out of the app's panic and error locations. The
# encoded form takes paths with spaces; its separator is 0x1f.
cargo_home="${CARGO_HOME:-$HOME/.cargo}"
export CARGO_ENCODED_RUSTFLAGS="--remap-path-prefix=$cargo_home=cargo"$'\x1f'"--remap-path-prefix=$root=src"
(cd "$ui" && npm run tauri:build -- --bundles appimage --config "$linux/tauri.appimage.json")
built=("$bundle"/appimage/*.AppImage)
[ -f "${built[0]}" ] || fail "No AppImage found in $bundle/appimage."
app="$bundle/appimage/AfterWords.AppDir"
echo "$apprun_sha256  $app/AppRun.wrapped" | sha256sum --check --quiet || fail 'AppRun is not the known one.'

step 'Adding the runtime and making the file'
# linuxdeploy, which Tauri runs, looks into every library in the image and changes it. That breaks the
# packages in the runtime, so Tauri makes an image without it and pack.sh makes the real one.
download "$appimagetool_url" "$appimagetool_sha256" "$downloads/appimagetool-1.9.1.AppImage"
download "$appimage_runtime_url" "$appimage_runtime_sha256" "$downloads/appimage-runtime-20251108"
chmod +x "$downloads/appimagetool-1.9.1.AppImage"
mkdir -p "$out/installer"
final="$out/installer/$(basename "${built[0]}")"
"$linux/pack.sh" "$app" "$stage/runtime" "$final" \
  "$downloads/appimagetool-1.9.1.AppImage" "$downloads/appimage-runtime-20251108"
step "AppImage: $final ($(du -h "$final" | cut -f1))"
