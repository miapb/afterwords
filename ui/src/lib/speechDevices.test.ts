import { describe, expect, it } from 'vitest'
import { speechDeviceOptions } from './speechDevices'

const found = {
  devices: [
    { id: 'CPU', name: 'Example Core 7', kind: 'cpu' as const },
    { id: 'GPU.0', name: 'Example Graphics', kind: 'integrated' as const },
    { id: 'GPU.1', name: 'Example Arc', kind: 'discrete' as const },
  ],
  recommended: 'GPU.1',
}

describe('speechDeviceOptions', () => {
  it('names what the PC has and marks the recommended device', () => {
    expect(speechDeviceOptions(found, 'GPU.1')).toEqual([
      { value: 'CPU', label: 'Example Core 7 (processor)' },
      { value: 'GPU.0', label: 'Example Graphics (built-in graphics)' },
      { value: 'GPU.1', label: 'Example Arc (graphics card), recommended' },
    ])
  })

  it('keeps a saved device the PC does not have', () => {
    expect(speechDeviceOptions(found, 'GPU.2').at(-1)).toEqual({ value: 'GPU.2', label: 'GPU.2 (not found on this PC)' })
    expect(speechDeviceOptions(found, 'GPU').at(-1)).toEqual({ value: 'GPU', label: 'GPU' })
  })

  it('falls back to the plain names when nothing was found', () => {
    expect(speechDeviceOptions(undefined, 'GPU').map((o) => o.value)).toEqual(['GPU', 'CPU'])
    expect(speechDeviceOptions({ devices: [], recommended: 'CPU' }, 'GPU')).toHaveLength(2)
  })
})
