"""Technical topics from a meeting summary, and how well a piece of code matches one. Deterministic and
local: no engine is asked. Section names are known in the languages of summary_words.py; words that say
nothing about the code are left out in English and Norwegian."""
import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Literal

from meetingnotes.core.code_index import LANGUAGES, Symbol, identifier_words
from meetingnotes.core.markdown_links import replace_links
from meetingnotes.core.summary_words import VERSION, every

TopicKind = Literal["action", "decision", "question", "topic", "identifier", "file", "term"]

MAX_TOPICS = 30
MAX_TERMS = 8
MAX_TOPIC_CHARS = 200
MATCHES_PER_TOPIC = 5
CANDIDATES_PER_TOPIC = 120

# How much of a topic a hit covers, by where its word was found.
IN_SYMBOL = 1.0
IN_PATH = 0.8
IN_TEXT = 0.35
EXACT_SYMBOL = 0.95
EXACT_FILE = 0.9
# Tests rank after the code they test: their long names repeat the topic's words.
IN_TESTS = 0.85
# Hits in the text alone (IN_TEXT) can never reach it, so prose words shared with comments do not
# count: about 40% of the topic's weight must be in a symbol name, or 56% in the path.
MATCH_THRESHOLD = 0.6
# A name hit only counts as specific when its word is in at most this share of the space's chunks
# (and never fewer than SPECIFIC_MIN_CHUNKS), so "test" or "api" alone cannot make a match.
SPECIFIC_SHARE = 0.15
SPECIFIC_MIN_CHUNKS = 3
# A symbol whose whole name is topic words (retry for "retry failed jobs in the worker") is what the
# topic means, so the topic's words missing from it count this much.
NAMED_MISSING = 0.5


@dataclass(frozen=True)
class Topic:
    text: str
    kind: TopicKind
    # Search words: lowercase stems, matched as prefixes (see term_matches).
    terms: tuple[str, ...]
    # Identifiers and file names written in the summary, lowercased, for exact hits.
    names: tuple[str, ...] = ()


# Topic extraction


@lru_cache
def _sections(version: int) -> dict[str, TopicKind | None]:
    """Section names and their kinds, as that version of the words knew them."""
    names: dict[str, TopicKind | None] = dict.fromkeys(every("other", version))
    for kind in ("action", "decision", "question", "topic"):
        names.update(dict.fromkeys(every(kind, version), kind))
    return names


_HEADING = re.compile(r"(#{1,6})\s+")
_INDENT = re.compile(r"\s{0,3}(?=#)")
_BOLD_LINE = re.compile(r"^\s*(?:\d+[.)]\s*)?\*\*([^*]{1,60})\*\*\s*+:?\s*+$")
_PLAIN_HEADING = re.compile(r"^\s*(?:\d+[.)]\s*)?([^\W\d][\w /&'’-]{1,40}?)\s*:\s*$")
PSEUDO_LEVEL = 7
# The first version of the words from which a hyphen can be any of the three.
_ALL_HYPHENS = 4
# The first version from which "Points d'action:" is a heading without any marks.
_APOSTROPHES = 5
BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(.+)$")
_LEAD = re.compile(r"^\s*\*\*([^*]{1,80})\*\*\s*:?\s*(.*)$")
_OWNER_SPLIT = re.compile(r"\s+[-–—|]\s+")
_CODE_SPAN = re.compile(r"`([^`\n]{1,120})`")
_QUOTED = re.compile(r"\"([^\"\n]{2,60})\"|“([^”\n]{2,60})”|«([^»\n]{2,60})»|„([^“”\n]{2,60})[“”]")
_FILE_NAME = re.compile(r"(?<![\w/.])(?:[\w.-]+/)*[\w-]+\.(?P<ext>[A-Za-z]{1,10})\b")
_SNAKE = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+\b")
_CAMEL = re.compile(r"\b[a-z]+[A-Z][A-Za-z0-9]*\b|\b[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)+\b")
_DOTTED = re.compile(r"\b[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+(?:\(\))?")
_CALL = re.compile(r"\b[A-Za-z_]\w{2,}\(\)")
_WORD = re.compile(r"[^\W_]+")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s")
_EXTENSIONS = {ext.lstrip(".") for ext in LANGUAGES}

