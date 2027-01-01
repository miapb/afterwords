# Tests of the whole app

These tests use AfterWords as a person does: they click through the real interface, with the real service behind
it. They find what the tests of each part can't, such as a title that is there but can't be read.

Nothing of yours is touched. Every test gets a data folder of its own with invented meetings, keys go into a file in
that folder and not into the computer's password store, and a small stand-in on this PC answers as the summary
service, so nothing costs money or leaves the PC.

## Run them

Once, and again when `service/uv.lock` or a `package-lock.json` changes:

```
cd service && uv sync --frozen --extra audio --extra openvino --extra claude-api --extra secrets
cd ../ui && npm ci
cd ../e2e && npm ci && npx playwright install chromium
```

After each change of the interface run `npm run build` in `ui/`. Then, in `e2e/`:

```
npm test               # all of them, about two minutes
npm test -- meeting    # the files with "meeting" in their name
npm test -- --headed   # watch it happen
npx playwright show-report out/report
```

CI runs them on every pull request that changes the interface, the service or these tests. When one fails, its log
shows what was on the page and what the service wrote, and the pictures are in the run's `e2e-report`.

## What they cover

| File in `tests/click-through/` | What it does |
| --- | --- |
| `setup.spec.ts` | A new install: the first screen, a key for a summary service, a wrong key |
| `meeting.spec.ts` | One meeting: title, notes, names, decisions, summary, transcript, ask, delete and undo |
| `action-items.spec.ts` | Tick, filter, owners, ticks after a new summary |
| `series.spec.ts` | Meeting series and types: rename and delete a series, a summary for the chosen type, what the last meeting left open |
| `side-menu.spec.ts` | Search, tags, width, long lists |
| `summary-faults.spec.ts` | The summary service refuses, stops half-way or is not there |
| `no-network.spec.ts` | The PC loses its network: a meeting opens, a change is saved |
| `release-notes.spec.ts` | What is new after an update, and the release notes in Settings |
| `backup.spec.ts`, `export.spec.ts` | Back up and restore, export |
| `pages.spec.ts` | Every page, light and dark, wide and narrow: contrast and names for screen readers (WCAG A and AA), nothing wider than the window, no text without room |

Each test also fails when the page or the service writes an error that nobody expected.

## Recordings

The tests in `tests/recordings/` record invented meetings with the real recorder and the real models, and compare what
was written with what was said. They take as long as the meetings do and need the processor for themselves, so they are
not part of a pull request. GitHub runs them at night when dev has changed. For a change of the recorder, the
transcription, the live transcript or the names of the voices, run them for your branch from **Actions > Test
recordings > Run workflow**. The table on the run's page shows for every meeting how many words were lost or added, which
person lost the most, how many lines have the right name, how long the live text took and how long the rest took after
Stop. The language and the number of people have to be right in every meeting of the list below.
GitHub's computers are too slow to show the newest words with the app's own speech model, so one test checks that part
with a small, quick and less exact model (`rig/small-model.ts`).

On Linux you can also run them yourself. They start a PulseAudio server of their own, so nothing is heard and nothing of
your PC is recorded. Most desktops have PipeWire, and installing `pulseaudio` there can replace it: use a container or
a virtual machine with `pulseaudio` and `pulseaudio-utils`. The first time downloads the speech models
(about 900 MB) to where AfterWords would look for it too, `~/.cache/huggingface/hub`.

```
npm run test:recordings              # all of them, about 36 minutes
npm run test:recordings -- -g call   # one
```

