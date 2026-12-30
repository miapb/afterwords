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

# llama.cpp, which runs the summary model on this PC. The same version as in build.ps1.
llama_version=b12939
llama_archive="llama-$llama_version-bin-ubuntu-vulkan-x64.tar.gz"
llama_sha256=059d59e6debfc0888d2784d99413688fc5d7f2cbf1f51077b2523f9264d8a447
llama_url="https://github.com/ggml-org/llama.cpp/releases/download/$llama_version/$llama_archive"
llama_source_sha256=600d7b658eb97a6a32ee0130233ee27df29aa15b146d5d14b598f36e0df455af
llama_source_url="https://github.com/ggml-org/llama.cpp/archive/refs/tags/$llama_version.tar.gz"

# What pack.sh makes the file with.
appimagetool_url=https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage
appimagetool_sha256=ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0
appimage_runtime_url=https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64
appimage_runtime_sha256=2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d

# What Tauri makes its image with. It downloads these itself, but not when they are in its cache.
# The names and the linuxdeploy version are those of tauri-bundler (linuxdeploy.rs): look there when the
# Tauri CLI gets a new version. Tauri takes the newest plugin, which changes under the same address.
tauri_tools_url=https://github.com/tauri-apps/binary-releases/releases/download
apprun_url=$tauri_tools_url/apprun-old/AppRun-x86_64
apprun_sha256=f30140a43a0a59e46db21bdefdf749b9e9f2c6946e92afabbacf98b8ae73fb4f
linuxdeploy_version=07333c6
linuxdeploy_url=$tauri_tools_url/linuxdeploy-$linuxdeploy_version/linuxdeploy-x86_64.AppImage
linuxdeploy_sha256=36a2d7e274d12e1050d0e9ecfe11d339ed54720b2bec464c286d53f8b07f5c62
appimage_plugin_url=https://github.com/linuxdeploy/linuxdeploy-plugin-appimage/releases/download/1-alpha-20250213-1/linuxdeploy-plugin-appimage-x86_64.AppImage
appimage_plugin_sha256=992d502a248e14ab185448ddf6f6e7d25558cb84d4623c354c3af350c25fccb3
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
for tool in uv npm cargo curl readelf cmake; do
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
# Test folders of pure helper packages only; leave_out.py takes care of openvino and sherpa-onnx.
for package in "$site"/*/; do
  case "$(basename "$package")" in
    openvino* | sherpa_onnx*) ;;
    *) find "$package" -type d -name tests -prune -exec rm -rf {} + ;;
  esac
done
find "$runtime" -type d -name __pycache__ -prune -exec rm -rf {} +
# Holds the wheel's path on the build PC, user name included.
rm -f "$site"/meetingnotes-*.dist-info/direct_url.json

"$python" -I -B "$here/leave_out.py" "$runtime"

step "llama.cpp $llama_version"
download "$llama_url" "$llama_sha256" "$downloads/$llama_archive"
download "$llama_source_url" "$llama_source_sha256" "$downloads/llama.cpp-$llama_version.tar.gz"
"$python" -I -B "$here/llama.py" "$downloads/llama.cpp-$llama_version.tar.gz" "$downloads/$llama_archive" "$out/llama" "$runtime"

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
# A cache folder of its own, with only the checked tools in it.
cache="$out/tauri-cache"
tools="$cache/tauri"
rm -rf "$cache"
download "$apprun_url" "$apprun_sha256" "$downloads/AppRun-x86_64"
download "$linuxdeploy_url" "$linuxdeploy_sha256" "$downloads/linuxdeploy-$linuxdeploy_version"
download "$appimage_plugin_url" "$appimage_plugin_sha256" "$downloads/linuxdeploy-plugin-appimage-20250213"
install -D "$downloads/AppRun-x86_64" "$tools/AppRun-x86_64"
install -D "$downloads/linuxdeploy-$linuxdeploy_version" \
  "$tools/linuxdeploy-$linuxdeploy_version-x86_64/linuxdeploy-$linuxdeploy_version-x86_64.AppImage"
install -D "$downloads/linuxdeploy-plugin-appimage-20250213" \
  "$tools/linuxdeploy-plugin-appimage-x86_64/linuxdeploy-plugin-appimage.AppImage"
# The plugin would download the newest of these itself.
download "$appimage_runtime_url" "$appimage_runtime_sha256" "$downloads/appimage-runtime-20251108"
tools_before="$(cd "$tools" && find . -type f -exec sha256sum {} + | sort)"
(
  cd "$ui"
  export XDG_CACHE_HOME="$cache" LDAI_RUNTIME_FILE="$downloads/appimage-runtime-20251108"
  npm run tauri:build -- --bundles appimage --config "$linux/tauri.appimage.json"
)
# Anything new there is a tool that Tauri downloaded itself, so one that was not checked.
[ "$(cd "$tools" && find . -type f -exec sha256sum {} + | sort)" = "$tools_before" ] ||
  fail "Tauri used other tools than the checked ones. See the versions at the top of build.sh."
built=("$bundle"/appimage/*.AppImage)
[ -f "${built[0]}" ] || fail "No AppImage found in $bundle/appimage."
app="$bundle/appimage/AfterWords.AppDir"
echo "$apprun_sha256  $app/AppRun.wrapped" | sha256sum --check --quiet || fail 'AppRun is not the known one.'

step 'Adding the runtime and making the file'
# linuxdeploy, which Tauri runs, looks into every library in the image and changes it. That breaks the
# packages in the runtime, so Tauri makes an image without it and pack.sh makes the real one.
download "$appimagetool_url" "$appimagetool_sha256" "$downloads/appimagetool-1.9.1.AppImage"
chmod +x "$downloads/appimagetool-1.9.1.AppImage"
mkdir -p "$out/installer"
final="$out/installer/$(basename "${built[0]}")"
"$linux/pack.sh" "$app" "$stage/runtime" "$final" \
  "$downloads/appimagetool-1.9.1.AppImage" "$downloads/appimage-runtime-20251108"
step "AppImage: $final ($(du -h "$final" | cut -f1))"
