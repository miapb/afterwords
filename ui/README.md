# meetingnotes ui

The interface of AfterWords: React, TypeScript (strict) and Vite. It talks only to the
local service in `../service` over its HTTP API. It runs in a browser during development and as a
desktop app in the Tauri shell in `src-tauri/` (see "Desktop app" below).

Needs Node 24 or newer.

```
npm ci
```

## Run against the real service

1. Start the service with a fixed port and token, and allow the dev server's origin. From `../service`
   (PowerShell):

   ```
   $env:MEETINGNOTES_TOKEN = "<at least 16 random characters>"
   uv run --all-extras meetingnotes serve --port 8765 --dev-origin http://127.0.0.1:5173
   ```

   Without `--port` and `MEETINGNOTES_TOKEN` the service picks both itself and prints them as its first
   line (`{"port": ..., "token": ...}`). Set `MEETINGNOTES_DATA_DIR` to a scratch folder to try the
   app without touching your real meetings.

2. Copy `.env.example` to `.env.local` (not committed) and fill in the same port and token:

   ```
   VITE_MEETINGNOTES_URL=http://127.0.0.1:8765
   VITE_MEETINGNOTES_TOKEN=<the token>
   ```

3. `npm run dev` and open http://127.0.0.1:5173. The dev server listens on 127.0.0.1 only, so the
   origin is `http://127.0.0.1:5173`, which is what `--dev-origin` must say.

The token is read in `src/api/connection.ts` only, kept in memory, and dropped from production builds.

## Mock mode

```
npm run dev:mock
```

Runs the app on invented sample data through a mock service worker (MSW), with no service needed.
Changes are kept until the page reloads. Mock mode is for the dev server only: `vite build --mode mock`
stops with an error, so the mocks can never ship. Other data sets: `?scenario=recording` (a recording in
progress), `?scenario=nosignal` (a recording whose microphone gives no sound), `?scenario=lowdisk` (a recording started on an almost full disk), `?scenario=empty` (no meetings, setup done), `?scenario=firstrun` (a new install: the first-run
setup), `?scenario=localgeneral` (the general engine pointed at a server on this PC), `?scenario=nomic`
(no microphone found), and for Settings > Backup `?scenario=nobackup` (no folder chosen, never backed up),
`?scenario=backuprunning` (a backup part way), `?scenario=backupfailed` (the last run failed) and
`?scenario=restored` (a restore that can be undone), `?scenario=damaged` (the recovery screen) and
`?scenario=nocopies` (the same with nothing to restore), and
`?scenario=newpc` (the default data on a PC without the speech model: meeting 2 is downloading it), `?scenario=retention` (the archive rule on, two archived meetings, 20 and 21, a kept one, 22, and one old enough to delete, 23), for example
`http://127.0.0.1:5173/?scenario=recording#/meetings/9`. The default data has questions on three
meetings: a short answered thread (meeting 1), one being answered (meeting 6, it never finishes) and
one that failed (meeting 5); a new question is answered after a few seconds. Meeting 1 has code
insights written already and a strong match to write more from; meeting 4 has no match strong enough.
Set `db.noCodeInsights` in a test for a service from before code insights. Action items sit on meetings 1, 4, 6, 8, 10
and 11, with one overdue, two done (one no longer in the summary) and two added by hand; the mock
reads only ISO dates from a typed deadline.

## Checks

