import type { Disagreement } from '../api/types'
import { CHANGED_TOO_MUCH, changedTooMuch, choicesLine, cloudText, editedSinceStarted, isOwnName } from './compare'

describe('cloudText', () => {
  it('lists only the parts that are sent', () => {
    expect(cloudText({ own_note: true, other_notes: 2, has_transcript: true, destination: 'Anthropic (api.anthropic.com)' })).toBe(
      'Your notes, the added notes and the transcript are sent to Anthropic (api.anthropic.com) to write the comparison.',
    )
    expect(cloudText({ own_note: false, other_notes: 2, has_transcript: false, destination: 'llm.example.test' })).toBe(
      'The added notes are sent to llm.example.test to write the comparison.',
    )
  })
})

describe('editedSinceStarted', () => {
  it('knows the one failure a retry cannot fix', () => {
    expect(editedSinceStarted(' The combined notes were edited after this run was started. Start a new comparison.')).toBe(true)
    expect(editedSinceStarted('The combined notes changed after this update was started. Update them again.')).toBe(true)
    expect(editedSinceStarted('CompareError: The combined notes changed after this update was started. Update them again.')).toBe(true)
    expect(editedSinceStarted('Ollama is not running at http://127.0.0.1:11434.')).toBe(false)
    expect(changedTooMuch(`CompareError: ${CHANGED_TOO_MUCH}`)).toBe(true)
    expect(changedTooMuch('CompareError: the answer has no <combined> block')).toBe(false)
  })
})

describe('isOwnName', () => {
  it('catches the names the service keeps for the owner, in any case', () => {
    expect(['Me', 'you', ' MYSELF '].map(isOwnName)).toEqual([true, true, true])
    expect(isOwnName('Colleague A')).toBe(false)
    expect(isOwnName('Medic')).toBe(false)
  })
})

describe('choicesLine', () => {
  const item = (choice: Disagreement['choice'], suggested: number | null): Disagreement => ({
    index: 0,
    topic: 'Topic',
    claims: [],
    transcript: { status: 'not_settled', supports: null, lines: [], comment: '' },
    choice,
    suggested,
  })
  const chosen = { kind: 'claim' as const, claim: 0 }

  it('counts what is left and what the recording suggests, quietly when it suggests nothing', () => {
    expect(choicesLine([item(null, 1), item(null, 0), item(null, null)])).toBe(
      '3 left to choose. The recording suggests an answer for 2 of them.',
    )
    expect(choicesLine([item(chosen, 1), item(null, 0)])).toBe('1 left to choose. The recording suggests an answer.')
    expect(choicesLine([item(chosen, 1), item(null, null)])).toBe('1 left to choose.')
  })

  it('says when every one is chosen', () => {
    expect(choicesLine([item(chosen, null), item({ kind: 'both', claim: null }, 0)])).toBe('All 2 are chosen.')
    expect(choicesLine([item(chosen, null)])).toBe('The disagreement is chosen.')
  })
})
