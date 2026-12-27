import { use, useId, useRef, useState, type SubmitEvent } from 'react'
import { errorText } from '../../api/errors'
import { useMeetingTypes, useSeries, useSetMeetingSeries } from '../../api/queries'
import type { Meeting } from '../../api/types'
import { OpenSettingsContext } from '../../app/openSettings'
import { Button } from '../../components/Button'
import floating from '../../components/Floating.module.css'
import { Menu, type MenuItem } from '../../components/Menu'
import { Popover } from '../../components/Popover'
import controls from '../../styles/controls.module.css'
import { TypeSelect } from '../meetingTypes/TypeSelect'
import { TriggerText } from '../meeting/TriggerText'
import styles from './Decisions.module.css'

const MAX_NAME_CHARS = 80
/** The meeting's own series row, which a tab opens when a line needs a series first. */
export const SERIES_ROW_ID = 'meeting-series'

/** Names that say what a series is, by the built-in type's name. */
const TYPE_NAMES: Record<string, RegExp> = {
  Standup: /stand-?up|daily/i,
  Retro: /\bretro/i,
  '1-1': /\b(?:1|one)[ -]?(?:[-:]|on|to)[ -]?(?:1|one)\b/i,
}

interface Props {
  meeting: Meeting
}

/** The series this meeting belongs to: pick one, make one, or none. */
export function SeriesPicker({ meeting }: Props) {
  const series = useSeries()
  const openSettings = use(OpenSettingsContext)
  const set = useSetMeetingSeries(meeting.id)
  const [naming, setNaming] = useState(false)
  const nameId = useId()
  const [name, setName] = useState('')
  const typeId = useId()
  // Until the person picks one, the name decides, or else what this meeting is.
  const [pickedType, setPickedType] = useState<number | null>(null)
  const types = useMeetingTypes().data
  const anchor = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const current = series.data?.find((s) => s.id === meeting.series_id)

  const items: MenuItem[] = [
    ...(series.data ?? []).map((s) => ({
      key: String(s.id),
      label: s.name,
      checked: s.id === meeting.series_id,
      onSelect: () => set.mutate({ id: s.id }),
    })),
    { key: 'none', label: 'No series', checked: meeting.series_id == null, onSelect: () => set.mutate({ id: null }) },
    {
      key: 'new',
      label: 'New series…',
      onSelect: () => {
        set.reset()
        setName('')
        setPickedType(null)
        setNaming(true)
      },
    },
    ...(series.data?.length ? [{ key: 'manage', label: 'Rename or delete series…', onSelect: () => openSettings('series') }] : []),
  ]
  const type = pickedType ?? types?.find((t) => !t.own && TYPE_NAMES[t.label]?.test(name))?.id ?? meeting.type_id ?? null
  const problem = set.error

  const create = (event: SubmitEvent) => {
    event.preventDefault()
    const typed = name.trim()
    if (!typed) return
    set.mutate(
      { name: typed, type_id: type },
      {
        onSuccess: () => {
          setNaming(false)
          trigger.current?.focus()
        },
      },
    )
  }

  return (
    <div className={floating.anchor} ref={anchor}>
      <Menu
        triggerRef={trigger}
        label="Series"
        buttonLabel={`Series: ${current?.name ?? 'none'}`}
        buttonClassName={styles.seriesPill}
        button={<TriggerText text={current?.name ?? 'None'} />}
        items={items}
      />
      {naming && (
        <Popover label="New series" anchor={anchor} trigger={trigger} onClose={() => setNaming(false)}>
          <form className={styles.newSeries} onSubmit={create}>
            <label htmlFor={nameId} className={styles.fieldLabel}>
              Name of the series
            </label>
            <input
              id={nameId}
              className={controls.input}
              value={name}
              data-unsaved={name.trim() ? '' : undefined}
              maxLength={MAX_NAME_CHARS}
              data-autofocus
              onChange={(e) => setName(e.target.value)}
            />
            <label htmlFor={typeId} className={styles.fieldLabel}>
              Type of its meetings
            </label>
            <TypeSelect id={typeId} value={type} onChange={setPickedType} />
            {set.error && (
              <p className={styles.error} role="alert">
                Not saved: {errorText(set.error)}
              </p>
            )}
            <div className={styles.formActions}>
              <Button size="sm" variant="ghost" onClick={() => setNaming(false)}>
                Cancel
              </Button>
              <Button size="sm" type="submit" variant="primary" disabled={set.isPending || !name.trim()}>
                Create
              </Button>
            </div>
          </form>
        </Popover>
      )}
      {problem && !naming && (
        <p className={styles.error} role="alert">
          Not saved: {errorText(problem)}
        </p>
      )}
    </div>
  )
}
