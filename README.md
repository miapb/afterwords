# AfterWords

[![CI](https://github.com/miapb/afterwords/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/miapb/afterwords/actions/workflows/ci.yml)
[![Security](https://github.com/miapb/afterwords/actions/workflows/security.yml/badge.svg?branch=dev)](https://github.com/miapb/afterwords/actions/workflows/security.yml)
[![Licence: Apache-2.0](https://img.shields.io/badge/licence-Apache--2.0-blue)](LICENSE)

A desktop app for Windows, with a test version for Linux, that records a meeting, transcribes it on your PC and writes a summary with
action items. You can also take notes without recording, compare your notes with the recording, ask
questions about a meeting and search across all of them.

Your meetings are stored in one database file on your own PC. Nothing is shared between people who use the
app: each person has their own database and their own engine key.

![A meeting in AfterWords, with sample data](docs/images/meeting.png)

The [download page](https://miapb.github.io/afterwords/) shows what it does and how to get started. How
to use it is in [GUIDE.md](GUIDE.md).

## What you need

- Windows 10 or 11, 64-bit. Or, to try the test version, Linux on a 64-bit Intel or AMD processor, at
  least as new as Ubuntu 24.04, Fedora 40 or Debian 13, with PipeWire or PulseAudio (they all have one).
- About 540 MB for the app, about 830 MB for the speech model, which is downloaded the first time you
  record or transcribe, and about 120 MB for the speaker model, downloaded with the first meeting that
  gets speaker labels.
- A microphone. The other participants are recorded from the computer's own audio, so no meeting bot
  joins the call.
- One summary engine, see below. The free one that runs on your PC needs 24 GB of memory and about 13 GB of
  free disk space.

There is no Mac version yet.

## Install

1. Download `AfterWords_<version>_x64-setup.exe` from the
   [download page](https://miapb.github.io/afterwords/) or the
   [latest release](https://github.com/miapb/afterwords/releases/latest).
2. Optional but recommended: check that the file is the one the release built (see below).
3. Run the installer. It installs for your user only and needs no administrator rights, and nothing
   else has to be installed first.
4. The installer is not code signed, so Windows shows "Windows protected your PC" the first time.
   Choose More info, then Run anyway. Only do this for a file you downloaded from the release page
   above.
5. Start the app and choose a summary engine on the first screen. You can change it later in Settings.
   [GUIDE.md](GUIDE.md#before-the-first-meeting-a-summary-engine) has the steps for each engine.

### Linux (test version)

It has been tried with test tones on a virtual screen, not yet with real meetings on many computers.
Please [say how it goes](https://github.com/miapb/afterwords/issues).

1. Download `AfterWords_<version>_amd64.AppImage` from the
   [latest release](https://github.com/miapb/afterwords/releases/latest) and put it where it can stay,
   such as a folder `Applications` in your home folder. Updates replace that file.
2. Allow it to run: right-click the file, Properties, and turn on "Executable as Program", or
   `chmod +x AfterWords_*.AppImage`.
3. Open it. Nothing is installed, and removing the app is deleting the file.

Keys need a password store: GNOME Keyring, KWallet or KeePassXC. On GNOME, which shows no tray icons by
itself, closing the window quits the app.

### Check the download

Each release lists the SHA-256 of its files in `SHA256SUMS.txt`. On Linux, with both files in the same
folder, run `sha256sum --ignore-missing -c SHA256SUMS.txt`. In PowerShell, in the folder you downloaded to:

```
Get-FileHash .\AfterWords_0.5.0_x64-setup.exe -Algorithm SHA256
```

The `Hash` it prints must match the hash in `SHA256SUMS.txt` (upper or lower case does not matter).
Or let PowerShell compare them, with both files in the same folder:

```
(Get-FileHash .\AfterWords_0.5.0_x64-setup.exe).Hash -eq (Get-Content .\SHA256SUMS.txt).Split(' ')[0]
```

It prints `True` when they match. The installer is built by GitHub Actions
from the tagged code, and the build is attested, so with the [GitHub CLI](https://cli.github.com/), signed in with
`gh auth login`, you can also check where it came from:

```
gh attestation verify .\AfterWords_0.5.0_x64-setup.exe --repo miapb/afterwords
```

## Summary engines

The recording is always transcribed on your PC. The engine writes the summary from the transcript and
your notes, and the app shows where that text goes before it is sent.

| Engine | Where the text goes | What you need |
| --- | --- | --- |
| On this PC | Stays on this PC | 24 GB of memory and one download of 10 GB |
| Claude (API key) | Anthropic | Your own API key |
| OpenAI-compatible service, such as OpenAI, OpenRouter, Groq, Mistral or LM Studio | The service you choose, or the address you enter | A key from that service; LM Studio needs none |
| Ollama on this PC | Stays on this PC | Ollama installed separately, and a model |

Keys are kept in Windows Credential Manager, never in a file. With no Claude key saved, the app uses
the key in the `ANTHROPIC_API_KEY` environment variable, if there is one (set it before starting the
app). It writes no summary with that key by itself until you have chosen Claude, in the setup or in Settings >
Engines. Use a key made for AfterWords alone, with a monthly spend limit in the Claude Console, so a
leaked key costs no more than that. Delete it there when you stop using the app.

## Before you record

- Tell the other participants that the meeting is recorded.
- For work meetings, and for meetings with people outside your organisation, check what your employer
  allows, both for recording and for sending the text to an engine that is not on your PC. If in
  doubt, use an engine that stays on the PC.
- You are responsible for what you record and where you send the text. `PRIVACY.md` lists what
  leaves your PC and when.

## Where things are kept

| What | Where |
| --- | --- |
| Meetings, notes, summaries, and the audio until it is deleted (24 hours after transcription by default) | `%LOCALAPPDATA%\MeetingNotes` |
| Speech model | `%USERPROFILE%\.cache\huggingface\hub\models--OpenVINO--whisper-large-v3-turbo-int8-ov` |
| Summary model, if you downloaded it (10 GB) | `%LOCALAPPDATA%\MeetingNotes\models` |
| Keys | Windows Credential Manager |

On Linux the first is `~/.local/share/MeetingNotes`, with the summary model in it, the second is under
`~/.cache/huggingface/hub`, and keys are in the desktop's password store.

Uninstalling removes the app and leaves these in place. To remove them too, delete the `MeetingNotes`
folder and the speech model folder (not the whole `huggingface` folder, which other programs may use),
and remove the `MeetingNotes` entries in Credential Manager. The folder and the entries keep the app's
earlier working name, MeetingNotes, so meetings recorded before the rename stay where they were.
To free only the 10 GB of the summary model, choose **Remove the model** in Settings > Engines before you
uninstall.

Settings has a backup of your meetings, settings and audio, made every week by itself once you choose a
folder, and whenever you press Back up now. It does not include keys. Restore, in the same place, goes back
to a backup and can be undone for 30 days. The app also copies its database, without audio, once a day on
the same drive.

## Limits

- No Mac version, and the Linux version is a test version. Transcription speed depends on the PC. It is fastest with an Intel graphics
  chip; without one it can take as long as the meeting or longer.
- A transcript has mistakes, more so with poor sound, several people talking at once, and names. Read
  a summary before you rely on it.
- Telling the other participants apart ("Label speakers") takes a little extra time and can mix people
  up. It is on from the start; turn it off in Settings > Speaker labels.
- The speech model has to be downloaded once, during the setup or at the first transcription, which needs
  an internet connection.
- Some company PCs block installers that are not code signed.
- The app looks for a new version once a day, but installs it only when you choose Restart and update.
  Version 0.1.0 cannot do this: install a newer version by hand once.
- Old meetings are kept until you delete them, unless you turn on the rules under Settings, Old
  meetings.

## Help and contributing

- Questions, bugs and ideas: [Issues](https://github.com/miapb/afterwords/issues). Please never paste
  meeting content or keys there.
- Security problems: privately, as [SECURITY.md](SECURITY.md) describes.
- Code: [CONTRIBUTING.md](CONTRIBUTING.md). Everyone taking part follows the
  [Code of Conduct](CODE_OF_CONDUCT.md).
- What changed in each version: [CHANGELOG.md](CHANGELOG.md).

## For developers

- `service/`: the local service (Python), see `service/README.md`.
- `ui/`: the interface and the desktop shell, see `ui/README.md`.
- `packaging/`: how the installer is built, see `packaging/README.md`.
- `THIRD_PARTY.md`: the libraries and models the app uses, with their licences.

The code is under the Apache License 2.0, see `LICENSE`. It is provided as is, without warranty, and
nothing in this repository is legal advice.
