import { Fragment, useEffect, useMemo, useRef, useState } from 'react'
import { useMeeting, useSettings, useTranscript } from '../../api/queries'
import type { Job, Meeting, Sleep, StateSnapshot } from '../../api/types'
import { Icon } from '../../components/Icon'
import { ErrorState, Loading } from '../../components/States'
import { cx } from '../../lib/cx'
import { formatTimestamp } from '../../lib/format'
import { markWords, type Phrase } from '../../lib/search'
import { sleptHere } from '../../lib/sleeps'
import { soundTo } from '../../lib/speechService'
import { meetingState } from '../../lib/status'
import { isAfter, liveNote, paragraphs, withNewest, type Line } from '../../lib/transcript'
import styles from './TranscriptDrawer.module.css'
import { TRANSCRIPT_TOGGLE_ID } from './transcriptToggle'

const NO_SLEEPS: readonly Sleep[] = []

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
        sleeps={detail.data?.sleeps ?? NO_SLEEPS}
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
  sleeps,
  recording,
  focusLine,
  searchPhrases,
  liveJob,
  snapshot,
  onClose,
}: Omit<Props, 'meetingId' | 'overlay' | 'leaving'> & { meeting: Meeting; sleeps: readonly Sleep[]; recording: boolean }) {
  const transcript = useTranscript(meeting.id, true)
  const state = meetingState(meeting, liveJob)
  const job = liveJob ?? meeting.job
  // Lines from while recording are there before the transcribe step has done the rest.
  const unfinished = job?.kind === 'process' && job.step === 'transcribe' && job.state !== 'done'
  // One after the last line has its place once the rest is written.
  const placed = unfinished ? sleeps.filter((s) => transcript.data?.segments.some((line) => isAfter(line, s.at_ms))) : sleeps
  const rewriting = job?.step === 'transcribe' && (state.kind === 'queued' || state.kind === 'processing') ? state.again : null

  return (
    <>
      <div className={styles.header}>
        <h2 className={styles.title}>Transcript</h2>
        <button type="button" data-close className={cx(styles.close, 'press')} aria-label="Close the transcript" onClick={onClose}>
          <Icon name="close" size={15} />
        </button>
      </div>
      {/* In the tab order, so the keyboard can scroll it: there is nothing else in it to stop at. */}
      <div className={styles.scroll} tabIndex={0} role="region" aria-label="What was said">
        {recording ? (
          <LiveLines
            snapshot={snapshot}
            segments={transcript.data?.segments ?? []}
            sleeps={sleeps}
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
            <Lines segments={transcript.data.segments} sleeps={placed} language={meeting.language} focusLine={focusLine} searchPhrases={searchPhrases} />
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
  sleeps,
  language,
  revision,
  searchPhrases,
}: Pick<Props, 'snapshot' | 'searchPhrases'> & { segments: readonly Line[]; sleeps: readonly Sleep[]; language: string | null; revision: number }) {
  // A new line comes with the snapshot that no longer has its words as the newest, but is fetched after
  // it. Until it is here the words stay, or they would be gone for a moment.
  const [newest, setNewest] = useState(snapshot?.recording.live_newest)
  if (snapshot && revision >= snapshot.revision && newest !== snapshot.recording.live_newest) {
    setNewest(snapshot.recording.live_newest)
  }
  const service = soundTo(useSettings().data)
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
      <p className={styles.note}>{liveNote(snapshot?.recording, service)}</p>
      {lines.length > 0 && <Lines segments={lines} sleeps={sleeps} language={language} focusLine={null} searchPhrases={searchPhrases} />}
      <div ref={end} />
    </>
  )
}

function Lines({
  segments,
  sleeps,
  language,
  focusLine,
  searchPhrases,
}: {
  segments: readonly Line[]
  sleeps: readonly Sleep[]
  language: string | null
  focusLine: number | null
  searchPhrases: readonly Phrase[]
}) {
  const focusRef = useRef<HTMLSpanElement>(null)
  const hasFocus = segments.some((s) => s.id === focusLine)
  const groups = useMemo(
    () =>
      paragraphs(
        segments,
        sleeps.map((s) => s.at_ms),
      ),
    [segments, sleeps],
  )
  const gapsBefore = useMemo(() => {
    const places = new Map<number, Sleep[]>()
    for (const sleep of sleeps) {
      const next = groups.findIndex(({ lines: [first] }) => first != null && isAfter(first, sleep.at_ms))
      const place = next < 0 ? groups.length : next
      places.set(place, [...(places.get(place) ?? []), sleep])
    }
    return places
  }, [groups, sleeps])
  const gaps = (place: number) =>
    gapsBefore.get(place)?.map((sleep) => (
      <li key={sleep.started_at} className={styles.gap}>
        {sleptHere(sleep)}
      </li>
    ))

  // Again for each new line: a comparison's chips open lines of the same meeting one after another.
  useEffect(() => {
    if (hasFocus && focusRef.current) scrollToMiddle(focusRef.current)
  }, [hasFocus, focusLine])

  return (
    <ol className={styles.lines}>
      {groups.map((group, i) => {
        const sameSpeaker = groups[i - 1]?.speaker === group.speaker && !gapsBefore.has(i)
        const focused = group.lines.some((l) => l.id === focusLine)
        return (
          <Fragment key={group.lines[0]?.id}>
            {gaps(i)}
            <li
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
          </Fragment>
        )
      })}
      {gaps(groups.length)}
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
