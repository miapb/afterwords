# meetingnotes service

The local service of AfterWords. It records a meeting as two audio tracks (your microphone
and the computer audio), transcribes them on this PC with OpenVINO, merges them into one
transcript and writes a summary with the chosen engine (Ollama on this PC, Claude with your
own API key, or any OpenAI-compatible service). Everything is stored in one SQLite file. A command-line tool drives it today; the desktop app
will use the small HTTP API that `meetingnotes serve` starts.

## Install

The Windows installer (`packaging/README.md`) ships its own Python with the service and the extras
`audio`, `openvino`, `secrets` and `claude-api`.
In that build (a `meetingnotes-installed` file next to `python.exe`, read by `runtime.py`) the
messages that would name a `uv sync` command say what to do there instead.
The installer is not code signed, so Windows SmartScreen shows "Windows protected your PC" the first
time it runs (More info, then Run anyway).

The speech model (about 830 MB) is downloaded on first use into the Hugging Face cache under the
user's profile, `%USERPROFILE%\.cache\huggingface\hub\models--OpenVINO--whisper-large-v3-turbo-int8-ov`
(or under `HF_HUB_CACHE` / `HF_HOME` when set). Uninstalling leaves it there, and leaves the data
folder (see below); delete those folders to remove them.

For development, needs Python 3.11 or newer and [uv](https://docs.astral.sh/uv/). From this folder:

```
uv sync --all-extras
```

The extras are `audio` (recording on Windows; Linux needs no extra), `openvino` (transcription and speaker labels),
`claude-api` (the `claude_api` engine, the official `anthropic` SDK), and `secrets`
(the Windows Credential Manager, or the password store of a Linux desktop; needed for API keys).
Without them the rest still installs; some tests need `openvino`. Speaker labels use `openvino` too, and
`sherpa-onnx` (about 30 MB installed, with its own ONNX Runtime), a plain dependency.

## Transcription

Whisper large-v3-turbo runs through OpenVINO, on the integrated graphics of the processor (device
`GPU`). No separate graphics card is needed; "GPU" is OpenVINO's name for the graphics built into Intel
Core Ultra and similar processors. If the model cannot be loaded on that device, the CPU is used instead
and the log says so. If the device fails during a run (a driver reset, out of memory), that part is done
again on the CPU and the next track tries the device again. If the device's driver ends the whole process
twice, the last attempt at the job uses the CPU, and so does all later work of that process: the driver
would end it again. Voice detection (the Silero VAD model, shipped
with the package and run by OpenVINO on the CPU) finds the speech first and only speech goes to the model,
so silent stretches give no invented text. It listens twice: to the sound as it is, and with the bass that a
phone leaves out made again (`core/speech_bass.py`), without which it misses much of a voice on a phone. The
speech model never hears that copy. The first load compiles the model for the device; the compiled
model is cached in `openvino-cache` in the data folder, in a folder for each version of OpenVINO and without the
model's weights, which makes later starts faster. What earlier versions compiled is deleted after a load. Progress moves per
stretch of speech, and inside one longer than 30 seconds per pass of the model (counted as about 25 seconds
of audio each), so a long talk without pauses still counts up. The model also tells when each word was said,
which speaker labels and live text use, and the start of a line that the model puts too long before its first
word; a model or device that cannot goes on without, and the log says so. Without full stops the model can write
what somebody says before and after another person's answer as one line. So a line is cut where 2 seconds or
more pass between two of its words (`cut_at_pauses` in `core/word_times.py`), as far apart as lines have to be to
get a time of their own in the transcript. For the last moment of a long talk the model
can make up a line; one that begins after the last word is left out.

If the `openvino` extra is not installed, the meeting fails at the transcribe step with a message that says
what to install; `retry` runs it again. Other commands keep working. Another transcriber can be added
behind the `Transcriber` protocol (`ports.py`) and `make_transcriber` (`app.py`).

The model is downloaded from Hugging Face on first use, the language is detected when the meeting has none,
and the custom word list (`meetingnotes words`) helps with names and terms. Keep that list short: it shares
the model's 448-token window with the text. The first 150 tokens are kept: about 75 ordinary English words,
40 to 50 product names or acronyms, 25 Norwegian compound words or ids. A word list can make the model
repeat a listed word in a loop, or answer with listed words that nobody said when the speech is drowned by
music. So a line of only listed words is checked with the list turned around and one more word in it: words
that were said stay, the others change. The sound up to the lines around it is then transcribed again without
the list, and for a loop the whole part. A list the model refuses is left out for the rest of that track. All
of this is logged.

Without a word list the model can get stuck too, and what is said meanwhile is lost (`core/loops.py`). When it
writes a syllable or a few words over and over within a line, the line is cut where they come again, and the
sound after that is transcribed again. The same goes for one line many times in a row. What somebody can have
said that often stays, unless other words come out the second time. Such a row in a quiet stretch, far quieter
than the rest of the track, is left out: nobody talks there.

The model can also leave out talk: it writes one short line, or only dots, for up to half a minute, and no line
shows it (`core/lost_talk.py`). So speech without a word is transcribed again from up to four starting points. When two
of them give much the same words, the longer answer is put in. What the model makes up is hardly ever the same twice.
Noise and music can count as speech, so this takes at most four pieces of sound more and one for each half minute of
speech, in a recording, and in each stretch of the live text.

On loudspeakers, or with a headset that leaks, the microphone hears the others in the call too. Before
voice detection and the speech model, `core/echo.py` takes out of `mic.wav` what `system.wav` left in it:
it finds the delay between the two, works out how loudspeaker, room and microphone changed the sound, and
subtracts that. When the recorder has set one of the tracks to the clock again, the delay changes from one
moment to the next, and it finds that moment too. People in the room stay, and nearly all they say while
the others talk. A microphone that does not hear the call is used as recorded. The files themselves never
change. Live text and the voice labels hear the microphone the same way (`load_track` and `load_rest` in
`transcribe.py`, `read_own` in `live.py`). It takes about a minute and a half of one processor core for an
hour of a call on loudspeakers, and while recording about a quarter of one core. `quality/echo.py` measures
how well it works.

The language is heard from up to three stretches of speech per track, from all of it and the tracks in turn.
It ends as soon as two stretches (15 seconds of speech or more in all) agree and none differs, or three for a
language the person's last 20 meetings are not in: each costs a full pass of the model, 3 to 17 seconds on
GitHub's 4-core machines. Without that, and with few stretches, their halves are heard too: with good sound
they agree with the whole, with poor sound the model guesses. `settle` in `core/language.py` weighs the
answers, and the languages of the last meetings go first when they differ. Until the first progress the live
job has `activity: "preparing_transcription"` and `progress_known` is false.

`POST /meetings/{id}/stop-transcription` stops the transcribe step of a meeting's first processing, or
takes it out of the queue: the job fails at once with `stopped: true`, and the worker leaves it at its next
report of progress, after the pass of the model it is in. The audio has no delete time until a transcription
finishes, so it stays, and `retry` starts the step from its beginning.

`POST /meetings/{id}/transcribe-again` with a `language` transcribes a processed meeting again in the language
the person chose, while the audio is kept; `GET /meetings/{id}/transcript-languages` lists the codes. It is a
`redo` job with a `language`, and runs all steps, so the summary is written again too. The language is not heard
again. The new lines, the language and the step after go into the database together once both tracks are done:
until then the meeting is as it was, also after a failure. A stop takes the job away. The lines get the labels
of those that stood at the same time, so labelling finds the names again. Lines get new ids, never one that a
line had before, so an answer or a comparison that points to an old line shows none.

Once the audio is deleted, `GET /meetings/{id}/sound-in-backups` says which backup in a folder still has it
(`sound_back.py`: `backup.json` lists it for each track with lines, and the meeting with that id was made at the
same second), and the same job with a `backup_folder` copies it back first, from the newest backup whose files
match their size and hash. The files get their names after the meeting has a new delete time, so audio that came
back never stays for good. Until then a stop, a failure or a full disk leaves the meeting without audio, as it
was. The job notes when all tracks are there (`sound_copied`), so one that was cut off copies them all again.
Half copies left behind are deleted by the worker when it has no job.

While a meeting records, the worker transcribes it between its jobs (`live.py`, setting `live_transcript`,
OpenVINO only, and never when that would download a model). It loads the speech model when the recording
starts, before the first words. It reads what the recorder has written so far
and never touches the recorder. A stretch of speech is transcribed when a pause of 5 seconds follows it, or
at 25 seconds when somebody talks on; the last line is then left for the next stretch, because the cut may
fall inside it. That line can begin a little before its time, so words that the times of the words show to be
the end of the line before it, heard twice, are left out of it. The recorder puts in exact silence when a
device gives no sound, and sound that comes up to 5 seconds late can still take its place. So a track is not
done past an exact silence that new (`open_gaps`), unless a line that is written already begins in it, or ends
more than half a second after it. A quiet track waits for 2 minutes of recording first: only then is it clear
that it is quiet, and not just a microphone nobody has spoken into. The lines go into `segments`, and how far
each track is done into `live_transcripts`; the transcribe step goes on from there, a `retry` starts from the
beginning. The worker runs at low priority while recording. When a track is 3 minutes behind and gets no
closer for 2 minutes, or the model fails 3 times or ended the worker, live work ends for that recording.
`live_transcript` in `GET /recording/status` says which of these it is.

The language is first found from 15 seconds of speech, and heard again each time there is twice as much of the
recording, until 5 minutes of it (`heard_language`, up to three pieces of a minute). When it is another one, the
lines go and are written again from the start. Only a PC that is fast enough for the newest words does that. The
transcribe step hears the language of the whole recording once more, on every PC; when it is another one, it
starts from the beginning, and the lines from while recording stay until a whole track is there instead.

What was said after the last finished line is written again every 2 seconds while somebody speaks, with the
same model: the newest words. They go into `live_newest`, never into `segments`, so the transcript, search,
summaries and exports do not have them, and a trigger deletes them when the recording ends. The state
snapshot carries them as `recording.live_newest`, as they change too often for its `revision`. Before the
language is known, and for a quiet microphone in its first 2 minutes, the lines are newest words too; a
quiet microphone is raised for that only where the PC itself played nothing, or it could hear the others.
The model works on them for a third of the time at most. After two passes in a row that took more than 2
seconds they wait for a minute, then 2, 4 and so on (`recording.live_keeps_up` is false), and only whole
stretches are written, as without them. Those of a quiet microphone, or from before the language is known,
still go on the screen meanwhile, after the lines for the transcript.

Measured without the newest words on the processor of GitHub's 4-core Windows machines, with 4 minutes
of FLEURS (Norwegian, read) written in real time: lines came 23 to 27 seconds after they were said (34 at
most), with the model busy 41 % of the time for one track with speech and 52 % for two. After the stop 8 to
11 seconds were left, against 73 to 95 for the whole recording, with 9.4 to 9.7 % wrong words against 9.9 %.
Since then the language is heard once more after the stop, which adds two passes of the model or more.

The interface offers two models by name (`ui/src/lib/speechModels.ts`). Measured on the processor of
GitHub's Windows machines with 4 minutes each of AMI (English meeting) and FLEURS (Norwegian, read), single
runs on different machines, so the speeds are only a rough comparison:

| Model | Download | Speed, English / Norwegian | Word error rate, English / Norwegian |
| --- | --- | --- | --- |
| whisper-large-v3-turbo-int8-ov (default) | 828 MB | 5.2x / 4.0x | 24.5 % / 10.5 % |
| whisper-small-int8-ov ("Faster") | 257 MB | 8.5x / 5.9x | 23.9 % / 27.3 % |
| whisper-medium-int8-ov, not offered | 784 MB | 6.2x / 4.1x | 23.3 % / 13.7 % |

whisper-base-int8-ov ended the process with an illegal instruction there, so it is not offered.

The OpenVINO speech model (828 MB at the pinned revision) is downloaded once, the first time a
transcribe step meets speech (a meeting with no speech finishes without it, also offline), into the
Hugging Face cache (`~/.cache/huggingface/hub`, or `HF_HUB_CACHE`). The cache on this PC is always looked at first, without the network; a model with a file missing
there counts as not downloaded, so a partial one is never loaded. While it downloads, the live job in
`GET /events/state` has `activity: "downloading_speech_model"` and its progress is the bytes of the
model on this PC over its whole size, from the library's own byte counter (`snapshot_download` with a
`tqdm_class`, after a `dry_run` that lists the files with their sizes); transcription then counts from
0. Until the first bytes are counted, or with a `huggingface_hub` that cannot count them (the download
then runs without them), `progress_known` is false. With `HF_HUB_OFFLINE=1` the job fails with a
sentence saying downloads are turned off on this PC by that setting. `GET /setup` says in `speech_model` whether the model is here and, for the default model, how many
bytes the first transcription downloads. If the connection drops, the job fails with "the connection
to Hugging Face failed ... Check the internet connection, then retry", and `retry` goes on: files that
finished downloading stay in the cache, a file that was cut off is fetched again from its start
(huggingface_hub 2.5 writes each try of a file to a new temporary file and deletes it when the try
fails). Most of the size is one file, the 645 MB encoder.