STOPWORDS = frozenset(
    """
    a an and are as at be been but by can could did do does done for from had has have he her his how i
    if in into is it its let lets may me might more most must my no not of on or our out over own per
    she should so some such than that the their them then there these they this those through to too
    under up us very was we were what when where which while who why will with would you your also
    about after again all any because before being both each few further here just like many much new
    now off once only other same still yet via etc ie eg one two three four five
    meeting meetings discuss discussed discussion talk talked agree agreed decide decided decision
    follow following next step steps week weeks month months day days today tomorrow yesterday time
    team everyone someone people person thanks thank please good great nice fine ok okay sure maybe
    welcome joining joined attending attended
    probably need needs needed want wants make makes made get gets got look looks looked check checked
    review reviewed update updated plan planned planning point points item items action actions owner
    deadline stated unclear asap soon later end start continue keep work working done issue issues
    question questions topic topics note notes summary mention mentioned said say says go going went
    monday tuesday wednesday thursday friday saturday sunday january february march april june july
    august september october november december q1 q2 q3 q4 tbd
    add adds added fix fixes fixed move moved handle handles use used using create created remove
    removed change changed changes implement implemented support improve improved investigate look
    find write set try ensure make sure figure consider explore discuss prepare send share ask
    og i på er det en et som til av for med å ikke har de den vi jeg du han hun kan skal vil må fra om
    så men eller hvis når hva hvem hvor hvordan hvorfor at også bare noe noen alle her der nå da ble
    blir være vært var etter før over under ved mot mellom uten hos sin sitt sine deres vår våre min
    mitt mine din ditt dine seg oss dem meg deg dette disse denne hele mer mest mange flere litt
    møte møtet møter diskutere diskuterte diskusjon snakke snakket enige enes bli ble besluttet
    beslutning følge opp oppfølging neste steg uke uken uker måned dag dager dagen i dag i morgen tid
    alle team teamet takk bra fint greit ok trenger trengs må lage lager laget sjekke sjekket se
    gjennomgå gjennomgang oppdatere oppdatert plan planlegge punkt punkter ansvarlig frist uklart
    ikke oppgitt senere fortsette jobbe arbeid sak saker spørsmål tema notat notater sammendrag sa
    mandag tirsdag onsdag torsdag fredag lørdag søndag januar februar mars april mai juni juli august
    september oktober november desember
    legge til lagt fikse fikset flytte flyttet endre endret fjerne fjernet undersøke forbedre
    implementere støtte håndtere bruke skrive sette prøve sørge vurdere finne sende dele spørre
    eks osv bla evt ca dvs mtp iht
    fast faster slow slower long short big small better worse easy easier hard simple quick quickly
    rask raskere treg tregere lang langt kort stor store liten små bedre verre enkel enklere
    """.split()
)
# Suffix and the shortest stem it may leave: English and Norwegian endings, kept mild so "widget"
# and "socket" stay whole.
_STEM_SUFFIXES = (
    ("ingen", 4), ("ene", 4), ("ing", 4), ("ed", 4), ("er", 5), ("en", 5), ("et", 5), ("es", 4), ("s", 3),
)


def stem(word: str) -> str:
    for suffix, shortest in _STEM_SUFFIXES:
        if word.endswith(suffix) and not word.endswith("ss") and len(word) - len(suffix) >= shortest:
            return word[: -len(suffix)]
    return word


def term_matches(term: str, word: str) -> bool:
    """A word holds a term when it starts with it (job: jobs, jobqueue) or stems to it."""
    return word.startswith(term) or stem(word) == term


def extract_topics(summary_markdown: str) -> list[Topic]:
    """Topics to look up in the code, in summary order: section bullets (action items, decisions,
    open questions, topics), then identifiers, file names and quoted terms found anywhere. Topics
    with no words worth searching are left out."""
    topics: list[Topic] = []
    kept: list[str] = []
    for line in summary_lines(summary_markdown):
        if line.fenced:
            continue
        kept.append(line.text)
        if not line.text.strip() or line.heading is not None or line.section is None:
            continue
        bullet = BULLET.match(line.text)
        if bullet:
            text = bullet.group(1)
        elif line.section == "topic":
            text = _paragraph_lead(line.text)
        else:
            continue
        if line.section == "action":
            # "task - owner - deadline": the owner and date say nothing about the code.
            text = _OWNER_SPLIT.split(text)[0]
        topic = make_topic(text, line.section)
        if topic:
            topics.append(topic)
    topics.extend(_named_topics("\n".join(kept)))
    return _dedupe(topics)[:MAX_TOPICS]


