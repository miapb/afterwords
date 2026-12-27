import { Fragment, useEffect, useMemo, useRef, useState } from 'react'
import { errorText } from '../../api/errors'
import { useMeeting, useRemoveSpeaker, useTranscript } from '../../api/queries'
import type { Job, Meeting, Speaker, StateSnapshot } from '../../api/types'
import { Button } from '../../components/Button'
import { Dialog } from '../../components/Dialog'
import { Icon } from '../../components/Icon'
import { ErrorState, Loading } from '../../components/States'
import { cx } from '../../lib/cx'
import { formatTimestamp } from '../../lib/format'
import { markWords, type Phrase } from '../../lib/search'
import { meetingState } from '../../lib/status'
import { liveNote, paragraphs, withNewest, type Line } from '../../lib/transcript'
import { PeopleList } from './People'
import { SpeakerLabels } from './SpeakerLabels'
import styles from './TranscriptDrawer.module.css'
import { TRANSCRIPT_TOGGLE_ID } from './transcriptToggle'

interface Props {
  meetingId: number
  /** The segment a search hit points at: scrolled to and marked. */
  focusLine: number | null
  searchPhrases: readonly Phrase[]
  liveJob: Job | undefined
  /** The latest state of the service: how the transcript of a running recording comes along. */
  snapshot: StateSnapshot | undefined
  /** Lies over the page (narrow window) instead of beside it. */
  overlay: boolean
  /** Closed, and on its way out: seen, but no longer there to use. */
  leaving: boolean
  onClose: () => void
}

export function TranscriptDrawer({
  meetingId,
  focusLine,
  searchPhrases,
  liveJob,
  snapshot,
  overlay,
  leaving,
  onClose,
}: Props) {
  const detail = useMeeting(meetingId)
  const ref = useRef<HTMLElement>(null)
  const onCloseRef = useRef(onClose)
  useEffect(() => {
    onCloseRef.current = onClose
  })
  const meeting = detail.data?.meeting
  const ready = meeting != null

  // Over the page it takes focus when it opens, and a click on the page closes it.
  useEffect(() => {
    if (!overlay || !ready || leaving) return
    ref.current?.querySelector<HTMLElement>('[data-close]')?.focus()
    const onDown = (event: PointerEvent) => {
      if (!(event.target instanceof Node) || ref.current?.contains(event.target)) return
      if (document.getElementById(TRANSCRIPT_TOGGLE_ID)?.contains(event.target)) return
      onCloseRef.current()
    }
    document.addEventListener('pointerdown', onDown)
    return () => document.removeEventListener('pointerdown', onDown)
  }, [overlay, ready, leaving])

  if (!meeting) return null
  const recording = meeting.status === 'recording'
  const close = () => {
    onClose()
    document.getElementById(TRANSCRIPT_TOGGLE_ID)?.focus()
  }
  return (
    <aside
      ref={ref}
      className={cx(styles.drawer, leaving && styles.leaving)}
      aria-label="Transcript"
      aria-hidden={leaving || undefined}
      inert={leaving}
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || event.defaultPrevented || !overlay) return
        event.preventDefault()
        close()
      }}
    >
      <Content
        meeting={meeting}
        recording={recording}
        focusLine={focusLine}
        searchPhrases={searchPhrases}
        liveJob={liveJob}
        snapshot={snapshot}
        onClose={close}
      />
    </aside>
  )
}

