"""Request and response bodies of the local API. The app's TypeScript types are generated from these."""
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    MISSING,
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from meetingnotes import logseq_api
from meetingnotes.config import (
    CALLS_LEFT_ALONE_MAX,
    PROGRAM_NAME_MAX,
    RETENTION_MAX_DAYS,
    RETENTION_MIN_DAYS,
    SILENCE_STOP_MAX,
    SILENCE_STOP_MIN,
    each_once,
    is_local_folder,
)
from meetingnotes.core import action_items, ask, compare, pictures
from meetingnotes.core import decisions as decision_text
from meetingnotes.engines import EngineConfigError
from meetingnotes.engines.keys import MAX_KEY_CHARS, check_key_format
from meetingnotes.engines.ollama import MIN_NUM_CTX, check_loopback_url
from meetingnotes.engines.openai_compat import check_base_url
from meetingnotes.models import (
    ActionItemSource,
    ArchivedFilter,
    JobKind,
    JobState,
    LabelsState,
    MeetingStatus,
    QuestionState,
    RetentionOutcome,
    SearchSource,
    TemplateKind,
    Track,
)
from meetingnotes.usage import Purpose

# A space's key, as getSpaces lists them. It stays the same when the space is renamed.
SpaceName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9-]{1,40}$")]
# "ollama" is shown as "free", "claude_api" as "fast", and "openai" (any OpenAI-compatible
# service) as "custom" (see EngineStatus.label). "local" is a model that AfterWords runs itself.
EngineName = Literal["ollama", "claude_api", "openai", "local"]
EngineLabel = Literal["free", "fast", "custom", "built_in"]
KeyEngineName = Literal["claude_api", "openai"]
SpeechServiceName = Literal["soniox"]
Transcription = Literal["this_pc", "soniox"]
StepName = Literal[
    "transcribe", "label", "merge", "summarize", "cleanup", "compare", "ask"
]
RecorderState = Literal["idle", "recording", "paused", "stopped"]
LogseqContent = Literal["executive", "summary", "all"]

MAX_NOTE_CHARS = 1_000_000
MAX_OTHER_VOICES = 30
# SQLite's integer range: a larger id in a request is refused (422) before it reaches the database.
DbId = Annotated[int, Field(ge=-(2**63), le=2**63 - 1)]
# A position in a list, such as a comparison's disagreements.
Position = Annotated[int, Field(ge=0, le=10_000)]
MAX_PROMPT_CHARS = 50_000

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
TagName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
Color = Annotated[str, StringConstraints(to_lower=True, pattern=r"^#[0-9a-fA-F]{6}$")]
SpeakerName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Word = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
LanguageCode = Annotated[str, StringConstraints(pattern=r"^[a-z]{2,3}$")]
SettingText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]


def _not_a_network_path(value: str) -> str:
    # A model on a share would be read over the network at every load, and could be swapped there.
    if value.startswith(("\\\\", "//")):
        raise ValueError("network paths are not allowed for models")
    return value


ModelRef = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=300),
    AfterValidator(_not_a_network_path),
]
DeviceName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9.:,_()-]{0,60}$")]


def _local_folder(value: str) -> str:
    if value and not is_local_folder(value):
        raise ValueError("must be empty or a full path to a folder on this PC, not a network path")
    return value


FolderSetting = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=300), AfterValidator(_local_folder)
]


def _base_url(value: str) -> str:
    if not value:
        return value
    try:
        return check_base_url(value).url
    except EngineConfigError as exc:
        raise _plain(str(exc)) from None


def _context_tokens(value: int) -> int:
    if value < MIN_NUM_CTX:
        raise _plain(f"At least {MIN_NUM_CTX} tokens.")
    if value > MAX_CONTEXT_TOKENS:
        raise _plain(f"At most {MAX_CONTEXT_TOKENS} tokens.")
    return value


def _plain(sentence: str) -> PydanticCustomError:
    # Shown as it is in a 422, without pydantic's "Value error, " in front.
    return PydanticCustomError("invalid", "{sentence}", {"sentence": sentence})


def _silence_minutes(value: int) -> int:
    if value != 0 and not SILENCE_STOP_MIN <= value <= SILENCE_STOP_MAX:
        raise _plain(f"Use 0 to turn it off, or {SILENCE_STOP_MIN} to {SILENCE_STOP_MAX} minutes.")
    return value


SilenceMinutes = Annotated[int, Field(strict=True), AfterValidator(_silence_minutes)]


ProgramName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=PROGRAM_NAME_MAX)
]


ProgramNames = Annotated[list[ProgramName], Field(max_length=CALLS_LEFT_ALONE_MAX), AfterValidator(each_once)]

MAX_CONTEXT_TOKENS = 10_000_000
BaseUrl = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300), AfterValidator(_base_url)]
ContextTokens = Annotated[
    int,
    AfterValidator(_context_tokens),
    Field(json_schema_extra={"minimum": MIN_NUM_CTX, "maximum": MAX_CONTEXT_TOKENS}),
]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


# Errors


class Problem(BaseModel):
    detail: str


class ValidationIssue(BaseModel):
    loc: list[str | int]
    msg: str
    type: str


class ValidationProblem(BaseModel):
    detail: list[ValidationIssue]


# Meetings and jobs


class Job(BaseModel):
    id: int
    meeting_id: int
    step: str = Field(description="One of StepName; a stored unknown step is shown as it is")
    step_index: int | None = Field(description="0-based position of step in the pipeline; null if unknown")
    step_count: int
    kind: JobKind = Field(
        description="redo: a summary redo of a processed meeting, or the whole of it transcribed again when"
        " language is set; label: speaker labels added to one;"
        " compare: compare and combine the meeting's notes (one step, compare); ask: answer one question"
        " about the meeting (one step, ask; it does not change the meeting's status). Only process jobs fail"
        " the meeting; the others leave it done"
    )
    with_summary: bool = Field(description="A label job that also writes the summary again")
    state: JobState
    progress: float = Field(ge=0, le=1, description="Progress of the current step, 0 to 1")
    progress_known: bool = Field(
        default=True,
        description="Whether the current step reports progress as it goes. False for steps that are one"
        " call with nothing to measure (merge, summarize, compare, ask): show the step"
        " without a percent"
        " then."
        " Always sent",
    )
    activity: Literal[
        "downloading_speaker_model",
        "downloading_speech_model",
        "preparing_transcription",
        "waiting_for_model",
    ] | None = Field(
        default=None,
        description="What the running step does now, when it is not its usual work: downloading_speaker_model"
        " while the label step fetches the speaker model once, downloading_speech_model while the transcribe"
        " step fetches the speech model once (progress is then the download's, and starts again from 0 for"
        " the step's own work; while no bytes of the speech model are counted yet, progress_known is false),"
        " preparing_transcription while the transcribe step loads the speech model and finds the language;"
        " waiting_for_model while the job is queued until the summary model on this PC is downloaded"
        " (progress_known is false). Always sent",
    )
    error: str | None
    attempts: int
    engine: EngineName | None = Field(description="Summary engine for this job only; null uses the meeting's")
    on_this_pc: bool = Field(
        default=False,
        description="The person chose to transcribe this meeting on this PC, whatever service the others go"
        " to. Always sent",
    )
    destination: str | None = Field(
        None,
        description="Where this job sends the text, fixed when it was queued (and again by a retry):"
        " scheme://host:port. Null when not known",
    )
    language: str | None = Field(
        default=None,
        description="The language the person chose for a redo job that transcribes the meeting again"
        " (transcribeAgain). Null for other jobs. Always sent",
    )
    from_backup: bool = Field(
        default=False,
        description="Whether such a job copies the meeting's audio back from a backup first. Always sent",
    )
    can_stop: bool = Field(
        default=False, description="Whether stopTranscription can stop this job now. Always sent"
    )
    stopped: bool = Field(
        default=False,
        description="A failed job that the person stopped (stopTranscription), not a fault. Always sent",
    )
    applies_choices: bool = Field(
        default=False,
        description="A compare job that updates the latest combined notes with the owner's choices"
        " (applyComparisonChoices) instead of comparing the notes again. Always sent",
    )


class Tag(BaseModel):
    id: int
    name: str
    color: str | None
    meeting_count: int


