from dataclasses import dataclass, field
from typing import Literal

# Summary engines; the interface calls them "free" (ollama), "fast" (claude_api, with the
# person's own key) and "custom" (openai: any OpenAI-compatible service).
ENGINE_NAMES = ("ollama", "claude_api", "openai")
Track = Literal["mic", "system"]
MeetingStatus = Literal["recording", "queued", "processing", "done", "failed"]
JobState = Literal["queued", "running", "done", "failed"]
# "redo" runs from the summarize step for a meeting that is already processed, or from the start when it has a
# language of its own; "label" adds speaker labels to one, and summarizes again only when asked; "compare"
# compares and combines its notes; "ask" answers one question about it; "code_insights" writes code insights
# from its code matches.
JobKind = Literal["process", "redo", "label", "compare", "ask", "code_insights"]
# Jobs beside the meeting's own: they never change its status and are never its `job`.
SIDE_JOB_KINDS = ("ask", "code_insights")
# How speaker labelling went for a meeting; None when it was not asked for.
LabelsState = Literal["done", "skipped", "failed"]
TemplateKind = Literal["summary", "code_insights", "combine", "ask", "resolve"]
SearchSource = Literal["transcript", "summary", "note", "other_note", "combined"]
ExportTarget = Literal["file", "logseq", "word", "obsidian"]

# Order matters: a job resumes at its stored step and runs the rest in this order.
STEPS = ("transcribe", "label", "merge", "summarize", "cleanup")
COMPARE_STEP = "compare"
ASK_STEP = "ask"
CODE_INSIGHTS_STEP = "code_insights"
ALL_STEPS = (*STEPS, COMPARE_STEP, ASK_STEP, CODE_INSIGHTS_STEP)
# Steps that report progress as they go; merge is instant, the others are one engine call.
MEASURED_STEPS = frozenset({"transcribe", "label", "cleanup"})

ME_LABEL = "me"
OTHERS_LABEL = "others"


def job_steps(kind: str, with_summary: bool = False) -> tuple[str, ...]:
    """The steps a job of this kind runs, in order. A label job keeps the merged transcript as it is."""
    if kind == "label":
        return ("label", "summarize", "cleanup") if with_summary else ("label", "cleanup")
    if kind == "compare":
        return (COMPARE_STEP,)
    if kind == "ask":
        return (ASK_STEP,)
    if kind == "code_insights":
        return (CODE_INSIGHTS_STEP,)
    return STEPS


@dataclass(frozen=True)
class Meeting:
    id: int
    title: str
    started_at: str
    ended_at: str | None
    language: str | None
    space: str
    status: MeetingStatus
    engine: str
    label_speakers: bool
    audio_dir: str | None
    audio_delete_after: str | None
    audio_deleted_at: str | None
    duration_ms: int | None = None
    labels_state: LabelsState | None = None
    # Why labelling was skipped or failed; safe to show (no text, no paths).
    labels_reason: str | None = None
    # The voices besides the person's own that labelling looks for; None lets it find the number.
    other_voices: int | None = None
    # The people who shared the person's microphone, besides them; None lets labelling find the number.
    room_voices: int | None = None
    # False for a meeting made without a recording: it never has audio, a transcript or a process job.
    recorded: bool = True
    archived_at: str | None = None
    unarchived_at: str | None = None
    # Never archived or deleted by the retention rules.
    keep: bool = False
    # The latest summary was asked for in another language than the meeting's; None while nobody looked.
    other_language: int | None = None
    # Of the title, the summary and what is taken from it; None while it is not known.
    text_language: str | None = None
    # When the row was made (null only before schema 12 filled it in).
    created_at: str | None = None
    # The meeting series whose decision log this meeting adds to.
    series_id: int | None = None
    # The meeting type set on the meeting itself; see meeting_types for the one it gets without.
    type_id: int | None = None
    # The app took the title from a summary, and nobody has written another since.
    title_from_app: bool = False


@dataclass(frozen=True)
class Segment:
    """One utterance. speaker is a label such as "me", "others" or "S1"; None before merging."""

    start_ms: int
    end_ms: int
    text: str
    track: Track
    speaker: str | None = None
    # The stored row's id, set when read from the database; not part of a segment's value.
    id: int | None = field(default=None, compare=False)
    # When each word was said, as core/word_times.py writes it. None when that is not known.
    words: str | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class LiveTranscript:
    """How far a recording is transcribed while it runs."""

    state: Literal["on", "off"]
    mic_ms: int
    system_ms: int
    busy: bool
    # False while this PC is too slow for the newest words.
    keeps_up: bool


