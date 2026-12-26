import type { MeetingDetail, SpeakersStatus } from '../api/types'

/** The size of the speaker model in MB, or null when it is on this PC already. */
export function speakerDownloadMb(status: SpeakersStatus | undefined): number | null {
  return status?.download_bytes ? Math.max(1, Math.round(status.download_bytes / 1_000_000)) : null
}

/** Said only before the first labelling, to someone who may have skipped the setup. */
export function speakerDownloadNote(status: SpeakersStatus | undefined): string | null {
  const mb = speakerDownloadMb(status)
  return mb === null ? null : `The first time, a speaker model of about ${mb} MB is downloaded once from Hugging Face. The audio stays on this PC.`
}

type Speaker = MeetingDetail['speakers'][number]

const byName = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' })
export const nameOf = (s: Speaker) => s.display_name ?? s.label
// The lines of a removed speaker go to "others", so that one and the user's own stay.
export const isRemovable = (s: Speaker) => !s.is_me && s.label !== 'others'
/** Someone beside the user's microphone, whom labelling could have taken for the user. */
export const canBeOwn = (s: Speaker) => s.on_mic && !s.is_me && s.label !== 'others'
/** A detected voice nobody has named yet. */
export const needsName = (s: Speaker) => !s.display_name && !s.is_me && !s.added && s.label !== 'others'

/** The user first, then by name with Speaker 2 before Speaker 10. */
export const speakersInOrder = (speakers: readonly Speaker[]) =>
  [...speakers].sort((a, b) => Number(b.is_me) - Number(a.is_me) || byName.compare(nameOf(a), nameOf(b)))