class Meeting(BaseModel):
    id: int
    title: str
    started_at: datetime
    ended_at: datetime | None
    duration_ms: int | None
    language: str | None
    space: SpaceName
    status: MeetingStatus
    engine: EngineName
    label_speakers: bool
    has_audio: bool = Field(description="The audio files are still on disk")
    labels_state: LabelsState | None = Field(
        description="How speaker labelling went; null when it was not asked for or was removed"
    )
    labels_reason: str | None = Field(description="Why labelling was skipped or failed")
    other_voices: int | None = Field(
        default=None, description="How many people besides the person labelling looks for; null: it finds out"
    )
    room_voices: int | None = Field(
        default=None,
        description="How many people shared the person's microphone, besides them; null: labelling finds out",
    )
    # Fields added after the interface was built have defaults, so its existing mocks still type-check;
    # responses always carry them.
    recorded: bool = Field(
        default=True,
        description="False for a meeting created without a recording (createMeeting): it is done from"
        " the start and never has audio, a transcript or a process job. Always sent",
    )
    label_speakers_editable: bool = Field(
        description="label_speakers can still be changed with updateMeeting; after processing use"
        " addSpeakerLabels or removeSpeakerLabels"
    )
    audio_delete_after: datetime | None
    audio_deleted_at: datetime | None
    archived: bool = Field(
        default=False,
        description="Left out of listMeetings, searchMeetings and the open action items unless asked for;"
        " kept in full and opens as usual. Set by hand (updateMeeting) or by the archive rule. Always sent",
    )
    keep: bool = Field(
        default=False,
        description="The retention rules never archive or delete this meeting. Always sent",
    )
    series_id: DbId | None = Field(
        default=None, description="The meeting series whose decision log it adds to"
    )
    type_id: DbId | None = Field(
        default=None,
        description="The meeting type (a summary template) its next summary gets: the one set on it, else"
        " that of its latest summary, else its series' type, else the general one. Always sent",
    )
    summary_type_id: DbId | None = Field(
        default=None,
        description="The type its latest summary was written with; null without one, or when that type is"
        " deleted. Always sent",
    )
    second_language: str | None = Field(
        default=None,
        description="A part of the recording seems to be in this language, as a code such as no, though all"
        " of the transcript is written in language; null without one, and for meetings transcribed before"
        " this was looked for. Always sent",
    )
    text_language: str | None = Field(
        default=None,
        description="The language of the title, the summary and what is taken from it, as a code such as no."
        " Usually the meeting's; null when it is not known, as when the summary's instructions ask for"
        " another one. Always sent",
    )
    tags: list[Tag]
    job: Job | None = Field(description="The meeting's latest job, whatever its state")


class Summary(BaseModel):
    id: int
    meeting_id: int
    engine: str
    model: str
    template_id: int | None
    job_id: int | None
    created_at: datetime
    body_markdown: str
    engine_display_name: str | None = Field(
        None, description="The engine's name when it wrote this; null for versions written before it was kept"
    )
    destination: str | None = Field(
        None, description="Where the engine sent the text when it wrote this, in words; null when not kept"
    )
    action_item_lines: list["LineRange"] = Field(
        default_factory=list,
        description="Lines of body_markdown (from 0, end exclusive) holding action item sections of which"
        " every word is on the meeting's action items (listActionItems), so the items can be shown in their"
        " place. Empty unless the meeting's items were taken from this very summary. Always sent",
    )


class UsageTotals(BaseModel):
    """What the engines' answers used. cost_usd leaves out the answers whose price is not known, and the
    tokens leave out answers that came without counts; unpriced and uncounted say how many those are."""

    answers: int
    input_tokens: int
    output_tokens: int
    cost_usd: float = Field(description="US dollars, before tax")
    estimated: int = Field(description="Answers whose cost is from the app's price list, so an estimate")
    reported: int = Field(description="Answers whose cost the service gave itself")
    local: int = Field(description="Answers from an engine on this PC, which cost nothing")
    unpriced: int = Field(description="Answers from a service whose price the app does not know")
    uncounted: int = Field(description="Answers without token counts")
    audio_ms: int = Field(
        description="How much sound was sent to be turned into text, which counts as an answer without tokens"
    )


class ModelUsage(UsageTotals):
    engine: str
    engine_display_name: str | None = Field(description="The engine's name when it answered")
    model: str


class PurposeUsage(UsageTotals):
    purpose: Purpose
    runs: int = Field(
        description="How many summaries, comparisons, questions or code insights; one can take several"
        " answers, and a try that failed after an answer counts too"
    )


class Usage(BaseModel):
    total: UsageTotals
    models: list[ModelUsage] = Field(description="The most expensive first")
    purposes: list[PurposeUsage]
    first_at: datetime | None = Field(
        description="When the first answer of all was counted, whatever the period; earlier ones, from"
        " older versions of the app, are not known. Null when none was"
    )
    prices_checked: date = Field(description="The day the app's price list was compared with the services'")


class SummaryUsage(UsageTotals):
    summary_id: int


class MeetingUsage(BaseModel):
    total: UsageTotals = Field(description="Everything engines were asked about this meeting")
    summaries: list[SummaryUsage] = Field(
        description="Each summary version whose use was counted, with its title and the check against"
        " earlier decisions. Versions edited by hand or from older versions of the app are left out"
    )
    prices_checked: date


class LineRange(BaseModel):
    start: int
    end: int


class SummaryVersion(BaseModel):
    id: int
    meeting_id: int
    engine: str
    model: str
    template_id: int | None
    job_id: int | None
    created_at: datetime
    engine_display_name: str | None = Field(
        None, description="The engine's name when it wrote this; null for versions written before it was kept"
    )
    destination: str | None = Field(
        None, description="Where the engine sent the text when it wrote this, in words; null when not kept"
    )


class StepTiming(BaseModel):
    step: str
    seconds: float


class Speaker(BaseModel):
    label: str
    display_name: str | None
    is_me: bool
    added: bool = Field(False, description="Added by hand, with no lines of their own in the transcript")
    on_mic: bool = Field(False, description="Heard on the person's microphone: them or someone beside them")


class MentionedLabel(BaseModel):
    label: str
    name: str | None = Field(description="Who it is now, once made one with someone; null when not known")


class SpeakerClip(BaseModel):
    wav_base64: str = Field(description="A few seconds of the speaker's voice, as a WAV file")


class OtherNote(BaseModel):
    id: int
    meeting_id: int
    author: str
    body_markdown: str
    created_at: datetime
    updated_at: datetime


class Picture(BaseModel):
    id: int
    meeting_id: int
    mime: str
    size_bytes: int
    created_at: datetime


class PictureData(BaseModel):
    id: int
    mime: str
    data_base64: str


class SentTo(BaseModel):
    """A service outside this PC that has had text or sound of a meeting."""

    destination: str = Field(description='Who it is, such as "Anthropic (api.anthropic.com)"')
    host: str
    text: bool
    sound: bool


class Sleep(BaseModel):
    started_at: datetime
    ended_at: datetime
    at_ms: int = Field(description="The place in the recording, where this time is missing")


class MeetingDetail(BaseModel):
    meeting: Meeting
    summary: Summary | None
    note: str
    timings: list[StepTiming]
    total_seconds: float
    speakers: list[Speaker]
    mentioned_labels: list[MentionedLabel] = Field(
        default_factory=list,
        description='Labels ("Speaker 9") in the latest summary and action items that are no speaker of'
        " the meeting any more. renameSpeaker says who one is. Always sent",
    )
    invited: list[str] = Field(
        default_factory=list,
        description="Names from the invitation in the person's calendar that nobody in the meeting has yet,"
        " to choose from for a speaker. Empty once every speaker has a name, and after 30 days. Always sent",
    )
    sleeps: list[Sleep] = Field(
        default_factory=list,
        description="When the PC slept for a minute or more during the recording, oldest first. That time was"
        " not recorded. Always sent",
    )
    other_notes: list[OtherNote] = Field(
        default_factory=list, description="Notes added from other people, oldest first. Always sent"
    )
    comparison: "Comparison | None" = Field(
        default=None, description="The latest comparison and combined draft. Always sent"
    )
    sent_to: list[SentTo] = Field(
        default_factory=list,
        description="The services outside this PC that answered with text of this meeting, whatever engine is"
        " chosen now. Always sent",
    )


class Segment(BaseModel):
    id: int = Field(description="Stays the same until the meeting is transcribed again")
    start_ms: int
    end_ms: int
    text: str
    track: Track
    speaker: str | None = Field(description="Display name when renamed, else the label")


class Transcript(BaseModel):
    segments: list[Segment]
    text: str
    speakers: list[Speaker]
    revision: int = Field(description="The state snapshot's revision this transcript is from, or older")


class MeetingPatch(Request):
    title: Title | MISSING = MISSING
    started_at: AwareDatetime | MISSING = Field(
        default=MISSING, description="With a UTC offset; ended_at moves by the same amount"
    )
    space: SpaceName | MISSING = MISSING
    engine: EngineName | MISSING = MISSING
    label_speakers: bool | MISSING = Field(
        default=MISSING, description="Only until processing reaches the label step (label_speakers_editable)"
    )
    room_voices: Annotated[int, Field(ge=0, le=MAX_OTHER_VOICES)] | None | MISSING = Field(
        default=MISSING,
        description="How many people share the person's microphone, besides them; null lets labelling find"
        " out. Only until processing reaches the label step",
    )
    archived: bool | MISSING = Field(
        default=MISSING,
        description="Archive or un-archive by hand. A meeting un-archived by hand is never archived by the"
        " archive rule again",
    )
    keep: bool | MISSING = Field(default=MISSING, description="Keep it from the retention rules")
    type_id: DbId | None | MISSING = Field(
        default=MISSING,
        description="The meeting type for the next summary; null follows the latest summary or the series",
    )


class NoteBody(Request):
    body_markdown: str = Field(max_length=MAX_NOTE_CHARS)