| Script | What it does |
| --- | --- |
| `npm test` | Vitest: the pure modules in `src/lib` and the app against the mocked API (jsdom, time zone fixed to Europe/Oslo) |
| `npm run lint` | ESLint with typescript-eslint (strict, type-checked) and the React hooks rules |
| `npm run typecheck` | `tsc -b`, then `api:check` |
| `npm run build` | Type check and production build into `dist/` |
| `npm run api:types` | Regenerates `src/api/schema.d.ts` from `../service/openapi.json` |
| `npm run api:check` | Fails when `src/api/schema.d.ts` is older than `../service/openapi.json` |
| `npm run screenshots` | Mock-mode screenshots of the main states at 1440x900, narrow widths 1280, 1100, 1000, 760 and 720, and the side panes at their limits, light and dark, into `screenshots/` (not committed) |
| `npm run docs:images` | The pictures in `README.md` and `GUIDE.md`, from the mock data at 1280x800 (twice the pixels), light, into `../docs/images/`, and light and dark for the guide on the download page into `../site/images/guide/` |
| `npm run site:images` | The pictures on the download page (`../site`), from the mock data, light and dark, into `../site/images/`. Needs Playwright in the same way |
| `npm run site:guide` | The guide on the download page, `../site/guide.html`, from `../GUIDE.md` and `../site/index.html`. Run it after changing one of them; CI checks that it is up to date |

After the API changes: run `uv run meetingnotes openapi --out openapi.json` in `../service`, then
`npm run api:types` here, and fix what the type check reports.

`npm run screenshots` needs Playwright, which is not a dependency of the app: point `NODE_PATH` at a
folder that has it (`npm root -g` after `npm i -g playwright`). It uses the installed Microsoft Edge;
set `PW_CHANNEL=chromium` to use a browser downloaded by Playwright instead. It serves on port 5179;
set `SCREENSHOT_PORT` when that port is taken. A name filter takes only some shots, such as
`npm run screenshots -- backup`. `npm run docs:images` works the same way, on port 5180; run it
after a change to a screen the guide shows, and commit the pictures.

## Layout

