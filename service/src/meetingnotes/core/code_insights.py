"""Code insights: which pieces of the matched code go to the summary engine with the summary, the
request, and a reader for its answer.

Pure: the caller reads the files and stores the result. Only matches at or above STRONG_MATCH are
sent, a bounded number of lines around each; the transcript and the notes are never part of it. The
answer is untrusted text; the files it names are checked against the files it was sent."""
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from meetingnotes.core import code_index
from meetingnotes.core.compare import strip_invisible
from meetingnotes.models import SentSnippet, StoredCodeMatch

# Stricter than code_match.MATCH_THRESHOLD: a match shown in the list is not always worth sending.
STRONG_MATCH = 0.75
MAX_TOPICS = 6
SNIPPETS_PER_TOPIC = 2
MAX_SNIPPET_LINES = 30
# Lines kept above the matched line, so a symbol is read with what leads up to it.
LINES_BEFORE = 3
MAX_SNIPPET_CHARS = 2_000
MAX_LINE_CHARS = 300
MAX_INSIGHTS = 50
# Tokens kept free for the answer.
ANSWER_ROOM = 2048
MAX_REPLY_CHARS = 100_000
MAX_ANSWER_CHARS = 20_000

# The reader depends on this, so it is added after the editable template and cannot be edited away.
OUTPUT_FORMAT = """\
Answer in Markdown, without a heading for the whole answer. Write each file path exactly as it is
given after "File:", inside backticks, such as `src/app.py`. Do not copy long pieces of the code."""

SECRET_MARK = "[line left out: it looked like it held a secret]"
_GAP = "…"
_TAGS = r"(?:summary|code|snippet|topic)"
_BLOCK_TAG = re.compile(rf"[<＜﹤](?=\s*[/／]?\s*{_TAGS}\b)", re.IGNORECASE)
_SAFE_LT = "‹"
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_FENCED = re.compile(r"\A```[A-Za-z]*[ \t]*\n(.*)\n[ \t]*```\Z", re.DOTALL)
_NONE = re.compile(r"\W*NONE\W*")
_CODE_SPAN = re.compile(r"`([^`\n]{1,300})`")
_LOCATION = re.compile(r"(?::\d+(?:-\d+)?|#L\d+(?:-L?\d+)?)$")
_PATH_LIKE = re.compile(r"[\w.-]+(?:/[\w.-]+)*\.[A-Za-z]{1,10}|[\w.-]+(?:/[\w.-]+)+")

class CodeInsightError(ValueError):
    """Code insights cannot be written, or the answer cannot be read. The message holds no text."""


def strong_matches(matches: Iterable[StoredCodeMatch]) -> list[StoredCodeMatch]:
    """The matches worth sending, in the order to send them: the best of each of the MAX_TOPICS
    topics with the strongest matches first, then their second best, at most SNIPPETS_PER_TOPIC each.
    A piece of code found for two topics is sent once."""
    by_topic: dict[int, list[StoredCodeMatch]] = {}
    for m in matches:
        if m.score >= STRONG_MATCH:
            by_topic.setdefault(m.topic_index, []).append(m)
    for found in by_topic.values():
        found.sort(key=lambda m: -m.score)
    topics = sorted(by_topic, key=lambda t: (-by_topic[t][0].score, t))[:MAX_TOPICS]
    topics.sort()
    picked: list[StoredCodeMatch] = []
    seen: set[tuple[int, str, int]] = set()
    for rank in range(SNIPPETS_PER_TOPIC):
        for t in topics:
            if rank < len(by_topic[t]):
                m = by_topic[t][rank]
                key = (m.repo_id, m.path, m.line)
                if key not in seen:
                    seen.add(key)
                    picked.append(m)
    return picked