@dataclass(frozen=True)
class SummaryLine:
    index: int
    text: str
    # The kind of section the line is in; a heading line starts its own section.
    section: TopicKind | None
    # The section's name, lowercased, when the line is a heading.
    heading: str | None = None
    # Inside a code fence, or the fence line itself.
    fenced: bool = False
    # A heading's level: 1 to 6 for "#" headings, PSEUDO_LEVEL for a bold line or "Name:".
    level: int | None = None


def summary_lines(summary_markdown: str, version: int = VERSION) -> list[SummaryLine]:
    """Every line of a summary with the section it belongs to. Text before the first heading is a topic."""
    lines: list[SummaryLine] = []
    section: TopicKind | None = "topic"
    in_fence = False
    for index, raw in enumerate(summary_markdown.splitlines()):
        if raw.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
            lines.append(SummaryLine(index, raw, section, fenced=True))
            continue
        if in_fence:
            lines.append(SummaryLine(index, raw, section, fenced=True))
            continue
        found = _section_name(as_read(raw, version), version) if raw.strip() else None
        heading, level = found if found else (None, None)
        if heading is not None:
            section = section_kind(heading, version)
        lines.append(SummaryLine(index, raw, section, heading, level=level))
    return lines


def section_kind(name: str, version: int = VERSION) -> TopicKind | None:
    """The kind of a known section name; "topic" for any other heading."""
    return _sections(version).get(_section_of(name, version), "topic")


def is_known_section(name: str, version: int = VERSION) -> bool:
    return _section_of(name, version) in _sections(version)


def _section_of(name: str, version: int) -> str:
    """ "Decisions (agreed)" is the decisions; the versions before 3 did not know that. A note after another
    name is a part of it, but see is_action_heading in action_items.py."""
    bare = without_note(name).strip()
    return bare if version >= 3 and _sections(version).get(bare) == "decision" else name


def without_note(text: str) -> str:
    """The text without a note in brackets at its end: "Friday (tentative)" is "Friday"."""
    end = text.rstrip()
    if not end.endswith(")"):
        return text
    # From the first "(" after the ")" before, found without a regex, which is slow on many "(".
    start = end.find("(", end.rfind(")", 0, -1) + 1)
    return text if start == -1 else end[:start].rstrip()


def heading(line: str) -> tuple[int, str] | None:
    """The level and the text of "## Decisions ##". The end is not in the pattern, where a long row of spaces
    or # inside the heading would be tried in every way."""
    start = _HEADING.match(line)
    return (len(start[1]), line[start.end() :].rstrip().rstrip("#").rstrip()) if start else None


def _section_name(line: str, version: int) -> tuple[str, int] | None:
    indent = _INDENT.match(line)
    if indent and (found := heading(line[indent.end() :])):
        level, name = found
        return _bare_name(name), level
    for pattern in (_BOLD_LINE, _PLAIN_HEADING):
        if match := pattern.match(line):
            name = _bare_name(match[1])
            is_section = pattern is _BOLD_LINE or (
                is_known_section(name, version)
                and (version >= _APOSTROPHES or not re.search("['’]", name))
            )
            return (name, PSEUDO_LEVEL) if is_section else None
    return None


def _bare_name(name: str) -> str:
    return re.sub(r"^\d+[.)]\s*", "", re.sub(r"[*_:#`]", "", name)).strip().lower()


def _paragraph_lead(line: str) -> str:
    lead = _LEAD.match(line)
    if lead:
        return lead.group(1)
    head, colon, _ = line.partition(":")
    if colon and len(head.split()) <= 6:
        return head
    first = _SENTENCE_END.split(line.strip(), maxsplit=1)[0]
    return " ".join(first.split()[:15])


def plain_hyphens(text: str) -> str:
    """With "-" for the hyphens "‐" and "‑", which look the same and which some models write: "2026‑12‑18"."""
    return text.replace("\u2010", "-").replace("\u2011", "-")


def as_read(line: str, version: int) -> str:
    """A line of a summary as that version of the words read it."""
    return plain_hyphens(line) if version >= _ALL_HYPHENS else line


