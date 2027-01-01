#!/usr/bin/env bash
# Puts Python, the PC app's service and the packages it needs in python/, for one kind of phone at a time:
#   scripts/get-python.sh ios | ios-simulator | android | android-emulator | host
# "host" is this computer, for the tests. It needs uv and a Python 3.14 on this computer, which also makes the files
# that Python otherwise makes at each start.
set -euo pipefail
phone=$(cd "$(dirname "$0")/.." && pwd)
service=$phone/../service
target=${1:?which phone?}
out=$phone/python
rm -rf "$out"
mkdir -p "$out/app"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

fetch() { # address, sha256, file
  curl --fail --silent --show-error --location --retry 3 --output "$3" "$1"
  echo "$2  $3" | shasum -a 256 --check --quiet
}

python=${PYTHON:-$(uv python find 3.14)}

case $target in
ios | ios-simulator)
  fetch https://github.com/beeware/Python-Apple-support/releases/download/3.14-b15/Python-3.14-iOS-support.b15.tar.gz \
    543c275cf92687e6a89d11e30ffe864ce2cddfd66329103d692dc7aec2fb1a47 "$work/python.tar.gz"
  tar -xzf "$work/python.tar.gz" -C "$out" Python.xcframework
  # What is said of each library. Python calls each one an app, and Apple's upload tool then takes one of them for ours.
  # Some of them need iOS 17, as the app does, and Apple compares that too.
  sed -i.old -e "s/>APPL</>FMWK</" -e "s/>13\.0</>17.0</" "$out/Python.xcframework/build/iOS-dylib-Info-template.plist"
  if [ "$target" = ios ]; then
    platform=arm64-apple-ios slice=ios-arm64
  else
    platform=arm64-apple-ios-simulator slice=ios-arm64_x86_64-simulator
  fi
  link="extra_build_script_line=cargo:rustc-link-search=framework=$out/Python.xcframework/$slice
extra_build_script_line=cargo:rustc-link-lib=framework=Python"
  homes=("$out/Python.xcframework/lib" "$out/Python.xcframework"/ios-*/lib*)
  ;;
android | android-emulator)
  if [ "$target" = android ]; then
    cpu=aarch64 abi=arm64-v8a sum=7d4ee7897a964d7045a4f0938d19491583a5e747165d69ad25dfa038189e8ab4
  else
    cpu=x86_64 abi=x86_64 sum=01b813a6500a0408a5294883dec293ccd8aff1c8a906e4701aa097176c4b0cd0
  fi
  platform=$cpu-linux-android
  fetch "https://www.python.org/ftp/python/3.14.11/python-3.14.11-$cpu-linux-android.tar.gz" "$sum" "$work/python.tar.gz"
  mkdir -p "$work/python" "$out/home/lib" "$out/jniLibs/$abi"
  tar -xzf "$work/python.tar.gz" -C "$work/python"
  cp -R "$work/python/prefix/lib/python3.14" "$out/home/lib/"
  # The phone finds a library that others ask for only here.
  cp "$work/python/prefix/lib/libpython3.14.so" "$work/python/prefix/lib/libsqlite3_python.so" "$out/jniLibs/$abi/"
  link="lib_dir=$out/jniLibs/$abi"
  homes=("$out/home/lib")
  ;;
host)
  platform='' homes=()
  lib=$("$python" -c 'import sysconfig; print(sysconfig.get_config_var("LIBDIR"))')
  "$python" -c 'import sys; print(sys.base_prefix, end="")' > "$out/home.txt"
  link="lib_dir=$lib"
  ;;
*)
  echo "unknown phone: $target" >&2
  exit 1
  ;;
esac

cat > "$out/pyo3.txt" <<TXT
implementation=CPython
version=3.14
shared=true
lib_name=python3.14
pointer_width=64
$([[ $link == *framework* ]] && echo "suppress_build_script_link_lines=true")
$link
TXT
# It takes no empty lines.
sed -i.old '/^$/d' "$out/pyo3.txt" && rm "$out/pyo3.txt.old"