class NoteSaved(BaseModel):
    meeting_id: int
    saved: bool


Author = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=compare.MAX_AUTHOR_CHARS),
    AfterValidator(compare.clean_author),
]
OtherNoteText = Annotated[str, Field(max_length=compare.MAX_OTHER_NOTE_CHARS)]


class OtherNoteCreate(Request):
    author: Author = Field(description="Who wrote the notes; one line, trimmed")
    body_markdown: OtherNoteText


class PictureCreate(Request):
    data_base64: str = Field(
        min_length=1,
        max_length=pictures.MAX_BASE64_CHARS,
        description="A PNG, JPEG, GIF or WebP file as base64; the type is read from the file itself",
    )


class OtherNotePatch(Request):
    author: Author | MISSING = MISSING
    body_markdown: OtherNoteText | MISSING = MISSING


class NewMeeting(Request):
    title: Title
    started_at: AwareDatetime | None = Field(default=None, description="With a UTC offset; null is now")
    space: SpaceName | None = Field(default=None, description="null uses default_space")
    engine: EngineName | None = Field(default=None, description="null uses default_engine")


class ImportAudio(Request):
    path: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)] = Field(
        description="Full path of a WAV, MP3, FLAC, OGG, M4A or MP4 file here; it is read, never changed"
    )
    title: Title | None = Field(default=None, description="null uses the file's name")
    started_at: AwareDatetime | None = Field(
        default=None, description="With a UTC offset; null counts back from when the file was last changed"
    )
    space: SpaceName | None = Field(default=None, description="null uses default_space")
    engine: EngineName | None = Field(default=None, description="null uses default_engine")
    label_speakers: bool | None = Field(default=None, description="null uses label_speakers_default")
    type_id: DbId | None = Field(default=None, description="The meeting type; null is the general one")


class RedoSummary(Request):
    engine: EngineName | None = Field(
        default=None, description="Engine for this redo only; null uses the meeting's"
    )
    type_id: DbId | None = Field(
        default=None, description="Becomes the meeting's type; null keeps the one it has"
    )


class SummaryEdit(Request):
    base_id: DbId = Field(description="The version the edit was made on; 409 when it is not the latest")
    body_markdown: str = Field(min_length=1, max_length=MAX_NOTE_CHARS)


class CompareRequest(Request):
    engine: EngineName | None = Field(
        default=None, description="Engine for this run only; null uses the meeting's"
    )
    after_edit: bool = Field(
        default=False,
        description="Needed when the latest combined draft was edited (CompareInfo.latest_edited):"
        " the run then adds a new latest version and the edited one stays as an earlier version",
    )


class NoteSource(BaseModel):
    label: str = Field(description="The note's id in the request to the model, such as N1")
    mine: bool = Field(description="The owner's own note")
    note_id: int | None = Field(
        description="The added note (listOtherNotes); null for the own note. It may be deleted since"
    )
    author: str = Field(description='"Me" for the own note, else the author name at the time of the run')


class SharedPoint(BaseModel):
    text: str
    sources: list[NoteSource] = Field(description="Two or more notes")


class OnlyInOnePoint(BaseModel):
    text: str
    source: NoteSource


class DisagreementClaim(BaseModel):
    source: NoteSource
    text: str


class TranscriptLine(BaseModel):
    segment_id: int = Field(description="As in getTranscript")
    start_ms: int
    speaker: str | None
    text: str = Field(description="The transcript's own text for the line, not the model's")


class TranscriptEvidence(BaseModel):
    status: Literal["supports", "not_settled", "no_transcript"] = Field(
        description="supports: the lines support the claim of `supports`; not_settled: the transcript"
        " was used but does not settle it; no_transcript: the run had no transcript"
    )
    supports: NoteSource | None
    lines: list[TranscriptLine] = Field(
        description="Checked to be this meeting's lines; references the model made up are dropped"
    )
    comment: str = Field(description="The model's short comment on the evidence; may be empty")


class DisagreementChoice(BaseModel):
    kind: Literal["claim", "both", "several"] = Field(
        description="claim: one claim is right; both: keep all open; several: keep some open, drop the rest"
    )
    claim: int | None = Field(description="With claim: the claim's position in claims, from 0; else null")
    claims: list[int] | None = Field(
        default=None, description="With several: the positions kept open, ascending; else null"
    )


class Disagreement(BaseModel):
    index: int = Field(description="Position in disagreements, from 0, as the choice routes take it")
    topic: str
    claims: list[DisagreementClaim] = Field(description="Two or more, from different notes")
    transcript: TranscriptEvidence
    choice: DisagreementChoice | None = Field(description="The owner's choice; null when not chosen yet")
    suggested: int | None = Field(
        description="The position of the one claim the transcript supports; null when it supports none"
    )


class ComparisonVersion(BaseModel):
    id: int
    meeting_id: int
    job_id: int | None
    engine: str
    model: str
    template_id: int | None
    created_at: datetime
    edited: bool = Field(description="The draft differs from what the model wrote")
    edited_at: datetime | None = Field(description="When the draft was last saved through the API")
    transcript_used: bool = Field(
        description="The transcript was sent with the notes; false when there is none or it did not"
        " fit the engine"
    )
    notes_changed: bool = Field(
        description="My note or an added note was added, changed or deleted since this version was made"
    )
    engine_display_name: str | None = Field(
        None, description="The engine's name when it wrote this; null for versions written before it was kept"
    )
    destination: str | None = Field(
        None, description="Where the engine sent the text when it wrote this, in words; null when not kept"
    )
    updated_from: int | None = Field(
        None,
        description="This version's draft was written by updating that version's draft with the owner's"
        " choices; the comparison itself is the same. Null for a comparison run. Always sent",
    )


class Comparison(ComparisonVersion):
    sources: list[NoteSource] = Field(description="Every note that went into the run")
    shared: list[SharedPoint]
    only_in_one: list[OnlyInOnePoint]
    disagreements: list[Disagreement]
    body_markdown: str = Field(description="The combined draft as last saved; this is what is exported")
    generated_markdown: str = Field(description="The draft as the model wrote it, to go back to")
    open_choices: int = Field(description="Disagreements without a choice")
    suggested_open: int = Field(description="Disagreements without a choice that have a suggested claim")
    apply_choices_reason: str | None = Field(
        description="Why the combined notes cannot be updated with the choices now; null when they can"
    )


class ChoiceBody(Request):
    kind: Literal["claim", "both", "several"]
    claim: int | None = Field(default=None, ge=0, description="Needed with kind claim: the claim's position")
    claims: list[Position] | None = Field(
        default=None,
        max_length=50,
        description="Needed with kind several: two or more positions, fewer than the disagreement has",
    )


class ApplyChoicesRequest(Request):
    engine: EngineName | None = Field(
        default=None, description="Engine for this update only; null uses the meeting's"
    )


class CombinedDraftBody(Request):
    body_markdown: str = Field(max_length=compare.MAX_DRAFT_CHARS)


class CombinedDraftSaved(BaseModel):
    comparison_id: int
    saved: bool
    edited: bool


class CompareInfo(BaseModel):
    engine: EngineName = Field(description="The engine a run would use: the one asked for, or the meeting's")
    label: EngineLabel
    is_local: bool = Field(
        description="False: the notes, the other people's notes and the transcript are sent to the"
        " cloud provider; true: nothing leaves this PC"
    )
    model: str = Field(description="The configured model; empty uses the engine's default")
    destination: str | None = Field(
        default=None,
        description='Who would get the text, in words: "this PC", or the service and its host name.'
        " Always set; optional only for older clients",
    )
    host: str | None = Field(
        default=None,
        description="The host the text is sent to; null for Ollama",
    )
    own_note: bool = Field(description="The owner's note has text")
    other_notes: int = Field(description="Added notes with text")
    has_transcript: bool
    can_compare: bool
    reason: str | None = Field(description="Why a run cannot start now")
    latest_edited: bool = Field(description="The latest combined draft was edited; a run needs after_edit")


# Questions


class QuestionCreate(Request):
    question: str = Field(
        min_length=1, max_length=ask.MAX_QUESTION_CHARS, description="Trimmed; must have text"
    )
    engine: EngineName | None = Field(
        default=None, description="Engine for this question; null uses the meeting's"
    )

    @field_validator("question")
    @classmethod
    def _clean(cls, value: str) -> str:
        try:
            return ask.clean_question(value)
        except ValueError:
            raise _plain("Write a question.") from None


