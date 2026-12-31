#!/usr/bin/env bash
# Puts what the phone's test app needs in the current folder: the source of pydantic-core, checked against
# the service's lock file, and the service with its tests.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
service="$here/../../service"

mkdir -p enginetests
cp -R "$here/shim" "$here/run_tests.py" "$service/src" "$service/tests" "$service/scripts" "$service/openapi.json" enginetests/

found=$(python3 - "$service/uv.lock" <<'PY'
import sys, tomllib
with open(sys.argv[1], "rb") as lock:
    packages = tomllib.load(lock)["package"]
sdist = next(p["sdist"] for p in packages if p["name"] == "pydantic-core")
print(sdist["url"], sdist["hash"].removeprefix("sha256:"))
PY
)
read -r url hash <<<"$found"
curl --fail --silent --show-error --location --output pydantic_core.tar.gz "$url"
echo "$hash  pydantic_core.tar.gz" | shasum -a 256 --check
