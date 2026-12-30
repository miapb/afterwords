"""Speaks the lines of hour/<language>.json for a language without voices of its own in hour.py, and writes
speech/hour-<language>/<name>.ogg: Norwegian, Swedish and Danish.

Speaks what is not there yet, and takes away what nobody says any more. Listen to them, or let the app write
them: to say a line once more, delete its file and give another number for --take. It takes five times as long
as the lines do, so --part 2/8 speaks a part of them on one of eight computers. How to get the voices is in
make_phone.py:
  uv run --no-project --python 3.11 --with chatterbox-tts==0.1.7 --with soundfile --with "setuptools<81"
    make_hour.py <the folder with them> <language> [--take 2] [--part 2/8]
"""

import argparse
from pathlib import Path

import soundfile as sf
from hour import SHOPS, meeting, spoken
from make_phone import Speaker

# About 20 kbit/s, which the speech model hears as well as the whole sound.
SMALL = 0.95


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("model", type=Path)
    parser.add_argument("language")
    parser.add_argument("--take", type=int, default=1)
    parser.add_argument("--part", default="1/1")
    asked = parser.parse_args()
    part, parts = map(int, asked.part.split("/"))
    files = {}
    for person, text, *_ in meeting(asked.language, SHOPS):
        files[spoken(asked.language, person, text)] = person, text
    folder = next(iter(files)).parent
    folder.mkdir(parents=True, exist_ok=True)
    for old in set(folder.iterdir()) - set(files):
        old.unlink()
    speaker = Speaker(asked.model)
    for n, (file, (person, text)) in enumerate(files.items()):
        if n % parts == part - 1 and not file.exists():
            sound, rate = speaker.says(person, text, asked.language, asked.take * 1000 + n)
            sf.write(file, sound, rate, "OPUS", compression_level=SMALL)
            print(file.stem, person, text, flush=True)


if __name__ == "__main__":
    main()
