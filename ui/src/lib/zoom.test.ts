import { fittingZoom, nextZoom, readZoom, writeZoom, ZOOM_KEY, ZOOM_LEVELS, zoomStep } from './zoom'

const key = (name: string, held: Partial<KeyboardEvent> = { ctrlKey: true }) =>
  zoomStep({ key: name, ctrlKey: false, metaKey: false, altKey: false, ...held })

describe('the size of the window’s content', () => {
  it('follows Ctrl with +, - and 0, on Norwegian and English keyboards', () => {
    expect(['+', '=', '-', '0', 'k'].map((name) => key(name))).toEqual(['in', 'in', 'out', 'reset', null])
  })

  it('leaves plain keys and AltGr alone', () => {
    expect(key('+', {})).toBeNull()
    expect(key('0', { ctrlKey: true, altKey: true })).toBeNull()
  })

  it('goes one level at a time and stops at both ends', () => {
    expect(nextZoom(1, 'in')).toBe(1.1)
    expect(nextZoom(1, 'out')).toBe(0.9)
    expect(nextZoom(2, 'in')).toBe(2)
    expect(nextZoom(0.5, 'out')).toBe(0.5)
    expect(nextZoom(1.75, 'reset')).toBe(1)
  })

  it('is never larger than the window has room for', () => {
    expect(fittingZoom(2, 1920)).toBe(2)
    expect(fittingZoom(2, 1280)).toBe(1.75)
    expect(fittingZoom(2, 720)).toBe(1)
    expect(fittingZoom(0.5, 720)).toBe(0.5)
    expect(fittingZoom(1.5, 600)).toBe(1)
  })

  it('is remembered, and anything else that is stored counts as normal', () => {
    for (const zoom of ZOOM_LEVELS) {
      writeZoom(localStorage, zoom)
      expect(readZoom(localStorage)).toBe(zoom)
    }
    writeZoom(localStorage, 1)
    expect(localStorage.getItem(ZOOM_KEY)).toBeNull()
    for (const stored of ['', 'big', '40', '-1', 'NaN']) expect(readZoom({ getItem: () => stored })).toBe(1)
  })
})