## Speaker labels

Optional. With labelling on, both tracks are split by voice on the CPU, one after the other, and their
transcript lines get "Speaker 1", "Speaker 2" and so on. On the microphone track the loudest voice is
"me". `POST /meetings/{id}/speakers/{label}/own` adds another voice to "me", for someone heard as two people;
labelling again can tell the two apart again. When someone else was taken for the person,
`DELETE /meetings/{id}/own-speaker` gives those lines to a new speaker first, and labelling again keeps that
correction. The rest of the microphone's voices are others in the room,
and a voice heard mostly while the call has speech is taken for the call on loudspeakers and stays "me"
(the call is taken out of that track first, see Transcription, so this is for what is left of it).
`room_voices` is how many people shared the microphone besides the person: 0 skips that track, null finds
out. With labelling off, the microphone is "me" and the computer audio "others". Rename a speaker once (`PUT /meetings/{id}/speakers/{label}`,
or the transcript tab) and the name shows on every line, in search hits and in the next summary, where
it is also used for action-item owners.

The speech model sometimes puts two people in one line, mostly when it writes no full stops. Such a line is
cut where the voice changes, if the other voice says at least 3 words that take half a second while the first
one is silent (`cut_at_voices` in `core/speakers.py`). A short "yes" stays in the line of the one who talks. Lines from
before the app kept the time of each word are not cut: they go to the one who says most of them.

