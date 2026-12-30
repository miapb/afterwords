import { ApiError, errorText, problemText, reasonText } from '../api/errors'
import type { Settings } from '../api/types'
import { DEFAULT_SETTINGS } from '../mocks/data'
import { parseWordList, settingsDiff, wordListProblem } from './settings'
import { readThemePreference, resolveTheme } from './theme'

describe('problemText', () => {
  it('reads the detail string, without the number of the meeting', () => {
    expect(problemText(409, { detail: 'meeting 3 is being processed; try again when it is done' })).toBe(
      'The meeting is being processed; try again when it is done.',
    )
    expect(problemText(404, { detail: 'meeting 3 not found' })).toBe('The meeting was not found.')
    expect(problemText(409, { detail: 'A backup is already running.' })).toBe('A backup is already running.')
  })

  it('lists the failed fields of a 422 without the body prefix', () => {
    const body = { detail: [{ loc: ['body', 'title'], msg: 'String should have at least 1 character', type: 'x' }] }
    expect(problemText(422, body)).toBe('title: String should have at least 1 character')
  })

  it('falls back to the status', () => {
    expect(problemText(401, undefined)).toBe('The service did not accept the access token.')
    expect(problemText(500, 'oops')).toBe('The service answered with status 500.')
  })

  it('explains a network failure', () => {
    expect(errorText(new TypeError('Failed to fetch'))).toBe('The service could not be reached. Is it running?')
    expect(errorText(new ApiError(404, 'Gone.'))).toBe('Gone.')
  })
})

describe('reasonText', () => {
  it('says "the meeting" where the service names it by id', () => {
    expect(reasonText('meeting 11 needs at least two notes with text to compare')).toBe(
      'The meeting needs at least two notes with text to compare.',
    )
    expect(reasonText('meeting 4: the notes are too long for this engine.')).toBe('The notes are too long for this engine.')
    expect(reasonText('Not possible now.')).toBe('Not possible now.')
  })
})

describe('settingsDiff', () => {
  const saved: Settings = { ...DEFAULT_SETTINGS }

  it('sends only changed fields within the section', () => {
    const draft = { ollama_model: ' qwen3:14b ', mic_device: '', default_space: 'personal' as const }
    expect(settingsDiff(saved, draft, ['ollama_model', 'mic_device'])).toEqual({ ollama_model: 'qwen3:14b' })
  })
})

describe('parseWordList', () => {
  it('splits on lines and commas, trims and drops repeats', () => {
    expect(parseWordList('Kubernetes\n grafana, Grafana\n\nOpenVINO ')).toEqual(['Kubernetes', 'grafana', 'OpenVINO'])
  })
})

describe('theme', () => {
  it('follows the system unless a choice is stored', () => {
    expect(resolveTheme('system', true)).toBe('dark')
    expect(resolveTheme('light', true)).toBe('light')
    expect(readThemePreference({ getItem: () => 'dark' })).toBe('dark')
    expect(readThemePreference({ getItem: () => 'purple' })).toBe('system')
    expect(
      readThemePreference({
        getItem: () => {
          throw new Error('blocked')
        },
      }),
    ).toBe('system')
  })
})

describe('wordListProblem', () => {
  it('names the line that is too long', () => {
    expect(wordListProblem(['Grafana', 'x'.repeat(100)])).toBeNull()
    expect(wordListProblem(['Grafana', `Kubernetes and Grafana and Open${'x'.repeat(80)}`])).toBe(
      'Not saved: “Kubernetes and Grafana and Ope…” is longer than 100 characters. Shorten it, or put each word on a line of its own.',
    )
  })

  it('says how many words fit', () => {
    const words = Array.from({ length: 2001 }, (_, i) => `word ${String(i)}`)
    expect(wordListProblem(words.slice(1))).toBeNull()
    expect(wordListProblem(words)).toBe('Not saved: the list can have at most 2,000 words.')
  })
})