class Question(BaseModel):
    id: int
    meeting_id: int
    job_id: int | None = Field(
        description="The job that answers it, or answered it last; null once that job is gone"
    )
    question: str
    state: QuestionState = Field(
        description="pending: queued or being answered (see job_state); failed: see error"
    )
    job_state: Literal["queued", "running"] | None = Field(
        None,
        description="While pending: queued, waiting for other work of the queue, or running, being answered",
    )
    job_progress: float | None = Field(
        None,
        description="While running: below 0.1 the meeting is being read, from 0.1 the engine is writing",
    )
    answer_markdown: str | None = Field(description="Set when answered")
    citations: list[TranscriptLine] = Field(
        description="The transcript lines the answer relies on, in the model's order; checked to be this"
        " meeting's lines, so references the model made up and lines gone since are left out"
    )
    partial: bool = Field(
        description="The meeting was too long to send whole: the answer saw the summary, the notes and"
        " only the transcript lines that match the question, with their neighbours"
    )
    error: str | None = Field(
        description="Why answering failed, as a sentence to show; never the engine's own text"
    )
    engine: str | None = Field(description="The engine that answered; null until answered")
    asked_engine: EngineName | None = Field(
        None,
        description="The engine its job uses, which a retry uses again; null once that job is gone",
    )
    model: str | None
    engine_display_name: str | None = Field(None, description="The engine's name when it answered")
    destination: str | None = Field(
        None, description="Where the engine sent the text when it answered, in words"
    )
    created_at: datetime
    answered_at: datetime | None


class QuestionThread(BaseModel):
    meeting_id: int
    questions: list[Question] = Field(description="Oldest first")
    can_ask: bool
    reason: str | None = Field(description="Why a question cannot be asked now")
    has_transcript: bool
    own_note: bool = Field(description="The owner's note has text")
    has_summary: bool
    engine: EngineName = Field(description="The engine a question would use: the meeting's")
    label: EngineLabel
    is_local: bool = Field(
        description="False: the question, the notes, the summary and the transcript are sent to the cloud"
        " provider; true: nothing leaves this PC"
    )
    destination: str = Field(
        description='Who would get the text, in words: "this PC", or the service and its host'
    )
    host: str | None = Field(
        description="The host the text is sent to; null for Ollama"
    )


class QuestionQueued(BaseModel):
    question: Question
    job: Job


class AddSpeakerLabels(Request):
    with_summary: bool = Field(default=False, description="Also write the summary again, with the names")
    other_voices: int | None = Field(
        default=None,
        ge=1,
        le=MAX_OTHER_VOICES,
        description="How many people besides the person were in the call; null lets the labelling find out",
    )
    room_voices: int | None = Field(
        default=None,
        ge=0,
        le=MAX_OTHER_VOICES,
        description="How many people shared the person's microphone, besides them; null lets the labelling"
        " find out",
    )


class TranscriptLanguage(BaseModel):
    code: str
    name: str = Field(description="In English")
    usual: bool = Field(description="Several of the person's other meetings are in it")


def _absolute_folder(value: str) -> str:
    if value and not Path(value).is_absolute():
        raise _plain("Write the folder's full path, such as D:\\Backups.")
    return value


BackupFolder = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=1000), AfterValidator(_absolute_folder)
]


class TranscribeAgain(Request):
    language: str = Field(description="A code from listTranscriptLanguages", max_length=20)
    backup_folder: BackupFolder | None = Field(
        default=None,
        description="For a meeting without audio: the folder in which findSoundInBackups found it. The job"
        " copies the audio back first",
    )


class SoundInBackup(BaseModel):
    created_at: datetime = Field(description="When the backup was made")
    bytes: int


class SoundInBackups(BaseModel):
    folder: str = Field(description="The folder looked in; empty when no backup folder is chosen")
    folder_problem: str | None = Field(description="Why it could not be looked in, as a sentence")
    found: SoundInBackup | None = Field(description="The newest backup there with this meeting's audio")


class SpeakerAdd(Request):
    name: SpeakerName


class SpeakerRename(Request):
    display_name: SpeakerName | None = Field(description="null goes back to the label")


# Spaces


def _one_line(value: str) -> str:
    if any(ord(c) < 32 or c == "\x7f" for c in value):
        raise ValueError("a name is one line of text")
    return value


SpaceTitle = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40), AfterValidator(_one_line)
]


class Space(BaseModel):
    key: SpaceName
    name: str
    export_dir: str = Field(description="The space's own export folder; empty when it has none")
    folder: str = Field(description="Where its Markdown exports go")
    is_default: bool = Field(description="New meetings go here unless another space is chosen")
    meeting_count: int


class SpaceCreate(Request):
    name: SpaceTitle


class SpacePatch(Request):
    name: SpaceTitle | MISSING = MISSING
    export_dir: FolderSetting | MISSING = Field(
        default=MISSING, description="Empty goes back to a folder named after the space in the export folder"
    )


# Tags


class TagCreate(Request):
    name: TagName
    color: Color | None = None


class TagPatch(Request):
    name: TagName | MISSING = MISSING
    color: Color | None | MISSING = Field(default=MISSING, description="null removes the color")


# Recording and live state


class StartRecording(Request):
    title: Title | None = None
    space: SpaceName | None = None
    engine: EngineName | None = None
    label_speakers: bool | None = Field(default=None, description="null uses label_speakers_default")
    type_id: DbId | None = Field(
        default=None, description="The meeting type; null is the series' type, or the general one"
    )
    series_id: DbId | None = Field(default=None, description="The series it belongs to")
    calendar_meeting_id: Annotated[str, StringConstraints(max_length=64)] | None = Field(
        default=None,
        description="A meeting in the calendar, whose title it gets when title is null. The names of the"
        " invited are kept to choose from (see MeetingDetail.invited). One that is no longer in the"
        " calendar changes nothing",
    )
    call_id: int | None = Field(
        default=None, description="The call whose question this answers. One that is over changes nothing"
    )


class LiveLine(BaseModel):
    start_ms: int
    end_ms: int
    text: str
    track: Track
    speaker: str


class RecordingStatus(BaseModel):
    active: bool
    meeting_id: int | None
    state: RecorderState
    elapsed_ms: int
    mic_active: bool
    system_active: bool
    save_problem: Literal["disk_full", "other"] | None = Field(
        description="Why the recording is not being saved right now; null when it is. The service keeps"
        " trying, also after a stop: the state is then stopped and the recording still active"
    )
    low_space_min: int | None = Field(
        default=None,
        description="Set when the disk was low on space as this recording started: about how many minutes"
        " fit from its start. null when a long meeting fits",
    )
    live_transcript: Literal["off", "starting", "on", "ended"] = Field(
        default="off",
        description="The transcript while recording: off (turned off, or the speech model is not on this PC"
        " yet), starting (no line yet), on, or ended (this PC did not keep up; the rest is transcribed"
        " after the recording). Always sent",
    )
    live_newest: list[LiveLine] = Field(
        default_factory=list,
        description="While recording: what was said after the transcript's last line, oldest first. Written"
        " again every couple of seconds, so it can still change, and gone once the recording ends."
        " Always sent",
    )
    live_keeps_up: bool = Field(
        default=True,
        description="False while this PC is too slow for live_newest: the text then comes about half a"
        " minute behind. Always sent",
    )


class SourceLevel(BaseModel):
    level: float = Field(ge=0, le=1, description="Loudness now: 0 at -60 dBFS or below, 1 at full scale")
    signal: bool = Field(
        description="False when the source gave no sound for a while (microphone 5 s, computer audio 15 s),"
        " or is not open"
    )


class RecordingLevels(BaseModel):
    """One reading of the level meters. Numbers only: no audio is sent, stored or logged."""

    mic: SourceLevel
    system: SourceLevel


class RecordingStopped(BaseModel):
    meeting: Meeting
    job: Job


class Health(BaseModel):
    status: Literal["ok", "recovery"] = Field(
        description="recovery: the database cannot be opened, and only the restore routes, this one and"
        " getState answer"
    )
    recording: bool
    worker: bool


class SilenceStop(BaseModel):
    meeting_id: int
    minutes: int = Field(description="The stop_after_silence_min setting at the time")


class Call(BaseModel):
    id: int = Field(description="A new number for each call, from 1 at each start of the service")
    program: str = Field(description="The program's name, such as Zoom, never the title of a window")
    since: str = Field(description="When the program started to use the microphone")


class CalendarMeeting(BaseModel):
    id: str = Field(description="The same each time the calendar is read")
    title: str = Field(description="Empty when the calendar has none")
    start: str
    end: str


class CallQuestion(BaseModel):
    kind: Literal["record", "stop", "meeting"] = Field(
        description="record: a call has started, and nothing records. stop: the call that is recorded seems"
        " to be over. meeting: calendar_meeting has started, nobody is on a call, and nothing records"
    )
    call_id: int | None = Field(description="null with meeting")
    program: str | None = Field(description="null with meeting")
    calendar_meeting: CalendarMeeting | None = Field(
        default=None,
        description="With record and meeting: the one meeting in the person's calendar that is on now. null"
        " without a calendar, and when it could be more than one. Always sent",
    )


class CallAnswer(Request):
    answer: Literal["not_now", "never", "keep_recording"] = Field(
        description="not_now: no more questions about this call. never: its program also goes on the list"
        " calls_left_alone. keep_recording: the call is over, and the recording goes on without more"
        " questions about it"
    )