| Meeting | What is hard about it |
| --- | --- |
| `call` | Nothing: a headset, three people |
| `quiet-microphone` | The microphone is turned down low |
| `mostly-listening` | The headset lets a little of the others through, and the person says little |
| `loudspeakers` | No headset: the microphone hears the others through the room |
| `both-at-once` | On loudspeakers, and people begin before the other has finished |
| `one-room` | Two people at one microphone, a third on the call |
| `one-room-far` | Two people in a room with ventilation, one of them far from the microphone and weak. Nobody on the call, in Norwegian |
| `one-room-far-cleaned` | The same after noise removal, which many PCs and headsets do: it takes the weak voice for noise too |
| `one-after-the-other` | The speech model puts two people in one line |
| `norwegian` | In Norwegian |
| `phone-no`, `phone-en`, `phone-sv`, `phone-da`, `phone-de`, `phone-fr`, `phone-nl` | The two others sound as on a phone. The same call in every language that the app has, with the same voices and the same limits |
| `notice-calls.spec.ts` | A pretend call in a real browser: noticed, through a mute and beside a recording, and over when it ends |
| `interrupted.spec.ts` | Pause, a second recording straight after the first, two seconds, the headset unplugged, the service killed |

`scenes/scene.py` mixes the meetings from the lines in `scenes/speech/`. Change a level, an echo or an order there. The
lines are spoken by synthetic voices and `scenes/make_speech.py` makes them. After a change of `one-room-far`, run
`scenes/make_cleaned.py`: it removes the noise with [RNNoise](https://github.com/xiph/rnnoise). Never add a recording of
a real person.

### From the call to the summary

The other tests get their summaries from a stand-in. On GitHub the calls over a phone line go all the way: `qwen3:14b`,
the model that the app suggests for Ollama, writes the summary on the same machine, for nothing. The test then looks at the
summary's language, the title, the decisions, the action items and who has them (`rig/judge-summary.ts`). It asks
whether the whole way works, in every language. How good summaries are is measured in
[`quality/summaries/`](../quality/summaries/README.md). To run it yourself, start [Ollama](https://ollama.com) with the
model and set `SUMMARY_MODEL=qwen3:14b`. Without that, only the transcript is checked.

What is said in these calls is in `scenes/phone.json`. When the app gets another language, add the call there, have
`scenes/make_phone.py` speak it, and name the language in `scenes/scene.py`, `phone.spec.ts`, `rig/judge-summary.ts`,
`.github/workflows/recordings.yml` and `packaging/release-check.mjs`. Write the meeting of an hour in that language too.

### A meeting of an hour

What goes well for five minutes can fail after fifty. `tests/hour/` records one meeting of a full hour, from the first
word to the summary: a chain of bakeries goes through its shops, with a break of two minutes in the middle. Every ten
minutes count on their own: the words lost, the names, how far the live text is behind, how fast the page draws itself,
and how much memory the service, the speech model's process and the window use. Then come the time that the rest takes
after Stop, the time to open the transcript, and whether the summary service gets the shops of the beginning, the middle
and the end.

A second test gives the words of the same hour to `qwen3:14b` in Ollama and looks for the shops in its summary, by name
or by what was said about them. That takes a computer without a graphics card two hours or more, so nothing is recorded
there.

Both take hours, so they are in no pull request and not in Release check. **Actions > Test an hour** runs them every
Saturday night and with **Run workflow**, in every language, the recording on Linux and in the installed Windows app. On
Linux you can also run them yourself, in the same way as the recordings:

```
HOUR_LANGUAGE=no npm run test:hour                                   # an hour
HOUR_LANGUAGE=no HOUR_SHOPS=1 npm run test:hour                      # four minutes, to try the test itself
HOUR_LANGUAGE=no SUMMARY_MODEL=qwen3:14b npm run test:hour:summary   # the summary, with Ollama
```

`scenes/hour/` has what is said in every language, `scenes/make_hour.py` spoke it once and `scenes/hour.py` puts it
together. After a change of the words, have `make_hour.py` speak the new lines. `HOUR_SMALL_MODEL=1` takes the small
speech model, which hears Norwegian as Swedish.

### The voices and the noise

The app loses a lot of `one-room-far-cleaned`: about 40 % of the words, and 70 % of what the weak person says. Its limits
for lost and added words only say that this must not get much worse. The names have to be as right as everywhere, in the
lines that were written. When the app gets better at it, make the limits stricter.

The voices are [Piper](https://github.com/OHF-Voice/piper1-gpl)'s. The English one learned from
[VCTK](https://datashare.ed.ac.uk/handle/10283/3443) (CSTR, University of Edinburgh) and before that from
[Hi-Fi TTS](https://www.openslr.org/109/) (NVIDIA), the one for `one-after-the-other` from
[LibriTTS](https://www.openslr.org/60/) (Google), all [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The
Norwegian one learned from [NVCC](https://www.nb.no/sprakbanken/en/resource-catalogue/oai-nb-no-sbr-75/) (the National
Library of Norway, CC0).

The calls over a phone line and the meeting of an hour are spoken by
[Chatterbox Multilingual](https://huggingface.co/ResembleAI/chatterbox) (Resemble AI, MIT), which speaks all the
languages. Its voices are made after the synthetic ones of the English lines, not after recordings of a person, and it
puts a mark into the sound that says it is synthetic.

## The installed Windows app

The same tests, and some more, also run in the app as people get it. **Actions > Installed Windows app** builds the
installer, installs it on a clean GitHub machine and opens it. Playwright then drives the window of the app itself. It
runs every Monday, before a release, and for your branch with **Run workflow**. That takes about half an hour.

| Part | What it does |
| --- | --- |
| `clicks` | All of `tests/click-through/`, with the real folder and file dialogs |
| `calls`, `loudspeakers`, `phone`, `interrupted` | `tests/recordings/`, on a virtual sound card and microphone. Only the unplugged headset is left out: the machine has one microphone. The summaries come from the stand-in |
| `desktop` (`tests/installed/`) | Quit in the tray menu, also with text that is not saved, during a backup, while recording and when a recording can't be finished, an almost full disk, the size of the window's content (Ctrl with +, - and 0), Record while the app looks for microphones, a recording with the network of the machine switched off, the question about a call in a browser, and a summary with the program and a small model on this PC |
| `update` (`tests/update/`) | The last release updates itself to your branch from inside the app, keeps its meetings and shows what is new. A meeting that was deleted before is in none of its files then, other than its own copies of the database. After it, your branch refuses an update that is not signed with the right key |
| `test versions` (`tests/update/`) | Your branch is offered a test version only after **Get test versions** is chosen, and then updates itself to it and keeps its meetings |

After a release is published, **Actions > After a release** does the update once more with the real files: the release
before it has to find the new one, accept its signature, update itself and keep its meetings. It also checks the
checksums, where the files were built and what the download page gives. When it fails, installed apps may not be able to
update, so look at it at once. After a test version it does this with the test version before it. To start it by hand,
choose the release's tag, so that its own tests are used.

These tests add drivers, fill the disk, switch off the network and change settings of the whole machine, so they
refuse to run anywhere but on GitHub. Don't get around that on a PC that is in use.

## Before a release

**Actions > Release check** starts all of it on one commit: this, the recordings, the Linux app and the summaries of the
meetings kept apart. It also starts by itself for the pull request that makes a release. Its last job, "Ready for a
release", shows each part and the same call in every language side by side, and is red when a part is.

## Write one

```ts
import { expect, test } from '../../rig/app.ts'

test('a meeting gets a new title', async ({ app }) => {
  await app.go('/meetings/1')
  await app.page.getByRole('button', { name: 'Rename' }).click()
})
```

- Find things by the words a person reads, or by what a screen reader says. Never by class name.
- `app.api()` prepares or checks something outside the window, `app.summaries` is the stand-in summary service (what
  it was asked, and what it should answer), `app.picks` is what the next folder or file dialog answers, and
  `app.restart()` closes and opens the app.
- `test.use({ start: 'new' })` starts as after a new install, and `'empty'` without meetings. The invented meetings
  are in `rig/seed.py`. Without `'new'`, the release notes count as read, or they would cover the page.
- A test that fails now and then is a fault, in the app or in the test. There are no second tries.

## What still needs a person

Whether a summary is good, how the app feels, and what a real computer adds: its microphone and its room, its graphics,
a real call in Teams or Zoom, a headset that is plugged in or out, sleep, and its notifications.
