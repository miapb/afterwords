import { ENGINES_SECTION_ID } from '../../app/openSettings'

// The sections in the order of the page, under the names of their headings.
export const SETTINGS_GROUPS: { title: string; items: { id: string; label: string }[] }[] = [
  {
    title: 'Summaries',
    items: [
      { id: ENGINES_SECTION_ID, label: 'Engines' },
      { id: 'types', label: 'Meeting types' },
      { id: 'templates', label: 'Templates' },
      { id: 'usage', label: 'Usage and cost' },
    ],
  },
  {
    title: 'Sound and speech',
    items: [
      { id: 'recording', label: 'Recording' },
      { id: 'calendar', label: 'Calendar' },
      { id: 'transcription', label: 'Transcription' },
      { id: 'speakers', label: 'Speaker labels' },
      { id: 'words', label: 'Word list' },
    ],
  },
  {
    title: 'Organising',
    items: [
      { id: 'tags', label: 'Tags' },
      { id: 'series', label: 'Series' },
    ],
  },
  {
    title: 'Storage',
    items: [
      { id: 'retention', label: 'Audio retention' },
      { id: 'old-meetings', label: 'Old meetings' },
      { id: 'backup', label: 'Backup' },
    ],
  },
  { title: 'Sharing', items: [{ id: 'export', label: 'Export' }] },
  {
    title: 'App',
    items: [
      { id: 'appearance', label: 'Appearance' },
      { id: 'updates', label: 'Updates' },
    ],
  },
]

/** Speaker labels, exports to a folder and backups are not on the phone yet; the phone's store updates the app. */
export const NOT_ON_PHONE = ['speakers', 'backup', 'export', 'updates']

export const SETTINGS_SECTION_IDS = SETTINGS_GROUPS.flatMap((group) => group.items.map((item) => item.id))
