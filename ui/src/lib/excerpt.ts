/** The first words of a summary as plain text: its first paragraph or point, without headings and marks. */
export function excerpt(markdown: string): string {
  const lines = markdown.split(/\r?\n/).map((line) => line.trim())
  const start = lines.findIndex((line) => line && !isMark(line))
  const first = lines[start]
  if (first === undefined) return ''
  // A number is a point only in a list of them: "13. juni" is a date.
  const next = NUMBER.test(first) ? NUMBER : BULLET
  const after = lines.slice(start + 1).findIndex((line) => !line || isMark(line) || BULLET.test(line) || next.test(line))
  const text = lines
    .slice(start, after < 0 ? undefined : start + 1 + after)
    .join(' ')
    .replace(BULLET, '')
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/(\*\*|__|`)(.+?)\1/g, '$2')
    .replace(/(?<!\w)([*_])(.+?)\1(?!\w)/g, '$2')
    .replace(/\\([^\w\s])/g, '$1')
    .trim()
  return text.length > MAX_CHARS ? `${text.slice(0, text.lastIndexOf(' ', MAX_CHARS)).replace(/[,;:.]$/, '')}…` : text
}

/** About three lines on the front page's card. More would only be read out, not seen. */
const MAX_CHARS = 200

const BULLET = /^[-*+] +(?:\[[ xX]\] +)?/
const NUMBER = /^\d+[.)] /

/**
 * Nothing to read as a sentence: a rule, a table or a heading, also the ones the service takes for headings
 * (code_match.py), a line in bold or a short one that ends in a colon.
 */
const isMark = (line: string) =>
  /^(?:#{1,6}(?:\s|$)|[-*_]{3,}$|\||```)/.test(line) || /^(?:\d+[.)] +)?\*\*[^*]+\*\*:?$/.test(line) || /^(?:\d+[.)] +)?[^.!?]{1,40}:$/.test(line)