class StateSnapshot(BaseModel):
    revision: int = Field(
        description="Changes whenever meetings, jobs, summaries or tags change; refetch lists then"
    )
    recording: RecordingStatus
    silence_stop: SilenceStop | None = Field(
        description="The latest recording the service stopped by itself after silence; null once"
        " another recording starts"
    )
    jobs: list[Job] = Field(description="Queued and running jobs, running first")
    worker: bool
    backup: bool = Field(description="A backup is being made; the service stops it when it ends")
    call: Call | None = Field(
        default=None,
        description="A program that has used the microphone for about a second or more; null while none does,"
        " and while notice_calls is off. Known only while the call lasts: it is not saved. Always sent",
    )
    call_question: CallQuestion | None = Field(
        default=None,
        description="What to ask the person about a call, until it is answered (answerCall, or by recording)"
        " or the call is over. Always sent",
    )


# Search

MAX_SEARCH_CHARS = 2000


class SearchRequest(Request):
    q: str = Field(
        max_length=MAX_SEARCH_CHARS,
        description="Words to find, all of them; the last letters of each may be missing. Words in"
        " double quotes must stand together. Other characters are ignored. Only the first 200"
        " characters count",
    )
    space: SpaceName | None = None
    tag_id: DbId | None = None
    status: MeetingStatus | None = None
    started_from: AwareDatetime | None = Field(
        default=None, alias="from", description="Inclusive, with a UTC offset"
    )
    started_before: AwareDatetime | None = Field(
        default=None, alias="to", description="Exclusive, with a UTC offset"
    )
    archived: ArchivedFilter | None = Field(
        default=None,
        description="hide (also null, the default) leaves archived meetings out, only shows them alone,"
        " include adds them",
    )
    limit: int = Field(default=20, ge=1, le=50, description="Meetings per page")
    offset: int = Field(default=0, ge=0, le=2**31)


class SnippetPart(BaseModel):
    text: str
    match: bool = Field(description="This part matches a search word; show it highlighted")


class SearchHit(BaseModel):
    source: SearchSource
    snippet: list[SnippetPart] = Field(description="Plain text in order; join the parts to read it")
    segment_id: int | None = Field(description="Transcript hits: the segment's id, as in getTranscript")
    note_id: int | None = Field(default=None, description="other_note hits: the added note's id")
    author: str | None = Field(default=None, description="other_note hits: who wrote the note")
    comparison_id: int | None = Field(default=None, description="combined hits: the comparison's id")
    start_ms: int | None = Field(description="Transcript hits: where the segment starts")
    speaker: str | None = Field(description="Transcript hits: display name when renamed, else the label")


class SearchMeeting(BaseModel):
    meeting: Meeting
    hits: list[SearchHit] = Field(
        description="The first hits: own note, added notes, combined draft, summary, then transcript in"
        " time order. Empty when only the meeting's title, series or tags match"
    )
    hit_count: int = Field(description="All hits in this meeting, shown or not")


class SearchResults(BaseModel):
    terms: list[str] = Field(description="The words searched for, lower case; empty when the query had none")
    meetings: list[SearchMeeting] = Field(description="Newest first")
    total: int = Field(description="Meetings found, on all pages")
    next_offset: int | None = Field(description="Offset of the next page; null on the last one")


# Settings


RetentionDays = Annotated[int, Field(ge=RETENTION_MIN_DAYS, le=RETENTION_MAX_DAYS)]


class SettingsOut(BaseModel):
    default_space: SpaceName
    default_engine: EngineName
    label_speakers_default: bool
    speaker_labels_max_minutes: int
    audio_retention_hours: int
    stop_after_silence_min: int = Field(
        description="Stop a recording when the computer audio of a call has been silent this many"
        " minutes; 0 is off, otherwise 5 to 120"
    )
    remind_to_tell_others: bool = Field(
        description="Ask on the page of a running recording to tell the others about it"
    )
    notice_calls: bool = Field(
        description="Look at which program uses the microphone, to notice a call. Off: nothing is looked at"
    )
    ask_at_meetings: bool = Field(
        description="Ask to record when a meeting in the connected calendar starts and nobody is on a call"
    )
    calls_left_alone: list[str] = Field(
        description="Programs that are never taken for a call, by the names in a call's program"
    )
    archive_after_days: int | None = Field(
        default=None, description="Archive meetings older than this many days; null is off. Always sent"
    )
    delete_after_days: int | None = Field(
        default=None,
        description="Delete meetings older than this many days; null is off. More than archive_after_days"
        " when both are set. Always sent",
    )
    default_language: str
    transcription: Transcription = Field(
        description="Where speech becomes text: on this PC, or at a service that gets the sound of each"
        " meeting after it. Changed with chooseSpeechService"
    )
    live_transcript: bool = Field(
        description="Transcribe a recording while it runs, as far as this PC keeps up"
    )
    openvino_model: str
    openvino_model_revision: str
    openvino_device: str
    ollama_url: str
    ollama_model: str
    mic_device: str
    system_device: str
    export_dir: str = Field(description='Empty uses an "AfterWords" folder in Documents')
    logseq_graph_dir: str = Field(description="Empty turns the Logseq export off")
    obsidian_vault_dir: str = Field(description="An Obsidian vault folder; empty turns that export off")
    logseq_content: LogseqContent = Field(
        description="What a Logseq export holds when it names no parts: the summary's first section,"
        " the whole summary, or every part"
    )


class SettingsPatch(Request):
    default_space: SpaceName | MISSING = MISSING
    default_engine: EngineName | MISSING = MISSING
    label_speakers_default: bool | MISSING = MISSING
    speaker_labels_max_minutes: Annotated[int, Field(ge=1, le=600)] | MISSING = MISSING
    audio_retention_hours: Annotated[int, Field(ge=0, le=24)] | MISSING = MISSING
    stop_after_silence_min: SilenceMinutes | MISSING = MISSING
    remind_to_tell_others: bool | MISSING = MISSING
    notice_calls: bool | MISSING = MISSING
    ask_at_meetings: bool | MISSING = MISSING
    calls_left_alone: ProgramNames | MISSING = MISSING
    archive_after_days: RetentionDays | None | MISSING = Field(
        default=MISSING, description="null turns the archive rule off"
    )
    delete_after_days: RetentionDays | None | MISSING = Field(
        default=MISSING,
        description="null turns the delete rule off. Refused (409) unless more than archive_after_days",
    )
    default_language: LanguageCode | MISSING = MISSING
    live_transcript: bool | MISSING = MISSING
    openvino_model: ModelRef | MISSING = MISSING
    openvino_model_revision: SettingText | MISSING = MISSING
    openvino_device: DeviceName | MISSING = MISSING
    ollama_url: SettingText | MISSING = MISSING
    ollama_model: SettingText | MISSING = MISSING
    mic_device: SettingText | MISSING = MISSING
    system_device: SettingText | MISSING = MISSING
    export_dir: FolderSetting | MISSING = MISSING
    logseq_graph_dir: FolderSetting | MISSING = MISSING
    obsidian_vault_dir: FolderSetting | MISSING = MISSING
    logseq_content: LogseqContent | MISSING = MISSING

    @field_validator("ollama_url")
    @classmethod
    def _loopback(cls, value: str) -> str:
        try:
            check_loopback_url(value)
        except EngineConfigError as exc:
            raise ValueError(str(exc)) from None
        return value


# Retention


class RetentionRun(BaseModel):
    ran_at: datetime
    outcome: RetentionOutcome = Field(
        description="done; skipped_recording: a recording was running, so it waits for the next run;"
        " copy_failed: the safety copy of the database could not be made, so nothing was changed;"
        " skipped_clock: the PC's clock looked wrong, so nothing was changed; skipped_too_many: the"
        " delete rule would take more than half of all meetings, so nothing was deleted (archiving ran);"
        " error: the run failed"
    )
    archived: int
    deleted: int
    reason: str | None = Field(
        description="copy_failed: why, as a short phrase to put after 'because'; error: the error type"
    )
    would_delete: int | None = Field(
        default=None, description="skipped_too_many: how many meetings the delete rule would take"
    )
    meeting_count: int | None = Field(default=None, description="skipped_too_many: of how many meetings")


class RetentionRunRequest(Request):
    allow_deletes: int = Field(
        ge=0, description="The number of meetings the person confirmed may be deleted by this run"
    )


class RetentionStatus(BaseModel):
    archive_after_days: int | None
    delete_after_days: int | None
    last_run: RetentionRun | None = Field(description="The latest run; null before the first")


class RetentionPreview(BaseModel):
    archive_days: int | None
    delete_days: int | None
    archive_count: int | None = Field(
        description="Meetings the archive rule would archive now; null when it is off. Meetings the"
        " delete rule takes are not counted here"
    )
    delete_count: int | None = Field(description="Meetings the delete rule would delete now; null when off")
    problem: str | None = Field(
        description="Why these days cannot be saved, as a sentence; null when they can"
    )


class AudioDevices(BaseModel):
    available: bool
    reason: str | None = Field(description="Why the list is empty, when available is false")
    mic: list[str]
    system: list[str]
    mic_device: str = Field(description="The configured microphone; empty is the default of the system")
    system_device: str


class WordList(Request):
    words: Annotated[list[Word], Field(max_length=2000)]


MeetingDetail.model_rebuild()


