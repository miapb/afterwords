#!/usr/bin/env bash
# Checks a built Android app: may it only do what it needs, is everything left out of the backup, and did making it
# smaller keep the code that Rust looks up by name?
# Usage: scripts/check-apk.sh <the .apk>
set -euo pipefail

apk=$1
tools=$ANDROID_HOME/build-tools/36.0.0
failed=0

fail() {
  echo "::error::$1"
  failed=1
}

expected="FOREGROUND_SERVICE FOREGROUND_SERVICE_DATA_SYNC FOREGROUND_SERVICE_MICROPHONE INTERNET POST_NOTIFICATIONS RECORD_AUDIO WAKE_LOCK"
asked=$("$tools/aapt2" dump permissions "$apk" | sed -n "s/^uses-permission: name='android\.permission\.\([A-Z_]*\)'.*/\1/p" | sort | xargs)
[ "$asked" = "$expected" ] || fail "the app asks for: $asked"

manifest=$("$tools/aapt2" dump xmltree --file AndroidManifest.xml "$apk")
for line in 'allowBackup\(0x[0-9a-f]+\)=false' 'fullBackupContent\(0x[0-9a-f]+\)=false' \
  'dataExtractionRules\(0x[0-9a-f]+\)=@' 'foregroundServiceType\(0x[0-9a-f]+\)=0x0*80$' \
  'foregroundServiceType\(0x[0-9a-f]+\)=0x0*1$'; do
  grep -qE "$line" <<< "$manifest" || fail "missing in the manifest: $line"
done

folder=$(mktemp -d)
trap 'rm -rf "$folder"' EXIT
unzip -q "$apk" 'classes*.dex' -d "$folder"
for name in RecorderPlugin RecordService WorkService Core; do
  grep -qa "Lapp/afterwords/recorder/$name;" "$folder"/*.dex || fail "$name is gone"
done

for name in startWork unseal; do
  grep -qa "$name" "$folder"/*.dex || fail "$name is gone"
done

for name in libpython3.14.so libsqlite3_python.so; do
  unzip -Z1 "$apk" "lib/arm64-v8a/$name" > /dev/null || fail "$name is missing"
done

[ "$failed" = 0 ] && echo "The app asks for what it needs and keeps recordings on the phone"
exit "$failed"
