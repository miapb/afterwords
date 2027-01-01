#!/usr/bin/env bash
# Records a built-in beep in the iPhone simulator, ends the app in the middle, opens it again and checks what is left.
# Usage: scripts/simulator-test.sh <the .app, built with --features selftest> <folder for pictures and the log>
set -euo pipefail

app=$1
out=$2
id=app.afterwords.phone
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$out"

fail() {
  echo "::error::$1"
  exit 1
}

# What check-app.sh looks for, so that this app can't reach a real iPhone by mistake.
grep -rq "the test starts to record" "$app" || fail "check-app.sh can't tell this app from a real one"

# The newest iPhone on the newest iOS this Xcode has.
phone=$(xcrun simctl list devices available --json | python3 "$here/newest_iphone.py")
echo "::notice::Simulator: $phone"
udid=${phone%% *}
xcrun simctl boot "$udid"
xcrun simctl bootstatus "$udid" -b > /dev/null
xcrun simctl install "$udid" "$app"

running() {
  local all
  # Read whole first: "grep -q" stops early, and the broken pipe would look like an app that ended.
  all=$(xcrun simctl spawn "$udid" launchctl list)
  [[ $all == *"$id"* ]]
}

echo "Record"
SIMCTL_CHILD_AW_SELFTEST=record xcrun simctl launch "$udid" "$id"
log="$(xcrun simctl get_app_container "$udid" "$id" data)/Library/Application Support/$id/recorder.txt"
# The service starts the recording, and the first start takes longest.
since=$SECONDS
until grep -q "the test starts to record: 200" "$log" 2> /dev/null; do
  if [ $((SECONDS - since)) -gt 90 ]; then
    sed 's/^/log: /' "$log" || true
    fail "the recording did not start"
  fi
  sleep 1
done
sleep 15
xcrun simctl io "$udid" screenshot "$out/recording.png"
data=$(xcrun simctl get_app_container "$udid" "$id" data)
cp "$data/Library/Application Support/$id/recorder.txt" "$out/" || fail "the app wrote no log, so it did not start"
running || fail "the app ended by itself while it recorded"

echo "End the app in the middle and open it again"
xcrun simctl terminate "$udid" "$id"
xcrun simctl launch "$udid" "$id"
sleep 12
xcrun simctl io "$udid" screenshot "$out/recovered.png"
running || fail "the app did not stay open the second time"

# By itself, and without the speech model, because nobody talks in the beep.
service="$data/Library/Application Support/$id/service"
since=$SECONDS
until meeting=$(python3 "$here/check_meeting.py" "$service" "${service%service}recordings"); do
  cp "$data/Library/Application Support/$id/recorder.txt" "$out/"
  if [ $((SECONDS - since)) -gt 120 ]; then
    sed 's/^/log: /' "$out/recorder.txt"
    fail "the recording did not become a meeting: $meeting"
  fi
  sleep 2
done
sleep 5
xcrun simctl io "$udid" screenshot "$out/meeting.png"
cp "$data/Library/Application Support/$id/recorder.txt" "$out/"
sed 's/^/log: /' "$out/recorder.txt"
for line in "the interface got an answer" "the key was kept and removed" "a request over the internet: 200"; do
  grep -q "$line" "$out/recorder.txt" || fail "missing in the log: $line"
done

recordings="$data/Library/Application Support/$id/recordings"
python3 "$here/check_beeps.py" "$recordings" --end closed --at-least 10 || fail "$(python3 "$here/check_beeps.py" "$recordings" --end closed --at-least 10 2>&1 | tail -1)"
[[ $(xattr "$recordings") == *com_apple_backup_excludeItem* ]] || fail "the recordings are not left out of the backup"
echo "::notice::$meeting"
echo "::notice::The recording was kept, every beep is in its place, and it is left out of the backup"
