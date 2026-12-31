#!/usr/bin/env bash
# Puts what the phone's test app needs in the folder "package": the source of pydantic-core, checked against
# the service's lock file, and in it the service with its tests, where cibuildwheel looks for them.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
service="$here/../../service"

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
mkdir -p package/enginetests
tar -xzf pydantic_core.tar.gz -C package --strip-components 1
cp -R "$here/shim" "$here/run_tests.py" "$service/src" "$service/tests" "$service/scripts" "$service/openapi.json" \
  package/enginetests/
