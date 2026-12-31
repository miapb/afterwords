import type { SpeechDevices } from '../api/types'

const KINDS: Record<SpeechDevices['devices'][number]['kind'], string> = {
  cpu: 'processor',
  integrated: 'built-in graphics',
  discrete: 'graphics card',
  other: 'other',
}
const FALLBACK = [
  { value: 'GPU', label: 'GPU (integrated graphics)' },
  { value: 'CPU', label: 'CPU' },
]

/** What the PC has, with the best one marked; the saved device stays listed when the PC lacks it. */
export function speechDeviceOptions(found: SpeechDevices | undefined, saved: string) {
  if (!found?.devices.length) return FALLBACK
  const options = found.devices.map((d) => ({
    value: d.id,
    label: `${d.name} (${KINDS[d.kind]})${d.id === found.recommended ? ', recommended' : ''}`,
  }))
  if (saved && !options.some((o) => o.value === saved)) {
    // OpenVINO takes "GPU" as the first of GPU.0, GPU.1, ...
    const family = options.some((o) => o.value.startsWith(`${saved}.`))
    options.push({ value: saved, label: family ? saved : `${saved} (not found on this PC)` })
  }
  return options
}