function Content({
  meeting,
  recording,
  focusLine,
  searchPhrases,
  liveJob,
  snapshot,
  onClose,
}: Omit<Props, 'meetingId' | 'overlay' | 'leaving'> & { meeting: Meeting; recording: boolean }) {
  const transcript = useTranscript(meeting.id, true)
  const state = meetingState(meeting, liveJob)
  const speakers = transcript.data?.speakers ?? []
  const job = liveJob ?? meeting.job
  // Lines from while recording are there before the transcribe step has done the rest.
  const unfinished = job?.kind === 'process' && job.step === 'transcribe' && job.state !== 'done'
  const rewriting = job?.step === 'transcribe' && (state.kind === 'queued' || state.kind === 'processing') ? state.again : null

  return (
    <>
      <div className={styles.header}>
        <h2 className={styles.title}>Transcript</h2>
        {speakers.length > 0 && (
          <span className={cx(styles.count, 'num')}>
            {speakers.length} {speakers.length === 1 ? 'participant' : 'participants'}
          </span>
        )}
        <button type="button" data-close className={cx(styles.close, 'press')} aria-label="Close the transcript" onClick={onClose}>
          <Icon name="close" size={15} />
        </button>
      </div>
      <div className={styles.scroll}>
        <div className={styles.speakers}>
          {speakers.length > 0 && (
            <>
              <h3 className={styles.speakersTitle}>Participants</h3>
              <PeopleList meetingId={meeting.id} speakers={speakers} />
            </>
          )}
          <SpeakerLabels meeting={meeting} state={state} />
        </div>
        {recording ? (
          <LiveLines
            snapshot={snapshot}
            segments={transcript.data?.segments ?? []}
            language={meeting.language}
            revision={transcript.data?.revision ?? 0}
            searchPhrases={searchPhrases}
          />
        ) : transcript.isPending ? (
          <Loading label="Loading the transcript" />
        ) : transcript.isError ? (
          <ErrorState error={transcript.error} onRetry={() => void transcript.refetch()} />
        ) : transcript.data.segments.length === 0 ? (
          <p className={styles.note}>
            {state.kind === 'failed' && state.again == null && meeting.job?.step === 'transcribe'
              ? 'This recording has not been transcribed.'
              : meeting.status === 'done' || meeting.status === 'failed' || state.kind === 'comparing'
                ? 'No speech was found in this recording.'
                : 'The transcript appears here when transcription is done.'}
          </p>
        ) : (
          <>
            {unfinished && <p className={styles.note}>The rest of the recording is still to be transcribed.</p>}
            {rewriting && <p className={styles.note}>This transcript stays until the one in {rewriting} is ready.</p>}
            <Lines segments={transcript.data.segments} language={meeting.language} focusLine={focusLine} searchPhrases={searchPhrases} />
          </>
        )}
      </div>
    </>
  )
}

/** The transcript of a running recording. It follows the newest words unless the person scrolled up. */
function LiveLines({
  snapshot,
  segments,
  language,
  revision,
  searchPhrases,
}: Pick<Props, 'snapshot' | 'searchPhrases'> & { segments: readonly Line[]; language: string | null; revision: number }) {
  // A new line comes with the snapshot that no longer has its words as the newest, but is fetched after
  // it. Until it is here the words stay, or they would be gone for a moment.
  const [newest, setNewest] = useState(snapshot?.recording.live_newest)
  if (snapshot && revision >= snapshot.revision && newest !== snapshot.recording.live_newest) {
    setNewest(snapshot.recording.live_newest)
  }
  const lines = useMemo(() => withNewest(segments, newest ?? []), [segments, newest])
  const end = useRef<HTMLDivElement>(null)
  const following = useRef(true)
  useEffect(() => {
    const pane = end.current ? scrollPane(end.current) : null
    if (!pane) return
    const onScroll = () => {
      following.current = pane.scrollHeight - pane.scrollTop - pane.clientHeight < 40
    }
    pane.addEventListener('scroll', onScroll)
    return () => pane.removeEventListener('scroll', onScroll)
  }, [])
  useEffect(() => {
    const pane = end.current ? scrollPane(end.current) : null
    if (pane && following.current) pane.scrollTop = pane.scrollHeight
  }, [lines])
  return (
    <>
      <p className={styles.note}>{liveNote(snapshot?.recording)}</p>
      {lines.length > 0 && <Lines segments={lines} language={language} focusLine={null} searchPhrases={searchPhrases} />}
      <div ref={end} />
    </>
  )
}