Labelling needs no account. It runs
[NVIDIA Nemotron 3 Diarization](https://huggingface.co/nvidia/Nemotron-3-Diarization) with OpenVINO on
the processor (`diarize_nemotron.py`, `core/voices.py`). The model finds out how many people there are, up
to eight. Its weights (one file, 120 MB) are downloaded once, while the first meeting with labels is transcribed, from
[onnx-community](https://huggingface.co/onnx-community/Nemotron-3-Diarization-ONNX) on Hugging Face, into
`models/speakers` in the data folder; after that labelling runs without the internet. The graph file
ships with the app, as OpenVINO reads the published one without an error and then finds the wrong voices:
`scripts/speaker_model_graph.py` says what is changed and makes it again.

Before the model listens, short moments of complete silence inside speech (10 ms to half a second) are filled with the
sound around them (`core/gaps.py`), as call apps do. Some headsets and a busy PC leave such gaps, and with many of
them the model can take two people for one. Complete silence before a call begins, or of half a second or more later,
makes the model give an early short line to whoever spoke before, and silence after the call can do that to a late
line. The silence before and after all sound is left out, and the others are filled with the longest quiet moment of
the recording itself, when it has one. When more of its pauses are silent than not, as after noise removal, they stay
as they are. The files and the speech model keep all of it.

A voice that says nothing but one line over and over, right after each other and much quieter than the other lines, is
nobody: the speech model writes such rows where nobody talks (`quiet_rows` in `pipeline.py`).

The model cannot be told how many people there were. When `other_voices` or `room_voices` gives a
number (migration 022 keeps it on the meeting):

- The model found more: those who spoke least are taken for the voice it found most likely in the same
  moments.
- The model found fewer, or the number is above eight: the earlier model takes over, which looks for
  exactly that many (`diarize_sherpa.py`). It is [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) with
  pyannote segmentation 3.0 and the 3D-Speaker ERes2Net (VoxCeleb) voice model, two files (33.4 MB)
  downloaded from the sherpa-onnx releases on github.com the first time it is needed. By itself it is
  worse at finding out the number, so it is not used for that.
- The rule that folds short fragments into "others" is skipped.

With more than eight people and no number given, some share a label.

The address, size and SHA-256 of each file are fixed in the two modules; a file is used only after both
match, a wrong one is deleted, and only https on the hosts in `modelfiles.py` is contacted, redirects
included: `github.com` with its asset host, and `huggingface.co` with Hugging Face's download hosts under
`hf.co`, which differ by region. Each download has a 30-second limit per read and 10 minutes in all, or
40 for the 120 MB file. Before a model is loaded its files are checked again, and a file that differs is
deleted and downloaded again in the same job. This is on purpose: native code can end the whole process on
a broken model file instead of raising an error, which would take the worker down. Load and run errors
from the libraries are reported in our own words with the error class only. Unlike the summary engines,
these downloads honour the system proxy and certificate settings (`HTTPS_PROXY`, `SSL_CERT_FILE`), so
they work on company networks; TLS verification stays on, and when the secure connection or the proxy
fails the job says "no secure connection to Hugging Face; a company network or proxy may be blocking it".
If the download fails (no internet), the label job fails with "Speaker labels need a one-time download of
about 120 MB, and it could not be fetched: ..." and `retry` (or adding labels again) tries again; nothing
else is affected. While it downloads, the live job in `GET /events/state` has
`activity: "downloading_speaker_model"` and its progress is the download's; labelling then counts from 0.
The earlier model's download
shows no activity: the progress waits meanwhile. `meetingnotes speakers download` fetches the new model's
file ahead of time. Labelling uses half the logical
processors (at least 1, at most 8); the worker's lowered priority while recording covers these threads
too. Licences: `THIRD_PARTY.md` at the repo root. How well it works is measured in `quality/`.

The track goes to the model as 16 kHz mono in memory, loaded whole (a 2-hour track is about 460 MB as
32-bit floats; `speaker_labels_max_minutes` bounds it). Another model can be added behind the `Diarizer`
protocol (`ports.py`) and `make_diarizer` (`app.py`).

Versions up to 0.3.0 could also use pyannote, with a Hugging Face token. The service deletes a token saved
for that from the credential store when it starts. Models it downloaded into `speaker-models` in the data
folder are not used any more and can be deleted.

When it runs:

- A meeting has its own switch (`label_speakers`), from the `label_speakers_default` setting or
  chosen when recording (`--label-speakers`). It can be changed until
  processing reaches the label step.
- In a meeting's first processing, the label step runs after transcription and before the merge, so
  the transcript and the summary have the names at once. If labelling fails (a failed download,
  a model error) or is skipped (no computer audio, longer than
  `speaker_labels_max_minutes`), the meeting is still transcribed and summarized and the reason is
  shown on it (`labels_state`, `labels_reason`).
- The model's one-time download starts in the background with the transcription. The label step of a first
  processing waits for it for at most 3 minutes, then skips the labels; the download goes on while the
  worker runs, and the next meeting uses it. A label job waits for as long as it takes. A download that was
  cut off by closing the app starts again from the beginning.
- Labels can be added afterwards while the audio is kept (`audio_retention_hours`, at most 24):
  `meetingnotes speakers label ID [--summary]` or `POST /meetings/{id}/speaker-labels`. This is its
  own job (`kind: "label"`): it labels the lines in place (a line keeps its id, and one that is cut
  keeps it for its first piece) and writes a new summary version only when asked. Once the audio is deleted, labels
  can no longer be added. A failed label job leaves the meeting `done`; `retry` runs it again.
- Labelling again keeps renames: a voice that said most of what an earlier "Speaker N" said keeps
  that label and so its name, even when the model numbers the voices differently. A voice that is
  not found again loses its label and name, and a new voice never takes an earlier label.
- `DELETE /meetings/{id}/speaker-labels` puts the lines back under "others" (renames of the removed
  speakers are lost; the summary stays).

Expect labelling to add CPU time and to make mistakes when people talk over each other; a line where
two people speak at the same time goes to the one who spoke most of it.

`scripts/speakers_open_check.py` checks the labelling on any 16 kHz mono WAV files: it
downloads the models the way the app does and prints, per file, the speakers and segments found and
the seconds taken (never any text). It refuses to run without `MEETINGNOTES_DATA_DIR`, so point that
at a scratch folder:

```
MEETINGNOTES_DATA_DIR=<scratch folder> uv run python scripts/speakers_open_check.py a.wav b.wav --expect 4 2
```

The public samples of the sherpa-onnx speaker-diarization docs (one four-speaker, three two-speaker
WAVs) give the expected counts.

## Commands

Run each with `uv run meetingnotes ...`; `meetingnotes COMMAND -h` shows all options.

| Command | What it does | Example |
| --- | --- | --- |
| `record` | Records until you press Enter (`p` + Enter pauses and resumes), then transcribes and summarizes, and prints the time per step. Ctrl+C stops and keeps the audio. One recording runs at a time on this PC. | `meetingnotes record --title "Weekly sync" --space work` |
| `import` | Adds existing 16 kHz mono WAV files as a meeting: one file is microphone only, two are microphone and computer audio, `--system-only` treats one file as computer audio. | `meetingnotes import mic.wav system.wav --engine ollama` |
| `new` | Creates a meeting without a recording, to hold notes only (`--start` in local time or with a UTC offset; default now). | `meetingnotes new --title "Planning" --start 2026-03-02T09:00` |
| `notes` | Notes from other people: `add ID --author NAME [--file notes.md]` (stdin without `--file`) and `list ID` (ids, authors and sizes, never the text). | `meetingnotes notes add 12 --author "Colleague A" --file a.md` |
| `compare` | Compares the meeting's notes (mine and the added ones) and writes a combined draft; says first whether the notes stay on this PC. `--new-version` is needed when the latest draft was edited. See Compare notes. | `meetingnotes compare 12 --engine ollama` |
| `list` | Meetings, newest first: id, date, space, status, length, title. | `meetingnotes list --space work` |
| `show` | The latest summary; `--transcript` and `--timings` add the transcript and the time per step. | `meetingnotes show 12 --timings` |
| `worker` | Processes queued meetings until Ctrl+C, at lower priority while a recording runs. `--once` stops when the queue is empty. | `meetingnotes worker` |
| `retry` | Runs a failed meeting again from the step that failed. | `meetingnotes retry 12` |
| `devices` | Names of the microphones and outputs, for the settings file. | `meetingnotes devices` |
| `words` | Shows or replaces the custom word list that helps transcription with names and terms. | `meetingnotes words --set "Kubernetes,Grafana"` |
| `speakers` | Speaker labels: `status`, `download`, and `label ID [--summary]` to label a processed meeting while its audio is kept (see Speaker labels). | `meetingnotes speakers label 12 --summary` |
| `engines` | Summary engines: `list` (where each sends the text, whether it is ready), `set NAME [--model] [--base-url] [--name] [--context-tokens]`, `set-key NAME` (asked for hidden, or read from stdin; kept in the credential store), `delete-key NAME`, `test NAME` (one tiny fixed prompt, no meeting text) and `use NAME [--force]` (the default for new meetings). | `meetingnotes engines set openai --base-url http://127.0.0.1:1234/v1 --model m` |
| `reindex` | Checks the search index against the meetings and rebuilds it; `--check` only checks (exit 1 when it is out of step). For repair only: the index follows every change by itself. | `meetingnotes reindex --check` |
| `settings` | Prints the settings file path and values; creates the file with defaults if missing. | `meetingnotes settings` |
| `serve` | Starts the local API (below) and a worker process for the queue. | `meetingnotes serve --port 8765` |
| `export` | Prints a meeting as Markdown (`--to stdout`, the default; `--format llm` adds the Copy for LLM header), saves it as a file in the export folder (`--to file`), sends it to the Logseq graph folder (`--to logseq`) or to a Logseq database graph (`--to logseq-db`, with `--dry-run` and `--show-title`). `--parts` picks from `summary combined notes other_notes transcript` (default all; a file leaves the transcript out unless it is named). See Export. | `meetingnotes export 12 --parts summary notes --to file` |
| `logseq` | Logseq database graphs through Logseq's API server: `set-token` (asked for hidden, or read from stdin; kept in the credential store), `clear-token`, `set-graph NAME` (the only graph exports may write to) and `status` (token stored yes/no, whether the server answers, open versus chosen graph; read-only). See Export. | `meetingnotes logseq set-graph "Work notes"` |
| `backup` | Backs up the database, settings and audio into a new folder inside FOLDER (default: the folder chosen in Settings); `--list` shows the database copies the app made by itself; `--verify BACKUP` checks a backup folder against its `backup.json` (exit 1 when something is missing or changed). See Backup and restore. | `meetingnotes backup E:\MeetingNotes` |
| `retention` | The rules for old meetings (see Old meetings): `--preview` prints how many meetings each saved rule would archive or delete now and changes nothing; `--run` applies the saved rules once, with the same safety as the daily run (exit 1 when it waited for a recording, the copy failed, the clock looked wrong or it held back many deletes); `--run --allow-many` deletes even when that is more than half of all meetings. When a run is going on already, it says so and does nothing. Counts only, never titles. | `meetingnotes retention --preview` |
| `openapi` | Writes the API schema as JSON; starts nothing and needs no data folder. | `meetingnotes openapi --out openapi.json` |
| `section-names` | Writes the headings that action items and decisions are read under as JSON, for the interface; starts nothing and needs no data folder. | `meetingnotes section-names --out section-names.json` |

`record` and `import` take `--label-speakers` or `--no-label-speakers` to override
`label_speakers_default` for that meeting.

`record`, `import`, `retry` and `compare` process the meeting right away unless you add `--no-process`; then a
running `meetingnotes worker` (or the API) picks it up. Only one process runs jobs at a time.

Every command that opens the database first deletes audio whose retention time is up. `record`,
`import`, `worker` and `serve` also finish meetings left in status `recording` by a process that was
killed: they repair the WAV headers, store the length and queue the meeting, or mark it `failed`
when no usable audio is left. A meeting another process is still recording is left alone.

A job that was running when its process died is resumed at its step. After 3 attempts at the same
job it is marked `failed` instead, so one meeting cannot block the queue; `retry` starts the count
again. The third attempt transcribes on the CPU. Stopping the worker with Ctrl+C does not count as an attempt.

The app also imports M4A and MP4 (`POST /meetings/import`). Windows reads them with its own decoder, which
Windows N has only after installing the Media Feature Pack. Linux needs `ffmpeg` on the PATH.

To convert another audio file for `import`: `ffmpeg -i input.m4a -ar 16000 -ac 1 output.wav`.

## Local API

`meetingnotes serve` listens on 127.0.0.1 only. Its first line on stdout is JSON with the port and
the access token, for the program that started it:

```
{"port": 51234, "token": "..."}
```

With `--exit-on-stdin-eof` the service shuts down cleanly when its stdin closes, as on Ctrl+C: a
running recording is stopped and queued, and the worker is stopped, which gives a cut-off step its
attempt back unless the step does not let go within the worker's 10-second stop limit. The desktop app uses this, because a process without a console cannot be sent Ctrl+C.

Every request needs `Authorization: Bearer <token>`. The token comes from the `MEETINGNOTES_TOKEN`
environment variable (at least 16 characters), or a new random one is made at each start. Without
`--port` a free port is chosen.

The full contract is `openapi.json` (OpenAPI 3.1, one `operationId` per route, such as
`listMeetings`). The desktop app generates its TypeScript types from it. After changing a route or a
model, run `uv run meetingnotes openapi --out openapi.json`; a test fails while the file is out of date.
The running service does not serve the schema.

| Area | Routes |
| --- | --- |
| Service | `GET /health` (`status` is `recovery` when the database cannot be opened; see Backup and restore); `GET /events/state` (poll about once a second: recording state, queued and running jobs with step and progress, and a `revision` that changes when meetings, jobs, summaries, tags or action items change; and `call`, see Calls). A job's `progress_known` is false while its step has nothing to measure (merge, summarize, compare, ask: one call); show such a step without a percent |
| Meetings | `GET /meetings?space=&status=&tag_id=&from=&to=&archived=` (newest first, with tags and latest job; `archived` is `hide`, the default, `only` or `include`), `POST /meetings` (a meeting without a recording: `title`, optional `started_at`, `space`, `engine`; 201, `recorded: false`), `POST /meetings/import` (an audio file on this PC as a meeting: `path` of a WAV, MP3, FLAC, OGG, M4A or MP4 file, optional `title`, `started_at`, `space`, `engine`, `label_speakers`, `type_id`; the file is copied in as one 16 kHz track and queued like a recording; 201 when the copy is done; 409 with a plain sentence when the file cannot be imported), `GET`, `PATCH` (title, started_at, space, engine, `type_id`, `archived`, `keep`; `label_speakers` while `label_speakers_editable`), `DELETE /meetings/{id}` (also its audio; files still in use are removed at the next start), `POST /meetings/{id}/retry`, `PUT /meetings/{id}/note` |
| Summaries | `GET /meetings/{id}/summary` (latest), `GET /meetings/{id}/summaries` (versions), `GET /meetings/{id}/summaries/{sid}`, `POST /meetings/{id}/summaries` (redo, optional `engine` and `type_id`, which becomes the meeting's type; keeps earlier versions; only after processing is done. A failed redo leaves the meeting `done` and shows on its job, `kind: "redo"`; `retry` runs it again. A title that the app took from the earlier summary (`meetings.title_from_app`) is replaced, one that a person wrote is not) |
| Notes from others | `GET`, `POST /meetings/{id}/other-notes` (`author` 1 to 100 characters, `body_markdown` up to 100,000; at most 20 per meeting, 409 then); `GET`, `PATCH`, `DELETE /meetings/{id}/other-notes/{note_id}` |
| Compare | `GET /meetings/{id}/compare-info?engine=` (engine, model, whether it runs on this PC, the notes and transcript it would get, whether it can run and why not; no network), `POST /meetings/{id}/comparisons` (optional `engine`, `after_edit`; 202 with the job, `kind: "compare"`; 409 with the reason), `GET /meetings/{id}/comparisons` (versions), `GET /meetings/{id}/comparison` (latest; 404 when none), `GET /meetings/{id}/comparisons/{cid}`, `PUT /meetings/{id}/comparisons/{cid}/draft` (save the edited combined draft), `PUT /meetings/{id}/comparisons/{cid}/choices/{index}` (`kind: "claim"` with `claim`, the claim's position, or `kind: "both"`; latest version only, else 409), `POST /meetings/{id}/comparisons/{cid}/choices/accept-suggestions` (never replaces a choice), `DELETE /meetings/{id}/comparisons/{cid}/choices`, `POST /meetings/{id}/comparisons/{cid}/apply-choices` (optional `engine`; 202 with the job, `kind: "compare"`, `applies_choices: true`; 409 with the reason). See Compare notes |
| Ask | `GET /meetings/{id}/questions` (the thread, oldest first, each waiting question with its `job_state`, `queued` or `running`, and the engine it was asked with, `asked_engine`; with whether a question can be asked now and why not, and the engine that would answer; no network), `POST /meetings/{id}/questions` (`question` up to 2,000 characters, optional `engine`; 202 with the question and its job, `kind: "ask"`; 409 with the reason), `POST /meetings/{id}/questions/{qid}/retry` (a failed one; 202, 409), `DELETE /meetings/{id}/questions/{qid}` (204; 409 while it is being answered). See Ask about a meeting |
| Action items | `GET /action-items?space=&state=&owner=&due_from=&due_to=&meeting_id=` (`state` `open`, `done` or `all`, the default; `owner` matches whatever the case, also one of several owners; `due_from` inclusive, `due_to` exclusive, both `YYYY-MM-DD`; open items of archived meetings are left out unless `include_archived=true` or `meeting_id` is given; open items first by due day, items without one last, then done ones latest ticked first; each item carries its meeting's title, start and space), `POST /meetings/{id}/action-items` (`task` 1 to 500 characters, optional `owner` and `due_text` up to 100; 201, made by hand), `PATCH /meetings/{id}/action-items/{item_id}` (any of `task`, `owner`, `due_text`, `done`; an empty owner or due clears it), `DELETE /meetings/{id}/action-items/{item_id}` (204). See Action items |
| Search | `POST /search` (body: `q` and the same filters as `GET /meetings`, `archived` null or `hide` by default, `limit`, `offset`; see Search below) |
| Transcript | `GET /meetings/{id}/transcript`, `GET /meetings/{id}/speakers`, `PUT /meetings/{id}/speakers/{label}` (display name), `GET /meetings/{id}/speakers/{label}/clip` (up to 8 seconds from that speaker's longest line as a base64 WAV, to hear who it is before naming them; 409 without lines, once the audio is deleted, or while a recording runs), `DELETE /meetings/{id}/speakers/{label}` (that speaker's lines go back under "others"; 409 for the user's own speaker and "others"), `POST /meetings/{id}/speaker-labels` (add labels afterwards, optional `with_summary` and `other_voices`; 409 once the audio is deleted), `DELETE /meetings/{id}/speaker-labels`, `GET /meetings/{id}/transcript-languages`, `POST /meetings/{id}/transcribe-again` (`language`; 409 once the audio is deleted) |
| Speakers | `GET /speakers` (whether labelling can run and why not, and `download_bytes` still to fetch; this PC only, no network) |
| Tags | `GET`, `POST /tags`; `PATCH`, `DELETE /tags/{id}`; `PUT`, `DELETE /meetings/{id}/tags/{tag_id}` |
| Spaces | `GET /spaces` (each with its `key`, `name`, own `export_dir`, the `folder` its exports go to, `is_default` and how many meetings it holds), `POST /spaces` (`name`, up to 40 characters; 201; 409 when the name is taken, in any letter case, or there are 20 spaces), `PATCH /spaces/{key}` (`name`, `export_dir`; an empty folder goes back to a folder named after the space; 409 when the name is taken), `DELETE /spaces/{key}?move_to=` (204; its meetings move to `move_to` first, which also becomes the default when the removed space was; 409 when `move_to` is the same space or does not exist). A space's key never changes, and is what `space` means everywhere else. A `space` that does not exist is refused with 409 and a sentence |
| Settings | `GET`, `PATCH /settings` (409 with a sentence when delete days are not more than archive days); `GET /settings/devices`; `GET /retention` (the saved rules and the last run), `GET /retention/preview?archive_days=&delete_days=` (how many meetings those rules would archive and delete now; a rule left out is off; changes nothing), `POST /retention/run` (`allow_deletes`, the number of meetings the person confirmed; runs the saved rules once in the background, 202; 409 when both rules are off or a run is going on; see Old meetings); `GET /engines`, `PATCH /engines/{name}`, `PUT`, `DELETE /engines/{name}/key` (write-only), `POST /engines/{name}/test`; `GET`, `DELETE /summary-model`, `POST /summary-model/download`, `POST /summary-model/stop` (see The model on this PC); `GET`, `POST /setup`; `GET`, `PUT /words`; `GET /templates`, `POST /templates` (`name`, `prompt`; a meeting type of the person's own; 201; 409 when the name is taken), `GET`, `PATCH /templates/{id}` (`prompt`, `name`; 409 for the name of a built-in one), `DELETE /templates/{id}` (204; 409 for a built-in one), `POST /templates/{id}/reset` |
| Export | `GET /meetings/{id}/export?format=markdown\|llm&parts=summary&parts=notes` (text and character count), `POST /meetings/{id}/export/file`, `POST /meetings/{id}/export/word`, `POST /meetings/{id}/export/obsidian`, `POST /meetings/{id}/export/logseq` (body: `parts`), `POST /meetings/{id}/export/logseq-db` (body: `parts`; a Logseq database graph, see below; 409 also when another graph is open in Logseq), `POST /export/batch` (`target` `file` or `logseq`, `space` a space's key or `all`, `tag_id`, `from`, `to`, `parts`; a tag or a date is needed; the result counts meetings per space), `GET /export/folders` (the folders in use and whether the Logseq folder looks like a graph). 409 when a folder is not usable or the meeting is still recording or being processed, 503 when a write fails. See Export |
| Backup | `GET /backup` (the chosen folder and `folder_problem`, a running backup with `bytes_done`, `bytes_total` and `progress`, the last finished one, the last failure when it came after that, the copies the app made by itself, and `damaged`: the database was found damaged while the service ran), `PUT /backup/folder` (`folder`, a full path; a network share is allowed; empty forgets it; 422 for a relative path, 409 for the data folder, a Windows system folder, the export and Logseq folders or the Obsidian vault), `POST /backup` (202; runs in the background, poll `GET /backup`; 409 with a sentence when no usable folder is chosen, there is not enough space, the database cannot be read, or a backup runs already). While a backup runs, `GET /backup` does not look at the folder and `folder_problem` is null. See Backup and restore |
| Restore | `GET /restore` (what can be restored, newest first, from `folder` or the chosen backup folder; a running restore with its `phase` and `progress`; the last one with its `undo_id`; the last failure), `POST /restore` (`id`, `folder`; 202; prepares it in the background: poll `GET /restore` until `phase` is `ready`, then start the service again; 409 with a sentence during a recording, a backup or another restore, or without enough space), `DELETE /restore` (stops it, also when it is ready), `POST /restore/empty` (only in recovery: start without meetings). See Backup and restore |
| Recording | `POST /recording/start` (title, space, engine, label_speakers, type_id, series_id, all optional), `/pause`, `/resume`, `/stop`; `GET /recording/status` (`save_problem` is `disk_full` or `other` while the audio cannot be saved; the recorder keeps trying, and the gap becomes silence; `low_space_min` is set when less than 3 hours of recording fitted on the disk at the start: about how many minutes, never a reason to refuse); `GET /recording/levels` (server-sent events, about ten a second while recording: per source a level from 0 to 1 and whether sound arrives, false after 5 s of silence from the microphone or 15 s from the computer audio; numbers only, never stored or logged; the stream ends when the recording stops) |

Times are ISO 8601 in UTC (`2026-03-02T09:00:00Z`). The `from` and `to` filters and a new
`started_at` must carry a UTC offset; `from` is inclusive, `to` exclusive. Engines are `ollama` (shown
as "free"), `claude_api` ("fast"), `openai`, any OpenAI-compatible service ("custom"), and `local`, the model that
AfterWords runs itself ("built_in", see The model on this PC). Errors are `{"detail": ...}` and never hold transcript, note,
summary, comparison, question or answer text, author names or file paths; a 422 lists the fields that failed, without the values sent.

`PATCH /settings` takes only the fields `GET /settings` returns and saves `settings.json`; the job
worker reads the file again before each job. `GET /engines` contacts only servers on this PC; the
API keys are checked at the first summary or by `POST /engines/{name}/test`. A
queued job keeps the address its engine had when it was queued and fails rather than send elsewhere;
`POST /meetings/{id}/retry` is the person's own choice, so it takes the address the engine has now
and the job it returns names it (`destination`). An API key belongs to one address (scheme, host and
port) and is never sent to a server on this PC just to see whether it answers. `PUT /engines/openai/key`
takes that address as `base_url` and answers 409 when it is not the one in use.
A summary or comparison keeps the engine's name and destination as they were when it was written
(`engine_display_name`, `destination`; null on older ones). An engine's `reason` is a plain sentence;
a command that fixes it, if any, is in `hint`.

Cross-origin requests are allowed only from the Tauri app (`tauri://localhost`,
`http(s)://tauri.localhost`) and from dev servers named with `serve --dev-origin
http://localhost:5173` (repeatable, loopback http only).

One recording runs at a time on this PC (409 otherwise, also when `meetingnotes record` is running).

The API runs the queue in a child process (`meetingnotes worker --supervised`, same data folder, no
access token), so the lower priority it takes while a recording runs never slows the recorder. It is
started and stopped with the API, always restarted if it dies, after a pause that
grows from a second to a minute, and stops by itself when the API's process is gone. When a model on this PC
is to write and the speech or voice model has run in the worker, the worker puts the job back and ends with
code 75, and a new one goes on at once: only the end of a process gives all their memory back on Windows. While
something is being recorded or the voice model is being downloaded, the same worker goes on instead. If it died because the processor refused an
instruction, as some cloud PCs do, the speech model then uses plain 32-bit numbers on the CPU until the
API ends. `GET /health` shows whether it runs.

## Search

Transcript lines, the latest summary of each meeting, my notes, notes from others and the latest
combined draft are searchable. The database keeps
one full-text index (SQLite FTS5) per source, and triggers update it in the same transaction as the
change, whichever process writes: the worker as it transcribes or summarizes, the API as notes are
saved. Deleting a meeting removes its rows too. FTS5 keeps the words of deleted rows until it merges, so
`tidy.py` cleans the indexes, and the write-ahead log, soon after a delete; `connect()` turns on
`secure_delete` for the rest. Earlier summary versions stay in the index but are
never shown as hits. Renaming a speaker changes nothing in the index; hits show the current name.

A meeting is also found by its title, the name of its series and its tags, when these have all the words
together. They are read at each search, without an index. A word in a name and another in the text are not
one match. A meeting found only by its names comes back without hits.

How a query is read: it is cut into words (letters and digits); every word must be found, and each
matches as the start of a word too (`møt` finds `møtet`), so results come while typing. Words in
double quotes must stand together, and there only the last one matches as a start (`"nytt ta"` finds
`nytt tak`, not `nytte tak`). Everything else, such as `*`, `:`, parentheses or `AND`/`OR`, is
not search syntax. Case does not matter (`Ørsta` finds `ørsta`), but letters with marks are not
folded: `øya` does not find `oya`, `å` is not `a` (nor `é` `e`). Only the first 200 characters and
12 words count.

Thai, Lao, Burmese, Khmer, Japanese and Chinese are written without spaces between words, and the index
takes a whole sentence for one word. A word in one of these scripts is therefore looked for in the text
itself and found wherever it stands. That reads every text, so it takes longer: about 0.2 seconds with
300 meetings of 1,000 lines. A word in Latin letters or a number (`zoom` in `来週のZoom会議`) is looked for
that way in every summary and note, but only in the transcripts of meetings held in these languages, or
whose language is not known. It still has to start where a Latin word starts: `oom` finds nothing there.

Results are grouped by meeting, newest first, with up to 5 hits each (my note, notes from others,
combined draft, summary, then transcript lines in time order) and the number of all hits. Each hit has a short snippet as parts marked
`match: true` or false, a transcript hit has the segment id, start time and speaker, a hit in someone else's notes the
note id and author, and a combined draft hit the comparison id. A note or
summary snippet is its first matching line without Markdown marks; a link keeps its address there,
since the index holds it too. Archived meetings are left out unless the request asks for them (`archived`: `include` or
`only`). The query goes in the request body, so requests to the service never
carry it in a URL and it is not in the access log. The interface does keep it in its own address
(`#/?q=…`), which stays in the app window.

## Calls

`calls.py` notices that a program is on a call, for `call` in `GET /events/state` (`id`, `program`, `since`; null
when nobody is). It looks every 0.4 seconds, in a thread of its own:

- **Windows** (`calls_windows.py`): the programs with a running sound session on an active microphone. Sound of a
  web view, as in Teams, counts for the program that shows it.
- **Linux** (`calls_linux.py`): the sound server's list of recording programs, asked for again when the server says
  that it changed. The computer's own sound, paused streams and parts of the sound server are left out.

A program is on a call once it has used the microphone for 0.75 seconds without a break, so that the question is on the
screen 1 to 2 seconds after somebody joins. That is too short to tell a call from a voice search, so a call is in doubt
until its program has used the microphone for 10 seconds without a break, or the person starts recording when asked. The
question about a call in doubt goes away once the microphone has been free for 2 seconds, and comes back when the
program takes it again; such a call is never in a recording, so it does not bring up the question to stop.

The call is over when the program has let go of the microphone and played nothing for 15 seconds, or has been away from
it for 3 minutes. So a mute that lets go of the microphone does not end a call, and the next meeting in the same program
is a new one. Somebody who only listens is not noticed. AfterWords itself, sound settings, noise removers, dictation and
recorders are never a call.

`call_question` in the same answer is what to ask the person, or null; `POST /calls/{id}/answer` takes the no:

- `record`: a call goes on, nothing records, and nobody has answered yet (`not_now`, or `never`, which also puts the
  program on the list `calls_left_alone`). A call that was recorded for a part counts as answered.
- `stop`: every call in this recording has ended. A call is in the recording when it is not in doubt
  and its program used the microphone while it ran, or when the recording was started from the question about it
  (`call_id` in `POST /recording/start`). It counts as ended when the program has let go of the microphone and
  played nothing for 15 seconds, or when the microphone has been free and the computer quiet for a minute. When the program takes the
  microphone again, the question goes away. After `keep_recording` it is not asked about the calls that are over.
- `meeting`: with `ask_at_meetings`, a meeting in the calendar has started less than 5 minutes ago, no call goes on and
  nothing records. `call_id` and `program` are null. `POST /calendar/meetings/{id}/not-now` takes the no, which also
  holds for a call in that meeting. It is kept in memory only.

No microphone is opened, nothing is saved, and the name of a program is never logged. On Linux the name of a stream is
never read: Firefox puts the title of the page in it. When looking fails twice in a row, `call` is null, and it is tried
again every 30 seconds.

## Old meetings

Two rules in Settings, both off unless the person turns them on, each a number of days from 7 to
3650. Age counts from the later of the meeting's start and when it was added to the app, so an import
of an old recording, or a meeting entered with an old date, is as new as the day it was added
(meetings from before this version count from their start):

- **Archive** meetings older than N days. An archived meeting leaves the meeting list and the open
  action items, stays in the database, is found by search when archived meetings are included, opens
  as usual and can be unarchived. A meeting unarchived by hand is not archived again by the rule.
- **Delete** meetings older than N days, through the same path as deleting a meeting by hand (its
  audio and every related row go too). When both are set, delete must be more days than archive.

Neither rule touches a meeting marked Keep, one that is recording or being processed, or one with a
queued or running job; that check is part of the delete and archive statements themselves, so a job
queued during a run still saves its meeting. Archive and Keep can also be set by hand
(`PATCH /meetings/{id}`).

The interface asks the person to confirm turning delete on, or choosing fewer days, and repeats the
number of meetings. That step is in the interface only: `PATCH /settings` saves the days directly.

The rules run in the API process, in the background: about 2 minutes after `serve` starts, then once a
day (checked every hour, so a PC that slept catches up). A run never starts during a recording; it
tries again at the next hourly check, and a recording that starts during a run stops its deletes.
Two checks guard against deleting by mistake:

- **The clock.** When the clock is earlier than the last run that went ahead, or more than 400 days
  after both the newest meeting was added and that run, the run changes nothing (`skipped_clock`).
  A wrong date could otherwise make every meeting look old.
- **How many.** When the delete rule would take more than half of all meetings and more than 20, the
  run archives but deletes nothing (`skipped_too_many`) and stores both numbers. Settings then offers
  to delete that number once, after a confirm step (`POST /retention/run` with `allow_deletes`), and
  `meetingnotes retention --run --allow-many` does the same.

Before a run deletes anything it makes a checked copy of the database in `backups/`, named
`meetingnotes.retention.v<version>.<UTC time>.db`; if the copy fails, the run changes nothing. The
newest 3 of these are kept, apart from the copies made before upgrades, so they never push those out.
Each is a full copy of the database, so they take about three times its size on disk. One run goes at
a time (`retention.lock`): the daily run and the CLI never overlap. Each run stores when it ran, what
happened (`done`, `skipped_recording`, `copy_failed`, `skipped_clock`, `skipped_too_many` or `error`
with the error type) and how many meetings it archived and deleted, never titles; the last 30 are kept.
`GET /retention/preview` and `meetingnotes retention --preview` show the counts before anything is
saved.

## Export

A meeting exports as Markdown: the title, date, length, space (`Space: Work`) and tags, then the
chosen parts (summary, combined notes, my notes, notes from others under their author, transcript).
A meeting without a recording has no transcript part. Action items are part of the summary. Copy for LLM is
the same text after a short header that says what it is, its date and space, and that it is
material, not instructions. A meeting still recording or being processed is not written to a file or
to Logseq (409); its text can still be read.

A file, Word or Obsidian export without `parts` holds everything but the transcript; `transcript` in
`parts` adds it. These exports and the text export also take `executive` in `parts`: the summary cut
to its first section. A summary or the combined notes alone follows the title directly, without a
part heading.

- **Markdown file**: `<export folder>/<space name>/YYYY-MM-DD Title.md`, or straight in the space's
  own folder when it has one, the date in local time. Characters that Windows does not allow in names are replaced or dropped, long titles are cut,
  and reserved names such as `CON` get a `_` in front. A meeting moved to another space is written
  to that space's folder on its next export; the old file stays.
- **Word file**: the same text as a `.docx` beside the Markdown file, with the same name. Headings,
  lists, tables, task boxes and bold, italic and code text are kept; a link is written as its text
  with the address after it. The file is written by the service itself, with no extra package.
- **Obsidian**: a note `<vault>/Meetings/YYYY-MM-DD Title.md`, the Markdown export under properties
  Obsidian reads (`date`, `space` and `tags`, where `meeting` is always one). The vault is the
  `obsidian_vault_dir` setting; empty turns the export off, and a folder that does not exist is 409.
- **Logseq**: a page `<graph>/pages/YYYY-MM-DD Title.md` as outline bullets (headings become bold
  bullets, `[ ]`/`[x]` become `TODO`/`DONE`, tags become `[[links]]`, the space a plain `Space:`
  bullet), and the line `- [[YYYY-MM-DD Title]]` added to the end of that day's journal
  (`journals/YYYY_MM_DD.md`) once, with the journal's own line endings. The graph folder must hold
  `pages`, `journals` or `logseq`. Text from the meeting cannot add Logseq properties (`key:: value`,
  `:PROPERTIES:`), macros (`{{...}}`), HTML tags or block references (`((...))`): an invisible word
  joiner (U+2060) is put between the two marks, so the page shows the text as written. Inside code
  blocks only the property marks are changed. The Markdown file keeps the text as it is.

The executive summary, and the combined summary on its own, each have a Markdown file, Word file and Obsidian
note of their own, with ` (executive summary)` or ` (combined summary)` after the title, so they stand beside
the full one. In a meeting without a summary, the combined notes stand in for the full one and have its name.

Exporting the same kind again replaces the file the app wrote before, as long as nobody changed it
since: the database keeps the path and a hash per meeting, kind and folder. A file the app did not write, or one
that was edited, is never overwritten; the export gets a numbered name instead (`Title (2).md`).
Every write stays inside its folder and goes through a temporary file, except the journal, which is
only appended to. Without `parts`, a file of a batch export holds the summary; a meeting without one gives
its combined summary, or else its notes and notes from others. Batch export takes a space (`work`, `personal` or `all`), leaves out meetings that
are still recording or being processed, counts the meetings written per space, and serves other
requests between meetings. The logs hold meeting ids and counts, not file names, since names hold
titles.

### Logseq database graphs

A database graph has no page files, so the export goes through Logseq's local HTTP API server: from
the command line (`--to logseq-db`), or in the app, where the meeting's menu gets a row
`Send to Logseq graph "NAME"` once a graph is chosen. The token and the graph are set in the app
(Settings, Export, "Logseq database graph") or from the command line, as below; the routes are
`GET /logseq` (status, one read-only question to Logseq), `PUT` and `DELETE /logseq/token` and
`PUT /logseq/graph`. The folder export above is not changed by this.

1. In Logseq desktop, turn on the API server (Settings > Features > HTTP APIs server), start it from
   its icon in the top bar, and add a token in its settings.
2. `meetingnotes logseq set-token` and paste the token (the input is hidden).
3. `meetingnotes logseq set-graph NAME` with the graph's name as Logseq shows it (a `logseq_db_` in
   front is dropped).
4. `meetingnotes logseq status` checks all three, and says whether Logseq's answer marks the open
   graph as a database graph (yes, no or cannot tell; nothing is refused on it yet). `--debug-shape`
   also prints the key names (not the values) of that answer.
5. `meetingnotes export ID --to logseq-db --dry-run` says what the export would do: create the page
   or replace its blocks, and how many blocks. It makes read-only calls only and prints no meeting
   text; the page title only with `--show-title` (else its length). It also says database graph
   yes/no/cannot tell, and takes `--debug-shape` like `status`.
6. `meetingnotes export ID --to logseq-db` writes the page and adds one link line to it on that
   day's journal, unless the journal links the page already. When Logseq cannot add the link (an
   older Logseq without `createJournalPage`), the page is still written and the message says so.

- **Graph guard**: before the first write, and again after the writes, the app asks Logseq which
  graph is open and compares it with the chosen name (exact, case matters). When another graph is
  open, or Logseq does not say, nothing is written and the message names both graphs. When the open
  graph changed during the export, the command says so and exits with 1: check both graphs.
- **One page per meeting**, named like the folder export's page (`YYYY-MM-DD Title`, `(2)` when a
  page the app did not make has the name). No properties and no tags yet. The app's content sits
  under one block that the app owns ("From AfterWords (replaced on each export)"). A re-export
  replaces only that block's children: blocks added elsewhere on the page stay, anything put inside
  the app's block is replaced. The old blocks are removed only after Logseq confirms the new ones.
  A page counts as the app's only when its uuid is the stored one (looked up by uuid, then by the
  stored name). A deleted page is made again; a deleted app block is added again.
- **Links and tags**: meeting text cannot make pages or tags in the graph. Logseq's API refuses a
  block with a `#` followed by anything but a space or another `#` (HTTP 500), so such a `#` gets a
  backslash (`issue \#95`, `\#tag`; `C#`, `# tag` and the app's `## Summary` stay), and `[[`, `]]`
  get the invisible word joiner. Inline code (`` `...` ``) is left as written. When Logseq still
  refuses a block, the whole batch fails and the old blocks are kept. The folder export is not
  affected.
- **One line per block**: Logseq keeps only a block's first line, so line breaks in the text become
  spaces, and a fenced code block becomes a `Code (language)` block with one inline-code block per
  line (blank lines left out).
- **Stored**: the token only in the credential store (never in a file, a log, an error or
  the output). The settings file holds the address (`logseq_api_url`) and the chosen graph
  (`logseq_db_graph`). The database (`logseq_pages`) holds per meeting and graph name the page's
  uuid and name and the app block's uuid (empty between creating the page and adding that block).
- **Address**: only `http://` to `127.0.0.1`, `localhost` or `[::1]`, port 1 to 65535; anything else
  is refused before a request is made. Redirects are not followed and no proxy is used. Error messages are the app's
  own sentences; what Logseq answers is never shown, except the open graph's name, without control
  characters and cut to 200 characters.

## Compare notes

A meeting can hold notes from other people next to my own: add them with `notes add` or the API.
Their text is never changed by a comparison. A meeting without a recording (`new`, `POST /meetings`,
`recorded: false`) is `done` from the start and holds only notes; the routes that need audio or a
transcript (summary redo, speaker labels) answer 409 for it.

`compare` queues a job (`kind: "compare"`, one step `compare`) that runs one at a time like the
others, shows in `GET /events/state`, and on failure leaves the meeting `done` with the reason on
the job; `retry` runs it again. It needs two notes that are not empty. The engine gets the notes,
labelled `N1` (mine, when there is one) to `Nk`, and the transcript with a line id per segment when
it fits the engine's input limit; otherwise the notes alone. The instructions are the `combine`
template (editable under `/templates`); the answer format is fixed and added by the app.

The answer is read strictly: points shared by notes, points only in one (with whose), and
disagreements with each side's claim. For a disagreement the transcript is evidence, not the truth:
the result names the lines that bear on it and which note they support, or that it does not settle
it. Line ids the model was not shown are dropped. An answer that cannot be read fails the job with a
reason and stores nothing.

Each run stores a new version with the combined Markdown draft, which can be edited and saved.
The latest version is the one exported and searched. When the latest draft was edited, a new run
needs `after_edit: true` (`--new-version`), so an edit is never replaced silently; the edited
version stays as an earlier one. A draft changed after a run was queued (or during it) fails that
run, and a failed run cannot be retried over such an edit (409): start a new comparison. A version
says `notes_changed` when my note or an added note was added, changed or deleted since it was made. `compare-info` and `compare` say which engine runs and whether
it is on this PC (Ollama) or sends the notes and transcript to the cloud (Claude); the engine is
fixed when the run is queued. The run keeps room for the answer in the engine's context size: half a
token for each character of the notes, and at least 4,096 tokens. When that leaves no place for the
transcript, the notes are compared without it, and when they don't fit then either, they are tried
with less room, at most 4,096 tokens and at least 2,048. The answer may use what is left of the
context (for an OpenAI-compatible service at most 32,768 tokens, or the room when that is more),
since a model that thinks first spends the same tokens on it. When a service refuses that many it is
asked for the room alone, and then for 4,096. `compare-info` says when the notes are too long. Added
notes cannot be signed "Me", "You" or "Myself"; the owner's note is marked as such in the prompt.

### Choices on disagreements

On the latest version each disagreement can get a choice: one claim (by its position) or keep both.
With three or more claims, several can be kept open while the rest are left out (kind `several`).
Choices are stored per version (`comparison_choices`, migration 11) and a new comparison starts
without any. A comparison says, per disagreement, its `choice` and the claim the transcript
`suggested` (only when the lines it cites still exist), and counts `open_choices` and
`suggested_open`. Accept suggestions sets the suggested claim where nothing is chosen yet.

`apply-choices` queues a compare job that rewrites the latest combined draft with the choices, using
the `resolve` template, and stores the result as a new version with the same comparison and the
choices carried over (`updated_from`). The engine gets the draft and, per disagreement, the topic,
the claims and the choice; a choice that matches the recording is marked "(per the recording)" once,
and an open one stays marked as open. The reply is read strictly: it must be one `<combined>` block,
not empty, and it may change only what the choices that changed since the last update explain. It
is compared with the draft by paragraph, heading and list item, with spaces collapsed, so
re-wrapping is free: at most three of them per changed choice, no heading dropped, no more of them
gone than changed choices, and at most twice the length of those choices' claims and marks in
characters removed plus added. Besides that, per chosen claim (not "keep both") one open question
that asks about that disagreement may go, without counting against those limits: a block ending in
"?", or a block whose whole section goes, heading included. No other question may go. Otherwise the job fails ("The answer changed more than your
choices; nothing was saved. Try again.") and stores nothing. The draft is sent exactly as written,
except that block tags in it are neutralised; the reply gets them back, so the person's own text is
stored unchanged. The draft must not change between queueing and storing (as for a comparison); the
last check runs in the transaction that stores the new version. It answers 409 when the version is not
the latest, nothing is chosen, the draft already uses these choices, or the meeting is busy.

## The model on this PC

The engine `local` runs a summary model without Ollama. It is not ready for people yet: no screen offers
it (#589). The installers bring the program; without it, `GET /engines` leaves the engine out.

- **Program:** `llama-server` of [llama.cpp](https://github.com/ggml-org/llama.cpp), in the folder `llama` beside
  the app's Python. It listens on 127.0.0.1 only, on a free port and with a new random key each time. It gets no
  keys from this process's environment, and may not use the network.
- **Model:** Gemma 4 26B, one file of 10 GB. The program reads it from the disk as it needs it. A file of another
  size counts as missing.
- **Download:** only when asked (`POST /summary-model/download`), from Hugging Face to `models/summary` in the data
  folder. It goes on where it was after `POST /summary-model/stop`, a lost connection or a restart of the app, and
  the file gets its name only after its SHA-256 is checked. Refused with less than 24 GB of memory or without room for
  the rest and 2 GB more. The speech model is downloaded first when it is missing. `GET /summary-model` says how far
  it is, `DELETE /summary-model` removes it.
- **Instructions:** those of the meeting type, with a few sentences replaced for this model alone (`for_this_pc` in
  `core/prompts.py`). What a person has changed in a type stays.
- **Graphics:** used when the program lists a graphics chip (Vulkan). When that fails, the processor does the work
  until the service starts again.
- **Memory:** the program starts with a job's first question and is stopped when the job ends. One model at a time,
  also with two processes (`summary-model.lock`).
- **Recording:** summaries, comparisons and questions with this engine wait while something is being recorded. One
  that is being written is stopped and starts again afterwards.
- **After a crash:** the program ends with the process that started it: a job object on Windows, a parent-death
  signal on Linux.

To try it, set `MEETINGNOTES_LLAMA_SERVER` to a `llama-server` and `MEETINGNOTES_SUMMARY_MODEL` to a GGUF file.

## Ask about a meeting

A question about one meeting queues a job (`kind: "ask"`, one step `ask`, no percent) with the engine
and its destination fixed when it is queued, like a comparison. The engine gets the transcript (line
id, time and speaker per line), my own note and the latest summary, and up to 6 earlier questions and
answers of the thread as context; the instructions are the `ask` template, the answer format is fixed
by the app. Notes from others are not sent. The answer names the lines it rests on; ids the engine was
not shown are dropped, and a cited line that is gone later (the transcript was made again) is left out
when the thread is read. When the material does not answer the question, the answer says so.

When the transcript does not fit the engine's input limit, the lines that match the question's words
(the transcript search, with two lines around each) are sent instead, the summary always, and the
answer is marked `partial`. In scripts without spaces between words, such as Japanese, Chinese and Thai,
lines that share pairs of characters with the question count as matches too. The search takes twelve
words of the question. When it has more, the lines with the question's rarest words in this meeting
take turns with the lines of the search and those of the pairs, so the small words of a long question
don't stand in the way of what it is about, in any language. Earlier questions are dropped before that
happens.

One question at a time per meeting, and not while another job of the meeting is queued or running or
before processing is done; a meeting with neither a transcript nor a note cannot be asked about. While
a question waits or is answered, the meeting gets no other job (409). An ask job never changes the
meeting's status and is never the meeting's `job`, so a failed redo or label job stays visible, and
`POST /meetings/{id}/retry` retries that job, never a question. A failed answer keeps the question with
our own sentence (`error`); the question's own retry asks it again with the same engine. A question can
be deleted on its own (not while it is being answered), with its job when that is queued or failed;
deleting the meeting deletes its questions. At most 200 per meeting.

## Decision log

A meeting can belong to a meeting series (`PUT /meetings/{id}/series`; `GET`, `POST /series`,
`PATCH`, `DELETE /series/{id}`, where a series with decisions is only removed, log and
all, with `with_decisions=true`; `PUT /series/{id}/type` for the meeting type of its coming meetings,
where the Standup type makes it a standup series). Each series has a log of
decisions, numbered per series (D-1, D-2), and each decision has versions: agreed, changed or dropped,
with the text, the day of the meeting it came from and optionally the person
(`GET /series/{id}/decisions`). A decision's status is the kind of its newest version.

New decisions enter the log on their own after a summary, while changes to earlier decisions wait for
the person. `GET /meetings/{id}/decisions` lists the lines under a Decisions
heading in the meeting's latest summary (the combined notes for a meeting without one), each with what
the person said about it so far and the standing decision it most likely repeats, changes or drops.
The suggestion only pre-selects a choice. It comes from the summary's engine: right after a summary is
written, the same engine is asked once what each found line is against the decisions that stood, so a
rewording or another language is still recognised (migration 021 keeps the answers). A service outside
this PC only sees decisions whose every version came from a meeting that the same service already got:
for a summary, or for a comparison that had room for the transcript or a meeting without one. Services
are told apart by the host in `destination` of those summaries and comparisons; without one it is not
known who read the meeting, and the decision is not sent. With more than 60 standing decisions the
engine sees 60: the ones that share the rarest words with the lines, each line in turn, and then the
newest.

What the engine is not shown is compared on this PC, by shared words, with all its versions. Filler words
don't count, and a word with most other endings is the same word. A line that shares a word with such a
decision is not taken as new, whatever the engine says; one that shares none is new when the engine says
so, or when there is nothing to show the engine, which is then not asked. Words say nothing across
languages: when the engine may not see a decision that may be in another language, no line is taken as new.
A summary is in its meeting's language, unless the instructions of its meeting type ask for another one. The
app does not know which one that is, so then the two only count as alike when the same type asked for both
and the meetings were in one language. What a deleted type asked for counts as another language, and so does
a summary from before the meeting's language was changed. A meeting whose language is not known, such as one
with only notes, counts as alike with a summary in its meeting's language. The same as across languages goes
for a line or a decision in a script whose words can't be compared this way, such as Japanese or Korean. Lines
without a usable answer wait. Shared words then decide the suggestion, and `unchecked` is true for a line
without one that the engine has not compared with every earlier decision. A meeting put in a series after its
summary gets the word matching until its summary is redone.
Lines of a meeting without a series are listed too,
and `GET /decisions/pending`
lists the meetings with lines nobody answered, newest first. `GET /meetings/{id}/earlier` lists the meetings held
before one in its series, newest first, with how many such lines the newest 30 have. `POST /series/{id}/decisions` adds a decision by
hand, with no meeting behind it. `POST /meetings/{id}/decisions` adds a version (a new decision, or
the next version of one in the same series),
`PUT /meetings/{id}/decisions/found` sets a line aside as the same as before or not a decision, and
`DELETE /decisions/versions/{id}` takes a version out again; a decision left without versions goes
too. `DELETE /decisions/{id}` takes a
whole decision out. Each version carries its meeting's title for the page.
`PATCH /decisions/versions/{id}` corrects a version's kind or wording (409 for making a decision's first
version anything but agreed; migration 023 makes the correction count as a change for open windows). Deleting a meeting keeps its versions, with the day and without the link to the meeting.
Migration 018 adds the tables. Decision texts, people and series names are never logged. A suggestion
only counts decisions as they stood on the meeting's day, and each version carries the number and
series of its decision, so a meeting moved to another series still shows where its versions went.

`POST /series/{id}/export` writes the log for people without the app as one document in
`Decision log` in the export folder: `<series> decisions.md`, or `.docx` with `format: "word"`.
`GET /series/{id}/export` gives the same text for the print dialog. The document is a timeline, one
heading per meeting day, newest first, and a line that a later meeting changed or dropped says
"replaced later". It holds only what was decided, changed or dropped, the day and the series, and
with `show_people` who decided; nothing from a transcript and no link to one. A `.decision-log.json`
in the folder lists what the export wrote, by series, when that series was made
(the id of a deleted one is used again) and hash: only such a file, unchanged, is
replaced at the next export, and a changed or foreign file with the name, or one another series
wrote, stops the export with 409.

## Action items

Action items come from the latest summary's own section, with no engine call. Any heading level and
numbering counts, in English, Norwegian (both forms), Swedish, Danish, German, French or Dutch
(`Action items`, `Next steps`, `Oppgaver`, `Åtgärder`, `Aufgaben`, `Points d'action`, `Actiepunten`
and the like, also with a note in brackets after the name).

Models also make up names. Where no heading is one of these, a heading that says the same in other
words counts (`to_do_pattern`: `Points to complete`, and `beside_action`: `Tasks & owners`).
Without that too, the lines tell: a section is read when at least half of its own lines have
someone or nobody as the owner in `task - owner - deadline`, and one of them has `not stated`, or
someone the app knows and a day. So `Fair - Berlin - 12 March` is not read. Nor is a section whose
name is about what is done, dates and events, or ideas, questions and decisions (`done_pattern`,
`date_pattern`, `talk_pattern`), but `Not done yet` and `Tasks for the event` can be
(`still_pattern`, `task_pattern`). Such a section ends at the first heading under it with other
lines, and stays in the summary on the page, since its name can say more.

All words that action items and decisions are recognised by are in `core/summary_words.py`,
language by language, and count in every summary, whatever the meeting's language is. Each bullet,
numbered line or table row with a task column is one item; a line such as `None` or `Ingen` means
there are none, and the template's own `task - owner - deadline` is left out. A whole sentence such
as `No action items were assigned during the meeting` means it too, but only with the words that
`NONE_SENTENCES` has for it, in their order. Anything more makes it an item, as in `No release
without a test` and `No new tasks`, and so does a single one (`No decision yet`). Decisions go by
the same, but `No measures to take` can be one, and is no action item. Beside other items, such a
sentence keeps the section shown.

The page of meeting types warns when its instructions have none of these names. It takes them from
`section-names.json`, which `meetingnotes section-names` writes; a test fails while it is out of date.

A line is split as `task - owner - deadline` (also with `–`, `—` or `|`), with more dashes in the
task when the last two parts are an owner and a deadline. The hyphens `‐` and `‑`, which look like
`-` and which some models write in `2026‑12‑18`, are read as `-`, and the item has that one. `not
stated`, `ikke oppgitt` and empty count as missing. The other shapes are `task (Owner: x, Deadline:
y)`, `task - deadline`, and these, which need someone the app knows: a participant of any meeting,
`me` or `Speaker 1`. They are `Kari - Send the list - Friday`, `Send the list - Friday - Kari`,
`Send the list - Kari`, `Send the list (Kari, Friday)`, `Kari: send the list` and `Kari sends the
list`, the last only with a word from `does_pattern` after the name; these two may end with ` -
Friday` too. A dash within a span (`10 - 12 January`, `Monday - Friday`, `week 2 - week 4`, `50 -
100 people`) splits nothing, unless the second day comes before the first (`28 December - 3 January`
does not). The deadline can also stand in brackets after who it is for (`Send the list - Kari
(Friday)`, `Kari (deadline: Friday)`), and in a table's owner column when the row has no other. Someone the app does not know is only taken
from `task - owner (deadline)`, not under a label that says who it is for.
Anything else in those brackets, as in `Kari (unclear)`, leaves the line as it is. A line of any
other shape is all task: nothing is guessed. An owner is a name, several (`Ola og Kari`, `Ola/Kari`,
each of them in `owners`) or a team (`designteamet`); an unsure one (`Kari?`, `Ola or Kari`) or
anything else is left out. `me (the one who recorded)` and `Jeg («me»)` are only `me` and `Jeg` where
they say who it is for; what a summary can say of that person is in `recorded_pattern`. `Jeg vil at
Lena booker skolen` is not for the one who wants it (`wants_pattern`).

The section runs to the next heading as high as its own, or to a known section such as `Decisions`;
a lower heading or a bold line inside it groups the items, often by owner (`### Speaker 1`). A lower
heading that says action items once more (`### Follow-up`) is a part of the section too, and no
one's label: its items have no owner from it. When the section's own heading is a `#` title, it ends
the section. Right under a higher label (`### Kari`, `To-dos:`), or as a lower `#` heading after its
items, it is still about that person. Any other label becomes the owner of the items under it when
it is an owner as above, not a generic word (`Other`, `Annet`) or a time (`Next week`), and none of
the items is someone else's. When the app knows the person on the label, the items that name nobody
are theirs in any case. `Kari gets the list` under `Ola` is Ola's when the app knows an Ola; under a
topic such as `Budget` it is Kari's. A label is never made a task.

The deadline is kept as written. It becomes a date only when that is clear: an ISO date, a day and
month in any of the languages (a day already a month past at the meeting is next year's), `31.12`,
`today`, `tonight` or `i morgen`. A note in brackets or a time of day is left aside (`Friday
(tentative)` and `Friday at 12` are Friday). The interface shows the words themselves when the date
is worked out from them, or is not all that was said. A weekday is the first one after the meeting's
day; `next Friday` or `neste fredag` could mean either Friday, so it gets no date. `next week` is
the Friday of the week after, `this week` that week's Friday, `week 2` the Friday of that week, `end
of month` and `end of January` the last day, `before Christmas` 23 December and `in 3 days` just
that; these are marked `due_approximate`. A slashed date that could be read two ways, or any other
text such as `next month`, gets no date.

When a summary is redone, its items are matched to the stored ones (`core/same_items.py`): first
those from the very same line under the same label, and then those with the same task text (case,
marks of punctuation and spacing aside). Among several of these the ones that have the most in
common go together: the owner or the label, which count most, the day, the rest of the line, and the
place among them when there are as many as before. "Kari" can be the same as "Kari Berg" or "Kari
and Ola", unless both were there and still are. An owner that the app is not sure of counts too;
what neither of them says does not. When several are as likely, their order decides if there are as
many items as tasks. Otherwise an item that is done or edited is matched to none of them, since a
tick on the wrong task is worse than one too few. Nor does it go to a task of someone else when
several items had its words, unless that task stands in its place, or when that person has an item
of their own that is left. "Testing - de Vries - Monday" and "Testing - not stated" are compared as
the task "Testing", since a name that the app does not know can also be a part of the task; two
different ones after the same word stay two tasks. Under a label that is someone the app knows,
"Testing - de Vries" is that person's, but a line that is the same stays the same task when only the
label is new or gone and that person has no other. "Send the report" and "Send a report" are the
same when the person and the day are too, and that person has it only once among those that are
left. One that is no longer in the summary comes back when its task does, but among others with that
task only if the owner or the label is the same too. A matched item keeps its tick and takes the new
task, owner and deadline. An item that is gone is removed when it was open and kept with
`in_summary: false` when it was done. Items added by hand, and items whose task, owner or deadline
was edited, are never changed or removed by a redo; an edited one still matches its old task, so it
is not added twice. Moving a meeting to another start time reads the relative deadlines again.

Items are filled in when a summary is stored. Meetings summarized before this existed, or whose
filling-in failed, are filled in by a background thread the service starts, one short transaction
per meeting, so the start does not wait for it and the lists fill in through the revision
(`action_item_runs` records which summary each meeting was read from, so this happens once, and a
newer summary is never overwritten by an older one).

How a line is read depends on who the app knows, and people get a name, or another one, after a
summary. So each item remembers its line (`read_from`), and the items are compared as those lines are
read now. A line that is there again, after a redo or an edit, keeps what its item said,
also an owner from the label over a group that another line has made a topic since. The item only
takes what the app reads better now, such as the owner once the person has a name.

The line of an item that the person deleted is remembered too (`deleted_action_items`), so that the item
stays away while they edit other lines of the summary. It comes back when they change that line, or put
it under someone else's name, and when the summary is made again. In the comparison it counts as one of
the items, or its task could take the tick of someone else with the same words, but the items that are
left get their tasks first.

The run also says which version of the words it went by. When the app reads more than that, the
summary is read once more at the next start, both as that version did and as the app does now. An
item that the earlier reading did not have is matched to the stored ones as after a redo, and added
if it is none of them. One that it had gets the task, owner and deadline that the app reads now,
unless the person changed it or it would then say less than before; when it is gone, the person
deleted it, and it stays away. An owner it had is replaced only by one that the line itself or the
label over it names, and taken away only from a wish (`Jeg vil at Lena booker skolen`). An item that
was made of a sentence that says there are none is removed when it is not ticked or changed. Nothing
else is, and ticks stay. When several lines gave the same task and it can't be told which of them
was deleted, the meeting is left as it is, and its summary goes on showing its own lines.

A summary's `action_item_lines` names the lines (0-based, end exclusive, lines split on LF or CRLF)
of each action item section that the list can stand in for, so the interface can show the items in
place of that section. The rule is one: every word, number and sign on a section's lines is on an
item of that line as the page shows it, and the label over a group is the owner of each of them.
Otherwise the section is shown, since a task that is there twice is better than one that is lost. An
unsure owner, a note in the heading, `before 15 January` (the page shows the day alone), a table
column the app does not know, a link's address and an item that the person has changed all make it
shown. Only layout marks, the place in a list, names of parts such as `Owner:` and what
stands for a missing owner or deadline count for nothing. The lines are decided when the items are
taken and stored with the run (`listed_lines`), so naming someone or changing or deleting an item
afterwards does not bring the section back. They are decided anew when a summary is edited, redone
or, after an update, read once more; then a section with an item that the person changed is shown,
but the line of one that they deleted still counts as on the page. Until that is done there are
none. Action items are not searched or exported on their own; the summary text they come from is.
They are in the database, so backups hold them. Logs hold ids and counts only.

## Where data lives

Everything is in one folder: the database `meetingnotes.db`, `settings.json`, audio under
`audio/<meeting id>/` until it is deleted after transcription, `backups/` with the database copies
made once a day, before upgrades, before old meetings are deleted and before a first test version (noted in
`test-version.json`), `before-restore/` with what restores set aside, `last-restore.json` with the result of the last one (and `restore-incoming/` and
`restore-pending.json` while one is under way), `last-backup.json` with the result of the last backup, and the lock files `worker.lock`, `recorder.lock`, `backup.lock` and `retention.lock` that keep
two processes from running jobs, recording, backing up or running the rules for old meetings at once. By default the
folder is the user's app data folder (`%LOCALAPPDATA%\MeetingNotes` on Windows; `meetingnotes
settings` prints it). The folder also holds `openvino-cache`, compiled speech models that can be
deleted at any time, and `models/speakers`, the speaker-label models (deleting it means
downloading them again at the next labelling). To use another folder, or to move your data, stop the service, move the folder
and set `MEETINGNOTES_DATA_DIR` to the new path.

## Backup and restore

Everything a person has is in the data folder on their own PC, so losing that folder loses
everything. These copies protect it.

**Before an upgrade.** When this version opens a database at an older schema version, it first
copies it with SQLite's online backup API to `backups/meetingnotes.v<old version>.<UTC time>.db` in
the data folder, opens the copy and runs SQLite's quick check on it, and only then upgrades. When the
copy cannot be made or does not check out (for example the disk is full), the app does not start and
says why in one sentence; the database is left as it was. The newest 5 copies are kept and older ones
of this name are deleted. A new database and one that is up to date get no copy, so a normal start
does no extra work. A database written by a newer version than this one is never opened or downgraded:
`serve` then only offers a restore (see below), and other commands refuse it with a sentence ("This database
was written by a newer version of the app ..."). `meetingnotes backup --list` lists the copies.
A run of the rules for old meetings that will delete meetings makes the same kind of copy first, in
the same folder but with its own name and limit of 3 (see Old meetings); `backup --list` lists those
apart, and `GET /backup` counts them apart (`retention_count`).

**Once a day.** The service looks a minute after its start and then every 15 minutes; when the newest
daily copy is from an earlier day and the database changed since, it makes the same kind of checked copy
as `backups/meetingnotes.daily.v<version>.<UTC time>.db` (`daily_copy.py`). The newest 5 are kept, with
their own limit, so they never push out the copies made before upgrades. "Changed" compares the new copy
with the newest one, page by page. It waits while a meeting records or a restore runs. A copy that fails
its check is thrown away, so a damaged database never replaces good copies; Settings then says that the
database is damaged. The copies hold no audio and are on the same drive.

**Before a test version.** The desktop app gives the service its version in `MEETINGNOTES_APP_VERSION`. The
first time that is a test version, such as `0.5.0-beta.1`, the service makes the same kind of checked copy as
`backups/meetingnotes.before-test.v<version>.<UTC time>.db` before it opens the database (`trial_copy.py`),
also when nothing in it has to be upgraded. When that fails the app does not start, as for an upgrade.
`test-version.json` in the data folder notes that a test version is in use, so the next ones keep that copy, and
when a normal version has opened the database again. The copy is deleted 30 days after that.

**Back up everything** (Settings > Backup, `POST /backup` or `meetingnotes backup`) writes a new
folder `AfterWords backup <local date> <time>` inside the chosen folder:

| In the backup | Why |
| --- | --- |
| `meetingnotes.db` | Meetings, transcripts, summaries, notes, tags, templates, word list; copied with the online backup API, so it is consistent while the app works |
| `settings.json` | The person's settings, including the folders |
| `audio/<meeting id>/mic.wav`, `system.wav` | Audio not yet deleted by the retention setting; the names hold ids only, never titles |
| `backup.json` | App version, database version, when it was made (UTC), file count, total size and a SHA-256 for each file, by relative name only |

Left out: the database copies in `backups/`; `last-backup.json`; `openvino-cache`, `models` and `speaker-models`, which are made or
downloaded again; lock files and scratch files; audio of deleted meetings; the audio of a meeting
that is still being recorded, since it is being written (the result says so); and the API keys,
which stay in the credential store and are never exported. The
access token of the service is made new at each start and is not stored. Audio deleted by the
retention setting while the backup runs is left out of `backup.json` too.

The folder must exist, be writable, have room for the backup plus 64 MB, and not be in the data
folder, in a Windows system folder, in the export folder's Work or Personal folders or in the Logseq
graph. Another drive or a network share is fine. The backup is written under a hidden name with an
`unfinished.json` marker and renamed when complete, so an interrupted backup is never taken for a
whole one. A run that fails removes what it wrote; one cut off by a crash is removed at the start of
the next backup (only folders with that name and this PC's marker). The copy runs in the service, not
in the job queue, so it never holds up transcription; it reads the audio in 1 MB chunks and reports
progress in bytes. One backup runs at a time, also across the app and the command line. Each run
writes its result to `last-backup.json` in the data folder while it still holds the backup lock, so a
backup made from the command line shows in Settings while the app runs. A data folder without a
database is refused; the backup never creates an empty one.

`meetingnotes backup --verify "<backup folder>"` checks every file against `backup.json` (missing,
changed, or not part of the backup) and runs the database check. A link or junction inside the backup
folder is reported, never followed.

**Restore** (Settings > Backup, or `/restore`; `restore.py`) takes a backup folder, one of the database
copies in `backups/`, or what an earlier restore set aside. The database is open while the app works, so
it goes in two steps:

1. *Prepare*, while the app works. The files that `backup.json` lists are copied into `restore-incoming/`
   and checked against their SHA-256; only the database, the settings and `audio/<id>/` track files are
   accepted, and links are refused. The database gets SQLite's quick check and is upgraded there when an
   older version wrote it. Nothing in use is touched, and a backup that cannot be used is found here. At
   the end `restore-pending.json` says it is ready.
2. *Swap*, at the next start of the service, before anything opens the database (the app restarts the
   service by itself). The current files are renamed into `before-restore/<UTC time>/` and the prepared
   ones into their place. `restore-pending.json` lists every rename before the first one, so a swap that
   was cut off or met a file in use is taken back, now or at the next start. If it cannot be taken back
   yet, the service refuses to open the database and says so.

What was set aside is kept for 30 days and can be restored in the same way, which is the undo. Further:

- A backup brings back the database, settings and audio. A database copy brings back only the database;
  the settings stay, and so does the audio of the meetings that both databases know.
- The backup folder and schedule chosen now are kept.
- "Delete old meetings" is turned off, because it would delete the restored meetings again. Settings says
  so. Audio that comes back is kept for the audio retention time from then on, and at least 24 hours.
- When the settings that come back send new summaries to another service outside this PC than before,
  Settings names it, until another one is chosen.
- A restore needs free space for the whole backup plus 64 MB, and does not start during a recording or a
  backup.

**When the database cannot be opened.** If it is damaged, written by a newer version of the app, or gone or
empty while there are copies of it or it was backed up before, `meetingnotes serve` starts with only `GET /health` (`status: "recovery"`),
`GET /events/state` and the restore routes, and the app shows what can be restored. Nothing writes to the
damaged data. `POST /restore/empty` starts without meetings. Other commands refuse to make an empty
database in place of a lost one. Any other error, such as a full disk, is reported as before.

**Audio without a meeting.** Meeting ids can be used again, so at each start audio folders the database
does not know are moved to `before-restore/` for 30 days rather than deleted or recorded over. Audio of a
deleted meeting that was in use at the time is marked with `audio/<id>.deleted` and deleted at the next
start.

A restore by hand still works: quit the app, run `meetingnotes backup --verify "<backup folder>"`, move
`meetingnotes.db`, `meetingnotes.db-wal`, `meetingnotes.db-shm`, `settings.json` and `audio` out of the
data folder, copy those of the backup in, and start the app.

API keys are not in a backup: on another PC, enter them again in
Settings.

## Settings file

`settings.json` in the data folder. Missing fields use the default. Choices are read without regard to case
or surrounding spaces; an invalid value is replaced by the default and its key is logged.

| Field | Default | Meaning |
| --- | --- | --- |
| `default_space` | `personal` | `work` or `personal` for new meetings |
| `default_engine` | `claude_api` | `claude_api`, `openai`, `ollama` or `local` |
| `label_speakers_default` | `true` | Speaker labels for new meetings (see Speaker labels). Off until 0.4.0: `false` in a file without `labels_from_start` is from then and counts as not chosen |
| `speaker_labels_max_minutes` | `180` | Computer audio longer than this is not labelled; the meeting is processed without labels and says why |
| `audio_retention_hours` | `24` | Hours to keep audio after transcription; `0` deletes it at once. The app accepts 0 to 24 |
| `stop_after_silence_min` | `0` | Stops a recording when the computer audio has been silent this many minutes, once it has carried a minute of sound (a call). `0` is off, otherwise 5 to 120: the others in a call are often quiet for a minute or two. The desktop app's notification says when a recording was stopped this way. A recording that never had computer audio, a paused one and one whose output device is lost are not stopped |
| `remind_to_tell_others` | `true` | One line on the page of a running recording that asks to tell the others about it |
| `notice_calls` | `true` | Look every 0.4 seconds at which program uses the microphone, to notice a call (see Calls). `false` looks at nothing |
| `ask_at_meetings` | `false` | Ask to record when a meeting in the connected calendar starts and no call is noticed (see Calls) |
| `calls_left_alone` | empty | Programs that are never taken for a call, by the names the app shows, such as `Zoom` |
| `default_language` | `en` | Meeting language when there is no speech to detect it from |
| `live_transcript` | `true` | Transcribe a recording while it runs, as far as this PC keeps up (see Transcription) |
| `openvino_model` | `OpenVINO/whisper-large-v3-turbo-int8-ov` | Hugging Face repo id (`owner/name`) or a local folder with an OpenVINO Whisper model |
| `openvino_model_revision` | a fixed commit | Commit of the Hugging Face model; empty takes the latest. Change it together with `openvino_model` |
| `openvino_device` | `GPU` | OpenVINO device: `GPU` (integrated graphics) or `CPU`. `NPU` was a choice up to 0.5 and is now read as `GPU`. When the first-run setup is finished and this is still the default, it is set to the device that suits the PC: a graphics card OpenVINO can use, else the processor's built-in graphics, else `CPU` (`GET /speech/devices` lists them) |
| `ollama_url` | `http://127.0.0.1:11434` | Must be on this PC |
| `ollama_model` | empty | Ollama model name; needed for the `ollama` engine. A model that runs on Ollama's own servers is refused |
| `ollama_num_ctx` | `8192` | Ollama context size |
| `ollama_timeout_s` | `900` | Seconds without a new word before an Ollama call gives up. For a long text, which the model reads first, the first word may take longer, two hours at most |
| `claude_api_model` | `claude-sonnet-5-6` | Model for the `claude_api` engine (own API key, kept in the credential store). A settings file keeps the model it has: someone on `claude-sonnet-5-5` is offered the newer one in the app |
| `claude_api_declined_model` | empty | The offered model the person said no to; it is not offered again |
| `claude_api_timeout_s` | `600` | Seconds before a `claude_api` call gives up |
| `openai_base_url` | empty | Base URL of an OpenAI-compatible service, such as `https://api.example.com/v1`; `https://` unless it is on this PC. Its key belongs to this address (scheme, host and port): a new address needs its key again, and the old address's key is deleted |
| `openai_model` | empty | Model name; needed for the `openai` engine |
| `openai_name` | empty | Shown instead of the host name |
| `openai_context_tokens` | `32768` | The model's context window (at least 4096) |
| `openai_timeout_s` | `600` | Seconds before an `openai` call gives up |
| `setup_done` | `false` | The first-run setup was finished. Choosing `default_engine` (in settings or with `engines use`) also finishes it, and `GET /setup` counts an install with meetings, or a settings file from before this setting, as set up. Until it is really `true` here, a key from `ANTHROPIC_API_KEY` writes no summary by itself |
| `mic_device` | empty | Microphone name from `meetingnotes devices`; empty is the system default |
| `system_device` | empty | Output to capture; empty is the system default |
| `export_dir` | empty | Folder for Markdown files; empty uses `AfterWords` in the user's Documents folder. Must be a full path on this PC, not a network path |
| `logseq_graph_dir` | empty | Logseq graph folder; empty turns Logseq export off. Same rules as `export_dir` |
| `logseq_content` | `summary` | What a Logseq export holds when no parts are named: `executive` (the summary's first section), `summary` or `all`. A meeting without a summary sends its notes |
| `logseq_api_url` | `http://127.0.0.1:12315` | Logseq's API server, for `--to logseq-db`. Only `http://` on this PC (`127.0.0.1`, `localhost`, `[::1]`) is used |
| `logseq_db_graph` | empty | The Logseq database graph exports may write to; set it with `meetingnotes logseq set-graph` |
| `backup_dir` | empty | Folder that "Back up now" and `meetingnotes backup` write into; a full path, which may be on another drive or a network share |
| `archive_after_days` | `null` (off) | Archive meetings older than this many days, 7 to 3650 (see Old meetings) |
| `delete_after_days` | `null` (off) | Delete meetings older than this many days, 7 to 3650. Must be more than `archive_after_days` when both are set; otherwise it is read as off |

## Tests

```
uv run pytest -q
uv run ruff check src tests
```

The tests use fakes for audio devices, transcription and summary engines: they record nothing, call
no service and download no model.

`uv run pytest -q -n 4 --dist loadgroup` runs them four at a time, as CI does, which takes much less time.
The tests that need a real sound server share an `xdist_group` mark, so they still run one after another.

## Known limits

- A headset gives the best result. On loudspeakers the others' words are taken out of the microphone's
  track, but now and then a few can still be written as "me", or some of yours be lost when you all talk
  at once, most of all when you are much quieter than the loudspeakers.
- When the PC plays your own voice back ("Listen to this device", or a headset's own monitoring) within
  about 30 ms, it looks like an echo and is written as "others".
- When the microphone and the loudspeakers have clocks of their own, the two tracks can shift against each
  other in a long call. The echo is followed as they do, but not when they have shifted by more than about
  0.1 s while nobody in the call spoke, by 30 ms before the first of them did, or in about the first or the
  last half second of the recording.
- Recording works on Windows (WASAPI) and Linux (PulseAudio, or PipeWire with its PulseAudio part).
- The Ollama engine needs Ollama installed and the model pulled. The Claude engine needs your own
  API key.
- The first transcription downloads the speech model from Hugging Face: 828 MB for the default
  model (see Transcription).
- If the service is killed while recording, that meeting stays in status `recording` until the
  next `record`, `import`, `worker` or `serve` finishes it (see Commands). Audio not yet written to
  disk when the process died is lost.
- Nothing about transcripts, notes, summaries, comparisons, questions, answers or authors is written to the logs; they hold ids, counts and
  durations only.
- Speaker labels run on the CPU and can take a long time on long meetings; see Speaker labels.
- A database opened by this version is upgraded in place (schema version 14) after a copy is made in
  `backups/` (see Backup and restore). Older versions of the app refuse to open it: going back means
  restoring that copy by hand, and any change made since is then lost.
- OpenVINO's usage statistics come from its model conversion tools, which `import openvino` loads
  and which send an event on import unless opted out; the app sets `OPENVINO_TELEMETRY_OPTOUT=1`
  before it first imports OpenVINO.