class Template(BaseModel):
    id: int
    name: str
    kind: TemplateKind
    prompt: str
    is_default: bool = Field(description="The prompt equals the built-in default")
    has_default: bool = Field(description="Reset to default is possible")
    label: str = Field(description="The name to show; for a summary template, the meeting type's name")
    own: bool = Field(description="A meeting type the person made: it can be renamed and deleted")


TemplatePrompt = Annotated[str, StringConstraints(min_length=1, max_length=MAX_PROMPT_CHARS)]
TypeName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]


class TemplateCreate(Request):
    name: TypeName
    prompt: TemplatePrompt


class TemplatePatch(Request):
    prompt: TemplatePrompt | MISSING = MISSING
    name: TypeName | MISSING = Field(default=MISSING, description="Only for a meeting type the person made")


class ModelOffer(BaseModel):
    model: str = Field(description="The newer model, as the value for the engine's model setting")
    name: str
    current_name: str = Field(description="The name of the model in use")


class EngineStatus(BaseModel):
    name: EngineName
    label: EngineLabel
    is_local: bool = Field(description="True: the text stays on this PC; false: it goes to the destination")
    model: str
    usable: bool = Field(description="Ready to run: set up, key set, and a local server answers")
    reason: str | None = Field(description="Why the engine cannot be used now, in one sentence")
    note: str | None
    hint: str | None = Field(
        None, description="A command that fixes the reason, for those who want it; not part of the sentence"
    )
    # The fields below are always set; they are optional only so older clients' types stay valid.
    display_name: str | None = Field(default=None, description="The engine's name for people")
    destination: str | None = Field(
        default=None, description='Who gets the text: "this PC", or the service and its host name'
    )
    host: str | None = Field(default=None, description="The host the text is sent to, when known")
    uses_key: bool | None = Field(
        default=None, description="The engine takes an API key (PUT /engines/{name}/key)"
    )
    key_set: bool | None = Field(
        default=None, description="A key is stored or in the environment; the key is never returned"
    )
    key_from_env: bool | None = Field(
        default=None, description="claude_api: no key is stored and ANTHROPIC_API_KEY is used instead"
    )
    needs_choice: bool | None = Field(
        default=None,
        description="claude_api: the key in ANTHROPIC_API_KEY writes no summary by itself until the person"
        " chooses an engine (completeSetup, or default_engine in updateSettings)",
    )
    base_url: str | None = Field(default=None, description="openai: the service's base URL, or empty")
    context_tokens: int | None = Field(
        default=None, description="ollama and openai: the model's context window in tokens"
    )
    included: bool | None = Field(
        default=None,
        description="False: the engine cannot be set up here, as it is not in this app or the PC is small",
    )
    offer: ModelOffer | None = Field(
        default=None,
        description="A newer model at the same price per token, for the person to take (model) or refuse"
        " (declined_model); null when there is none, it was refused, or the engine cannot be used",
    )


KeyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_KEY_CHARS)]


class SpeechService(BaseModel):
    """A service that can turn speech into text instead of this PC."""

    name: SpeechServiceName
    display_name: str
    host: str
    usd_per_hour: float = Field(description="About what an hour of sound costs, before tax")
    key_set: bool
    problem: str | None = Field(description="Why the key could not be read; null when it could")
    chosen: bool = Field(description="It gets the sound of every meeting from now on")
    sound_left: bool = Field(
        description="It still has sound or text that the app will delete, also while it works on a meeting"
    )


class SavedSpeechKey(BaseModel):
    service: SpeechService
    checked: bool = Field(description="False when the service could not be asked whether the key is good")


class SpeechKey(Request):
    key: KeyText = Field(description="Write-only: kept in the credential store, never returned")

    @field_validator("key")
    @classmethod
    def _format(cls, value: str) -> str:
        try:
            return check_key_format(value)
        except ValueError as exc:
            raise _plain(str(exc)) from None


class SpeechChoice(Request):
    transcription: Transcription


class Retry(Request):
    on_this_pc: bool = Field(
        False, description="Transcribe this meeting on this PC, also when a service does it for the others"
    )


class EngineKey(Request):
    key: KeyText = Field(description="Write-only: kept in the credential store, never returned")
    base_url: str | MISSING = Field(
        default=MISSING,
        max_length=300,
        description="openai only, and required there: the address the key was given for",
    )

    @field_validator("key")
    @classmethod
    def _format(cls, value: str) -> str:
        try:
            return check_key_format(value)
        except ValueError as exc:
            raise _plain(str(exc)) from None


class EnginePatch(Request):
    """Settings of one engine. Which fields apply depends on the engine; others are refused (422)."""

    model: SettingText | MISSING = MISSING
    base_url: BaseUrl | MISSING = Field(default=MISSING, description="openai only")
    display_name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)] | MISSING = Field(
        default=MISSING, description="openai only"
    )
    context_tokens: ContextTokens | MISSING = Field(default=MISSING, description="openai and ollama")
    declined_model: SettingText | MISSING = Field(
        default=MISSING, description="claude_api only: the offered model that is not to be offered again"
    )


class EngineModel(BaseModel):
    id: str = Field(description="The value for the engine's model setting")
    name: str
    context_tokens: int | None = Field(description="The most the model reads at once, when known")
    recommended: bool = Field(description="The one to suggest; at most one, listed first")


class EngineModels(BaseModel):
    models: list[EngineModel]
    reason: str | None = Field(description="Why the models could not be listed, in one sentence")


class EngineTest(BaseModel):
    ok: bool
    reason: str | None = Field(description="Why the test failed, in one sentence")
    elapsed_ms: int


class SpeechModelStatus(BaseModel):
    present: bool = Field(
        description="The speech model is on this PC, so transcription needs no network. Also true when it"
        " is not checked: a model folder, the openvino extra not installed"
    )
    download_bytes: int | None = Field(
        ge=0,
        description="Bytes the first transcription downloads once from Hugging Face (the whole model; files"
        " already there are skipped); 0 when present, null when the size is not known (a model other than"
        " the default)",
    )
    downloading: bool = Field(
        False, description="POST /speech-model/download is running; a transcription's own download is not"
        " shown here"
    )
    progress: float | None = Field(
        None, ge=0, le=1, description="How far that download is, null until the first bytes are counted"
    )
    error: str | None = Field(None, description="Why the last such download failed, in one sentence")


class SummaryModelStatus(BaseModel):
    """The model that AfterWords runs itself (the engine "local")."""

    present: bool
    size_bytes: int = Field(description="The whole file")
    done_bytes: int = Field(
        ge=0, description="What is on this PC of a download that has not ended, also of one that was stopped"
    )
    phase: Literal["waiting_for_speech_model", "downloading", "waiting_for_connection", "checking"] | None = (
        Field(description="What a running download does now; null when none runs")
    )
    free_bytes: int | None = Field(description="Free on the disk of the model; null when unknown")
    problem: str | None = Field(
        description="Why it can't be downloaded on this PC now, such as too little memory or disk space,"
        " in a sentence"
    )
    error: str | None = Field(description="Why the last download failed, in a sentence")


class SetupStatus(BaseModel):
    setup_done: bool = Field(description="The first-run setup was finished")
    default_engine: EngineName
    any_ready: bool = Field(description="At least one engine is ready")
    engines: list[EngineStatus]
    speech_model: SpeechModelStatus = Field(
        description="Whether the first transcription downloads the speech model"
    )


class SpeechDevice(BaseModel):
    id: str = Field(description="The value for the openvino_device setting")
    name: str
    kind: Literal["cpu", "integrated", "discrete", "other"]


class SpeechDevices(BaseModel):
    devices: list[SpeechDevice] = Field(description="Empty when the PC's devices could not be listed")
    recommended: str = Field(description="A graphics card, else the processor's graphics, else CPU")


class SetupDone(Request):
    default_engine: EngineName = Field(description="The engine new meetings use; it must be ready")


class SpeakersStatus(BaseModel):
    usable: bool = Field(description="Labelling can run now (the models may still be downloaded first)")
    reason: str | None = Field(description="Why labelling cannot run")
    installed: bool = Field(description="The labelling library is installed")
    models_present: bool = Field(description="The model is on this PC, so no network is needed")
    model: str
    note: str | None
    download_bytes: int = Field(
        ge=0,
        description="Bytes the next labelling downloads once from Hugging Face before it starts; 0 when the"
        " model is on this PC",
    )


# Export

ExportPart = Literal["summary", "combined", "notes", "other_notes", "transcript"]
ExportFormat = Literal["markdown", "llm"]
ExportTargetName = Literal["file", "logseq"]
FilePart = Literal["executive", "summary", "combined", "notes", "other_notes", "transcript"]
ExportParts = Annotated[
    list[ExportPart] | None,
    Field(max_length=5, description="Parts to include, in any order; null or missing means all"),
]
FileParts = Annotated[
    list[FilePart] | None,
    Field(
        max_length=6,
        description='Parts to include, in any order; "executive" is the summary cut to its first section.'
        " Null or missing means everything but the transcript",
    ),
]


