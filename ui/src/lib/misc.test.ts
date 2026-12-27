import { ApiError, errorText, problemText } from '../api/errors'
import type { Settings } from '../api/types'
import { DEFAULT_SETTINGS } from '../mocks/data'
import { parseWordList, settingsDiff } from './settings'
import { readThemePreference, resolveTheme } from './theme'

describe('problemText', () => {
  it('reads the detail string', () => {
    expect(problemText(409, { detail: 'meeting 3 is recording; stop it first' })).toBe(
      'Meeting 3 is recording; stop it first.',
    )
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
