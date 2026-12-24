# Transcript quality

For the people who make AfterWords: transcribes test recordings with the app's own speech code,
compares the result with what was really said, and shows the words that went wrong with a likely
reason. It is not part of the app, and users never see it. `phase0/` picked the first speech model;
this folder is for making the transcripts better.

The loop: run it, read the report, change one thing, run it again under another name, keep the change
only if the numbers say so.

## Samples

Each sample in `data/` is a 16 kHz mono WAV with what was said beside it. The name starts with the
language.

| File | What it is |
| --- | --- |
| `en_ES2004a.wav` | The sound |
| `en_ES2004a.ref.json` | Each word with `text`, `start`, `end` (seconds) and `speaker`, or |
| `en_ES2004a.ref.txt` | the words alone, which gives fewer reasons |
| `en_ES2004a.terms.txt` | Optional: names and terms, one per line, as in the app's word list |

For the English meetings, put `<meeting>.Mix-Headset.wav` and `ami_public_manual_1.6.2.zip` from the
[AMI Meeting Corpus](https://groups.inf.ed.ac.uk/ami/download/) (CC BY 4.0) in `data/ami/`, then:

```
uv sync
uv run python prepare_ami.py
```

For Norwegian, put `<day>.json` and `<day>_16K_mp3.tar.gz` from the
[Norwegian Parliament Speech Corpus](https://huggingface.co/datasets/NbAiLab/NPSC) (CC0) in
`data/npsc/` and run `prepare_npsc.py`. It is formal speech, one person at a time, so it says less about
real meetings than the English samples do.

Your own meetings can be samples too. `data/` and `out/` are ignored by git and nothing is sent
anywhere, but a recording of other people stays private: never put it, its words or a report made from
it in an issue or a pull request.

## Run

```
uv run python run.py
uv run python run.py --name cpu --set openvino_device=CPU
uv run python run.py --name with-words --words
```

`--set` takes any setting of the app. Open `out/<name>/report.html` for the result.

## The call in the microphone

On loudspeakers the microphone hears the others too, and their words must not be written as the person's.
`echo.py` counts them with real devices from the
[AEC Challenge](https://github.com/microsoft/AEC-Challenge) (CC BY 4.0). Put its
`*_farend_singletalk_mic.flac`, `*_farend_singletalk_lpb.flac` and `*_nearend_singletalk_mic.flac` files, at
16 kHz, in `data/aec/`. A [copy in that format](https://huggingface.co/datasets/richiejp/aec-challenge-16k)
is in `real/`; one of its shards is more than enough.

```
uv run python echo.py --every 8
```

With `--slips` the two tracks also slip against each other twice, as when the recorder has set one of them to
the clock again.

## Reasons

| Reason | Means | Where to look |
| --- | --- | --- |
| cut away before the speech model | Voice detection took it for silence | Voice detection settings |
| two people talking at once | Someone else spoke at the same moment | Separate tracks |
| heard as speech, but nothing written | The model got the sound and wrote no line there | The model, window lengths |
| misheard | Another word was written | The model, the word list, the sound |
| left out | A word is missing inside a line | The model |
| added | Written, but never said | Voice detection, loops |

The speech engine does not say how sure it is of a word, so the reasons come from comparing times.
"11" for "eleven" counts as wrong, and so do the half words AMI writes down, so compare runs with each
other instead of reading one number as the truth.

## Tests

```
uv run pytest
uv run ruff check .
```
