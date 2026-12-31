"""Plays two WAV files at the same moment, each to the output device whose name holds the text before it:

    python play.py <device> <file> <device> <file>

Writes "playing" when the first sound goes out, and ends with the last one."""

import sys
import threading
import time

import numpy as np
import pyaudiowpatch as pyaudio
import soundfile as sf


def device_named(audio: pyaudio.PyAudio, name: str) -> dict:
    wasapi = audio.get_host_api_info_by_type(pyaudio.paWASAPI)["index"]
    devices = [audio.get_device_info_by_index(i) for i in range(audio.get_device_count())]
    found = [d for d in devices if d["hostApi"] == wasapi and d["maxOutputChannels"] > 0 and name in d["name"]]
    if len(found) != 1:
        raise SystemExit(f'{len(found)} devices are called "{name}": {[d["name"] for d in devices]}')
    return found[0]


def frames(path: str, rate: int) -> np.ndarray:
    sound, own_rate = sf.read(path, dtype="float32")
    if own_rate == rate:
        return sound
    at = np.arange(0, len(sound), own_rate / rate)
    return np.interp(at, np.arange(len(sound)), sound).astype(np.float32)


class Player:
    def __init__(self, audio: pyaudio.PyAudio, name: str, path: str, started: threading.Event) -> None:
        device = device_named(audio, name)
        rate, channels = int(device["defaultSampleRate"]), device["maxOutputChannels"]
        self._sound, self._channels, self._at, self._started = frames(path, rate), channels, 0, started
        self.stream = audio.open(format=pyaudio.paFloat32, channels=channels, rate=rate, output=True, start=False,
                                 output_device_index=device["index"], stream_callback=self._give)  # fmt: skip

    def _give(self, _data, count, _time, _status):
        # Only this moment in every channel: an hour in all of them does not fit in the computer's memory.
        block = np.repeat(self._sound[self._at : self._at + count], self._channels)
        self._at += count
        self._started.set()
        return block.tobytes(), pyaudio.paContinue if self._at < len(self._sound) else pyaudio.paComplete


def main() -> None:
    audio, started = pyaudio.PyAudio(), threading.Event()
    players = [Player(audio, name, path, started) for name, path in zip(sys.argv[1::2], sys.argv[2::2], strict=True)]
    for player in players:
        player.stream.start_stream()
    started.wait(10)
    print("playing", flush=True)
    while any(player.stream.is_active() for player in players):
        time.sleep(0.1)


if __name__ == "__main__":
    main()
