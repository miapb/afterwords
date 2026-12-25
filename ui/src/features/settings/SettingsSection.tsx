import { useState, type ReactNode } from 'react'
import { useUpdateSettings } from '../../api/queries'
import type { Settings, SettingsPatch } from '../../api/types'
import { settingsDiff, type SettingsKey } from '../../lib/settings'
import { useSavedFlash } from '../../lib/useSavedFlash'
import { SavedStatus } from './SavedStatus'
import styles from './SettingsPage.module.css'
import { useTypingSave } from './useTypingSave'

export interface Draft {
  get: <K extends SettingsKey>(key: K) => Settings[K]
  /** For typed values: saved after a pause in typing, or on blur. */
  set: <K extends SettingsKey>(key: K, value: Settings[K]) => void
  /** Typed text that sets several keys, saved as set does. */
  setAll: (values: Partial<Settings>) => void
  /** For choices: saved at once. */
  choose: <K extends SettingsKey>(key: K, value: Settings[K]) => void
  /** One choice that sets several keys, saved at once. */
  chooseAll: (values: Partial<Settings>) => void
  /** Saves what waits, for blur. */
  commit: () => void
  /** Drops a change that may not be saved, such as a number out of range. */
  discard: (key: SettingsKey) => void
}

interface Props {
  id: string
  title: string
  description?: ReactNode
  settings: Settings
  keys: readonly SettingsKey[]
  children: (draft: Draft) => ReactNode
  extra?: ReactNode
}

const same = (a: unknown, b: unknown) => JSON.stringify(typeof a === 'string' ? a.trim() : a) === JSON.stringify(b)

/** A settings group that saves each change: choices at once, typing after a pause or on blur. */
export function SettingsSection({ id, title, description, settings, keys, children, extra }: Props) {
  const [draft, setDraft] = useState<Partial<Settings>>({})
  const update = useUpdateSettings()
  const saved = useSavedFlash()

  // What each key was last sent as, while that save is out: the next change is compared to it, not
  // to the settings from before, so changing a value back still sends it.
  const [sending] = useState(() => new Map<SettingsKey, unknown>())

  const save = (current: Partial<Settings>) => {
    const base = { ...settings, ...Object.fromEntries(sending) }
    const patch: SettingsPatch = Object.fromEntries(
      Object.entries(settingsDiff(base, current, keys)).filter(([, v]) => typeof v !== 'number' || Number.isFinite(v)),
    )
    const sent = Object.entries(patch) as [SettingsKey, unknown][]
    if (sent.length === 0) return
    for (const [k, v] of sent) sending.set(k, v)
    const settle = () => {
      for (const [k, v] of sent) if (sending.get(k) === v) sending.delete(k)
    }
    // mutateAsync: callbacks given to mutate run only for the latest call, which would leave the
    // keys of an earlier, overlapping save in the draft.
    update.mutateAsync(patch).then(
      () => {
        settle()
        // Typing may have gone on while the save was out; only what was sent is done.
        setDraft((d) =>
          Object.fromEntries(Object.entries(d).filter(([k, v]) => !(k in patch) || !same(v, patch[k as SettingsKey]))),
        )
        saved.show()
      },
      settle,
    )
  }
  // The waiting save runs with the draft of the latest render.
  const typing = useTypingSave(() => save(draft))

  const chooseAll = (values: Partial<Settings>) => {
    const next = { ...draft, ...values }
    setDraft(next)
    typing.cancel()
    save(next)
  }

  const setAll = (values: Partial<Settings>) => {
    setDraft({ ...draft, ...values })
    typing.schedule()
  }

  const api: Draft = {
    get: (key) => draft[key] ?? settings[key],
    set: (key, value) => setAll({ [key]: value }),
    setAll,
    choose: (key, value) => chooseAll({ [key]: value }),
    chooseAll,
    commit: typing.flush,
    discard: (key) => {
      typing.cancel()
      setDraft(Object.fromEntries(Object.entries(draft).filter(([k]) => k !== key)))
    },
  }

  return (
    <section id={id} className={styles.section} aria-labelledby={`${id}-title`}>
      <div className={styles.sectionHead}>
        <h2 id={`${id}-title`} className={styles.sectionTitle} tabIndex={-1}>
          {title}
        </h2>
        <SavedStatus saved={saved.visible} error={update.error} />
      </div>
      {description && <div className={styles.sectionText}>{description}</div>}
      {extra}
      {children(api)}
    </section>
  )
}