@dataclass(frozen=True)
class Job:
    id: int
    meeting_id: int
    step: str
    state: JobState
    progress: float
    error: str | None
    attempts: int = 0
    # Summary engine for this job only; None uses the meeting's engine.
    engine: str | None = None
    kind: JobKind = "process"
    # A label job summarizes again only when this is set.
    with_summary: bool = False
    # Where the engine sends the text, fixed when queued; None when not fixed.
    destination: str | None = None
    # A compare job that applies the owner's choices to the latest draft: the choices as JSON.
    compare_choices: str | None = None
    # A redo job that starts with the recording, in this language, chosen by the person.
    language: str | None = None
    # Such a job of a meeting whose sound was gone: the folder with the backups to copy it back from, and
    # whether all of it is there.
    sound_from: str | None = None
    sound_copied: bool = False

    @property
    def applies_choices(self) -> bool:
        return self.compare_choices is not None

    @property
    def steps(self) -> tuple[str, ...]:
        return job_steps(self.kind, self.with_summary)


@dataclass(frozen=True)
class Summary:
    id: int
    meeting_id: int
    engine: str
    model: str
    template_id: int | None
    body_markdown: str
    created_at: str
    job_id: int | None = None
    engine_display_name: str | None = None
    destination: str | None = None


@dataclass(frozen=True)
class Space:
    """What meetings and repos are grouped by. The key is stored on them and never changes."""

    key: str
    name: str
    export_dir: str | None
    meeting_count: int = 0
    repo_count: int = 0


@dataclass(frozen=True)
class Tag:
    id: int
    name: str
    color: str | None
    meeting_count: int = 0


@dataclass(frozen=True)
class Speaker:
    label: str
    display_name: str | None
    is_me: bool
    # Added by hand: someone who was there without lines of their own in the transcript.
    added: bool = False
    # Has lines from the person's own microphone: them, or someone in the same room.
    on_mic: bool = False


@dataclass(frozen=True)
class MentionedLabel:
    """A "Speaker N" in the summary or action items that is no speaker of the meeting any more."""

    label: str
    # Who it is now, when it was made one with someone.
    name: str | None


@dataclass(frozen=True)
class Template:
    id: int
    name: str
    kind: TemplateKind
    prompt: str


@dataclass(frozen=True)
class SearchHit:
    """ref_id is the segment, summary, added note or comparison id, or (for the own note) the meeting id."""

    meeting_id: int
    source: SearchSource
    ref_id: int
    start_ms: int | None
    speaker: str | None
    text: str
    author: str | None = None


@dataclass(frozen=True)
class SearchPage:
    total: int
    # Each meeting with its number of hits and its first hits.
    meetings: list[tuple[Meeting, int, list[SearchHit]]]


@dataclass(frozen=True)
class OtherNote:
    """Notes someone else wrote about the meeting, added by the owner."""

    id: int
    meeting_id: int
    author: str
    body_markdown: str
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class NotePicture:
    """A picture in the owner's notes; the bytes are read apart."""

    id: int
    meeting_id: int
    mime: str
    size_bytes: int
    created_at: str


@dataclass(frozen=True)
class Comparison:
    """One compare run. result_json is the validated comparison; generated_markdown the draft as the
    model wrote it, body_markdown the draft as the owner last saved it."""

    id: int
    meeting_id: int
    job_id: int | None
    engine: str
    model: str
    template_id: int | None
    result_json: str
    generated_markdown: str
    body_markdown: str
    created_at: str
    edited_at: str | None
    notes_hash: str | None = None
    engine_display_name: str | None = None
    destination: str | None = None
    # Written by applying choices to this earlier version's draft; the comparison itself is the same.
    updated_from_id: int | None = None
    # compare.choices_to_json of the choices the draft was written with; None when none were.
    choices_applied: str | None = None

    @property
    def edited(self) -> bool:
        return self.body_markdown != self.generated_markdown


QuestionState = Literal["pending", "answered", "failed"]


@dataclass(frozen=True)
class Question:
    """One question about a meeting and its answer. citations are segment ids; error is our own sentence."""

    id: int
    meeting_id: int
    job_id: int | None
    question: str
    state: QuestionState
    answer_markdown: str | None
    citations: tuple[int, ...]
    partial: bool
    error: str | None
    engine: str | None
    model: str | None
    created_at: str
    answered_at: str | None
    engine_display_name: str | None = None
    destination: str | None = None


