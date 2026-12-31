"""Web requests through the phone's own encryption instead of Python's."""

import importlib
import threading
from typing import Any

from phone_speech_parts import Interrupted

# Anthropic's package uses the second one.
CLIENTS = ("httpx", "httpx2")
WORKER = "worker"


def _transport(library: Any, native: Any) -> type:
    class PhoneTransport(library.BaseTransport):
        def __init__(self, *_same: Any, **_as_always: Any) -> None:
            pass

        def handle_request(self, request: Any) -> Any:
            if request.url.scheme != "https":
                raise library.UnsupportedProtocol("only https", request=request)
            seconds = request.extensions.get("timeout", {}).get("read") or 60.0
            headers = [(name.decode("ascii"), value.decode("latin-1")) for name, value in request.headers.raw]
            try:
                status, answer, body = native.http(
                    request.method, str(request.url), headers, request.read(), float(seconds)
                )
            # What went wrong and never the address, the key or the text.
            except OSError as exc:
                # An iPhone cuts the line when the app is left. The work then goes on later. The interface
                # waits for its own requests, so those get their answer.
                if threading.current_thread().name == WORKER and not native.may_work():
                    raise Interrupted from None
                if not isinstance(exc, TimeoutError):
                    raise library.ConnectError("no connection", request=request) from None
                raise library.ReadTimeout("no answer in time", request=request) from None
            return library.Response(status, headers=answer, content=body, request=request)

    return PhoneTransport


def use(native: Any) -> None:
    """Every client that is made from now on asks the phone."""
    for name in CLIENTS:
        library = importlib.import_module(name)
        transport = _transport(library, native)
        importlib.import_module(f"{name}._client").HTTPTransport = transport
        library.HTTPTransport = transport
        if name == "httpx2":
            importlib.import_module("anthropic._base_client").HTTPTransport = transport
