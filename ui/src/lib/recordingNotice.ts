import { APP_NAME } from './appName'

// Makes no privacy claim: with a cloud engine the transcript leaves the PC for the summary.
export const RECORDING_NOTICE = `I'd like to record this meeting with ${APP_NAME} so I can write notes afterwards. Let me know if you'd rather I didn't record.`

export const NOTICE_COPIED = 'Recording notice copied'

export const copyRecordingNotice = () => navigator.clipboard.writeText(RECORDING_NOTICE)
