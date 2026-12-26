/** The speech models offered by name, each at a fixed version. The first is the default. */
export const SPEECH_MODELS = [
  {
    id: 'best',
    label: 'Best quality',
    model: 'OpenVINO/whisper-large-v3-turbo-int8-ov',
    revision: 'b568445dd5dc8c695bde596f8acbb4694fd6ba64',
  },
  {
    id: 'faster',
    label: 'Faster',
    model: 'OpenVINO/whisper-small-int8-ov',
    revision: '5b831719e093f86e1970be663e524fe001489f9b',
  },
] as const

export const OTHER_MODEL = 'other'

/** The offered model that these settings are, or OTHER_MODEL. */
export function speechModelId(model: string, revision: string): string {
  return SPEECH_MODELS.find((m) => m.model === model.trim() && m.revision === revision.trim())?.id ?? OTHER_MODEL
}

/** The version that goes with a typed model name. A version belongs to one model, so another model starts at its latest. */
export function revisionFor(model: string, saved: { model: string; revision: string }): string {
  const name = model.trim()
  if (name === saved.model.trim()) return saved.revision
  return SPEECH_MODELS.find((m) => m.model === name)?.revision ?? ''
}
