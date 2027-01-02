import { useSettings } from '../api/queries'
import { APP_NAME } from './appName'
import { soundTo, type SoundTo } from './speechService'

/** Makes no privacy claim: with a cloud engine the transcript leaves the PC for the summary. Says it when the sound does. */
export function recordingNotice(service: SoundTo | null): string {
  const sound = service ? ` The sound is turned into text by ${service.name}, a service on the internet.` : ''
  return `I'd like to record this meeting with ${APP_NAME} so I can write notes afterwards.${sound} Let me know if you'd rather I didn't record.`
}

export const NOTICE_COPIED = 'Recording notice copied'

/** Until the settings are there nothing is copied: the notice could leave out where the sound goes. */
export function useRecordingNotice(): { notice: string | undefined; service: SoundTo | null; copy: () => Promise<void> } {
  const settings = useSettings().data
  const service = soundTo(settings)
  const notice = settings && recordingNotice(service)
  return {
    notice,
    service,
    copy: () => (notice ? navigator.clipboard.writeText(notice) : Promise.reject(new Error('the settings are not loaded'))),
  }
}
