#!/usr/bin/env bash
# Starts the built AppImage on a virtual screen, records a test tone through the app, and quits it.
#
#   packaging/linux/test-appimage.sh <AfterWords_x.y.z_amd64.AppImage> [work folder]
#
# Needs xvfb, openbox, xdotool, wmctrl, imagemagick, dbus, pulseaudio and its utilities, curl and jq. It
# uses its own home folder and sound server, so it touches nothing of yours. The app's logs and
# pictures of its window are left in the work folder. Exits 1 at the first thing that is wrong.
set -euo pipefail

image="$(realpath "$1")"
inner="$(realpath "$0")"
work="$(mkdir -p "${2:-/tmp/afterwords-appimage-test}" && realpath "${2:-/tmp/afterwords-appimage-test}")"
if [ -z "${AFTERWORDS_TEST_INNER:-}" ]; then
  export AFTERWORDS_TEST_INNER=1
  exec xvfb-run -a -s '-screen 0 1440x900x24' dbus-run-session -- "$0" "$image" "$work"
fi

step() { echo "==> $*"; }
fail() { echo "FAILED: $*" >&2; exit 1; }
picture() { import -window root "$work/$1.png"; }
# until_true <seconds> <what> <command...>
until_true() {
  local end=$((SECONDS + $1)) what="$2"
  shift 2
  until "$@"; do
    [ "$SECONDS" -lt "$end" ] || { picture failed || true; fail "Waited for $what"; }
    sleep 0.5
  done
}

home="$(mktemp -d)"
export HOME="$home" XDG_RUNTIME_DIR="$home/run" GDK_BACKEND=x11 WEBKIT_DISABLE_DMABUF_RENDERER=1
export NO_AT_BRIDGE=1 HF_HUB_OFFLINE=1 APPIMAGE_EXTRACT_AND_RUN=1
unset XDG_DATA_HOME XDG_CONFIG_HOME XDG_CACHE_HOME XDG_STATE_HOME
mkdir -m 700 "$XDG_RUNTIME_DIR"
app=''
sound=''
cleanup() {
  # Only what this script started.
  [ -z "$app" ] || kill "$app" 2>/dev/null || true
  [ -z "$sound" ] || kill "$sound" 2>/dev/null || true
  find "$home" -name '*.log' -exec cp {} "$work/" \; 2>/dev/null || true
  rm -rf "$home"
}
trap cleanup EXIT

step 'Starting a sound server with a test microphone'
# Run as root only in a container, where PulseAudio warns but works.
pulseaudio --daemonize=no --exit-idle-time=-1 -n -L module-native-protocol-unix \
  -L 'module-null-sink sink_name=speakers' -L 'module-null-sink sink_name=voice' \
  -L 'module-remap-source master=voice.monitor source_name=microphone' > "$work/pulseaudio.log" 2>&1 &
sound=$!
until_true 20 'the sound server' pactl info > /dev/null 2>&1
pactl set-default-sink speakers
pactl set-default-source microphone
openbox > /dev/null 2>&1 &

step "Starting $(basename "$image")"
"$image" > "$work/app-output.txt" 2>&1 &
app=$!
service=''
find_service() {
  kill -0 "$app" 2>/dev/null || fail "The app ended by itself: $(tail -5 "$work/app-output.txt")"
  # Only the one with this test's home folder: you may have AfterWords open yourself.
  local pid
  for pid in $(pgrep -f 'meetingnotes.cli serve --port'); do
    if tr '\0' '\n' < "/proc/$pid/environ" 2>/dev/null | grep -qx "HOME=$home"; then
      service="$pid"
      return 0
    fi
  done
  return 1
}
until_true 60 'the service to start' find_service
environment() { tr '\0' '\n' < "/proc/$service/environ"; }
token="$(environment | sed -n 's/^MEETINGNOTES_TOKEN=//p')"
port="$(tr '\0' '\n' < "/proc/$service/cmdline" | grep -A1 -x -- --port | tail -1)"
api() {
  curl --fail --silent --show-error --max-time 60 -X "$1" -H "Authorization: Bearer $token" \
    -H 'Content-Type: application/json' ${3:+-d "$3"} "http://127.0.0.1:$port$2"
}
until_true 60 'the service to answer' api GET /health > /dev/null 2>&1
until_true 30 'the window' sh -c 'wmctrl -l | grep -q AfterWords'
sleep 3
picture window

step 'The service sees the system, not the libraries in the image'
root="$(realpath "/proc/$service/exe" | sed 's|/usr/lib/AfterWords/.*||')"
[ -f "$root/usr/lib/AfterWords/runtime/meetingnotes-installed" ] || fail "The service runs from $root"
leaked="$(environment | grep -F "$root" || true)"
[ -z "$leaked" ] || fail "Folders of the image in the service's environment: $leaked"
# What the service imports only when it needs it, so a start alone does not show that it is there.
OPENVINO_TELEMETRY_OPTOUT=1 "$root/usr/lib/AfterWords/runtime/bin/python3" -I -B -c \
  'import anthropic, huggingface_hub, keyring, openvino, openvino_genai, sherpa_onnx, soundfile, secretstorage
assert "CPU" in openvino.Core().available_devices' || fail 'A package in the runtime does not work'

step 'A summary with the program for the model on this PC'
if [ -n "${SMALL_SUMMARY_MODEL:-}" ]; then
  "$root/usr/lib/AfterWords/runtime/bin/python3" -I -B "$(dirname "$inner")/local_summary.py" "$SMALL_SUMMARY_MODEL" \
    || fail 'The summary was not written'
else
  echo '    Left out: SMALL_SUMMARY_MODEL does not name a model'
fi

step 'Recording a test tone'
tone="$home/tone.wav"
"$root/usr/lib/AfterWords/runtime/bin/python3" -I -B -c '
import sys, numpy, soundfile
t = numpy.arange(16000 * 4) / 16000
soundfile.write(sys.argv[1], 0.3 * numpy.sin(2 * numpy.pi * 440 * t), 16000)' "$tone"
api POST /recording/start '{}' > /dev/null
paplay --device=voice "$tone" & paplay --device=speakers "$tone"
sleep 1
picture recording
api POST /recording/stop '{}' > /dev/null || fail 'The recording did not stop'
sleep 2
"$root/usr/lib/AfterWords/runtime/bin/python3" -I -B -c '
import pathlib, sys, numpy, soundfile
files = sorted(pathlib.Path(sys.argv[1]).rglob("*.wav"))
files = [f for f in files if f.name != "tone.wav"]
assert len(files) == 2, f"expected two tracks, found {files}"
for f in files:
    sound, rate = soundfile.read(f)
    loud = float(numpy.abs(sound).max())
    print(f"    {f.name}: {len(sound) / rate:.1f} s, loudest {loud:.2f}")
    assert len(sound) / rate > 3.5 and loud > 0.1, f"{f} has no tone"' "$home/.local/share" \
  || fail 'The recording does not hold the tone on both tracks'

step 'Closing the window'
wmctrl -c AfterWords
# The recording waits for the speech model, which is not downloaded here, so the app asks "Quit anyway?".
sleep 2
picture closing
xdotool key alt+y
gone() { ! kill -0 "$app" 2>/dev/null && ! kill -0 "$service" 2>/dev/null; }
until_true 40 'the app and its service to end' gone
app=''
step 'All good'