| Folder | What lives there |
| --- | --- |
| `src/api` | Connection seam (`connection.ts`), typed client (`client.ts`), generated `schema.d.ts`, type aliases, error text, and all TanStack Query hooks (`queries.ts`) |
| `src/lib` | Pure, tested logic: dates and day boundaries, formatting, filters to query, search words and match marking, job status and how fresh the state is, autosave state machine and the unsaved-notes store, settings diff, theme, action item groups, due text and the summary without its action item lines, batch export request and result text, compare limits and reason text, the cloud hosts already accepted (shared by compare and ask), code folder states and match paths, backup sizes and progress text, the speech model download note |
| `src/components` | Small shared parts: button, dialog, tabs, Markdown view, engine picker, cloud notice, empty and error states |
| `src/features` | The screens: `engines` (an engine's fields, key and Test, shared by Settings and the first-run setup), `recording` (top bar, new recording), `sidebar` (with the search box, the action items entry and the new meeting without a recording), `actionItems` (the page across meetings and the block on a meeting), `meetings` (list and filters), `search` (results), `meeting` (header, status, notes, notes from others, compare and the combined summary, the comparison view, the Ask view, where in the code), `settings` |
| `src/app` | App shell, providers, hash route, theme hook |
| `src/shell` | Desktop app only: the gate that waits for the service and shows the error screen with Retry, and the bridge to the shell's commands and events |
| `src-tauri` | The Tauri shell (Rust), see below |
| `src/mocks` | Invented sample data and MSW handlers, used by mock mode and the tests |
| `src/styles` | Design tokens (`tokens.css`), global rules, shared input styles |

## Buttons and red

- In a dialog, a small window or a form, Cancel comes first and one filled button stands last, to the right:
  `primary`, or `danger` when it deletes or throws away. A button that only opens such a question is `dangerText`.
  `src/styles/buttonOrder.test.ts` checks it.
- A red box (`--warm-tint` with `--warm-text`) is for what failed, or can lose something now, and says so in words.
  A reminder or a tip gets a quiet box (`--field`). `src/styles/red.test.ts` has the list.

## Side panes

The meeting list (240 to 480 px) and the transcript drawer beside the page (300 to 640 px) are resized
by dragging their inner edge, or with the edge focused: Left and Right move it 16 px (48 px with Shift),
Home and End go to the narrowest and widest, Enter or a double-click goes back to the default. The page
between them keeps at least 480 px; when the window is too narrow for the chosen widths the drawer gives
way first, then the list, and both come back when the window grows. The widths are kept on this PC in
`meetingnotes.paneWidths` (`src/lib/paneWidths.ts` sets them as `--sidebar-width` and `--drawer-width`
on the app's root). Where the list or the drawer lies over the page, it has no handle and its default
width.

The line over the tags in the side menu is dragged up and down the same way (Up and Down with the
keyboard), which moves room between the meetings and the tags. The meetings keep at least 120 px; close to
the heading the tags fold away, and Enter or a double-click goes back to the height that fits. The height
is kept in `meetingnotes.tagsHeight` (`src/lib/tagsHeight.ts`).

## Engines

Settings > Engines, the first section, has one card per summary engine from `GET /engines`: its name,
where the text goes ("Stays on this PC" or "Sent to" the host), whether it is ready or what is missing,
the default marker with Use as default, and the fields that engine has (model; for the general,
OpenAI-compatible engine also its address, display name and context size), each saved when left. An
engine that takes a key has a password field that is never filled in: the key is sent once with a plain
request (not a TanStack mutation, so no cache holds it), the field clears, and the card then says only
that a key is saved, with Replace and Remove. Test sends the service's fixed test prompt and says how long
it took or why it failed. Every place that says where text goes (the meeting's top bar, the engine menu,
the compare notice, the retry button when the engine's address moved since the failed try) takes it
from the same list; until the list has loaded only the engine names are shown.

While `GET /setup` says `setup_done` is false, the main area shows the first-run setup instead of the
empty page: the engines to choose from, the chosen one's setup, and Finish (`POST /setup`, enabled once
that engine is ready). Set up later hides it until the app starts again; nothing is stored.

## Export

The meeting's More menu has Copy (a popover to pick summary, combined summary, your notes, notes from
others and transcript, copied as one Markdown block with a short header for pasting into an LLM or a
notes app, with the size, and a note when the text may be too long to paste; the choice is
remembered)
and a "Send to" group: Markdown file and Word file (the path shows in the status text next to the
menu), Print or PDF (the meeting as its own page in the print dialog, where saving as PDF is one of
the printers), Obsidian (only when a vault folder is set) and Logseq (unavailable until the Logseq
folder is set). Above it, "Export contains" picks what the file, Word, print and Obsidian exports
hold: Executive summary (the summary's first section), Full summary or Combined summary; never the
transcript. The choice is remembered, and a meeting without the chosen text sends the nearest it has
(the summary, else the combined summary, else the notes). The printed page has the title, one line
with the date, length, space and tags, and the text set for paper. Saving and sending wait until a meeting is recorded and
processed, and nothing is copied or exported while the typed notes cannot be saved. Settings > Export
holds the folders and exports several meetings from one space or both (the default space unless All
is chosen), by tag, dates or both; that request may run for up to 15 minutes before the interface
gives up on it. The service renders all text and writes all files; the interface only copies what it
gets back. Only the parts a meeting has are offered: one without a recording has no summary or
transcript, and the combined summary is the latest version, edits included. See Export in
`../service/README.md`.

## Compare notes

"Compare notes", behind the arrow beside New recording, needs no meeting: it makes one without a recording, called
"Notes comparison", at once and opens its Combined summary tab with the form for pasted notes open until two
sets are in. From there it is the same compare as below.

Notes from others are added on the meeting page; Compare and combine writes the combined summary
(editable, with versions) and a comparison. The notes page shows the combined summary and one line on
what the comparison found, with Open comparison. The comparison is its own view, opened with the
Comparison toggle in the top bar (shown once a meeting has a comparison, with the number of
disagreements not yet chosen): disagreements first, each topic a section with the claims as radios
(yours first; checkboxes when there are three or more, to keep several) and Keep both, in a card with what the recording says and its lines below the claims
(a line opens the transcript drawer there); then what only one note
has, by person; then what both have, folded away. Choices can only change on the latest version. A
line above, read out but not shown, says how many are left to choose and how many the recording has
an answer for (a live region); Accept suggestions (shown when the recording suggests any) fills those in and Clear choices asks first. A choice is saved at once
and rolled back with a sentence when the save fails. "Update combined summary with your choices",
below the disagreements and beside the combined summary, rewrites the combined summary as a new version;
it asks first for a cloud host not yet accepted and says why when it cannot run. Chips filter on one
group, and on one person when more than two notes were compared; the choice is not kept. The view shows the version picked on
the notes page and the state of a running or failed run. It is part of the address
(`#/meetings/10?tab=comparison`, with `&line=` for a transcript line opened from it), so Back leaves
it; opening another meeting goes to its notes page.

## Decision log

The meeting's Decisions tab holds its series (pick one, make one, or none) and, once it has
one, the decision lines found in the summary. Each line is confirmed by the person: added to the log
as a new decision or as a change to, or the dropping of, an earlier one (pre-selected when the service
suggests one), or set aside as the same as before or not a decision. What the meeting added to the log
is listed as cards with Edit (the wording) and Remove, and a decision can be typed by hand. Without a
series, Add to the log opens the series menu first. See Decision log in `../service/README.md`.

The Decision log page (`#/decisions`, `#/decisions/<series id>`; in the side menu once a series exists,
and behind the Decision log button on the tab) shows one series in two views. By decision (the default) has one card per decision
with its text as it stands, whether it stands, was changed or was dropped, and its history behind the
card. By meeting is a timeline: one heading per meeting day, newest first, where a line a later
meeting changed or dropped is dimmed and marked Replaced later. In both, a line's kind is a menu that
corrects it or removes the line from the log. The bin on a card deletes the whole decision after a
confirmation, and Add decision takes the day it was made. The page title is the series name; with
more than one series a select switches between them. Export writes the log as a Word or Markdown
file and shows where, or opens it in the print dialog; Show who decided adds the person.

## Ask about a meeting

The Ask toggle in the top bar (next to Transcript and Comparison; beside the open drawer the toggles
show only their icons) opens the meeting's Ask view (`#/meetings/1?tab=ask`). It holds the thread,
oldest first, with the field after it: Enter sends, Shift+Enter starts a new line. A sent question shows
at once with "Answering…" (no percent), or "Waiting for other work to finish…" while its job is queued
behind another; a new question waits until it is answered. A question is never shown as the meeting's
status in the list. Each answer is
Markdown with its cited lines as time chips (a chip opens the transcript drawer at that line), names
the engine that wrote it, and has Copy and Delete; a failed one shows the reason and Retry. A new
answer is announced once to screen readers, and focus stays in the field. An empty thread offers
example questions that fill the field. A question typed but not sent is kept for that meeting while the app is open, so closing the view does not lose it. Before the first question (or a retry, which uses the engine of
the failed try) goes to a cloud engine the view asks once per host; a host accepted when comparing is not asked again (both keep it in
`meetingnotes.compareCloudHosts`). The view says why when a question cannot be asked now. See Ask about
a meeting in `../service/README.md`.

## Action items

The sidebar's Action items entry shows a quiet count of open items in the
chosen space and opens its own page (`#/action-items`). The page follows the space chosen in the
sidebar and groups items as Overdue, This week (up to Sunday), Later and No date, with Done after
them, collapsed under All. Open is the default; Done and All are the other choices, and an owner can
be chosen too. A tick shows at once and is undone if the service refuses it, with the reason. An
item ticked or unticked stays where it is until another filter is chosen, so it can be ticked back.
Each row has the task as the checkbox's label, the owner and deadline as its description (an overdue
one with a warm dot and "overdue" for screen readers), a link back to the meeting, and Edit and
Delete; Delete asks first in a small popover, as the meeting's delete does.

A meeting shows its own action items under the summary, in the summary's order, with Add action
item. When every line of the summary's action item section became an item, the summary of the
latest version is shown without that section, so the items do not show twice. It is shown whole for
earlier versions, while the items load or when they could not be loaded, and while a search hit lies
in that section. Saving an edit that moves an item to another group keeps focus on its Edit button
there, or gives it to the page title when the item left the list. See Action items in `../service/README.md`.

## Where in the code

Settings > Code links repo folders, each to one space, and shows each folder's index state, counts
and when it was last indexed, with Index again and Remove (which removes only the index, never the
folder). While a folder is indexed, its list is polled once a second. A recorded meeting with a
summary shows "Where in the code" under the summary: the files and symbols the service matched to
each topic, with Copy path (the path relative to the repo folder, with its line). The section is left
out when the meeting's space has no linked folder or nothing matched. When the matches were never
made, Look in the code makes them; when the summary or the code changed since, Look again makes them
again. Both run on this PC only. See Where in the code
in `../service/README.md`.

Under the matches, Write code insights asks the engine which files and symbols are likely to change,
and the risks and open questions. It never runs by itself. When no match is strong enough there is no
button, only a quiet line; when one cannot be written now, the button is unavailable with the reason.
With a cloud engine a line says what is sent and where, that obvious secrets are left out by pattern
only, and the first run asks once per host. The request names the engine the notice was shown for, as
Ask does, so a meeting switched to another engine meanwhile is not sent there. A host
accepted for meeting text is asked again here: code has its own list, `meetingnotes.codeCloudHosts`.
The newest version shows as Code insights, with the engine that wrote it, the number of files sent,
Delete, and the earlier versions behind Show earlier versions; a muted line says what could not be
sent, when something was left out. A file in the answer that was sent
becomes a link that copies its path and first line, as Copy path does; other paths stay text. A
failed version shows the reason with Retry and Delete. Against a service without code insights the
matches show as before, with no button and no section. See Code insights in `../service/README.md`.

## Backup

Settings > Backup keeps the folder backups go into (a full path, saved on blur and checked by the
service), Back up now with a progress bar counted in bytes, and the last backup: when, its own folder
and size, or "Never backed up.". A failed run shows its sentence under the last good backup. A quiet
line says where the automatic copies, made once a day and before each upgrade, are kept. While a backup runs, the
status is polled once a second; the button stays focusable and says Backing up…. A hidden live region
announces only the start and the end.

Restore, below it, lists what the service can restore and can look in another folder without changing
the backup folder. `RestoreDialog` asks, saves notes that are still being typed, shows the progress and
calls the shell command `restart_to_restore`; when the service runs again the page loads anew, so nothing
from before the restore is saved into the restored data. In a browser tab the service has to be started
again by hand. `RecoveryGate` shows the recovery screen in place of the app when `GET /health` says
`recovery`. See Backup and restore in `../service/README.md`.

## Old meetings

Settings > Old meetings has two rules, both off until turned on: archive meetings older than a number
of days, and delete them. Each field shows, before anything is saved, how many meetings the rule would
affect now (`GET /retention/preview`). Turning delete on or choosing fewer days opens a confirm step that
repeats the number; a later day count or off is saved at once. Delete days that are not more than archive
days are refused with a sentence and nothing is saved. The confirm step is the interface's own: the
service saves the days it is sent. A quiet line says what the last run did: when the clock looked
wrong it says to check the date and time; when the run held back deleting more than half of all
meetings it gives both numbers and a "Delete N meetings now…" button, which asks to confirm that
number and runs the rules once (`POST /retention/run`).

The meeting's More actions menu has Archive or Unarchive and Keep or Stop keeping; the details line shows
Archived and Kept as words. Archived meetings leave the meeting list and the open action items. The
Archived button after the space filters shows only archived meetings, and search has "Also search
archived meetings". When the list is empty only because every meeting is archived, it says how many
are archived and offers Show archived meetings, instead of the first-run text.

Against an older service, whose settings have no `archive_after_days`, none of this is shown: no
section, no menu items, no Archived button, and search sends no `archived` field.

## Search

The search box at the top of the sidebar (Ctrl+K or `/` to focus it, unless another field such as the
notes editor has focus) searches transcripts, the latest
summaries, your notes, notes from others, the latest combined summary, titles, series and tags once two letters are typed, a quarter second after typing stops (Enter
searches at once). The results replace the meeting list and keep the space, tag and date filters. Up
and Down move through them, Enter opens one, Escape in the box clears it. A transcript hit opens the
Transcript tab scrolled to that line, which is marked; summary and note hits open their section, a hit
in notes from others scrolls to that person's notes and a combined-summary hit to the combined summary. The query
and the opened hit are part of the address (`#/meetings/12?q=budget&tab=transcript&line=345`), so
back, forward and reload keep them. Highlights in hits come from the service as plain-text parts, never HTML; those
in a result's title, series and tags are made here (`markWords`).

## Speaker labels

The status in Settings > Speaker labels comes from `GET /speakers`.

The model is downloaded once at the first labelling. (A second one, needed only when the user gives a
number of people the first cannot meet, is downloaded without a note.) While `GET /speakers` says `download_bytes` is above 0, the "Label speakers"
checkbox (meeting header and new recording), the "Add speaker labels" dialog and the first-run setup say
in one line how much is downloaded from Hugging Face and that the audio stays on this PC; after the download nothing is
said. While the label step downloads, the live job carries `activity: "downloading_speaker_model"` and
its progress is the download's: the status reads "Downloading the speaker model", then "Labelling
speakers" from 0 (`src/lib/status.ts`). Mock mode downloads for a few seconds at the first label job.

## Speech model

The first transcription downloads the speech model once (828 MB for the default model). While
`GET /setup` says `speech_model.present` is false, the first-run setup and the import dialog say
so in one line, with the size when the service gives it; after the download nothing is said. While the
transcribe step downloads, the live job carries `activity: "downloading_speech_model"`: the status line
reads "Downloading the speech model (one time), step 1 of 5, 312 of 828 MB" (the percent when the size is
not known, and neither while `progress_known` is false), the meeting list "Downloading the speech model" with the bar, then "Transcribing" from 0
(`src/lib/status.ts`). An older service sends neither field, and the app shows "Transcribing" as before.
In mock mode, `?scenario=newpc` shows the download and `?scenario=firstrun` the sentence in the setup.

## Desktop app

The Tauri 2 shell in `src-tauri/` runs the interface as a window with a tray icon and no terminal. It
starts the service itself, so there is nothing to start by hand. It runs on Windows and, from source
only, on Linux. It needs Rust (stable) and, for the service, uv. On Windows also the MSVC toolchain and
the WebView2 runtime (part of Windows 11); on Ubuntu or Debian also the packages
`libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev build-essential`.

| Script | What it does |
| --- | --- |
| `npm run tauri:dev` | Starts Vite and the app in debug mode. The service runs from this source tree (`uv run --project ../service --all-extras meetingnotes serve`) unless `shell.json` says otherwise; the first start installs its packages and can take minutes |
| `npm run tauri:build` | Production build of the interface, then a release build of the app: `src-tauri/target/release/afterwords.exe`. No installer is made (`bundle.active` is false); the installer comes from `packaging/build.ps1` (see `packaging/README.md`) |

Build the release app with `npm run tauri:build`, not with a plain `cargo build --release`: without
the Tauri CLI the build lacks the bundled interface and would load the dev server address, so such a
build refuses to start and says so.

Before you share a build: the release exe holds the source paths of the crates it was built from,
which include your user folder (`C:\Users\<name>\.cargo\registry\...`) and this repository's
path. Remap them at build time, for example in PowerShell in this folder:

```
$env:RUSTFLAGS = "--remap-path-prefix=$env:USERPROFILE\.cargo=cargo --remap-path-prefix=$((Get-Location).Path)=src"
npm run tauri:build
```

`packaging/build.ps1` applies the same remap when it builds the installer. Changing `RUSTFLAGS`
rebuilds everything once. One path can still remain: a dependency (`ctor`) that
stores its folder through an environment variable, which the remap does not reach. Search the exe for
your user name to check.

`cargo test`, `cargo fmt --check` and `cargo clippy --all-targets -- -D warnings` run in `src-tauri/`.

### Which service it starts

The shell reads the command from `shell.json` in its config folder
(`%APPDATA%\app.afterwords.desktop\shell.json`), or from the file named by the environment
variable `MEETINGNOTES_SHELL_CONFIG`:

```
{"serviceCommand": ["uv", "run", "--project", "C:/path/to/meeting-notes/service", "--all-extras", "meetingnotes", "serve"]}
```

The shell adds `--port`, passes a new random token (32 bytes, hex) in `MEETINGNOTES_TOKEN` (never on
the command line), and checks the first stdout line `{"port", "token"}`. Without `shell.json`, debug
builds run `../service` from this source tree, and release builds run the Python the installer puts
in `runtime\` under the install folder: `runtime\python.exe -I -m meetingnotes.cli serve`, in
isolated mode, so PATH, `PYTHONPATH`, a venv, uv and the current folder play no part. A release exe
built without the installer has no `runtime` folder and shows an error screen saying it could not run
that file; give it a `shell.json`. `MEETINGNOTES_DATA_DIR` and the rest of the environment are passed
on to the service unchanged.

The installer (`packaging/build.ps1`) is not signed, so Windows SmartScreen warns on the first run of
the download, and there is no update check. Also still missing: an installed app id, without which
Windows shows notifications as coming from PowerShell.

### How it behaves

- **Port and CSP.** The service is asked for port 47615 and, if that port is taken or reserved by
  Windows, 47616 to 47619 in turn. The CSP in `tauri.conf.json` is the built page's policy with
  `connect-src` narrowed to exactly these five ports (a Rust test keeps the two lists in step). A
  fixed short list was chosen over rewriting the header at runtime because it keeps one static policy,
  and a restarted service gets the same port again, so the page never has to reload.
- **Process tree.** The service starts suspended inside a Windows job object with "kill on close",
  then resumes, so uv, Python and the job worker are all in the job. Stopping terminates the job;
  when the app crashes or is killed, Windows closes the handle and ends the tree. (The worker also
  stops by itself when the API process is gone.) On Linux the service gets a process group of its own
  instead; when the app is gone, its stdin closes and it stops by itself.
- **Clean stop.** The service runs with `--exit-on-stdin-eof` and a pipe as stdin. To stop it (Quit,
  or a restart from the error screen) the shell closes that pipe: the service shuts down as on
  Ctrl+C, stops a running recording and stops the worker, which gives a cut-off processing step its
  attempt back. The shell waits up to 25 seconds (uvicorn's 5 s plus the worker's 10 s stop limit)
  and only then ends what is left through the job object. The log says which way it went. At Windows
  shutdown or sign-out the same stop runs, but Windows may end the processes before it is done; the
  service then finishes an interrupted recording at the next start.
- **Close and quit.** Closing the window hides it to the tray; recording and processing go on, and a
  notification says so the first time. Tray menu: Open, Start or Stop recording (with the defaults
  from the settings), Quit. Quit first asks the page to save typed notes
  (`window.meetingNotes.flushNotes()`), asks before quitting if that failed, and if a recording runs
  asks before stopping it through the API (so the audio is finalized) and quitting. If a meeting is
  being processed it says that processing continues at the next start. Then the service is stopped
  cleanly (above); the window, or the tray tooltip, says "Closing" while that runs. A second start of
  the app shows and focuses the running one. On a Linux desktop without tray icons, such as GNOME
  without an extension, closing the window is Quit: a hidden app could not be ended.
- **Size.** Ctrl with +, - and 0 sets the web view's zoom (`src/shell/WindowZoom.tsx`), from 50 to 200%, and
  the choice is kept in `meetingnotes.zoom`. The interface needs 720 px, so a window that is too narrow for the
  chosen size shows the largest that fits, and the chosen one comes back when it grows. In a browser tab the
  browser does this itself.
- **Service failure.** When the service cannot start or stops, the window shows what failed, where
  the log is and a Retry button. The app stays mounted behind that screen, so typed notes are kept.
- **Notifications.** Recording started and stopped, meeting processed or failed, and a new summary
  ready or failed; they hold the meeting title only. The shell polls the service for these itself, so
  they also come while the window is hidden.
- **Security.** The page can call only the shell's four commands (`connection`, `service_status`,
  `restart_service`, `restart_to_restore`, `notes_flushed`) and listen to its events: no shell, file system, HTTP, dialog or
  notification API. Navigation away from the app and new windows are blocked. No remote content,
  updater or telemetry; devtools are off in release builds, and a release build clears
  `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS`, `WEBVIEW2_BROWSER_EXECUTABLE_FOLDER` and
  `WEBVIEW2_USER_DATA_FOLDER` at start, so no debugging port or other browser can be slipped in
  through the environment. Debug builds keep them (useful for driving the window in tests).
- **Logs.** `%LOCALAPPDATA%\app.afterwords.desktop\logs\meetingnotes.log`: the shell's log and
  the service's stderr, at most 1 MB per file and three old files. The token is removed from every
  line. From the service, log records are kept as they are (without the once-a-second state polls),
  but a traceback is replaced by one line with the exception's class name: exception messages, from
  the service or the libraries it uses, can hold values such as text from a meeting. The service's
  own log lines are written to hold ids, counts and durations only, but that is not guaranteed for
  every library.

### Icons

The sources are in `src-tauri/icons-src/`: `app.svg`, `app-small.svg` (drawn on a 16 px grid and used
up to 32 px, where the full drawing would blur) and `recording.svg` (the tray while recording).
`node scripts/icons.mjs` draws every file in `src-tauri/icons/` from them, with Playwright on
`NODE_PATH` as for the screenshots (`PW_CHANNEL=chromium` where Edge is not installed). In `icon.ico` only
the 256 px picture is PNG; the smaller ones must stay bitmaps, or Chrome shows the downloaded installer
with a general icon. The favicon in `index.html` is `app-small.svg` as a data address.

## Notes on the shell seams

- `getConnection()` in `src/api/connection.ts` is the single place that knows the address and token:
  from the shell's `connection` command in the desktop app, from `.env.local` on the dev server.
- The built `index.html` carries a Content Security Policy that only allows connections to
  `127.0.0.1` and the Tauri IPC, and styles from the app's own files only. `connect-src` allows any
  port on `127.0.0.1` because the port is not known at build time; the shell's CSP in
  `src-tauri/tauri.conf.json` narrows it to the service's ports.
- Before quitting, the shell calls `await window.meetingNotes.flushNotes()` (through
  `src/shell/shell.ts`). It saves
  notes that are typed but not yet stored and resolves to `true` when the service has all of them
  (`false` means a save failed: the shell then asks before quitting). The app also saves
  when the page is hidden (`visibilitychange`, `pagehide`) and asks before a reload with unsaved
  notes, but a window close by the shell may not wait for those.
- Links in summaries are shown as text with their address; they never navigate, and the shell blocks
  any navigation away from the app. Opening them in the system browser would need a new shell command.
