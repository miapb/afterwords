<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/logo-dark.svg">
  <img src="docs/images/logo-light.svg" width="760" alt="The AfterWords logo: a sound wave becomes notes. Decision: move the launch. To do: update the plan. Open: which date?">
</picture>

# Get your meeting summary AfterWords.

AfterWords records your meeting, transcribes it on your own PC and writes a summary<br>
with the decisions and action items. No bot joins the call.

<a href="https://github.com/miapb/afterwords/releases/latest"><img src="docs/images/download.svg" height="52" alt="Download for Windows"></a>

Free and open source, for 64-bit Windows 10 and 11, with a [test version for Linux](#linux-test-version)

[Website](https://miapb.github.io/afterwords/) &nbsp;·&nbsp; [Guide](GUIDE.md) &nbsp;·&nbsp; [Privacy](PRIVACY.md) &nbsp;·&nbsp; [What's new](https://github.com/miapb/afterwords/releases/latest) &nbsp;·&nbsp; [Ask or report](https://github.com/miapb/afterwords/issues)

[![CI](https://github.com/miapb/afterwords/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/miapb/afterwords/actions/workflows/ci.yml)
[![Security](https://github.com/miapb/afterwords/actions/workflows/security.yml/badge.svg?branch=dev)](https://github.com/miapb/afterwords/actions/workflows/security.yml)
[![Licence: Apache-2.0](https://img.shields.io/badge/licence-Apache--2.0-blue)](LICENSE)

</div>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="site/images/meeting-dark.webp">
  <img src="site/images/meeting-light.webp" alt="A meeting in AfterWords, with sample data: the summary with its decisions, and the transcript beside it.">
</picture>

## Talk now, read later

1. **Record.** Start a recording and hold the meeting as usual. AfterWords hears your microphone and the sound
   your PC plays, so it should work with Teams, Zoom and Google Meet.
2. **Transcribe.** The transcript is written on your PC while you talk, a few seconds behind on a PC with fast
   graphics. On a slow PC you can choose a service for it instead.
3. **Read.** When you stop, you get a summary with decisions and action items. Claude can write it, or a free
   model on your own PC, or [another engine you choose](#summary-engines).

## Useful long after the meeting

### “Didn’t we decide this already?”

Meetings that belong together share a decision log. It keeps what was agreed before, when, and in which meeting.

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="site/images/decision-log-dark.webp">
  <img src="site/images/decision-log-light.webp" width="760" alt="A decision log, with sample data. The release ships in March is marked as changed once, with its history. Another decision is dropped, and a third still stands.">
</picture>
</p>

### One list of what people said they would do

Action items from every meeting land on one page, with who took them and when they are due.

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="site/images/action-items-dark.webp">
  <img src="site/images/action-items-light.webp" width="760" alt="The Action items page, with sample tasks grouped by when they are due.">
</picture>
</p>

### Two people took notes, and they disagree

Paste in a colleague's notes and AfterWords shows where they differ from yours, with what was said in the
recording. You choose what is right, and get one combined summary.

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="site/images/differences-dark.webp">
  <img src="site/images/differences-light.webp" width="760" alt="The Differences tab, with sample data: you wrote six weeks, a colleague wrote four weeks, and the recording supports four.">
</picture>
</p>

### Also in the app

- **Ask about a meeting.** The answer points to the lines in the transcript it builds on.
- **Meeting types.** A 1-1, a retro and a customer meeting each get a summary with their own sections.
- **Standup log.** Each person's done, next and blockers, day by day.
- **Search everything.** Transcripts, summaries and notes from all your meetings.
- **Take it with you.** Word, PDF, Markdown, Obsidian and Logseq.
- **Notes without a recording.** Write your own, with screenshots in them.

## The sound stays on your PC, unless you choose a transcription service or back it up to a shared folder. The text might go online.

There is no AfterWords server, no account and no usage reporting. Your meetings are in one database file on
your own PC, and each person who uses the app has their own database and their own key.

| Stays on your PC | Goes online |
| --- | --- |
| The recording | The text of a meeting, your notes and your questions, to the engine you chose for summaries. With the engine On this PC, or Ollama on your PC, this is not sent anywhere |
| Turning speech into text, unless you choose a service for it, and telling speakers apart | The parts of a recording with speech, if you choose a transcription service. It is off until you do. Backups, with the text and the sound, and exports, if you pick a folder that is shared or synced |
| Your saved meetings | One-time downloads of the speech and speaker models, and of the summary model if you ask for it, a daily check for a new version, and a request to your calendar service if you connect a calendar |

[PRIVACY.md](PRIVACY.md) lists everything that leaves your PC, and when.

### Before you record

- Tell the other participants that the meeting is recorded.
- For work meetings, and for meetings with people outside your organisation, check what your employer
  allows, both for recording and for sending sound or text to a service outside your PC. If in
  doubt, use an engine that stays on the PC.
- You are responsible for what you record and where you send the sound and the text.

## Install

1. Download `AfterWords_<version>_x64-setup.exe` from the
   [download page](https://miapb.github.io/afterwords/) or the
   [latest release](https://github.com/miapb/afterwords/releases/latest).
2. Optional but recommended: check that the file is the one the release built (open "Check the download" below).
3. Run the installer. It installs for your user only and needs no administrator rights, and nothing
   else has to be installed first.
4. The installer is not code signed, so Windows shows "Windows protected your PC" the first time.
   Choose More info, then Run anyway. Only do this for a file you downloaded from the release page
   above.
5. Start the app and choose a summary engine on the first screen. You can change it later in Settings.
   [GUIDE.md](GUIDE.md#before-the-first-meeting-a-summary-engine) has the steps for each engine.

<details>
<summary><b>What you need</b></summary>

- Windows 10 or 11, 64-bit. Or, to try the test version, Linux on a 64-bit Intel or AMD processor, at
  least as new as Ubuntu 24.04, Fedora 40 or Debian 13, with PipeWire or PulseAudio (they all have one).
- About 420 MB for the app, about 830 MB for the speech model, which is downloaded the first time you
  record or transcribe, and about 120 MB for the speaker model, downloaded with the first meeting that
  gets speaker labels. The app also keeps a prepared copy of the speech model, about 210 MB with Intel
  graphics and less without, so that it starts faster.
- A microphone. The other participants are recorded from the computer's own audio, so no meeting bot
  joins the call.
- One [summary engine](#summary-engines). The free one that runs on your PC needs 24 GB of memory and about 13 GB
  of free disk space.

There is no Mac version yet.

</details>

<details>
<summary><b>Check the download</b></summary>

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

</details>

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

## Summary engines

The recording is transcribed on your PC, unless you choose a transcription service. The engine writes the summary from the transcript and
your notes, and the app shows where that text goes before it is sent.

| Engine | Where the text goes | What you need |
| --- | --- | --- |
| On this PC | Stays on this PC | 24 GB of memory and one download of 10 GB |
| Claude (API key) | Anthropic | Your own API key |
| OpenAI-compatible service, such as OpenAI, OpenRouter, Groq, Mistral or LM Studio | The service you choose, or the address you enter | A key from that service; LM Studio needs none |
| Ollama on this PC | Stays on this PC | Ollama installed separately, and a model |

<details>
<summary><b>Where keys are kept, and how to keep them safe</b></summary>

Keys are kept in Windows Credential Manager, never in a file. With no Claude key saved, the app uses
the key in the `ANTHROPIC_API_KEY` environment variable, if there is one (set it before starting the
app). It writes no summary with that key by itself until you have chosen Claude, in the setup or in Settings >
Engines. Use a key made for AfterWords alone, with a monthly spend limit in the Claude Console, so a
leaked key costs no more than that. Delete it there when you stop using the app.

</details>

## Good to know

<details>
<summary><b>Limits</b></summary>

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

</details>

<details>
<summary><b>Where things are kept, and how to remove them</b></summary>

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

</details>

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