function Lines({
  segments,
  language,
  focusLine,
  searchPhrases,
}: {
  segments: readonly Line[]
  language: string | null
  focusLine: number | null
  searchPhrases: readonly Phrase[]
}) {
  const focusRef = useRef<HTMLSpanElement>(null)
  const hasFocus = segments.some((s) => s.id === focusLine)
  const groups = useMemo(() => paragraphs(segments), [segments])

  // Again for each new line: a comparison's chips open lines of the same meeting one after another.
  useEffect(() => {
    if (hasFocus && focusRef.current) scrollToMiddle(focusRef.current)
  }, [hasFocus, focusLine])

  return (
    <ol className={styles.lines}>
      {groups.map((group, i) => {
        const sameSpeaker = groups[i - 1]?.speaker === group.speaker
        const focused = group.lines.some((l) => l.id === focusLine)
        return (
          <li
            key={group.lines[0]?.id}
            className={cx(styles.line, focused && styles.focused)}
            aria-current={focused ? 'true' : undefined}
          >
            <div className={styles.lineHead}>
              {sameSpeaker ? (
                <span className="visually-hidden">{group.speaker ?? 'Unknown'}</span>
              ) : (
                <span className={styles.speaker}>{group.speaker ?? 'Unknown'}</span>
              )}
              <span className={cx(styles.time, 'num')}>{formatTimestamp(group.start_ms)}</span>
            </div>
            <div lang={language ?? undefined} className={styles.text}>
              {group.lines.map((line, j) => (
                <Fragment key={line.id}>
                  {j > 0 && ' '}
                  <span
                    ref={line.id === focusLine ? focusRef : undefined}
                    data-segment={line.id}
                    className={
                      line.newest ? styles.newest : line.id === focusLine && group.lines.length > 1 ? styles.cited : undefined
                    }
                  >
                    {searchPhrases.length > 0
                      ? markWords(line.text, searchPhrases).map((part, k) =>
                          part.match ? <mark key={k}>{part.text}</mark> : <span key={k}>{part.text}</span>,
                        )
                      : line.text}
                  </span>
                </Fragment>
              ))}
            </div>
          </li>
        )
      })}
    </ol>
  )
}

function scrollPane(inside: HTMLElement): HTMLElement | null {
  let pane = inside.parentElement
  while (pane && !/(auto|scroll)/.test(getComputedStyle(pane).overflowY)) pane = pane.parentElement
  return pane
}

/** Scrolls only the drawer; scrollIntoView would move the whole window too. */
function scrollToMiddle(line: HTMLElement) {
  const pane = scrollPane(line)
  if (!pane) return
  const offset = line.getBoundingClientRect().top - pane.getBoundingClientRect().top
  pane.scrollTop += offset - (pane.clientHeight - line.offsetHeight) / 2
}

/** Asks first: the lines of a removed speaker go back to "others". */
export function RemoveSpeakerDialog({ meetingId, speaker, onClose }: { meetingId: number; speaker: Speaker; onClose: () => void }) {
  const remove = useRemoveSpeaker(meetingId)
  return (
    <Dialog
      open
      title={`Remove “${speaker.display_name ?? speaker.label}”?`}
      onClose={onClose}
      actions={
        <>
          <Button variant="ghost" onClick={onClose} autoFocus>
            Cancel
          </Button>
          <Button variant="danger" disabled={remove.isPending} onClick={() => remove.mutate(speaker.label, { onSuccess: onClose })}>
            {remove.isPending ? 'Removing…' : 'Remove'}
          </Button>
        </>
      }
    >
      <p>Their lines go back to “others”. The summary stays as it is.</p>
      {remove.error && (
        <p className={styles.error} role="alert">
          {errorText(remove.error)}
        </p>
      )}
    </Dialog>
  )
}
