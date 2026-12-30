import names from '../../../../service/section-names.json'
import { missingSections } from './missingSections'

const ACTION_ITEMS = 'There is no section called Action items here, so that tab stays empty for meetings of this type.'
const DECISIONS = 'There is no section called Decisions here, so that tab stays empty for meetings of this type.'
const BOTH = 'There is no section called Decisions or Action items here, so those tabs stay empty for meetings of this type.'

/** How a name can stand in the instructions. */
const written = (name: string) => [
  `Write these parts:\n## ${name}\nOne line each.`,
  `Write these parts:\n1. **${name[0]?.toUpperCase()}${name.slice(1)}** (one line each)`,
  `Parts: Summary, ${name} and Questions.`,
  `- ${name}: who, what and when`,
  `Write a summary and "${name}".`,
]

describe('the warning about a missing section', () => {
  // The names come from the service (`meetingnotes section-names`), and a test there keeps the file up to date.
  it.each(names.action_items)('is not shown for action items under "%s"', (name) => {
    for (const text of written(name)) expect(missingSections(`${text}\nDecisions.`), text).toBeNull()
  })

  it.each(names.decisions)('is not shown for decisions under "%s"', (name) => {
    for (const text of written(name)) expect(missingSections(`${text}\nAction items.`), text).toBeNull()
  })

  it.each([
    'Points to complete',
    'What needs to be done',
    'Oppgaver vi må gjøre',
    'Hva som skal gjøres',
    'Vad vi måste göra',
    'Ting, der skal gøres',
    'Was noch zu erledigen ist',
    'Ce qui reste à faire',
    'Wat we nog moeten doen',
    'Tasks & owners',
    'Follow\u2011up',
  ])('is not shown for action items in other words: "%s"', (name) => {
    expect(missingSections(`## Decisions\n## ${name}`)).toBeNull()
  })

  it.each([
    'List the next steps with an owner for each, and the decisions.',
    'Décisions, actions',
    'Besluiten en taken',
    'Beslutningene og alle oppgavene som ble nevnt',
  ])('knows them in a sentence: "%s"', (text) => {
    expect(missingSections(text)).toBeNull()
  })

  it.each([
    ['The decisions that were taken, and what actions they lead to.', ACTION_ITEMS],
    ['Jouw taak is de besluiten te noteren.', ACTION_ITEMS],
    ['To do this well, read it all first. Decisions only.', ACTION_ITEMS],
    ['Un titre suivi des décisions', ACTION_ITEMS],
    ['## Next steps', DECISIONS],
    ['Write a short summary, and then the topics.', BOTH],
    ['Skriv et kort sammendrag og så temaene.', BOTH],
  ])('is shown for "%s"', (text, warning) => {
    expect(missingSections(text)).toBe(warning)
  })
})
