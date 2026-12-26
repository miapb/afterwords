"""Check of the built-in speaker labels: downloads the model once into the data folder
the way the app does, runs them on each WAV file on the CPU, and prints per file the number of speakers,
the number of segments and the seconds taken. Never any text.

    MEETINGNOTES_DATA_DIR=<scratch folder> uv run python scripts/speakers_open_check.py a.wav b.wav

MEETINGNOTES_DATA_DIR must be set, so a person's real data folder is never used by mistake. The WAV
files must be 16 kHz mono. --expect gives the speaker count of each file, in order; the exit code is 2
when any count differs.
"""

import argparse
import logging
import os
import time
from pathlib import Path

import soundfile as sf

from meetingnotes.config import ENV_DATA_DIR, data_dir
from meetingnotes.diarize_nemotron import NemotronDiarizer, download_size
from meetingnotes.diarize_sherpa import SherpaDiarizer, default_threads
from meetingnotes.speakers import SpeakersUnavailableError


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("wav", type=Path, nargs="+", help="16 kHz mono WAV files")
    parser.add_argument("--expect", type=int, nargs="*", default=[], help="speakers in each file, in order")
    parser.add_argument("--threads", type=int, help=f"CPU threads (default {default_threads()})")
    args = parser.parse_args()
    if not os.environ.get(ENV_DATA_DIR):
        parser.error(f"set {ENV_DATA_DIR} to a scratch folder first")
    if args.expect and len(args.expect) != len(args.wav):
        parser.error("give one --expect count per file")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    folder = data_dir()
    pending = download_size(folder)
    diarizer = NemotronDiarizer(
        folder, told_count=SherpaDiarizer(folder, threads=args.threads), threads=args.threads
    )
    print(f"Threads: {args.threads or default_threads()}; to download first: {pending / 1_000_000:.1f} MB")

    differs = False
    for index, wav in enumerate(args.wav):
        seconds = sf.info(str(wav)).duration
        started = time.perf_counter()
        try:
            turns = diarizer.diarize(wav)
        except SpeakersUnavailableError as exc:
            print(f"Not run: {exc}")
            return 1
        taken = time.perf_counter() - started
        found = len({t.label for t in turns})
        expected = args.expect[index] if args.expect else None
        differs |= expected is not None and found != expected
        wanted = f" (expected {expected})" if expected is not None else ""
        print(
            f"{wav.name}: {found} speakers{wanted}, {len(turns)} segments, {seconds:.1f} s audio "
            f"in {taken:.1f} s ({seconds / taken:.1f} x real time)"
        )
    return 2 if differs else 0


if __name__ == "__main__":
    raise SystemExit(main())
