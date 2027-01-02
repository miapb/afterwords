# Windows installer and Linux AppImage

The Linux part is at the [end](#linux-appimage).

`build.ps1` makes one installer that runs on a Windows PC without Python, Node, Rust, uv or any
account: a per-user NSIS installer (no administrator rights) with the desktop app, a standalone Python
with the service and its packages, and `THIRD_PARTY_NOTICES.txt`.

## Prerequisites (build PC only)

- Windows 10 or 11, x64, with an internet connection for the first build.
- [uv](https://docs.astral.sh/uv/).
- Node 24 and npm, with `npm ci` run once in `ui/`.
- [CMake](https://cmake.org/) on `PATH`, for llama.cpp.
- Rust (stable, MSVC toolchain) and Visual Studio 2022 or later, or its Build Tools, with the C++
  workload. The build copies the Visual C++ runtime DLLs from Visual Studio's `VC\Redist` folder; its
  licence lets licensed users redistribute those files, so the person building needs a valid licence.

## Build

From the repository root, in PowerShell:

```
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

`-SkipTauri` stops after the runtime is staged and checked, without building the app.

The steps:

1. Downloads the pinned python-build-standalone archive (CPython 3.14, `install_only`, x86_64
   Windows) from the project's GitHub releases into `out\downloads`, once, and checks its SHA-256
   against the value in the script.
2. Builds the service wheel offline, with the build backend pinned by hash in
   `build-constraints.txt`, exports the locked versions from `service/uv.lock` (`uv export --locked`,
   with the extras `audio`, `openvino`, `secrets`, `claude-api`) and installs both into the bundled
   Python with `uv pip install --require-hashes`. Every uv call runs with `--no-config`, so a
   `uv.toml` or index setting on the build PC cannot change what goes in. Packages come from the uv
   cache or PyPI.
3. Removes what the app does not use: pip, CPython's build headers and import libraries (`*.lib`),
   `pythonw.exe`, Tk, IDLE and test modules, test folders of the small helper packages,
   `__pycache__` and `*.pdb`. `leave_out.py` deletes the parts of OpenVINO and sherpa-onnx that the app has no
   use for, after step 4, and checks that the rest loads. It stops the build when it does not find one.
4. Copies the Visual C++ runtime (`msvcp140*.dll`, `vcruntime140*.dll`) next to `python.exe`, because
   OpenVINO needs `msvcp140.dll`, which a clean Windows lacks. The build stops if a DLL from Visual
   Studio is older than the one that came with Python; the version used goes into the build output
   and the notices.
5. Downloads the pinned source and release of llama.cpp (checked against the SHA-256s in the script).
   `llama.py` builds its server without its web page, because that holds a logo that may not be used
   commercially, and takes the parts for the processors and the graphics chip from the release. They
   go in `runtime\llama`, with the Visual C++ runtime beside them. If CMake refuses `out\llama` after the
   checkout moved or Visual Studio changed, delete that folder. Then writes `runtime\meetingnotes-installed`, which
   tells the service it runs as an installed build. A new version of llama.cpp also changes
   `linux/build.sh`, `licenses\llama.cpp-LICENSE.txt` and `THIRD_PARTY.md`.
6. `notices.py` writes `THIRD_PARTY_NOTICES.txt` from the bundled tree's own package metadata and
   licence files, plus the licences in `licenses\` that would be missing: ONNX Runtime (sherpa-onnx
   ships its DLL without it), Zstandard (left out of the Linux build of Python) and llama.cpp. It stops the build if a package is GPL. `check_runtime.py` stops it if a left-out package
   (faster-whisper, PyAV, ctranslate2, torch, pyannote, the Claude Agent SDK), Tcl/Tk or
   `claude.exe` is in the tree, or if a binary imports a Visual C++ runtime DLL that is not bundled next to it. It also
   prints the ten largest folders.
7. Compiles every `.py` file to `.pyc` (`compileall --invalidation-mode unchecked-hash`). The app
   starts Python with `-B`, so it uses these files and never writes into the install folder, and
   the uninstaller can remove everything it installed.
8. `pack_pure.py` moves a few pure-Python packages (the Claude library, httpx, httpcore, h11,
   Starlette) into `site-packages\pure-packages.zip`, with their `.pyc` files beside the `.py` ones,
   and adds a `.pth` file so Python imports from it. The Claude library alone is thousands of small
   files, which the installer would otherwise write one by one. Their `.dist-info` folders stay on
   disk. A package goes on that list only if it is plain Python and reads no files beside itself; the
   build then imports each one and stops if it does not come from the zip.
9. Runs `npm run tauri:build` with `tauri.installer.json` merged in (NSIS, current-user install, the
   runtime and the notices as resources, and `installer-hooks.nsh`). The Tauri CLI downloads the
   NSIS tools itself on the first run. The hooks show one status line instead of every file name
   while installing and uninstalling.

The installer lands in `out\installer\` (git-ignored, like everything under `out\`).

## Releases

Public installers are built by GitHub Actions, not on a PC (`.github/workflows/release.yml`):

1. On `dev`, set the new version in `ui/package.json`, `ui/package-lock.json`,
   `ui/src-tauri/tauri.conf.json`, `ui/src-tauri/Cargo.toml` and `ui/src-tauri/Cargo.lock` (the
   `meetingnotes-shell` package; the build stops if it was missed), and in `service/pyproject.toml`,
   `service/uv.lock` and `quality/uv.lock` (the `meetingnotes` package). Then run
   `node packaging/changelog.mjs release 0.2.0`: it gathers the files in `changelog.d/` into a dated section
   in `CHANGELOG.md` and removes them. Read that section through as someone who uses the app would.
2. Compare `README.md`, `GUIDE.md` and the download page (`site/`) with the changelog section for this
   version, and update what no longer fits, on `dev`: the text, the privacy table on the page (from
   `PRIVACY.md`), and the pictures when the app looks different. The commands are `docs:images`,
   `site:images` and `site:guide`, see `ui/README.md`.
3. Run the checks under "Before each shared build" below.
4. Open the pull request from `dev` to `main`. It also runs **Release check**, about an hour: the tests of the
   whole app in the installed Windows app with an update from the last release, the recordings, the same call in
   every language with its summary (`e2e/README.md`), the Linux app, and the summaries of the meetings kept apart
   (`quality/summaries/README.md`). Its last job, "Ready for a release", has one table and is red when a part is.
   To know earlier, start Actions > **Release check** > Run workflow on `dev`. Merge the pull request when all is
   green. The new version in `ui/package.json` then starts `release.yml`; a merge without
   a new version builds nothing. Do not make the tag yourself: GitHub makes it when the draft is published.
5. The workflow checks that the versions and the changelog match and that the version has no tag yet, runs
   `build.ps1` on a Windows runner and `linux/build.sh` on a Linux one, writes `SHA256SUMS.txt`, tests both files (below), signs them with
   the updater key, writes `latest.json`, attests the installer's build provenance and opens a draft
   release with the changelog section as its notes. If a run fails for a passing reason, delete the
   draft if there is one (a failed Linux build still leaves one for Windows) and choose Re-run failed
   jobs, or Re-run all jobs after a week, when the Linux build is no longer stored. If the version needs a fix before it is published, merge the fix into `main`, cancel the run
   if it is still going, delete the draft if there is one, and start Actions > Release > Run workflow on
   `main`. Otherwise there can be two drafts with the same version.
6. Install the draft's installer on a clean PC, then publish the release. Publish it as a normal
   release, not a pre-release (that is for test versions, below): installed apps read `latest.json` from
   the latest release, and GitHub leaves pre-releases out of that.
7. Publishing also puts the download page online from `main` (`.github/workflows/pages.yml`). Check that
   the run went through and open <https://miapb.github.io/afterwords/>. To update the page between
   releases, start the Download page workflow by hand, on `main`.
8. Publishing starts **After a release** too. It checks the published files, their attestation and the
   download page, and lets the version before update itself to this one. When it fails, installed apps may
   not be able to update.

### A patch

A patch, such as 0.6.1, is the released version with one fix that can't wait, and nothing else. `CLAUDE.md` says which
faults get one. Everything in `dev` waits for the next version as before.

**For a security hole,** stop before step 1 and agree with Mia how to do it. Nothing that is pushed before the release
may say what the hole is: not the branch name, a commit, a test, a changelog entry or the pull request. Mia adds the
`security` entry at the release.

1. Branch from `main`, not from `dev`: `git switch -c fix/<issue>-<few-words> origin/main`. `main` must be the last
   published version.
2. Make the fix, with a test that fails without it and a file in `changelog.d/`. If `dev` has the fix already, take over
   only that, and check that it needs nothing else from `dev`. Take nothing else along, also no package updates,
   unless the fix is one.
3. Set the version, the last number one higher, and make the changelog section, as in step 1 under "Releases".
   Change `README.md`, `GUIDE.md` and the download page only when the fix makes them wrong.
4. Run the checks under "Before each shared build" below. Ask Mia when they find something that the patch doesn't touch.
5. Have it reviewed, then open the pull request to `main`. It runs **Release check** on the patch, with an update
   from the last release. Then go on from step 4 under "Releases": merging, the draft, publishing and the checks
   afterwards are the same.
6. The same day, bring `main` back into `dev` with a pull request. Keep what is in `changelog.d/` in `dev`, but delete
   the entry of this fix if it has one. Put the patch's section in `CHANGELOG.md` above the version before it. Run the
   test of the fix there: the code around it can be different in `dev`.
7. Testers who have a test version are not offered the patch. Make a new test version the same day (below).

**Migrations.** The app remembers only the highest number a database has had, and leaves out every file with that
number or a lower one. If `dev` has 050 and a patch takes 050 or 051, people with the patch never get `dev`'s 050.
So:

- Compare `service/src/meetingnotes/db/migrations/` in `main` and `dev` first. When `dev` has a file that `main`
  doesn't, the patch gets no migration. Mend the fault without one.
- When both have the same files, the patch may take the next number. Bring it into `dev` before any other migration
  goes in there.
- The words the app finds action items with have a number of the same kind, the highest `version` in
  `service/src/meetingnotes/core/summary_words.py`. When `dev` has a higher one than `main`, a patch adds or changes no
  words at all. When they are the same, new words get the next number and go into `dev` before other new words.

### Test versions

A test version is for people who help to test: they get it before the release, and nobody else is offered it.
The number is that of the release to come with `-beta.` and a count, such as `0.5.0-beta.1`, then
`0.5.0-beta.2`. The updater puts those before `0.5.0`, so testers get the release as their next update.

1. Start Actions > **Test version** > Run workflow on `dev`, with the next number. Nothing in `dev` changes: the
   workflow writes the number, and what waits in `changelog.d/` as the notes, only into the copy it builds
   (`packaging/test-version.mjs`). It then builds, tests and signs like a release and opens a draft.
2. Read the draft and publish it. Leave **Set as a pre-release** on. To build the same number again, delete its
   draft first, or there are two and the old one can be published by mistake.
3. Publishing starts **After a release**, which checks the files, and that everyone else is still given the last
   release.

A test version reaches nobody by mistake: GitHub never takes a pre-release for the latest release, which is
where installed apps look, and it has no `latest.json`, only a `latest-test.json`.

- To take a test version back, delete its release. Nobody is offered it any more; who has it keeps it until the
  next one, so make that soon, with a higher number.
- A database migration that has been in a test version is as fixed as one in a release: never change it.
- When a release comes out in between, such as 0.4.1 while testers have `0.5.0-beta.2`, testers are not offered
  it, because its number is lower. Make a new test version with the same fixes on the same day.

### The installer test

`test_installer.mjs` runs on a clean Windows runner after the build. When it fails, nothing is signed
and there is no draft release. It installs silently, loads the libraries the service imports only when
it needs them, starts the app, waits until the window and the service answer, ends the app and
uninstalls. Then it installs the latest published version, makes a meeting with notes, installs the
new version over it and checks that the window shows that meeting and its notes are unchanged. Last,
it backs up that meeting and one with a made-up sound file, changes one and deletes the other, restores
the backup through the app's own restart, and checks that meetings, notes and audio are as they were.

The run keeps the app's logs and pictures of its window under Artifacts, `installer-test`. The test
does not click through the installer's windows. Recording, the restore dialog and the update from inside
the app are tested by **Installed Windows app**. Do not run it on your own
PC: it deletes AfterWords and its data, and stops if it finds them.

### The updater key

Installed apps update themselves (Settings > Updates, and a look once a day) and only run an
installer whose signature matches the public key in `ui/src-tauri/tauri.conf.json`
(`plugins.updater.pubkey`). This key is separate from Windows code signing and costs nothing. Make it
once, on your own PC:

```
cd ui
npx tauri signer generate -w "$HOME/.tauri/afterwords-updater.key"
```

Choose a password when asked. Then:

- Put the public key (the text in `afterwords-updater.key.pub`) in `plugins.updater.pubkey` in
  `tauri.conf.json` and commit it. It is public on purpose.
- Add two repository secrets (Settings > Secrets and variables > Actions):
  `TAURI_SIGNING_PRIVATE_KEY` with the content of `afterwords-updater.key`, and
  `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` with its password.
- Keep a copy of the private key and the password in your password manager. Never commit them. If the
  key is lost, installed apps can no longer update and everyone must install the next version by hand.

The release workflow stops while the public key is the placeholder or the secret is missing, and it
checks each signature against the public key before the draft is made. Only the `sign` job sees the
private key: it has no write permission, and from the repository it takes only `signer/`, whose
lockfile pins the Tauri CLI by hash. When you change the Tauri CLI in `ui/`, set the same version in
`signer/package.json` and run `npm install --package-lock-only` there; CI fails when they differ.

The Visual C++ runtime DLLs come from the Visual Studio on the runner image. A build on your own
PC with `build.ps1` is for testing.

## Before each shared build

Testers may send their logs, and each build ships third-party code and models. Run these before an
installer goes to anyone:

1. Logs hold no meeting content. Record a meeting, then summarize, ask, and export it, and run
   `uv run python scripts/check_logs.py` in `service/`. It reads the meetings database and looks
   for titles, names, tags, action items, questions and lines of notes, summaries and transcripts
   in the app's log folder. It prints only where a match is; exit code 1 means it found one.
2. `npm audit` in `ui/`: no high or critical findings left unexplained.
3. `pip-audit` for the service, on the locked versions:
   `uv export --frozen --all-extras --no-dev --no-emit-project --no-hashes -o req.txt`, then
   `uvx pip-audit -r req.txt --no-deps --disable-pip`. Drop the lines for Python below 3.12 and for
   macOS first; pip-audit refuses a package listed twice.
4. `THIRD_PARTY.md` names everything the installer bundles and every model the app downloads. The
   build writes `THIRD_PARTY_NOTICES.txt` itself and stops on a GPL licence; read its flags.

## What is in the installer

| Part | Why |
| --- | --- |
| `afterwords.exe` | The desktop shell; starts `runtime\python.exe -I -B -m meetingnotes.cli serve` |
| `runtime\` | CPython with the service and the extras above |
| `THIRD_PARTY_NOTICES.txt` | Licences of everything bundled |

The own-key Claude engine, an
OpenAI-compatible service and Ollama work. The speech model (about 830 MB) and the speaker label models are downloaded on first use.

## Installing over an older version

`installer-hooks.nsh` clears the old `runtime\` before the new one is copied, so packages the old
version had cannot stay behind. It only does this when `runtime\meetingnotes-installed` sits next to
`python.exe`, and only after Tauri's own check has closed the app and its Python service (or the
person cancelled, which stops the installer). The folder is first renamed to `runtime.old`; if a file
in it is still in use, the rename fails and the installer stops without deleting anything. The hook
uses Tauri's `CheckIfAppIsRunning` macro, which is internal to Tauri's NSIS template; check the hook
when Tauri is upgraded.

An update from inside the app runs the same installer without questions (passive mode). Before it
starts, the app does what Quit does: it saves typed notes, asks before stopping a recording, a backup or
queued work, and stops its service cleanly. In passive mode Tauri's check ends a process that is still running
without asking, so the service must already be stopped by then; `update_and_restart` in
`ui/src-tauri/src/lib.rs` makes sure of that.

## What stays after uninstalling

The uninstaller removes the app folder. It leaves the person's own data and the downloaded models:

| What | Where | Size |
| --- | --- | --- |
| Meetings, notes, settings, speaker models, OpenVINO cache | `%LOCALAPPDATA%\MeetingNotes` | varies |
| API keys and tokens | Windows Credential Manager, entries ending in `@MeetingNotes` | tiny |
| Speech model | `%USERPROFILE%\.cache\huggingface\hub\models--OpenVINO--whisper-large-v3-turbo-int8-ov` (or under `HF_HUB_CACHE` / `HF_HOME` if set) | about 830 MB |

To remove them, delete those folders. The Hugging Face cache may hold models of other programs; delete
only the `models--OpenVINO--whisper-...` folder there.

## Known limits

- Not code signed: Windows SmartScreen shows "Windows protected your PC" with "Unknown publisher"
  when the installer is first run. The person chooses More info, then Run anyway. Some company PCs
  block unsigned installers outright.
- No update check. A silent install (`/S`) over a running copy closes it, replaces `runtime\` and
  starts cleanly; a silent uninstall removes the app folder and its uninstall entry and keeps the
  data. The installer's own windows have not been clicked through.
- The installer needs the WebView2 runtime (part of Windows 11); on a PC without it, the installer
  downloads Microsoft's bootstrapper.

## Linux AppImage

`linux/build.sh` makes one file that runs on Linux (x86_64) without installing anything. Build it on
Ubuntu 24.04: the app starts only on systems with a glibc at least as new as the build's, and
`check_runtime.py` refuses anything newer than that release has.

You need uv, Node 24, Rust, CMake, and these packages:

```
sudo apt install libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good
```

Run `npm ci` in `ui/`, then `packaging/linux/build.sh`. `--runtime-only` stops after the runtime. The
steps are those of `build.ps1`, with these differences:

- `Removing what the app does not use` also drops the Berkeley DB module, for its licence.
- Tauri makes an AppImage without the Python runtime. Its helper linuxdeploy changes every library it
  finds, which breaks the Python packages. `linux/pack.sh` then adds the runtime, leaves out a GPL
  library the app has no use for, lists the Ubuntu packages in the notices and makes the file again.
- Tauri uses helpers that it downloads itself. `build.sh` puts them in Tauri's cache first,
  with fixed versions and hashes, and stops when Tauri fetched another one. After an update of the Tauri
  CLI, run "Linux app" under Actions by hand: it can mean new versions at the top of `build.sh`.
- `linux/tauri.appimage.json` lists the few GStreamer parts needed to play a clip of a speaker. Without
  them WebKitGTK plays no sound.
- The start script inside the image points the libraries, among others through `LD_LIBRARY_PATH`, to the
  image. The shell takes that out again for the service (`ui/src-tauri/src/appimage.rs`), which uses
  the system's sound library.

`linux/test-appimage.sh <file>` starts the AppImage on a virtual screen with its own home folder and
sound server, records a test tone on both tracks, and closes the window. The Linux app workflow
(`.github/workflows/linux.yml`) builds and tests on every pull request that changes a part of the image,
and can be run by hand to get a test version. It does not test transcription, a real sound card,
Wayland or the update; the update was tried once by hand with a test key.

When the Linux app does not build or pass its test, the release goes on with Windows alone: the run shows
a warning, and the draft and `latest.json` have no Linux file. Linux apps then stay on their version until
a later release has one. Take the Linux lines out of the notes before publishing such a draft.
