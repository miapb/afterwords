"""A stand-in for Logseq's local HTTP API server, on a random port of 127.0.0.1. It keeps pages and
block trees in memory and records every method it receives."""
import copy
import json
import re
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = "lsq-test-token-" + "Zq9" * 6
WRITES = {
    "logseq.Editor.createPage",
    "logseq.Editor.createJournalPage",
    "logseq.Editor.appendBlockInPage",
    "logseq.Editor.insertBatchBlock",
    "logseq.Editor.removeBlock",
}
REJECTED = b'{"error":"DB write failed with invalid data"}'
# What the real API refuses: a # followed by neither a space nor another #, unless a backslash
# escapes it; inline code is accepted as written.
_REFUSED_HASH = re.compile(r"(?<!\\)#[^\s#]")
_INLINE_CODE = re.compile(r"(`+).*?\1")


def refused(content: str) -> bool:
    return bool(_REFUSED_HASH.search(_INLINE_CODE.sub("", content)))


def _batch_refused(items: list) -> bool:
    return any(refused(i["content"]) or _batch_refused(i.get("children", [])) for i in items)


class LogseqStandIn:
    def __init__(self, graph: str | None = "Work notes", token: str = TOKEN):
        self.token = token
        # The graph name each getCurrentGraph answers in turn; the last one repeats.
        self.graphs: list[str | None] = [graph]
        # Logseq sends the plain name, and the prefix only in url.
        self.prefix = "logseq_db_"
        self.pages: dict[str, dict] = {}
        self.calls: list[tuple[str, list]] = []
        self.auth: list[str | None] = []
        # method -> (status, raw body, headers) answered instead of the real result.
        self.overrides: dict[str, tuple[int, bytes, dict]] = {}
        # How getPage answers a page uuid: "ok", "none" (only names are found) or "other" (another page).
        self.uuid_lookup = "ok"
        self._lock = threading.Lock()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(
            # It looks this often whether it has to stop, by itself only twice a second.
            target=self._server.serve_forever, args=(0.02,), daemon=True
        )

    def __enter__(self) -> "LogseqStandIn":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._server.shutdown()
        self._server.server_close()

    # What tests look at

    @property
    def graphs(self) -> list[str | None]:
        return self._graphs

    @graphs.setter
    def graphs(self, names: list[str | None]) -> None:
        self._graphs = list(names)
        self._graph_calls = 0

    @property
    def methods(self) -> list[str]:
        return [m for m, _ in self.calls]

    def writes(self) -> list[str]:
        return [m for m in self.methods if m in WRITES]

    def page_named(self, name: str) -> dict | None:
        return next((p for p in self.pages.values() if p["name"] == name.lower()), None)

    def meeting_pages(self) -> list[dict]:
        return [p for p in self.pages.values() if not p.get("journal")]

    def add_page(self, name: str) -> dict:
        page = {"uuid": str(uuid.uuid4()), "name": name.lower(), "originalName": name, "blocks": []}
        self.pages[page["uuid"]] = page
        return page

    def add_block(self, page: dict, content: str) -> dict:
        block = {"uuid": str(uuid.uuid4()), "content": content, "children": []}
        page["blocks"].append(block)
        return block

    def find_block(self, block_uuid: str) -> tuple[dict, list] | None:
        for page in self.pages.values():
            found = _find(page["blocks"], block_uuid)
            if found:
                return found
        return None

    # The API

    def _answer(self, method: str, args: list):
        if method == "logseq.App.getCurrentGraph":
            name = self.graphs[min(self._graph_calls, len(self.graphs) - 1)]
            self._graph_calls += 1
            if name is None:
                return {"url": None, "name": None, "path": None}
            return {"url": self.prefix + name, "name": name, "path": "/graphs/x"}
        if method == "logseq.Editor.getPage":
            if args[0] in self.pages and self.uuid_lookup != "ok":
                if self.uuid_lookup == "none":
                    return None
                return self._page_entity(self.add_page("someone else's page"))
            return self._page_entity(self._page(args[0]))
        if method == "logseq.Editor.createPage":
            existing = self._page(args[0])
            return self._page_entity(existing or self.add_page(args[0]))
        if method == "logseq.Editor.createJournalPage":
            page = self._page(args[0]) or self.add_page(args[0])
            page["journal"] = True
            return self._page_entity(page)
        if method == "logseq.Editor.appendBlockInPage":
            page = self._page(args[0])
            return None if page is None else _entity(self.add_block(page, args[1]))
        if method == "logseq.Editor.insertBatchBlock":
            found = self.find_block(args[0])
            if found is None:
                return None
            block, _ = found
            made = [_build(item) for item in args[1]]
            # In front of the existing children, so the app cannot rely on the order.
            block["children"][:0] = made
            return [_entity(b) for b in made]
        if method == "logseq.Editor.getPageBlocksTree":
            page = self._page(args[0])
            return None if page is None else copy.deepcopy(page["blocks"])
        if method == "logseq.Editor.removeBlock":
            found = self.find_block(args[0])
            if found:
                block, siblings = found
                siblings.remove(block)
            return None
        raise KeyError(method)

    def _page(self, ident: str) -> dict | None:
        return self.pages.get(ident) or self.page_named(ident)

    @staticmethod
    def _page_entity(page: dict | None):
        if page is None:
            return None
        return {"uuid": page["uuid"], "name": page["name"], "originalName": page["originalName"]}

    def _handler(self):
        standin = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))))
                method, args = body.get("method"), body.get("args", [])
                with standin._lock:
                    standin.calls.append((method, args))
                    standin.auth.append(self.headers.get("authorization"))
                    if self.path != "/api":
                        return self._send(404, b'{"error": "not found"}')
                    if self.headers.get("authorization") != f"Bearer {standin.token}":
                        # A body that must never be passed on.
                        return self._send(401, b'{"error": "LEAKED-BODY unauthorized"}')
                    if method in standin.overrides:
                        return self._send(*standin.overrides[method])
                    try:
                        if method == "logseq.Editor.appendBlockInPage" and refused(args[1]):
                            return self._send(500, REJECTED)
                        if method == "logseq.Editor.insertBatchBlock" and _batch_refused(args[1]):
                            # One refused block fails the whole batch.
                            return self._send(500, REJECTED)
                        result = standin._answer(method, args)
                    except KeyError:
                        return self._send(404, b'{"error": "MethodNotExist LEAKED-BODY"}')
                self._send(200, json.dumps(result).encode())

            def _send(self, status: int, data: bytes, headers: dict | None = None) -> None:
                self.send_response(status)
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        return Handler


def _build(item: dict) -> dict:
    return {
        "uuid": str(uuid.uuid4()),
        "content": item["content"],
        "children": [_build(c) for c in item.get("children", [])],
    }


def _entity(block: dict) -> dict:
    return {"uuid": block["uuid"], "content": block["content"], "title": block["content"]}


def _find(blocks: list, block_uuid: str) -> tuple[dict, list] | None:
    for block in blocks:
        if block["uuid"] == block_uuid:
            return block, blocks
        found = _find(block["children"], block_uuid)
        if found:
            return found
    return None


def contents(blocks: list) -> list[str]:
    """Every block's content, depth first."""
    out = []
    for block in blocks:
        out.append(block["content"])
        out.extend(contents(block["children"]))
    return out
