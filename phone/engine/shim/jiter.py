"""The one function of `jiter` that Anthropic's package uses. It has no phone packages, and is only asked to
read half an answer from a tool, which AfterWords never sends along."""

import json
from typing import Any


def from_json(data: bytes, *, partial_mode: Any = False, **_same: Any) -> Any:
    return json.loads(data)
