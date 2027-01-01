#!/usr/bin/env bash
# Records a built-in beep in the Android emulator that runs, swipes the app away, opens it again, ends it in the middle
# and checks what is left. The beep goes away for three seconds, as in a call.
# Usage: scripts/emulator-test.sh <the .apk, built with --debug --features selftest> <folder for pictures and the log>
set -euo pipefail

apk=$1
out=$2
id=app.afterwords.phone
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$out/recordings"
trap 'adb logcat -d > "$out/logcat.txt" || true' EXIT

fail() {
  echo "::error::$1"
  exit 1
}

# A debug build lets adb read the app's own files.
own() {
  adb exec-out run-as "$id" "$@"
}

picture() {
  adb exec-out screencap -p > "$out/$1.png"
}

open_app() {
  adb shell am start -W -n "$id/.MainActivity" > /dev/null
}

service_runs() {
  local services
  services=$(adb shell dumpsys activity services "$id")
  [[ $services == *isForeground=true* ]]
}

recorded() {
  own stat -c %s "recordings/$(own ls -1 recordings | tr -d '\r' | grep '\.wav$')"
}

adb install -r "$apk" > /dev/null
adb shell pm grant "$id" android.permission.RECORD_AUDIO
adb shell pm grant "$id" android.permission.POST_NOTIFICATIONS || true
# "Pixel Launcher isn't responding" on a slow machine would cover the app. For the app itself this looks in the log.
adb shell settings put global hide_error_dialogs 1
# The highest bar at the bottom, with three buttons, for the look at the tabs below.
adb shell cmd overlay enable com.android.internal.systemui.navbar.threebutton
adb logcat -c

echo "Record"
open_app
# The service starts the recording, and the first start takes longest.
since=$SECONDS
until own cat recorder.txt 2> /dev/null | grep -c "the test starts to record: 200" > /dev/null; do
  if [ $((SECONDS - since)) -gt 120 ]; then
    own cat recorder.txt | sed 's/^/log: /' || true
    picture not-started
    fail "the recording did not start"
  fi
  sleep 1
done
sleep 6
picture paused
sleep 3
picture recording
own cat recorder.txt > "$out/recorder.txt" || fail "the app wrote no log, so it did not start"
service_runs || fail "the phone doesn't know that a recording runs"
process=$(adb shell pidof "$id") || fail "the app ended by itself while it recorded"

echo "Lock the screen"
adb shell input keyevent KEYCODE_SLEEP
sleep 5
adb shell input keyevent KEYCODE_WAKEUP
adb shell wm dismiss-keyguard

echo "Swipe the app away"
task=$(adb shell am stack list | sed -n "s/.*taskId=\([0-9]*\): $id.*/\1/p" | head -1)
[ -n "$task" ] || fail "the app has no window to swipe away"
adb shell am stack remove "$task"
sleep 2
before=$(recorded)
adb shell cmd statusbar expand-notifications
sleep 2
picture swiped-away
adb shell cmd statusbar collapse
sleep 2
[ "$(recorded)" -gt "$before" ] || fail "the recording stopped when the app was swiped away"
service_runs || fail "the phone forgot the recording when the app was swiped away"

echo "Open it again"
open_app
sleep 5
picture opened-again
[ "$(adb shell pidof "$id")" = "$process" ] || fail "the app was started anew, so the recording did not go on"
# How long a window takes to tell what is in it differs, so this looks for half a minute before it gives up.
since=$SECONDS
until adb shell uiautomator dump /sdcard/window.xml > /dev/null &&
  adb pull /sdcard/window.xml "$out/opened-again.xml" > /dev/null &&
  grep -q 'text="Stop"' "$out/opened-again.xml"; do
  if [ $((SECONDS - since)) -gt 30 ]; then
    picture still-not-shown
    cat "$out/opened-again.xml"
    adb logcat -d | grep -iE "chromium|WebView|RustStdoutStderr|AndroidRuntime" | tail -40 || true
    fail "the app does not show the recording when it is opened again"
  fi
  sleep 2
done
density=$(adb shell wm density | tail -1 | grep -o '[0-9]*$')
height=$(adb shell wm size | tail -1 | grep -o '[0-9]*$')
tab=$(grep -o 'text="Home"[^>]*bounds="[^"]*"' "$out/opened-again.xml" | grep -o '[0-9]*\]"$' | tr -d ']"' | tail -1)
[ -n "$tab" ] || fail "the tabs are not there"
[ "$tab" -le $((height - 48 * density / 160)) ] || fail "the tabs lie under Android's own bar: $tab of $height"
own cat recorder.txt | grep -c "the interface got an answer" > /dev/null || fail "the interface did not reach the service"
echo "It showed the recording after 5 seconds and $((SECONDS - since)) more"

echo "End the app in the middle and open it again"
adb shell am force-stop "$id"
open_app
sleep 6
picture recovered
adb shell pidof "$id" > /dev/null || fail "the app did not stay open the last time"
# By itself, and without the speech model, because nobody talks in the beep.
fetch() {
  rm -rf "$out/service" "$out/recordings"
  mkdir -p "$out/service/audio/1" "$out/recordings"
  own cat recorder.txt > "$out/recorder.txt" || true
  local file
  for file in meetingnotes.db meetingnotes.db-wal audio/1/mic.wav; do
    own cat "service/$file" > "$out/service/$file" || true
  done
  for file in $(own ls -1 recordings | tr -d '\r'); do
    own cat "recordings/$file" > "$out/recordings/$file"
  done
}
since=$SECONDS
until fetch && meeting=$(python3 "$here/check_meeting.py" "$out/service" "$out/recordings"); do
  if [ $((SECONDS - since)) -gt 180 ]; then
    sed 's/^/log: /' "$out/recorder.txt"
    fail "the recording did not become a meeting: ${meeting:-}"
  fi
  sleep 2
done
echo "::notice::$meeting"
picture meeting
sed 's/^/log: /' "$out/recorder.txt"
for line in "the key was kept and removed" "a request over the internet: 200"; do
  grep -q "$line" "$out/recorder.txt" || fail "missing in the log: $line"
done

result=$(python3 "$here/check_beeps.py" "$out/recordings" --end closed --pauses 1 --at-least 20 2>&1) || fail "$result"
echo "::notice::$result"
log=$(adb logcat -d)
[[ $log != *"ANR in $id"* ]] || fail "the app did not respond for a while"
flags=$(adb shell dumpsys package "$id" | grep -E "^ *flags=")
if [[ $flags == *ALLOW_BACKUP* ]]; then
  fail "the recordings are not left out of the backup"
fi
echo "::notice::The recording went on with the screen locked and after the app was swiped away, a call paused it, it was kept, and its transcript was written after that"
