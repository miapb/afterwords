import json
import sys
import tempfile
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import check_beeps

RATE = check_beeps.RATE


class CheckBeeps(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "beeps.wav"
        check_beeps.make(self.path, 60 / 3600)

    def change(self, change):
        with wave.open(str(self.path)) as sound:
            data = sound.readframes(sound.getnframes())
        with wave.open(str(self.path), "wb") as out:
            out.setparams((1, 2, RATE, 0, "NONE", ""))
            out.writeframes(change(data))

    def fails(self, text, **more):
        with self.assertRaises(SystemExit) as stopped:
            check_beeps.check(self.path, more.get("end"), more.get("at_least", 1), more.get("pauses"))
        self.assertIn(text, str(stopped.exception))

    def test_whole(self):
        self.assertIn("60 beeps in 60.0 seconds, none missing", check_beeps.check(self.path, None, 50))

    def test_starts_between_two_beeps(self):
        self.change(lambda data: data[int(3.4 * RATE) * 2 :])
        self.assertIn("none missing", check_beeps.check(self.path, None, 50))

    def test_silence_in_the_middle(self):
        self.change(lambda data: data[: 20 * RATE * 2] + bytes(3 * RATE * 2) + data[23 * RATE * 2 :])
        self.fails("3 of 60 beeps are missing, the first at 20 seconds")

    def test_a_pause_explains_only_its_own_silence(self):
        self.test_silence_in_the_middle()
        gap = {"kind": "paused", "at_ms": 19_800, "ms": 3_100}
        beside = self.path.with_suffix(".json")
        beside.write_text(json.dumps({"lost_ms": 0, "end": "stopped", "gaps": [gap]}))
        self.assertIn("none missing outside pauses", check_beeps.check(self.path, None, 50, 1))
        self.fails("1 pauses, expected 2", pauses=2)
        beside.write_text(json.dumps({"lost_ms": 0, "end": "stopped", "gaps": [{**gap, "ms": 1_000}]}))
        self.fails("2 of 60 beeps are missing, the first at 21 seconds")

    def test_whole_seconds_cut_out(self):
        self.change(lambda data: data[: 20 * RATE * 2] + data[23 * RATE * 2 :])
        self.fails("the long beeps moved")

    def test_too_short(self):
        self.fails("only 60.0 seconds", at_least=61)

    def test_what_the_app_says(self):
        beside = self.path.with_suffix(".json")
        beside.write_text(json.dumps({"lost_ms": 0, "end": "stopped", "gaps": []}))
        self.fails("it ended with stopped", end="closed")
        beside.write_text(json.dumps({"lost_ms": 1000, "end": "closed", "gaps": []}))
        self.fails("counted 1000 ms", end="closed")


if __name__ == "__main__":
    unittest.main()