# What the service needs, as it is locked, without what a phone does in its own way: sound and speaker labels, the
# server, the encryption (engine/shim/ssl.py) and two packages that must be built for each system.
# pydantic-core is built as a part of the app (service/Cargo.toml).
without=()
for name in cffi certifi h11 httpx2-jsfetch jiter numpy pycparser pydantic-core sherpa-onnx sherpa-onnx-core \
  soundfile truststore tzdata; do
  without+=(--no-emit-package "$name")
done
uv export --quiet --project "$service" --frozen --no-dev --extra claude-api --no-emit-project "${without[@]}" \
  > "$work/packages.txt"
export IPHONEOS_DEPLOYMENT_TARGET=17.0
uv pip install --quiet --target "$out/app" --python "$python" ${platform:+--python-platform "$platform"} \
  --only-binary :all: --no-deps --require-hashes -r "$work/packages.txt" -r "$phone/scripts/phone-packages.txt"

read -r url hash <<< "$("$python" - "$service/uv.lock" <<'PY'
import sys, tomllib
with open(sys.argv[1], "rb") as lock:
    packages = tomllib.load(lock)["package"]
sdist = next(p["sdist"] for p in packages if p["name"] == "pydantic-core")
print(sdist["url"], sdist["hash"].removeprefix("sha256:"))
PY
)"
fetch "$url" "$hash" "$work/core.tar.gz"
mkdir -p "$out/pydantic-core"
tar -xzf "$work/core.tar.gz" -C "$out/pydantic-core" --strip-components 1
# As a part of the app, and not as a library of its own. It is no part of the app's own workspace either.
sed -i.old 's/^crate-type = .*/crate-type = ["rlib"]/' "$out/pydantic-core/Cargo.toml"
printf '\n[workspace]\n' >> "$out/pydantic-core/Cargo.toml"
cp -R "$out/pydantic-core/python/pydantic_core" "$out/app/"

cp -R "$service/src/meetingnotes" "$out/app/"
cp "$phone"/engine/shim/*.py "$out/app/"
cp "$phone"/engine/app/phone_*.{py,json} "$phone"/engine/speech/phone_*.py "$out/app/"

# Left out: tests, tools for a computer, and Python's own encryption, for which the app would need papers.
for lib in ${homes[@]+"${homes[@]}"}; do
  folder=$lib/python3.14
  [ -d "$folder" ] || continue
  (
    cd "$folder"
    rm -rf test idlelib tkinter turtledemo ensurepip lib2to3 pydoc_data venv site-packages \
      lib-dynload/_ssl.* lib-dynload/_hashlib.* lib-dynload/_test* lib-dynload/_ctypes_test.* lib-dynload/_xx* \
      lib-dynload/xx* config-3.14-*
  )
done
rm -rf "$out/app/bin"
find "$out/app" -type d \( -name tests -o -name __pycache__ \) -prune -exec rm -rf {} +
# Apple takes no app with a library for the linker in it, and nothing uses numpy's own test modules.
find "$out/app" -type f \( -name "*.a" -o -path "*/numpy/*_tests.*.so" \) -delete
rm -rf "$out"/app/numpy/{f2py,distutils,_pyinstaller} "$out"/app/numpy/_core/{include,lib}

"$python" -m compileall -q -j 0 --invalidation-mode unchecked-hash "$out/app" ${homes[@]+"${homes[@]}"} > /dev/null || {
  echo "some Python files could not be compiled" >&2
  exit 1
}

if [[ $target == android* ]]; then
  # In the app it is one file, which it unpacks once (service/src/python.rs).
  tar -czf "$out/home.tar.gz" -C "$out/home" lib -C "$out" app
  shasum -a 256 "$out/home.tar.gz" | cut -c1-16 | tr -d '\n' > "$out/home.txt"
  apps=$phone/src-tauri/gen/android/app/src/main/jniLibs
  mkdir -p "$apps"
  cp -R "$out/jniLibs/." "$apps/"
fi
echo "Python for $target is in python/"
