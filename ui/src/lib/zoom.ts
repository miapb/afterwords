/** The sizes that browsers use, up to the one that still fits a common laptop. */
export const ZOOM_LEVELS = [0.5, 0.67, 0.75, 0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2]
export const ZOOM_KEY = 'meetingnotes.zoom'

/** The narrowest the interface can be shown: the smallest window at normal size. */
export const MIN_WIDTH = 720

export type ZoomStep = 'in' | 'out' | 'reset'

export function readZoom(storage: Pick<Storage, 'getItem'> | undefined): number {
  try {
    const stored = Number(storage?.getItem(ZOOM_KEY))
    return ZOOM_LEVELS.includes(stored) ? stored : 1
  } catch {
    return 1
  }
}

export function writeZoom(storage: Pick<Storage, 'setItem' | 'removeItem'> | undefined, zoom: number) {
  try {
    if (zoom === 1) storage?.removeItem(ZOOM_KEY)
    else storage?.setItem(ZOOM_KEY, String(zoom))
  } catch {
    // Storage can be unavailable; the size then lasts for this session only.
  }
}

/** The chosen size, or the largest below it that a window this wide has room for. `width` is at normal size. */
export function fittingZoom(chosen: number, width: number): number {
  // Up to normal size always fits: the window can't be made narrower than MIN_WIDTH, give or take a rounded pixel.
  return ZOOM_LEVELS.findLast((level) => level <= chosen && (level <= 1 || width / level >= MIN_WIDTH)) ?? 1
}

export function nextZoom(current: number, step: ZoomStep): number {
  if (step === 'reset') return 1
  const next = step === 'in' ? ZOOM_LEVELS.find((level) => level > current) : ZOOM_LEVELS.findLast((level) => level < current)
  return next ?? current
}

/** What a key press asks for. Ctrl with Alt is AltGr, which types signs. */
export function zoomStep(event: Pick<KeyboardEvent, 'key' | 'ctrlKey' | 'metaKey' | 'altKey'>): ZoomStep | null {
  if (!(event.ctrlKey || event.metaKey) || event.altKey) return null
  switch (event.key) {
    // On an English keyboard + is on the = key, and nobody presses Shift for it.
    case '+':
    case '=':
      return 'in'
    case '-':
      return 'out'
    case '0':
      return 'reset'
    default:
      return null
  }
}