# Secret lines. Erring on the safe side: an ordinary line dropped costs little, a key sent costs a lot.
# Name parts that make a value a secret wherever they appear in the name, and words that must be a
# whole part of it (SIGNING_KEY, AccountKey; not keyboard).
_SECRET_NAME_PARTS = ("pass", "pwd", "secret", "token", "apikey", "credential", "auth")
_SECRET_NAME_WORDS = frozenset({"key", "sig", "signature"})
_ASSIGNMENT = re.compile(
    r"""(?P<name>["']?[A-Za-z_$@][\w$.@-]*["']?)\s*(?P<sep>:=|=>|(?<![=!<>:])=(?!=)|:(?![:=]))[ \t]*"""
    # A lookahead, so a later assignment on the same line is found too.
    r"""(?=(?P<value>.*))"""
)
_QUOTED = re.compile(r"""[rbuf]{0,2}(?P<q>["'`])(?P<body>.*)""", re.IGNORECASE)
_BARE = re.compile(r"[^\s,;#)}\]]+")
_DOTTED = re.compile(r"[A-Za-z_$][\w$]*(?:(?:\.|\?\.|->|::)[A-Za-z_$][\w$]*)+")
_PLAIN_NAME = re.compile(r"[A-Za-z_$][\w$]*")
_NOT_A_VALUE = frozenset({
    "none", "null", "nil", "true", "false", "undefined", "str", "string", "int", "bool", "bytes",
    "number", "any", "object", "optional", "list", "dict", "unknown", "void", "self", "this", "new",
    "await", "lambda", "function", "async", "def", "return",
})
_SECRET_SHAPE = re.compile(
    r"(?i:[a-z][\w+.-]*://[^/\s@:]*:[^/\s@]*@)"  # credentials in a URL, also with an empty user
    r"|(?i:\bauthorization\b[\"']?\s*[:=]\s*\S)"
    r"|(?i:\b(?:bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,})"
    r"|(?i:sharedaccesssignature|accountkey\s*=|\bsig=)"
    r"|(?i:(?:^|;)\s*(?:pwd|password)=[^;\s]+(?:;|$))"  # connection-string parts
    r"|AKIA[0-9A-Z]{16}"
    r"|[\"'][A-Za-z0-9+/=]{40,}[\"']"
    r"|[\"'][0-9a-fA-F]{32,}[\"']"
    r"|(?i:\bxox[a-z]-[\w-]{6,}|hooks\.slack\.com/)"
    r"|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}"
    r"|\bsk-[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{30,}"
    r"|\beyJ[\w-]{5,}\.[\w-]{5,}\.[\w-]*"
    r"|[\"'][A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}[\"']"
    r"|-----BEGIN"
)
_BASE64_LINE = re.compile(r"[A-Za-z0-9+/=]{40,}")
_OPENERS = {"(": ")", "[": "]", "{": "}"}
MAX_CONTINUATION = 20
MIN_BASE64_RUN = 3


def _secret_name(name: str) -> bool:
    words = code_index.identifier_words(name)
    squashed = "".join(words)
    return any(part in squashed for part in _SECRET_NAME_PARTS) or bool(_SECRET_NAME_WORDS & set(words))


def _literal(value: str, sep: str, name: str) -> bool:
    """The value after a secret name is a literal: anything quoted and not empty, or a bare value that
    is not a reference to something else (a dotted name, a call, a type or keyword, a placeholder)."""
    value = value.strip()
    if not value:
        return False
    # A value that goes on below: its lines are left out with it.
    if value in ("(", "[", "{", "\\", '"""', "'''", "`"):
        return True
    if quoted := _QUOTED.match(value):
        body = quoted["body"]
        return bool(body) and not body.startswith(quoted["q"])
    bare = _BARE.match(value)
    if bare is None:
        return False
    word = bare[0]
    rest = value[len(word):].lstrip()
    if word.lower() in _NOT_A_VALUE or word.startswith(("$", "%", "{", "<", "(", "[", "&", "*", "!")):
        return False
    if rest.startswith(("(", "[", ".")) or "(" in word or "[" in word:
        return False
    if _DOTTED.fullmatch(word):
        return False
    if _PLAIN_NAME.fullmatch(word) and not any(c.isdigit() for c in word):
        # Another name, unless it reads like a config or shell line: PASSWORD=changeme, password: changeme.
        shell = sep == "=" and name.strip("\"'").isupper()
        return (sep == ":" and not rest) or shell
    return True


def looks_like_secret(line: str) -> bool:
    """A line that assigns a secret-named value a literal, or holds a known secret shape. Checked after
    invisible characters are taken out."""
    text = strip_invisible(line)
    if _SECRET_SHAPE.search(text):
        return True
    for found in _ASSIGNMENT.finditer(text):
        if _secret_name(found["name"]) and _literal(found["value"], found["sep"], found["name"]):
            return True
    return False


