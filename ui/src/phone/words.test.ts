import { forPhone } from './words'

describe('the words on a phone', () => {
  it('says phone where the app says PC about the thing it runs on', () => {
    expect(forPhone('Meetings are transcribed on this PC. Your PC is slow.')).toBe('Meetings are transcribed on this phone. Your phone is slow.')
  })

  it('leaves other words alone', () => {
    const text = 'The PCs of the team, a new PC and thisPC'
    expect(forPhone(text)).toBe(text)
  })
})