def plain_text(text: str) -> str:
    # Emphasis marks go; the underscores inside snake_case names stay.
    text = replace_links(text, lambda label, _: label)
    text = re.sub(r"\*\*|__|`|(?<!\w)[*_](?=\S)|(?<=\S)[*_](?!\w)", "", text)
    return " ".join(text.split())


def make_topic(text: str, kind: TopicKind) -> Topic | None:
    names = [n.lower() for n in _names_in(text)]
    plain = plain_text(text).rstrip(" :")[:MAX_TOPIC_CHARS]
    terms = topic_terms(plain)
    if not terms:
        return None
    return Topic(plain, kind, terms, tuple(names))


def topic_terms(text: str, *, keep_stopwords: bool = False) -> tuple[str, ...]:
    """Search terms of a text. keep_stopwords is for identifiers: update_meeting is about both words."""
    found: list[str] = []
    for word in _WORD.findall(text):
        for part in identifier_words(word):
            if len(part) < 3 or part.isdigit() or part in _EXTENSIONS:
                continue
            if part in STOPWORDS and not keep_stopwords:
                continue
            term = stem(part)
            if term not in found and (keep_stopwords or term not in STOPWORDS):
                found.append(term)
    return tuple(found[:MAX_TERMS])


# Written with dots like a module path, but only words.
_ABBREVIATIONS = frozenset({"f.eks", "bl.a", "m.m", "o.l", "d.v.s", "m.a.o", "f.o.m", "t.o.m", "e.g", "i.e"})


def _names_in(text: str) -> list[str]:
    names: list[str] = []
    for span in _CODE_SPAN.findall(text):
        names.append(span.strip().removesuffix("()"))
    for pattern in (_FILE_NAME, _SNAKE, _CAMEL, _DOTTED, _CALL):
        for match in pattern.finditer(text):
            if pattern is _FILE_NAME and match.group("ext").lower() not in _EXTENSIONS:
                continue
            names.append(match.group(0).removesuffix("()"))
    return list(dict.fromkeys(n for n in names if n and n.lower() not in _ABBREVIATIONS))


def _named_topics(summary_markdown: str) -> list[Topic]:
    """Identifiers, file names and quoted terms anywhere in the summary, each as its own topic."""
    topics: list[Topic] = []
    for name in _names_in(summary_markdown):
        kind: TopicKind = "file" if _FILE_NAME.fullmatch(name) else "identifier"
        terms = topic_terms(name, keep_stopwords=True)
        if terms:
            topics.append(Topic(name, kind, terms, (name.lower(),)))
    for match in _QUOTED.finditer(summary_markdown):
        quoted = next(g for g in match.groups() if g)
        if len(quoted.split()) <= 5:
            topic = make_topic(quoted, "term")
            if topic:
                topics.append(topic)
    return topics


def _dedupe(topics: list[Topic]) -> list[Topic]:
    seen: set[frozenset[str]] = set()
    kept: list[Topic] = []
    for topic in topics:
        key = frozenset(topic.terms)
        if key in seen:
            continue
        seen.add(key)
        kept.append(topic)
    return kept


def match_expression(topic: Topic) -> str:
    """An FTS5 MATCH string for the index: any of the topic's terms, quoted, as prefixes (as
    term_matches does)."""
    return " OR ".join(f'"{t}"*' for t in topic.terms)


# Scoring


@dataclass(frozen=True)
class Candidate:
    """A chunk the index found for a topic, with the symbols of its file."""

    repo_id: int
    repo_name: str
    path: str
    start_line: int
    end_line: int
    text: str
    symbols: Sequence[Symbol] = field(default_factory=tuple)


@dataclass(frozen=True)
class Match:
    repo_id: int
    repo_name: str
    path: str
    symbol: str | None
    kind: str | None
    line: int
    score: float
    # The summary names this symbol or file exactly; such matches rank first.
    exact: bool = False


_TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)test_|_test\.|\.(test|spec)\.")


def term_weights(terms: Iterable[str], counts: dict[str, int], total: int) -> dict[str, float]:
    """Rarer words weigh more; a word not in the index at all weighs most, so a topic about something
    the code does not have stays unmatched."""
    return {t: math.log(1 + total / (1 + counts.get(t, 0))) for t in terms}


