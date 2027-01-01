import { expect, it } from 'vitest'

const sheets = import.meta.glob<string>('/src/**/*.module.css', { query: '?raw', import: 'default', eager: true })

/**
 * Red is for what failed, or can lose something now. A reminder or a tip gets a quiet box.
 * Add a place here only when that holds for it.
 */
const RED_BOXES = [
  'features/meeting/MeetingPane.module.css .failed',
  'features/recording/RecordingPill.module.css .error',
  'features/recording/RecordingPill.module.css .hint',
  'features/settings/BackupReminder.module.css .failed',
  'features/settings/SettingsPage.module.css .warning',
  // A blocker in the standup log: a kind of its own, with the word on it.
  "features/standups/Standups.module.css .part[data-part='blocker']",
  'phone/PhoneStart.module.css .notice',
]

it('has red boxes only for what failed or can be lost, with the text colour that can be read on them', () => {
  const red = Object.entries(sheets).flatMap(([file, css]) =>
    [...css.matchAll(/([^{}/]+)\{([^{}]*background(?:-color)?: var\(--warm-tint\)[^{}]*)\}/g)].map(([, selector = '', rule = '']) => ({
      place: `${file.replace('/src/', '')} ${selector.trim()}`,
      readable: rule.includes('color: var(--warm-text)'),
    })),
  )
  expect(red.map(({ place }) => place).sort()).toEqual(RED_BOXES)
  expect(red.filter(({ readable }) => !readable)).toEqual([])
})
