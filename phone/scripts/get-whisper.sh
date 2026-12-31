#!/usr/bin/env bash
# Fetches the speech engine that speech/build.rs builds, one fixed version, and checks it.
set -euo pipefail
version=1.9.6
sum=7ab15dc88022d2425ad94dcffd8abbf1b6d7018089b4e48d6b40780738e0b445
folder=$(cd "$(dirname "$0")/../speech" && pwd)
[ -f "$folder/whisper.cpp/$version" ] && exit 0

archive=$(mktemp)
trap 'rm -f "$archive"' EXIT
curl --fail --silent --show-error --location --retry 3 --output "$archive" \
  "https://codeload.github.com/ggml-org/whisper.cpp/tar.gz/refs/tags/v$version"
echo "$sum  $archive" | shasum -a 256 --check --quiet
mkdir -p "$folder/whisper.cpp"
tar -xzf "$archive" -C "$folder/whisper.cpp" --strip-components 1
touch "$folder/whisper.cpp/$version"
