import type { Job, Settings } from '../api/types'

/** A service that gets the sound of meetings and turns it into text. */
export interface SoundTo {
  name: string
  host: string
}

const SERVICES: Record<Exclude<Settings['transcription'], 'this_pc'>, SoundTo> = {
  soniox: { name: 'Soniox', host: 'api.soniox.com' },
}

/** Where the sound of every meeting goes; null while it stays on this PC. */
export function soundTo(settings: Settings | undefined): SoundTo | null {
  // An older service has no such setting.
  const chosen = settings?.transcription
  return chosen === undefined || chosen === 'this_pc' ? null : SERVICES[chosen]
}

/** Where a job that waits or runs sends the sound; null when it does not. */
export function jobSoundTo(job: Job | null | undefined, service: SoundTo | null): SoundTo | null {
  const goes = job?.step === 'transcribe' && (job.state === 'queued' || job.state === 'running')
  return goes && !job.on_this_pc ? service : null
}
