import names from '../../../../service/section-names.json'
import { missingSections } from './missingSections'

const ACTION_ITEMS = 'There is no section called Action items here, so that tab stays empty for meetings of this type.'
const DECISIONS = 'There is no section called Decisions here, so that tab stays empty for meetings of this type.'
const BOTH = 'There is no section called Decisions or Action items here, so those tabs stay empty for meetings of this type.'

/** What all the built-in types start with, in prompts.py. */
const INTRO = `You are writing notes for a meeting from its transcript. Someone who was not there should know after
the first lines what came out of it, and someone who was there should find their tasks.
Where it matters who said, suggested or objected to something, say so by that name.

Sections, in this order, each under a Markdown heading with the section's name and no number.
- Summary: 1 or 2 sentences on what the team should know.
`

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
    'Decisions and actions',
    'The decisions and tasks of the meeting',
    'Besluiten en taken',
    'Beslutningene og alle oppgavene som ble nevnt',
    'Decisions\n- Actions with owner and deadline',
    'Decisions\n- Actions per person',
    'Decisions\n- Tasks of each person',
    'Décisions, actions avec responsable et échéance',
    'Besluiten en taken met eigenaar',
    "Sections: 'Summary', 'Decisions' and 'Tasks'",
  ])('knows them in a sentence: "%s"', (text) => {
    expect(missingSections(text)).toBeNull()
  })

  it.each([
    ['The decisions that were taken, and what actions they lead to.', ACTION_ITEMS],
    ['Jouw taak is de besluiten te noteren.', ACTION_ITEMS],
    ['To do this well, read it all first. Decisions only.', ACTION_ITEMS],
    ['Un titre suivi des décisions', ACTION_ITEMS],
    ['Un titre, suivi des décisions', ACTION_ITEMS],
    ["Résumez l'action, puis les décisions", ACTION_ITEMS],
    ['Decisions, and the date of the follow-up meeting.', ACTION_ITEMS],
    ['The decisions made and taken, and the agreed course of action.', ACTION_ITEMS],
    ['The decisions made or taken', ACTION_ITEMS],
    ['## Decisions\n## Action plan', ACTION_ITEMS],
    ['Decisions\n- Follow-up meeting: date and place', ACTION_ITEMS],
    [`${INTRO}- Decisions: one line each, with who decided if it was said.`, ACTION_ITEMS],
    [INTRO, BOTH],
    ['## Next steps', DECISIONS],
    ['Write a short summary, and then the topics.', BOTH],
    ['Skriv et kort sammendrag og så temaene.', BOTH],
  ])('is shown for "%s"', (text, warning) => {
    expect(missingSections(text)).toBe(warning)
  })
})
