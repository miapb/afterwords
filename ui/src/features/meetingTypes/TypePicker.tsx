import { use } from 'react'
import { errorText } from '../../api/errors'
import { useMeetingTypes, useSeries, useSetSeriesType, useUpdateMeeting } from '../../api/queries'
import type { Meeting } from '../../api/types'
import { OpenSettingsContext } from '../../app/openSettings'
import { Menu, type MenuItem } from '../../components/Menu'
import decisions from '../decisions/Decisions.module.css'
import { TriggerText } from '../meeting/TriggerText'

/** What kind of meeting this is, which decides its summary's sections. A series can take over the choice. */
export function TypePicker({ meeting }: { meeting: Meeting }) {
  const types = useMeetingTypes().data ?? []
  const series = useSeries().data?.find((s) => s.id === meeting.series_id)
  const update = useUpdateMeeting(meeting.id)
  const setSeries = useSetSeriesType()
  const openSettings = use(OpenSettingsContext)
  const general = types[0]
  const current = types.find((t) => t.id === meeting.type_id) ?? general
  if (!general || !current) return null

  const items: MenuItem[] = types.map((t) => ({
    key: String(t.id),
    label: t.label,
    checked: t.id === current.id,
    group: 'Type of this meeting',
    onSelect: () => {
      if (t.id !== current.id) update.mutate({ type_id: t.id })
    },
  }))
  if (series && (series.type_id ?? general.id) !== current.id) {
    items.push({
      key: 'series',
      label: `Use ${current.label} for ${series.name} from now on`,
      hint:
        series.kind === 'standup'
          ? 'It leaves the standup log. What is logged is kept, and comes back with the Standup type.'
          : 'Meetings that already have a summary keep their type',
      onSelect: () => setSeries.mutate({ id: series.id, type_id: current.id }),
    })
  }
  items.push({ key: 'edit', label: 'Edit or add types…', onSelect: () => openSettings('types') })
  const problem = update.error ?? setSeries.error

  return (
    <div>
      <Menu
        label="Meeting type"
        buttonLabel={`Type: ${current.label}`}
        buttonClassName={decisions.seriesPill}
        button={<TriggerText text={current.label} />}
        items={items}
      />
      {problem && (
        <p className={decisions.error} role="alert">
          Not saved: {errorText(problem)}
        </p>
      )}
    </div>
  )
}