def _continuation(lines: Sequence[str], start: int) -> int:
    """How many lines after a dropped line still belong to its value: it ends with an opening bracket,
    an open quote or a backslash. At most MAX_CONTINUATION."""
    tail = lines[start].rstrip()
    end = min(len(lines), start + 1 + MAX_CONTINUATION)
    if tail.endswith("\\"):
        for i in range(start + 1, end):
            if not lines[i].rstrip().endswith("\\"):
                return i - start
        return end - start - 1
    for quote in ('"""', "'''", "`", '"', "'"):
        if tail.endswith(quote) and tail.count(quote) % 2 == 1:
            for i in range(start + 1, end):
                if quote in lines[i]:
                    return i - start
            return end - start - 1
    if tail and tail[-1] in _OPENERS:
        depth = 0
        for ch in tail:
            depth += (ch in _OPENERS) - (ch in _OPENERS.values())
        for i in range(start + 1, end):
            depth += sum(c in _OPENERS for c in lines[i]) - sum(c in _OPENERS.values() for c in lines[i])
            if depth <= 0:
                return i - start
        return end - start - 1
    return 0


def _base64_only(line: str) -> bool:
    text = line.strip().strip("\"'`,;+\\").strip()
    return bool(_BASE64_LINE.fullmatch(text))


def secret_lines(lines: Sequence[str]) -> set[int]:
    """Indexes (from 0) of the lines to leave out: secret-looking lines, the rest of a value they open,
    and runs of MIN_BASE64_RUN or more base64-only lines."""
    clean = [strip_invisible(line) for line in lines]
    dropped: set[int] = set()
    i = 0
    while i < len(clean):
        if looks_like_secret(clean[i]):
            more = _continuation(clean, i)
            dropped.update(range(i, i + more + 1))
            i += more + 1
        else:
            i += 1
    run: list[int] = []
    for i, line in enumerate([*clean, ""]):
        if i < len(clean) and _base64_only(line):
            run.append(i)
            continue
        if len(run) >= MIN_BASE64_RUN:
            dropped.update(run)
        run = []
    return dropped


@dataclass(frozen=True)
class Snippet:
    match: StoredCodeMatch
    start_line: int
    end_line: int
    # Numbered lines, "12: code"; a secret-looking line is replaced by SECRET_MARK.
    text: str
    dropped_lines: int

    def sent(self) -> SentSnippet:
        m = self.match
        return SentSnippet(m.repo_id, m.repo_name, m.path, m.symbol, self.start_line, self.end_line)


def cut_snippet(match: StoredCodeMatch, lines: Sequence[str]) -> Snippet | None:
    """At most MAX_SNIPPET_LINES lines and MAX_SNIPPET_CHARS characters from just above the matched
    line. None for an empty file."""
    if not lines:
        return None
    line = min(max(match.line, 1), len(lines))
    start = max(1, line - LINES_BEFORE)
    last = min(len(lines), start + MAX_SNIPPET_LINES - 1)
    # The whole file, so a value that starts above the snippet is still left out.
    secret = secret_lines(lines)
    kept: list[str] = []
    size = 0
    dropped = 0
    for number in range(start, last + 1):
        # As it will be sent: an invisible character must not split a key name.
        text = strip_invisible(lines[number - 1]).rstrip()
        if number - 1 in secret:
            text = SECRET_MARK
            dropped += 1
        elif len(text) > MAX_LINE_CHARS:
            text = text[: MAX_LINE_CHARS - 1] + _GAP
        entry = f"{number}: {text}"
        if kept and size + len(entry) + 1 > MAX_SNIPPET_CHARS:
            break
        kept.append(entry)
        size += len(entry) + 1
    return Snippet(match, start, start + len(kept) - 1, "\n".join(kept), dropped)


@dataclass(frozen=True)
class InsightRequest:
    system: str
    user: str
    # What was sent, in the order shown; only these files may become links.
    sent: tuple[Snippet, ...]
    # Some snippets were left out to fit the engine's input limit.
    partial: bool


