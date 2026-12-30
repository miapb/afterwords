import names from '../../../../service/section-names.json'

/** Names that a sentence can have too: "someone should find their tasks". They count where a heading or a part of a list starts. */
const ONLY_FIRST = new Set([
  'action', 'actions', 'tasks', 'taken', 'taak', 'follow-up', 'follow-ups', 'follow ups', 'oppfølging', 'opfølgning', 'uppföljning', 'opvolging', 'vervolg',
])

/** Those that go on in a sentence, such as "to do this well", have to be all of the heading or of the part of a list. */
const ONLY_ALONE = new Set([
  'to do', 'follow up', 'å gjøre', 'å gjere', 'at gøre', 'att göra', 'zu tun', 'noch zu tun', 'zu erledigen', 'noch zu erledigen', 'te doen', 'nog te doen',
  'à faire', 'reste à faire', 'suivi', 'suivis',
])

/** What the names are with other endings, or as a part of a word: "Skriv opp alle oppgavene". */
const DECISIONS = /d[eé]cision|beslut|beslui|besliss|afspra|vedtak|avgjerd|avgjersle|entscheidung|beschl[uü]ss/
const ACTION_ITEMS =
  /action item|action point|aksjonspunkt|tilta[kg]|oppg[aå]ve|gjeremål|åtgärd|uppgift|handlingspunkt|handlingsliste|handling(?:ar|er)|opgave|aufgabe|ma(?:ß|ss)nahme|aktionspunkt|points? d['’]action|plan d['’]action|liste d['’]action|t[âa]ches?\b|\bacties?\b|actiepunt|actielijst|vervolgstap/

const FIRST = "(?:^|[^\\p{L}\\d\\s'’]|(?<!\\p{L})(?:and|og|och|und|et|en) )[ \\t]*"
const ALONE = '(?= *(?:$|[^\\p{L}\\d\\s]| (?:and|og|och|und|et|en)(?!\\p{L})))'
const WORD_ENDS = '(?![\\p{L}\\d])'

/** Where a name counts as the name of a section, in small letters. */
function asSection(name: string): RegExp {
  const words = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  if (ONLY_ALONE.has(name)) return new RegExp(`${FIRST}${words}${ALONE}`, 'mu')
  // "Decisions made and taken" is English, and "besluiten en taken" is not.
  const notAfter = name === 'taken' ? '(?<!and )' : ''
  if (ONLY_FIRST.has(name)) return new RegExp(`${FIRST}${notAfter}${words}${WORD_ENDS}`, 'mu')
  return new RegExp(`(?<![\\p{L}\\d])${words}${WORD_ENDS}`, 'u')
}

/** "Points to complete": the action items in other words. */
const TO_DO = new RegExp(`${FIRST}(?:${names.to_do_pattern})${ALONE}`, 'mu')

/**
 * What to say when the instructions of a meeting type have no section for the decision log or the action items. The
 * headings that these are read under come from the service (summary_words.py).
 */
export function missingSections(prompt: string): string | null {
  // Some hyphens look the same and are others.
  const text = prompt.toLowerCase().replace(/[\u2010\u2011]/g, '-')
  // Few of the names are in a text at all, and that is quick to see.
  const has = (listed: string[]) => listed.some((name) => text.includes(name) && asSection(name).test(text))
  const missing = [
    DECISIONS.test(text) || has(names.decisions) ? null : 'Decisions',
    ACTION_ITEMS.test(text) || TO_DO.test(text) || has(names.action_items) ? null : 'Action items',
  ].filter((name) => name != null)
  if (missing.length === 0) return null
  return `There is no section called ${missing.join(' or ')} here, so ${missing.length === 1 ? 'that tab stays' : 'those tabs stay'} empty for meetings of this type.`
}
