import names from '../../../../service/section-names.json'

/** Names that are ordinary words as well, such as in "what actions they lead to" or "Jouw taak is". */
const ORDINARY = new Set(
  `action | actions | follow up | to do | taken | taak | te doen | nog te doen | vervolg | å gjøre | å gjere | at gøre | att göra |
  zu tun | noch zu tun | zu erledigen | noch zu erledigen | à faire | reste à faire | suivi | suivis`.split('|').map((name) => name.trim()),
)

/** What the names are with other endings, or a part of, in a sentence: "Skriv opp alle oppgavene". */
const IN_OTHER_WORDS = {
  decisions: 'd[eé]cision|beslut|beslui|besliss|afspra|vedtak|avgjerd|avgjersle|entscheidung|beschl[uü]ss',
  actionItems:
    "action item|action point|aksjonspunkt|tilta[kg]|oppg[aå]ve|gjeremål|åtgärd|uppgift|handlingspunkt|handlingsliste|handling(?:ar|er)|opgave|aufgabe|ma(?:ß|ss)nahme|aktionspunkt|points? d['’]action|plan d['’]action|liste d['’]action|t[âa]ches?(?!\\p{L})|(?<!\\p{L})acties?(?!\\p{L})|actiepunt|actielijst|vervolgstap",
}

const AND = '(?:and|or|of|og|eller|och|und|oder|et|ou|en)'

/** One of the names as a word, or as the whole of a heading or of a part of a list when it can be an ordinary word. */
function named(listed: string[], inOtherWords: string, asHeading: string[] = []): RegExp {
  const headings = [...listed.filter((name) => ORDINARY.has(name)), ...asHeading].join('|')
  const words = listed.filter((name) => !ORDINARY.has(name)).join('|')
  return new RegExp(
    `${inOtherWords}|(?<![\\p{L}\\d])(?:${words})(?![\\p{L}\\d])` +
      `|(?:^|[^\\p{L}\\d\\s]|(?<!\\p{L})${AND} ) *(?:${headings || '(?!)'})(?= *(?:$|[^\\p{L}\\d\\s]| ${AND}(?!\\p{L})))`,
    'imu',
  )
}

const DECISIONS = named(names.decisions, IN_OTHER_WORDS.decisions)
const ACTION_ITEMS = named(names.action_items, IN_OTHER_WORDS.actionItems, [names.to_do_pattern])

/**
 * What to say when the instructions of a meeting type have no section for the decision log or the action items. Which
 * headings these are read under is in the service, in summary_words.py.
 */
export function missingSections(prompt: string): string | null {
  // Some hyphens look the same and are others.
  const text = prompt.replace(/[\u2010\u2011]/g, '-')
  const missing = [DECISIONS.test(text) ? null : 'Decisions', ACTION_ITEMS.test(text) ? null : 'Action items'].filter((name) => name != null)
  if (missing.length === 0) return null
  return `There is no section called ${missing.join(' or ')} here, so ${missing.length === 1 ? 'that tab stays' : 'those tabs stay'} empty for meetings of this type.`
}
