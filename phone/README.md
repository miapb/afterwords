# AfterWords on a phone

AfterWords as an app of its own on iPhone and Android: it records with the screen locked, writes out what was said on the
phone itself, and summarizes with the engine the person chose. It is a test app, not released, and it doesn't share
meetings with the PC yet. See issue 107.

The interface is the PC app's (`ui/`), built with `npm run build:phone` there. `ui/src/phone/` has what only a phone has,
`isPhone()` tells the two apart, and rules under `:global(:root[data-phone])` give the phone's sizes. The PC app's service
runs inside the app, without an open port.

| Folder | What |
| --- | --- |
| `src-tauri/` | The small Tauri shell around it |
| `recorder/core/` | Rust, the same for both phones: the WAV file, the clock, the gaps and the repair |
| `recorder/ios/` | Swift: the microphone, calls, headphones, notifications |
| `recorder/android/` | Kotlin: the same for Android, with a service that keeps the recording going |
| `recorder/src/` | Rust between the interface, the phone's code and the core |
| `speech/` | Rust around whisper.cpp: fetches the speech model and writes the transcripts |

## How it records

- One WAV file, 16 kHz in one channel, about 115 MB an hour, and a small JSON file beside it. Both are forced to the
  disk every 5 seconds. If the app is closed in the middle, the next start repairs the file and says so.
- Every piece of sound comes with the time it was captured. Time without sound is filled with silence, so what follows
  stands at the right time. It is counted as lost, or as a pause when the phone took the microphone for a call.
- Android keeps the recording going when the app is swiped away. An iPhone ends it, and the next start repairs the file.
- The recordings are left out of the phone's backup, and Android doesn't move them to a new phone.
- The log (`recorder.txt`) says what happened and when. It never holds sound, names or the name of a recording.

## How it writes transcripts

- By itself after each recording, one at a time, the newest first. Nothing has to be pressed. What was recorded before
  the speech model came is written after the download.
- What was said is saved beside the recording (`<id>.text.json`) after each half minute of talk, so a transcript that
  was cut off goes on where it was. It is deleted with the recording.
- It waits while something is recorded: the recording needs the phone more.
- **iPhone:** iOS lets no app use the graphics chip while the phone is locked or another app is open, and without it the
  model takes many times as long. So AfterWords stops at once then, lets the model go and goes on when it is opened. The
  screen stays on by itself while it writes.
- **Android:** a service with a notification keeps it going with the phone locked, in another app and after AfterWords
  is swiped away, for at most six hours a day.
- A stretch that ended the app three times is left alone until someone presses Try again.

## Checks

On any computer (on Linux with `libwebkit2gtk-4.1-dev` and `librsvg2-dev`):

```
npm ci
npm --prefix ../ui ci
npm run build
scripts/get-python.sh host
python3 -m unittest scripts/test_check_beeps.py
cargo clippy --locked --workspace --all-targets --all-features -- -D warnings
cargo test --locked --workspace
```

On a Mac with Xcode 27 and Rust, this starts it in the simulator:

```
rustup target add aarch64-apple-ios-sim
npm run ios:init
npm run tauri ios dev
```

On any computer with Java 21, Rust and the Android SDK (`ANDROID_HOME`, with the NDK in `NDK_HOME`), this starts it on
a connected Android phone (10 or newer) or in the emulator:

```
rustup target add aarch64-linux-android x86_64-linux-android
npm run android:init
npm run tauri android dev
```

GitHub runs both for every change in this folder, with a built-in beep in place of the microphone
(`scripts/simulator-test.sh`, `scripts/emulator-test.sh`).

## The long test

`python3 scripts/check_beeps.py --make beeps.wav` makes 3 hours of beeps. Play it on the PC, record it with the phone
locked, share the recording and run `python3 scripts/check_beeps.py recording.wav`. It tells which beeps are missing or
moved.

## Icon

`src-tauri/icons-src/` has the PC app's icon in the forms the phones want: a full square for iPhone, and a front, a back and
a one-color picture for Android. `ios:init` and `android:init` make all sizes from `icons.json`. When
`ui/src-tauri/icons-src/app.svg` changes, change these too.

## TestFlight

`.github/workflows/phone-testflight.yml` builds the app and, once the maintainer approves it, signs it and sends it to
Apple. It runs for `dev` and for branches named `test/phone-...`. The environment `testflight` must allow only those
branches and require a review. A new `test/phone-...` branch starts it only when its push holds a new commit that changes
something in `phone/`. In App Store Connect the app is called "AfterWords: Meeting Notes". The environment holds:

| Secret | What |
| --- | --- |
| `IOS_CERTIFICATE_P12` | The Apple Distribution certificate with its key, as base64 |
| `IOS_CERTIFICATE_PASSWORD` | The password of that file |
| `IOS_PROFILE` | The App Store profile for `app.afterwords.phone`, as base64 |
| `APP_STORE_CONNECT_KEY` | The text of the `.p8` file, for a key with the Developer role |
| `APP_STORE_CONNECT_KEY_ID` | Its id |
| `APP_STORE_CONNECT_ISSUER_ID` | The issuer id beside it |
