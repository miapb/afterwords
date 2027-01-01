import { useEffect, useRef } from 'react'
import { useDevices, useSettings, useSetup, useSpeechDevices } from '../../api/queries'
import type { Settings } from '../../api/types'
import { Advanced } from '../../components/Advanced'
import { Checkbox } from '../../components/Checkbox'
import { NotLoaded } from '../../components/NotLoaded'
import { ErrorState, Loading } from '../../components/States'
import controls from '../../styles/controls.module.css'
import { hasRetention } from '../../lib/retention'
import { speechDeviceOptions } from '../../lib/speechDevices'
import { OTHER_MODEL, revisionFor, SPEECH_MODELS, speechModelId } from '../../lib/speechModels'
import type { ThemePreference } from '../../lib/theme'
import { SpeechModelDownload } from '../engines/SpeechModelDownload'
import { RecordingNotice } from '../recording/RecordingNotice'
import { SidebarButton } from '../sidebar/Sidebar'
import { UpdateSettings } from '../updates/UpdateSettings'
import { BackupSettings } from './BackupSettings'
import { CalendarSettings } from './CalendarSettings'
import { CallsSettings } from './CallsSettings'
import { EnginesSettings } from './EnginesSettings'
import { ExportSettings } from './ExportSettings'
import { NumberField, SelectField, TextField, type Option } from './fields'
import { MeetingTypesSettings } from './MeetingTypesSettings'
import { RetentionSettings } from './RetentionSettings'
import styles from './SettingsPage.module.css'
import { SeriesSettings } from './SeriesSettings'
import { SettingsSection, type Draft } from './SettingsSection'
import { SpeakersSettings } from './SpeakersSettings'
import { TagsSettings } from './TagsSettings'
import { TemplatesSettings } from './TemplatesSettings'
import { UsageSettings } from './UsageSettings'
import { WordsSettings } from './WordsSettings'
import { isLinux, isPhone } from '../../lib/system'

const SILENCE_MINUTES = [5, 10, 15, 30, 60]
// The settings file allows values outside the list.
const silenceStops = (saved: number): Option[] => [
  { value: '0', label: 'Never' },
  ...[...new Set([...SILENCE_MINUTES, saved])]
    .filter((minutes) => minutes > 0)
    .sort((a, b) => a - b)
    .map((minutes) => ({ value: String(minutes), label: `After ${minutes} minutes` })),
]
const LANGUAGES: Option[] = [
  { value: 'en', label: 'English' },
  { value: 'no', label: 'Norwegian' },
  { value: 'sv', label: 'Swedish' },
  { value: 'da', label: 'Danish' },
  { value: 'de', label: 'German' },
  { value: 'fr', label: 'French' },
  { value: 'nl', label: 'Dutch' },
]

interface Props {
  theme: { preference: ThemePreference; choose: (value: ThemePreference) => void }
  /** The one section shown; the side menu picks it. */
  section: string
}

