"""Keeps each answer of the speech model until its transcript is done, so that one that was cut off goes on
where it was. An iPhone cuts it off each time the app is left."""

import hashlib
import json
import shutil
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np
from phone_speech import Answer, Chunk, SaidWord


class Interrupted(BaseException):
    """The work must stop now and goes on later. Not a fault, so it doesn't count as a try."""


class Parts:
    """The speech model with a memory. `may_go_on` is asked before each run."""

    def __init__(self, pipeline: Any, folder: Path, may_go_on: Any) -> None:
        self._pipeline, self._folder, self._may_go_on = pipeline, folder, may_go_on

    def get_tokenizer(self) -> Any:
        return self._pipeline.get_tokenizer()

    def generate(self, audio: np.ndarray, *, streamer: Any = None, **asked: Any) -> Answer:
        sound = np.ascontiguousarray(audio, dtype=np.float32)
        key = hashlib.sha256(json.dumps(asked, sort_keys=True).encode() + sound.tobytes()).hexdigest()
        path = self._folder / f"{key}.json"
        known = _read(path)
        if known is not None:
            return known
        if not self._may_go_on():
            raise Interrupted
        try:
            answer = self._pipeline.generate(sound, streamer=streamer, **asked)
        except Exception:
            if not self._may_go_on():
                raise Interrupted from None
            raise
        self._folder.mkdir(parents=True, exist_ok=True)
        half = path.with_suffix(".new")
        half.write_text(json.dumps(asdict(answer)), encoding="utf-8")
        half.replace(path)
        return answer


def _read(path: Path) -> Answer | None:
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        chunks, words = saved["chunks"], saved["words"]
        return Answer(
            saved["language"],
            None if chunks is None else [Chunk(**chunk) for chunk in chunks],
            None if words is None else [SaidWord(**word) for word in words],
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def forget(folder: Path) -> None:
    shutil.rmtree(folder, ignore_errors=True)