class ExportText(BaseModel):
    format: ExportFormat
    parts: list[ExportPart] = Field(description="The chosen parts that have content, in document order")
    text: str
    chars: int = Field(description="Length of text in characters, to warn before a long paste")


class ExportRequest(Request):
    parts: ExportParts = None


class FileExportRequest(Request):
    parts: FileParts = None
    folder: FolderSetting | None = Field(
        default=None, description="A folder chosen for this file, instead of the space's folder"
    )


class ExportedFile(BaseModel):
    path: str
    folder: str
    replaced: bool = Field(description="An earlier export of this meeting was updated in place")


class LogseqExport(BaseModel):
    page: str = Field(description="The page name, as linked from the journal")
    path: str
    journal_path: str
    folder: str
    replaced: bool = Field(description="An earlier export of this meeting was updated in place")
    journal_added: bool = Field(description="False when the day's journal linked the page already")


class LogseqDbExport(BaseModel):
    graph: str
    page: str = Field(description="The page title in Logseq")
    action: Literal["create", "replace", "restore"]
    blocks: int
    warning: str | None = Field(description="Set when the open graph changed during the export")


class BatchExportRequest(Request):
    target: ExportTargetName
    space: SpaceName = Field(description="A space's key, or all for every space")
    tag_id: DbId | None = None
    started_from: AwareDatetime | None = Field(
        default=None, alias="from", description="Inclusive, with a UTC offset"
    )
    started_before: AwareDatetime | None = Field(
        default=None, alias="to", description="Exclusive, with a UTC offset"
    )
    parts: ExportParts = None

    @model_validator(mode="after")
    def _some_filter(self) -> "BatchExportRequest":
        if self.tag_id is None and self.started_from is None and self.started_before is None:
            raise ValueError("choose a tag, a date range or both")
        return self


class SpaceExportCount(BaseModel):
    space: SpaceName
    name: str
    count: int


class BatchExportResult(BaseModel):
    target: ExportTargetName
    folder: str
    matched: int = Field(description="Meetings with the tag and in the date range")
    created: int
    replaced: int = Field(description="Earlier exports updated in place")
    skipped: int = Field(description="Still recording or being processed")
    failed: int
    spaces: list[SpaceExportCount] = Field(description="Meetings written, for each space that had any")


class LogseqStatus(BaseModel):
    token_stored: bool | None = Field(description="null when the credential store could not be read")
    token_problem: str | None
    address: str
    address_problem: str | None
    answers: bool = Field(description="Logseq's API server answered, even if it refused the token")
    answer_problem: str | None
    open_graph: str | None = Field(description="The graph open in Logseq now, when it says")
    chosen_graph: str = Field(description="Exports write only while this graph is open; empty: none chosen")
    chosen_problem: str | None
    ready: bool = Field(description="A token is stored, Logseq answers and the chosen graph is open")


class Calendar(BaseModel):
    connected: bool
    host: str | None = Field(
        description="Where the calendar is, such as calendar.google.com; null while that is not known"
    )
    outlook: bool = Field(description="It is read from classic Outlook on this PC, without a link")
    outlook_here: bool = Field(description="This PC has a classic Outlook that can be connected")
    names_left_out: bool = Field(
        description="The invited people are left out, because Outlook would ask the person each time"
    )
    problem: str | None = Field(description="Why it could not be read the last time")
    read_at: str | None = Field(description="When it was last read")
    meetings: list[CalendarMeeting] = Field(
        description="What is on now and in the next seven days, first ones first. Left out: what lasts all"
        " day, what is cancelled and what the person said no to"
    )


class CalendarLink(Request):
    link: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)] = Field(
        description="Write-only: stored in the credential store and never returned"
    )


class LogseqToken(Request):
    token: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)] = Field(
        description="Write-only: stored in the credential store and never returned"
    )

    @field_validator("token")
    @classmethod
    def _format(cls, value: str) -> str:
        try:
            return logseq_api.check_token(value)
        except ValueError as exc:
            raise _plain(str(exc)) from None


class LogseqGraph(Request):
    name: Annotated[str, StringConstraints(max_length=300)] = Field(
        description="The graph's name as Logseq shows it; empty turns the export off"
    )

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        if not value.strip():
            return ""
        try:
            return logseq_api.check_graph_name(value)
        except ValueError as exc:
            raise _plain(str(exc)) from None


class ExportFolders(BaseModel):
    export_dir: str = Field(description="Where Markdown files go: the setting, or the default folder")
    default_export_dir: str = Field(description="Used when the export_dir setting is empty")
    logseq_graph_dir: str
    logseq_ready: bool
    logseq_problem: str | None = Field(description="Why Send to Logseq cannot run now")
    logseq_db_graph: str = Field(description="The chosen Logseq database graph; empty when none is chosen")
    obsidian_vault_dir: str
    obsidian_problem: str | None = Field(description="Why Send to Obsidian cannot run now")


# Backup


BackupPhase = Literal["database", "files", "finishing"]
BackupEveryDays = Literal[0, 1, 7]


class BackupFolderChoice(Request):
    folder: BackupFolder = Field(
        description="A full path; a folder on another drive or a network share is allowed. Empty forgets it"
    )


class BackupScheduleChoice(Request):
    every_days: BackupEveryDays = Field(description="7: weekly; 1: daily; 0: no scheduled backups")


class BackupRunning(BaseModel):
    started_at: str
    phase: BackupPhase = Field(description="database: copying it; files: settings and audio; finishing")
    bytes_done: int
    bytes_total: int
    files_done: int
    files_total: int
    progress: float = Field(ge=0, le=1, description="bytes_done over bytes_total")


class LastBackup(BaseModel):
    created_at: str = Field(description="When the copy was taken (UTC)")
    folder: str = Field(description="The backup's own folder")
    bytes: int
    files: int
    skipped_recording: int = Field(description="Meetings still recording, whose audio was left out")


class BackupFailure(BaseModel):
    at: str
    error: str = Field(description="A plain sentence")


class BackupStatus(BaseModel):
    folder: str = Field(description="The chosen folder; empty when none is chosen")
    folder_problem: str | None = Field(description="Why a backup cannot be written there now")
    running: BackupRunning | None
    last: LastBackup | None = Field(description="The last backup that finished; null when none did")
    last_failure: BackupFailure | None = Field(
        description="The last run that failed, when it came after the last one that finished"
    )
    automatic_folder: str = Field(description="Where the copies made before an upgrade are kept")
    automatic_count: int
    automatic_keep: int = Field(description="How many of those copies are kept")
    retention_count: int = Field(
        default=0,
        description="Copies made in the same folder before the rules for old meetings deleted meetings;"
        " not counted in automatic_count",
    )
    retention_keep: int = Field(default=0, description="How many of those copies are kept")
    every_days: BackupEveryDays = Field(
        default=7, description="Days between scheduled backups to the chosen folder; 0 is off"
    )
    next_due_at: str | None = Field(
        default=None,
        description="When the next scheduled backup is due (UTC); the current time when it is due now."
        " Null when the schedule is off. It is made only while the app runs and no meeting records",
    )
    scheduled_keep: int = Field(
        default=0, description="How many scheduled backups stay in the folder; backups made by hand all stay"
    )
    remind: bool = Field(
        default=False,
        description="There are meetings and no full backup finished in the last 7 days: show a reminder",
    )
    daily_count: int = Field(
        default=0,
        description="Copies of the database made once a day in the same folder; not counted in"
        " automatic_count",
    )
    daily_keep: int = Field(default=0, description="How many of those copies are kept")
    damaged: bool = Field(
        default=False,
        description="The database was found damaged since the service started: offer a restore",
    )


# Restore

RestoreKind = Literal["full", "daily", "upgrade", "retention", "before_test", "set_aside"]


class RestoreItem(BaseModel):
    id: str = Field(description="For startRestore, with the same folder")
    kind: RestoreKind = Field(
        description="full: a backup in the folder; daily, upgrade, retention, before_test: the app's own"
        " copies of the database, made once a day, before an upgrade, before old meetings were deleted or"
        " before the first test version; set_aside: the data from before an earlier restore, which undoes it"
    )
    created_at: str
    bytes: int
    contents: Literal["everything", "database"] = Field(
        description="everything: database, settings and audio; database: settings and audio stay"
    )
    problem: str | None = Field(description="Why it cannot be restored, as a sentence")
    expires_at: str | None = Field(
        description="When the app deletes it by itself: for set_aside, and for before_test once a normal"
        " version is in use again"
    )
    path: str = Field(description="Where it is")


class RestoreRunning(BaseModel):
    phase: Literal["copying", "checking", "ready"] = Field(
        description="ready: everything is checked, and the service puts it in place when it starts again"
    )
    bytes_done: int
    bytes_total: int
    progress: float = Field(ge=0, le=1)


class LastRestore(BaseModel):
    restored_at: str
    kind: RestoreKind | None = Field(description="Null when the app was started without meetings")
    created_at: str | None = Field(description="When the restored backup was made")
    delete_rule_off: bool = Field(description="The rule that deletes old meetings was on and was turned off")
    now_sent_to: str | None = Field(
        default=None,
        description="The service that new summaries go to, when the restored settings name another one than"
        " before and it is not on this PC",
    )
    undo_id: str | None = Field(description="The item that undoes it, while that is still kept")