def _neutralise(text: str) -> str:
    return _BLOCK_TAG.sub(_SAFE_LT, strip_invisible(text))


def _one_line(text: str) -> str:
    return " ".join(_neutralise(text).split())


def _snippet_block(s: Snippet) -> str:
    m = s.match
    symbol = f", symbol {_one_line(m.symbol)}" if m.symbol else ""
    where = f"(repo {_one_line(m.repo_name)}), lines {s.start_line}-{s.end_line}{symbol}"
    head = f"File: {_one_line(m.path)} {where}"
    return f"<snippet>\n{head}\n{_neutralise(s.text)}\n</snippet>"


def build_user_message(summary: str, snippets: Sequence[Snippet]) -> str:
    topics: dict[int, list[Snippet]] = {}
    for s in sorted(snippets, key=lambda s: s.match.topic_index):
        topics.setdefault(s.match.topic_index, []).append(s)
    blocks = [
        f"Topic: {_one_line(found[0].match.topic)}\n" + "\n".join(_snippet_block(s) for s in found)
        for found in topics.values()
    ]
    code = "\n\n".join(blocks) if blocks else "No snippet."
    return f"<summary>\n{_neutralise(summary.strip())}\n</summary>\n\n<code>\n{code}\n</code>"


def build_request(
    template: str, summary: str, snippets: Sequence[Snippet], max_input_chars: int
) -> InsightRequest:
    """The summary always goes; the snippets in their order, as long as they fit the engine. Never the
    transcript or the notes."""
    if not summary.strip():
        raise CodeInsightError("the meeting has no summary to write code insights from")
    system = f"{template.rstrip()}\n\n{OUTPUT_FORMAT}"

    def size(chosen: Sequence[Snippet]) -> int:
        return len(system) + len(build_user_message(summary, chosen))

    if size([]) > max_input_chars:
        raise CodeInsightError(
            f"the summary is too long for this engine: {size([])} characters with the instructions,"
            f" over this engine's limit of {max(max_input_chars, 0)}. Choose an engine that can read more at"
            " once."
        )
    chosen: list[Snippet] = []
    for s in snippets:
        if size([*chosen, s]) <= max_input_chars:
            chosen.append(s)
    if not chosen:
        raise CodeInsightError("no code snippet fits this engine's input limit with the summary")
    ordered = tuple(sorted(chosen, key=lambda s: s.match.topic_index))
    return InsightRequest(system, build_user_message(summary, chosen), ordered, len(chosen) < len(snippets))


def reference_path(text: str) -> str:
    """A file reference as the answer wrote it, without ./ in front or a line number after."""
    path = text.strip().replace("\\", "/")
    path = path.removeprefix("./")
    return _LOCATION.sub("", path)


@dataclass(frozen=True)
class Insight:
    # Empty when nothing_found.
    text: str
    nothing_found: bool
    # Sent paths the answer names, in its order.
    referenced: tuple[str, ...]
    # Path-like references to files that were not sent; for the log.
    dropped: int


def parse_reply(reply: str, sent_paths: Iterable[str]) -> Insight:
    """Reads the model's answer, or raises CodeInsightError saying what was wrong with it."""
    if len(reply) > MAX_REPLY_CHARS:
        raise CodeInsightError(f"the answer is longer than {MAX_REPLY_CHARS} characters")
    text = _unfence(strip_invisible(_CONTROL.sub("", reply)).replace("\r\n", "\n"))
    if not text:
        raise CodeInsightError("the answer is empty")
    if _NONE.fullmatch(text):
        return Insight("", True, (), 0)
    if len(text) > MAX_ANSWER_CHARS:
        text = text[: MAX_ANSWER_CHARS - 1].rstrip() + _GAP
    known = set(sent_paths)
    referenced: list[str] = []
    dropped = 0
    for span in _CODE_SPAN.findall(text):
        path = reference_path(span)
        if path in known:
            if path not in referenced:
                referenced.append(path)
        elif _PATH_LIKE.fullmatch(path):
            dropped += 1
    return Insight(text, False, tuple(referenced), dropped)


def _unfence(text: str) -> str:
    text = text.strip()
    match = _FENCED.match(text)
    return match.group(1).strip() if match else text