def score_candidate(
    topic: Topic, candidate: Candidate, weights: dict[str, float], specific: set[str]
) -> Match | None:
    """The candidate's best symbol and score for the topic, or None below MATCH_THRESHOLD."""
    total = sum(weights.values())
    if not total:
        return None
    path_words = identifier_words(candidate.path)
    text_lines = candidate.text.splitlines()
    text_words = {w for line in text_lines for w in identifier_words(line)}
    in_range = [s for s in candidate.symbols if candidate.start_line <= s.line <= candidate.end_line]
    outer = _enclosing(candidate.symbols, candidate.start_line)
    options = in_range + ([outer] if outer and outer not in in_range else [])

    best: Match | None = None
    for symbol in options or [None]:
        symbol_words = identifier_words(symbol.name) if symbol else []
        covered = 0.0
        missing = 0.0
        named_specific = False
        for term, weight in weights.items():
            if any(term_matches(term, w) for w in symbol_words):
                found = IN_SYMBOL
            elif any(term_matches(term, w) for w in path_words):
                found = IN_PATH
            elif any(term_matches(term, w) for w in text_words):
                found = IN_TEXT
            else:
                missing += weight
                continue
            covered += weight * found
            named_specific = named_specific or (found > IN_TEXT and term in specific)
        whole_name = bool(symbol_words) and all(
            any(term_matches(t, w) for t in weights) for w in symbol_words
        )
        scale = total - missing * (1 - NAMED_MISSING) if whole_name else total
        score = covered / scale if named_specific else 0.0
        if _TEST_PATH.search(candidate.path):
            score *= IN_TESTS
        exact = _exact(topic, candidate.path, symbol)
        score = max(score, exact)
        if score < MATCH_THRESHOLD:
            continue
        named = symbol is not None and any(term_matches(t, w) for t in weights for w in symbol_words)
        line = symbol.line if named and symbol else _first_line(weights, candidate)
        match = Match(
            candidate.repo_id,
            candidate.repo_name,
            candidate.path,
            symbol.name if named and symbol else None,
            symbol.kind if named and symbol else None,
            line,
            round(score, 3),
            exact > 0,
        )
        if best is None or _rank(match) < _rank(best):
            best = match
    return best


def _rank(match: Match) -> tuple:
    # Test names are often whole sentences that hold every topic word; the code they test comes first.
    tests = bool(_TEST_PATH.search(match.path))
    return (not match.exact, tests, -match.score, match.repo_name, match.path, match.line)


def _exact(topic: Topic, path: str, symbol: Symbol | None) -> float:
    if not topic.names:
        return 0.0
    lowered = path.lower()
    base = lowered.rsplit("/", 1)[-1]
    for name in topic.names:
        if symbol is not None and symbol.name.lower() in (name, name.rsplit(".", 1)[-1]):
            return EXACT_SYMBOL
        if "." in name and (base == name or lowered.endswith("/" + name) or lowered == name):
            return EXACT_FILE
    return 0.0


def _enclosing(symbols: Sequence[Symbol], line: int) -> Symbol | None:
    best = None
    for s in symbols:
        if s.line >= line:
            break
        best = s
    return best


def _first_line(weights: dict[str, float], candidate: Candidate) -> int:
    for offset, line in enumerate(candidate.text.splitlines()):
        if any(term_matches(t, w) for t in weights for w in identifier_words(line)):
            return candidate.start_line + offset
    return candidate.start_line


def best_matches(
    topic: Topic,
    candidates: Iterable[Candidate],
    counts: dict[str, int],
    total_chunks: int,
    limit: int = MATCHES_PER_TOPIC,
) -> list[Match]:
    """The strongest matches for a topic, one per file and symbol, best first."""
    weights = term_weights(topic.terms, counts, total_chunks)
    ceiling = max(SPECIFIC_MIN_CHUNKS, SPECIFIC_SHARE * total_chunks)
    specific = {t for t in topic.terms if counts.get(t, 0) <= ceiling}
    best: dict[tuple[int, str, str | None], Match] = {}
    for candidate in candidates:
        match = score_candidate(topic, candidate, weights, specific)
        if match is None:
            continue
        key = (match.repo_id, match.path, match.symbol)
        if key not in best or _rank(match) < _rank(best[key]):
            best[key] = match
    return sorted(best.values(), key=_rank)[:limit]