CodeInsightState = Literal["pending", "done", "failed"]


@dataclass(frozen=True)
class SentSnippet:
    """A piece of a file that was sent with a code insights request."""

    repo_id: int
    repo_name: str
    path: str
    symbol: str | None
    start_line: int
    end_line: int


@dataclass(frozen=True)
class CodeInsight:
    """One version of a meeting's code insights. files are the snippets sent; referenced the sent paths
    the answer names. error is our own sentence."""

    id: int
    meeting_id: int
    job_id: int | None
    summary_id: int | None
    state: CodeInsightState
    body_markdown: str | None
    nothing_found: bool
    partial: bool
    files: tuple[SentSnippet, ...]
    referenced: tuple[str, ...]
    error: str | None
    engine: str | None
    model: str | None
    created_at: str
    finished_at: str | None
    engine_display_name: str | None = None
    destination: str | None = None
    # Our own sentence on matched code that was not sent, such as a folder git could not check.
    note: str | None = None


@dataclass(frozen=True)
class ExportRecord:
    """The file a meeting was last exported to in one folder; rel_path is relative to that folder."""

    meeting_id: int
    target: ExportTarget
    folder: str
    rel_path: str
    sha256: str
    exported_at: str


@dataclass(frozen=True)
class LogseqPageRecord:
    """The page a meeting was exported to in one Logseq database graph, and the app's root block."""

    meeting_id: int
    graph: str
    page_uuid: str
    page_name: str
    root_uuid: str | None
    exported_at: str


RepoIndexState = Literal["new", "indexing", "ready", "missing", "failed"]


@dataclass(frozen=True)
class Repo:
    """A linked repo folder; its index only ever serves meetings of the same space."""

    id: int
    path: str
    name: str
    space: str
    created_at: str
    index_state: RepoIndexState
    index_error: str | None
    last_indexed_at: str | None
    skipped_count: int = 0
    truncated: bool = False
    file_count: int = 0
    symbol_count: int = 0
    chunk_count: int = 0


@dataclass(frozen=True)
class CodeMatchRun:
    meeting_id: int
    summary_id: int | None
    space: str
    computed_at: str
    topic_count: int


@dataclass(frozen=True)
class StoredCodeMatch:
    topic_index: int
    topic: str
    topic_kind: str
    repo_id: int
    repo_name: str
    path: str
    symbol: str | None
    symbol_kind: str | None
    line: int
    score: float


@dataclass(frozen=True)
class CodeSnippet:
    repo_id: int
    path: str
    start_line: int
    end_line: int
    text: str


ActionItemSource = Literal["summary", "manual"]
ActionItemState = Literal["open", "done", "all"]
# Archived meetings: left out (hide), the only ones (only), or with the others (include).
ArchivedFilter = Literal["hide", "only", "include"]


@dataclass
class KnownPerson:
    """Someone named as a participant. The meetings are latest first."""

    name: str
    is_me: bool
    meeting_ids: list[int]
    last_meeting_title: str
    last_meeting_started_at: str


@dataclass(frozen=True)
class ActionItem:
    """One action item with its meeting's title, start and space. due_date is YYYY-MM-DD."""

    id: int
    meeting_id: int
    position: int
    task: str
    owner: str | None
    due_text: str | None
    due_date: str | None
    due_approximate: bool
    done: bool
    done_at: str | None
    source: ActionItemSource
    summary_id: int | None
    edited: bool
    in_summary: bool
    created_at: str
    updated_at: str
    meeting_title: str
    meeting_started_at: str
    meeting_space: str
    meeting_language: str | None
    # Everyone in owner, each alone.
    owners: list[str] = field(default_factory=list)
    # They are all in the meeting's list of participants, so surely names.
    owner_is_participant: bool = False


RetentionOutcome = Literal[
    "done", "skipped_recording", "copy_failed", "skipped_clock", "skipped_too_many", "error"
]


@dataclass(frozen=True)
class RetentionRun:
    """One run of the retention rules: counts only. reason is a short safe phrase for copy_failed, or
    the error type for error."""

    id: int
    ran_at: str
    outcome: RetentionOutcome
    archived: int
    deleted: int
    reason: str | None
    would_delete: int | None = None
    meeting_count: int | None = None