class RestoreFailure(BaseModel):
    at: str
    error: str = Field(description="A plain sentence")


class RestoreStatus(BaseModel):
    reason: Literal["damaged", "missing", "newer"] | None = Field(
        description="Why the database could not be opened, newer when a newer version of the app changed it;"
        " null in a service that works"
    )
    folder: str = Field(description="The folder that was looked in for full backups; empty for none")
    folder_problem: str | None
    items: list[RestoreItem] = Field(description="Newest first; empty while a restore runs")
    running: RestoreRunning | None
    last: LastRestore | None
    last_failure: RestoreFailure | None = Field(
        description="The last restore that failed, when it came after the last one that finished"
    )


class StartRestore(Request):
    id: str = Field(min_length=1, max_length=300)
    folder: BackupFolder = Field(default="", description="As given to getRestore")


# Action items

TaskText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=action_items.MAX_TASK_CHARS)
]
ItemField = Annotated[str, StringConstraints(strip_whitespace=True, max_length=action_items.MAX_FIELD_CHARS)]


def _blank_is_none(value: str | None) -> str | None:
    return value or None


OptionalItemField = Annotated[ItemField | None, AfterValidator(_blank_is_none)]


class ActionItem(BaseModel):
    id: int
    meeting_id: int
    meeting_title: str
    meeting_started_at: datetime
    meeting_space: SpaceName
    meeting_language: str | None = Field(description="A code such as no; null while it is not known")
    position: int = Field(description="Order within the meeting: the summary's order, then the rest")
    task: str
    owner: str | None = Field(
        description="As written, with a speaker's name in place of its label; null when not stated"
    )
    owners: list[str] = Field(description="Everyone in owner, each alone: \"Kari og Ola\" is two")
    owner_is_participant: bool = Field(
        default=False, description="The owners are named among the meeting's participants. Always sent"
    )
    due_text: str | None = Field(description="The deadline as written; null when not stated")
    due_date: date | None = Field(
        description="The day due_text names, when that is clear; null for text such as \"soon\" or 3/4"
    )
    due_approximate: bool = Field(
        description="due_date was worked out from the meeting's day (\"Friday\", \"next week\"), or is not"
        " all that due_text says (\"10 January at 12\")"
    )
    done: bool
    done_at: datetime | None
    source: ActionItemSource = Field(description="summary: taken from a summary; manual: added by hand")
    summary_id: int | None = Field(description="The summary version the item was last found in")
    edited: bool = Field(description="Task, owner or due changed by hand; a new summary leaves it alone")
    in_summary: bool = Field(
        description="The latest summary has the item; false for items added by hand, and for done or"
        " edited items that a newer summary no longer has"
    )
    created_at: datetime
    updated_at: datetime


class KnownPerson(BaseModel):
    name: str = Field(
        description="As named among the participants; the user is \"me\" until they have a name"
    )
    is_me: bool
    meeting_ids: list[int] = Field(description="The meetings they were in, latest first")
    last_meeting_title: str
    last_meeting_started_at: datetime


class ActionItemCreate(Request):
    task: TaskText
    owner: OptionalItemField = None
    due_text: OptionalItemField = Field(default=None, description="The deadline in words or as a date")


class ActionItemPatch(Request):
    task: TaskText | MISSING = MISSING
    owner: OptionalItemField | MISSING = Field(default=MISSING, description="Empty or null clears it")
    due_text: OptionalItemField | MISSING = Field(default=MISSING, description="Empty or null clears it")
    done: bool | MISSING = MISSING


# Decision log

SeriesName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
DecisionText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=decision_text.MAX_TEXT_CHARS)
]
DecisionPerson = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=decision_text.MAX_PERSON_CHARS)
]
DecisionKind = Literal["agreed", "changed", "dropped"]
CandidateKey = Annotated[str, StringConstraints(min_length=1, max_length=decision_text.MAX_TEXT_CHARS)]


SeriesKind = Literal["other", "standup"]
StandupPart = Literal["done", "next", "blocker"]


class Series(BaseModel):
    id: DbId
    name: str
    meetings: int
    decisions: int
    kind: SeriesKind = Field(
        description="standup: its meetings list each person's updates for the standup log"
    )
    type_id: DbId | None = Field(description="The meeting type of its meetings; null is the general one")


class SeriesBody(Request):
    name: SeriesName


class SeriesCreate(SeriesBody):
    type_id: DbId | None = Field(default=None, description="The meeting type; null is the general one")


class SeriesTypeBody(Request):
    type_id: DbId


class StandupUpdate(Request):
    person: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    part: StandupPart
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class MeetingStandup(BaseModel):
    found: list[StandupUpdate] = Field(description="What the engine found when the summary was written")
    logged: list[StandupUpdate] = Field(description="What this meeting added to the standup log")


class StandupLogBody(Request):
    updates: list[StandupUpdate] = Field(max_length=200, description="Replaces what the meeting logged")


class StandupEntry(BaseModel):
    id: DbId
    meeting_id: DbId
    meeting_title: str
    title_language: str | None = Field(description="A code such as no; null while it is not known")
    meeting_language: str | None = Field(
        description="The language of the updates; null while it is not known"
    )
    said_on: date
    person: str
    part: StandupPart
    text: str
    also_on: list[date] = Field(
        description="Earlier days in the series when this person said something like it"
    )


class StandupSeriesLog(BaseModel):
    series_id: DbId
    name: str
    meetings: int
    entries: list[StandupEntry] = Field(description="Newest first")


class MeetingSeries(Request):
    series_id: DbId | None = Field(description="null takes the meeting out of its series")


class DecisionVersion(BaseModel):
    id: DbId
    decision_id: DbId
    meeting_id: DbId | None = Field(description="null once that meeting is deleted")
    kind: DecisionKind
    text: str
    person: str | None
    decided_on: date
    number: int = Field(description="Of its decision")
    series_id: DbId = Field(description="Of its decision; another than the meeting's after a move")
    meeting_title: str | None = Field(default=None, description="null without a meeting")
    meeting_language: str | None = Field(
        default=None, description="null without a meeting, or while it is not known"
    )


class Decision(BaseModel):
    id: DbId
    series_id: DbId
    number: int = Field(description="Counted per series, shown as D-14")
    title: str
    status: DecisionKind = Field(description="The kind of its newest version")
    versions: list[DecisionVersion] = Field(description="Newest first")


class DecisionSuggestion(BaseModel):
    decision_id: DbId
    kind: Literal["same", "changed", "dropped"]


class FoundDecision(BaseModel):
    key: str = Field(description="Names the line when recording it or setting it aside")
    text: str
    suggestion: DecisionSuggestion | None = Field(
        description="The standing decision this line most likely repeats or changes, by shared words"
    )
    outcome: Literal["recorded", "same", "ignored"] | None = Field(description="null until the person says")
    unchecked: bool = Field(
        description="A waiting line that the engine has not compared with every earlier decision, without a"
        " suggestion and not surely new"
    )


class MeetingDecisions(BaseModel):
    series_id: DbId | None
    found: list[FoundDecision] = Field(description="Lines under a Decisions heading in the summary")
    recorded: list[DecisionVersion] = Field(description="What this meeting added to the log")


class RecordDecision(Request):
    kind: DecisionKind
    text: DecisionText
    person: DecisionPerson | None = None
    decision_id: DbId | None = Field(default=None, description="null makes a new decision (kind agreed)")
    candidate_key: CandidateKey | None = Field(default=None, description="The found line this came from")


class RecordDecisionByHand(Request):
    kind: DecisionKind
    text: DecisionText
    person: DecisionPerson | None = None
    decision_id: DbId | None = Field(default=None, description="null makes a new decision (kind agreed)")
    decided_on: date | None = Field(default=None, description="null is today")


class PendingDecisions(BaseModel):
    meeting_id: DbId
    title: str
    language: str | None = Field(description="A code such as no; null while it is not known")
    started_at: datetime
    series_id: DbId | None
    count: int = Field(description="Found decisions nobody has said anything about yet")


class EarlierMeeting(BaseModel):
    meeting_id: DbId
    title: str
    started_at: datetime
    to_decide: int = Field(
        description="Found decisions nobody has said anything about yet; counted for the newest 30 meetings"
    )


class SetAsideDecision(Request):
    key: CandidateKey
    outcome: Literal["same", "ignored"] | None = Field(description="null asks about the line again")


class DecisionVersionPatch(Request):
    kind: DecisionKind | None = None
    text: DecisionText | None = None


class DecisionLogExport(Request):
    format: Literal["markdown", "word"] = "markdown"
    show_people: bool = Field(default=False, description="Name who decided, where that was written down")
    folder: FolderSetting | None = Field(
        default=None, description="A folder chosen for this file, instead of the export folder"
    )


class DecisionLogExported(BaseModel):
    path: str


class DecisionLogText(BaseModel):
    text: str