export function SettingsPage({ theme, section }: Props) {
  const settings = useSettings()
  const loaded = settings.data != null
  // A section picked in the menu takes focus on its heading; the first one shown leaves focus alone.
  const shown = useRef(section)
  useEffect(() => {
    if (shown.current === section || !loaded) return
    shown.current = section
    document.getElementById(`${section}-title`)?.focus()
  }, [section, loaded])
  return (
    <div className={styles.page}>
      <div className={styles.bar}>
        <SidebarButton />
      </div>
      <div className={styles.scroll}>
        <div className={styles.reading}>
          <h1 className="visually-hidden">Settings</h1>
          {settings.isPending && <Loading label="Loading settings" />}
          {settings.isError && (
            <ErrorState title="Settings could not be loaded" error={settings.error} onRetry={() => void settings.refetch()} />
          )}
          {settings.data && (
            <div key={section} className="enter">
              <Section id={section} settings={settings.data} theme={theme} />
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

function SpeechModelField({ draft }: { draft: Draft }) {
  const current = speechModelId(draft.get('openvino_model'), draft.get('openvino_model_revision'))
  return (
    <SelectField
      label="Speech model"
      hint="Faster suits a slow PC, but makes more mistakes, clearly more in Norwegian. A model is downloaded once, when it is first used."
      value={current}
      onChange={(id) => {
        const chosen = SPEECH_MODELS.find((m) => m.id === id)
        if (chosen) draft.chooseAll({ openvino_model: chosen.model, openvino_model_revision: chosen.revision })
      }}
      options={[
        ...SPEECH_MODELS.map((m) => ({ value: m.id, label: m.label })),
        ...(current === OTHER_MODEL ? [{ value: OTHER_MODEL, label: 'Other, see Advanced' }] : []),
      ]}
    />
  )
}

const focusMicrophone = () => document.querySelector<HTMLElement>('#recording select')?.focus()

function Section({ id, settings, theme }: { id: string; settings: Settings; theme: Props['theme'] }) {
  const devices = useDevices()
  const speech = useSpeechDevices().data
  const deviceOptions = (names: readonly string[] | undefined): Option[] => [
    { value: '', label: isLinux() ? 'System default' : 'Windows default' },
    ...(names ?? []).map((name) => ({ value: name, label: name })),
  ]

  if (id === 'templates') return <TemplatesSettings />
  if (id === 'types') return <MeetingTypesSettings />
  if (id === 'usage') return <UsageSettings />
  if (id === 'speakers') return <SpeakersSettings settings={settings} />
  if (id === 'calendar') return <CalendarSettings settings={settings} />
  if (id === 'words') return <WordsSettings />
  if (id === 'tags') return <TagsSettings />
  if (id === 'series') return <SeriesSettings />
  // Without rules for old meetings that section does not exist; its address shows the one beside it.
  if (id === 'old-meetings' && hasRetention(settings)) return <RetentionSettings settings={settings} />
  if (id === 'old-meetings') return <Section id="retention" settings={settings} theme={theme} />
  if (id === 'backup') return <BackupSettings />
  if (id === 'updates') return <UpdateSettings />
  if (id === 'export') return <ExportSettings settings={settings} />
  if (id === 'recording')
    return (
      <SettingsSection
        id="recording"
        title="Recording"
        settings={settings}
        keys={['mic_device', 'system_device', 'stop_after_silence_min', 'remind_to_tell_others', 'notice_calls', 'calls_left_alone']}
        extra={
          <>
            <RecordingNotice />
            {/* A phone has its own way to choose the microphone. */}
            {!isPhone() && <NotLoaded what="The microphones and other audio devices" query={devices} focusNext={focusMicrophone} />}
            {devices.data && !devices.data.available && (
              <p className={styles.warning}>No devices listed: {devices.data.reason ?? 'audio support is missing.'}</p>
            )}
          </>
        }
      >
        {(d) => (
          <div className={styles.grid}>
            {!isPhone() && (
              <>
                <SelectField
                  label="Microphone"
                  value={d.get('mic_device')}
                  onChange={(v) => d.choose('mic_device', v)}
                  options={deviceOptions(devices.data?.mic)}
                />
                <SelectField
                  label="Computer audio"
                  hint="Where you hear the others, usually your headset."
                  value={d.get('system_device')}
                  onChange={(v) => d.choose('system_device', v)}
                  options={deviceOptions(devices.data?.system)}
                />
                <SelectField
                  label="Stop when the computer has been silent"
                  hint="Ends a forgotten recording. Keep it off for meetings in a room."
                  value={String(d.get('stop_after_silence_min'))}
                  onChange={(v) => d.choose('stop_after_silence_min', Number(v))}
                  options={silenceStops(d.get('stop_after_silence_min'))}
                />
              </>
            )}
            <div className={styles.wide}>
              <Checkbox
                label="Remind me to tell the others"
                hint={isPhone() ? 'Before each recording.' : 'One line on the page of a running recording, with the notice to copy.'}
                checked={d.get('remind_to_tell_others')}
                onChange={(v) => d.choose('remind_to_tell_others', v)}
              />
            </div>
            {!isPhone() && (
              <div className={styles.wide}>
                <CallsSettings draft={d} />
              </div>
            )}
          </div>
        )}
      </SettingsSection>
    )
  if (id === 'transcription')
    return (
      <SettingsSection
        id="transcription"
        title="Transcription"
        settings={settings}
        keys={[
          'default_language',
          'live_transcript',
          'openvino_device',
          'openvino_model',
          'openvino_model_revision',
        ]}
        description="Turns the recording into text on this PC. The default language is used when the language cannot be heard."
        extra={isPhone() && <PhoneSpeechModel />}
      >
        {(d) => (
          <div className={styles.grid}>
            <SelectField
              label="Default language"
              value={d.get('default_language')}
              onChange={(v) => d.choose('default_language', v)}
              options={LANGUAGES}
            />
            {/* The phone has one speech model, and writes after the recording to save the battery. */}
            {!isPhone() && (
              <>
                <SpeechModelField draft={d} />
                <div className={styles.wide}>
                  <Checkbox
                    label="Transcribe while recording"
                    hint="The text follows a few seconds behind, or half a minute on a slower PC. If this PC cannot keep up, the rest is written afterwards. Turn it off to save power, or if your calls stutter."
                    checked={d.get('live_transcript')}
                    onChange={(v) => d.choose('live_transcript', v)}
                  />
                </div>
                <Advanced>
                  <TextField
                    label="Model name"
                    hint="A Whisper model for OpenVINO on Hugging Face, or a folder on this PC."
                    value={d.get('openvino_model')}
                    onChange={(v) =>
                      d.setAll({
                        openvino_model: v,
                        openvino_model_revision: revisionFor(v, {
                          model: settings.openvino_model,
                          revision: settings.openvino_model_revision,
                        }),
                      })
                    }
                    onBlur={d.commit}
                  />
                  <SelectField
                    label="Device"
                    value={d.get('openvino_device')}
                    onChange={(v) => d.choose('openvino_device', v)}
                    options={speechDeviceOptions(speech, d.get('openvino_device'))}
                  />
                  <TextField
                    label="Model revision"
                    hint="Empty takes the latest."
                    value={d.get('openvino_model_revision')}
                    onChange={(v) => d.set('openvino_model_revision', v)}
                    onBlur={d.commit}
                  />
                </Advanced>
              </>
            )}
          </div>
        )}
      </SettingsSection>
    )
  if (id === 'retention')
    return (
      <SettingsSection
        id="retention"
        title="Audio retention"
        settings={settings}
        keys={['audio_retention_hours']}
        description="The sound is deleted this long after it has become text. Text and notes are kept."
      >
        {(d) => (
          <NumberField
            label="Hours to keep audio"
            value={d.get('audio_retention_hours')}
            onChange={(v) => d.set('audio_retention_hours', v)}
            onBlur={d.commit}
            onInvalid={() => d.discard('audio_retention_hours')}
            min={0}
            max={24}
          />
        )}
      </SettingsSection>
    )
  if (id === 'appearance')
    return (
      <section id="appearance" className={styles.section} aria-labelledby="appearance-title">
        <h2 id="appearance-title" className={styles.sectionTitle} tabIndex={-1}>
          Appearance
        </h2>
        <fieldset className={styles.themes}>
          <legend className="visually-hidden">Theme</legend>
          {(['system', 'light', 'dark'] as const).map((value) => (
            <label key={value} className={styles.radio}>
              <input
                type="radio"
                className={controls.radio}
                name="theme"
                checked={theme.preference === value}
                onChange={() => theme.choose(value)}
              />
              {value === 'system' ? (isLinux() || isPhone() ? 'Same as the system' : 'Same as Windows') : value === 'light' ? 'Light' : 'Dark'}
            </label>
          ))}
        </fieldset>
      </section>
    )
  return <EnginesSettings settings={settings} />
}

/** A phone doesn't download the speech model by itself, so there has to be a place to do it later. */
function PhoneSpeechModel() {
  const setup = useSetup()
  if (setup.data) return <SpeechModelDownload setup={setup.data} />
  return setup.isError ? <ErrorState title="The speech model could not be checked" error={setup.error} onRetry={() => void setup.refetch()} /> : null
}
