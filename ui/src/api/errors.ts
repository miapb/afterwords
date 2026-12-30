export class ApiError extends Error {
  readonly status: number
  /** A 422's messages by the request field they are about, such as `path`. */
  readonly fields: Readonly<Record<string, string>>

  constructor(status: number, message: string, fields: Record<string, string> = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.fields = fields
  }
}

interface Issue {
  loc?: unknown
  msg?: unknown
}

/** Readable text for an error body: `{detail: string}`, or the 422 list of failed fields. */
export function problemText(status: number, body: unknown): string {
  const detail = isRecord(body) ? body.detail : undefined
  if (typeof detail === 'string' && detail.trim()) return reasonText(detail)
  if (Array.isArray(detail) && detail.length > 0) {
    return detail
      .map((issue: Issue) => {
        const loc = Array.isArray(issue.loc) ? issue.loc.filter((p) => p !== 'body').join('.') : ''
        const msg = typeof issue.msg === 'string' ? issue.msg : 'invalid value'
        return loc ? `${loc}: ${msg}` : msg
      })
      .join('; ')
  }
  if (status === 401) return 'The service did not accept the access token.'
  if (status === 0) return 'The service could not be reached.'
  return `The service answered with status ${status}.`
}

/** The 422 list of failed fields as readable sentences, by the field's name. */
export function fieldProblems(body: unknown): Record<string, string> {
  const detail = isRecord(body) ? body.detail : undefined
  if (!Array.isArray(detail)) return {}
  const fields: Record<string, string> = {}
  for (const issue of detail as Issue[]) {
    const field: unknown = Array.isArray(issue.loc) ? issue.loc.at(-1) : undefined
    if (typeof field !== 'string' || typeof issue.msg !== 'string' || field in fields) continue
    fields[field] = sentence(issue.msg.replace(/^Value error, /, ''))
  }
  return fields
}

export function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message
  if (error instanceof TypeError) return 'The service could not be reached. Is it running?'
  if (error instanceof Error) return error.message
  return 'Something went wrong.'
}

/** The service's reasons name the meeting by its number, as the command line does; here it is "the meeting". */
export function reasonText(reason: string): string {
  return sentence(
    reason
      .trim()
      .replace(/^meeting \d+ not found$/i, 'The meeting was not found')
      .replace(/^meeting \d+:\s*/i, '')
      .replace(/^meeting \d+\s+/i, 'The meeting '),
  )
}

function sentence(text: string): string {
  const trimmed = text.trim()
  const first = trimmed.charAt(0).toUpperCase() + trimmed.slice(1)
  return /[.!?]$/.test(first) ? first : `${first}.`
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}
