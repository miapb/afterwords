import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
import { SPEECH_DOWNLOAD_MS, type Scenario } from '../mocks/data'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
})

function renderApp(scenario: Scenario, hash = '#/') {
  const { server, db } = createMockServer(scenario)
  server.listen({ onUnhandledFrame: 'error' })
  resetClient()
  window.location.hash = hash
  const client = createQueryClient()
  const view = render(
    <Providers client={client}>
      <App />
    </Providers>,
  )
  stop = () => {
    view.unmount()
    client.clear()
    server.close()
  }
  return { db, user: userEvent.setup() }
}

const NOTE =
  'To write down what is said, AfterWords needs a speech model (about 828 MB, from Hugging Face). It is downloaded once, and the audio stays on this PC.'

describe('the speech model download', () => {
  it('shows the download with its bytes, then transcription from 0', async () => {
    const { db } = renderApp('newpc', '#/meetings/2')
    expect(
      await screen.findByText(/^Downloading the speech model \(one time\), step 1 of 5, \d+ of 828 MB$/),
    ).toBeInTheDocument()
    const list = await screen.findByRole('region', { name: 'All meetings' })
    const item = within(list).getByText('Downloading the speech model').closest('button')
    expect(item && within(item).getByRole('progressbar')).toBeInTheDocument()

    const job = db.jobs.find((j) => j.meeting_id === 2 && j.state === 'running')
    if (!job) throw new Error('job not found')
    db.jobStarted.set(job.id, Date.now() - SPEECH_DOWNLOAD_MS)
    expect(await screen.findByText(/^Transcribing, step 1 of 5, \d+% done$/)).toBeInTheDocument()
    expect(db.speechModelPresent).toBe(true)
    expect(screen.queryByText(/Downloading the speech model/)).not.toBeInTheDocument()
  })

  it('says it in the first-run setup of a new install', async () => {
    renderApp('firstrun')
    await screen.findByRole('heading', { name: 'Choose a summary engine' })
    expect(screen.getByText(NOTE)).toBeInTheDocument()
    expect(await screen.findByText(/^To show who says what, a speaker model \(about 120 MB, .* with your first meeting/)).toBeInTheDocument()
  })

  it('downloads it from the setup page, with progress from the start, until it is there', async () => {
    const { db, user } = renderApp('firstrun')
    await user.click(await screen.findByRole('button', { name: 'Download now' }))
    expect(await screen.findByText(/^Downloading, \d+ of 828 MB\. You can go on/)).toBeInTheDocument()
    expect(screen.getByRole('progressbar', { name: 'Downloading the speech model' })).toBeInTheDocument()
    db.speechDownloadStarted = Date.now() - SPEECH_DOWNLOAD_MS
    expect(await screen.findByText('The speech model is on this PC.')).toBeInTheDocument()
  })

  it('says why the download failed and lets it be tried again', async () => {
    const { db, user } = renderApp('firstrun')
    const start = await screen.findByRole('button', { name: 'Download now' })
    db.speechDownloadError = 'Hugging Face could not be reached.'
    await user.click(start)
    expect(await screen.findByRole('alert')).toHaveTextContent('Not downloaded: Hugging Face could not be reached.')
    db.speechDownloadError = null
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText(/^Downloading, /)).toBeInTheDocument()
  })
})

describe('the speech model in the settings', () => {
  it('starts another model typed under Advanced at its latest version', async () => {
    const { db, user } = renderApp('default', '#/settings/transcription')
    const best = { ...db.settings }
    expect(best.openvino_model_revision).not.toBe('')
    await user.click(await screen.findByText('Advanced'))
    const name = screen.getByRole('textbox', { name: 'Model name' })
    const revision = screen.getByRole('textbox', { name: 'Model revision' })

    await user.clear(name)
    await user.type(name, 'OpenVINO/whisper-base-int8-ov')
    expect(revision).toHaveValue('')
    await user.tab()
    await waitFor(() => expect(db.settings.openvino_model).toBe('OpenVINO/whisper-base-int8-ov'))
    expect(db.settings.openvino_model_revision).toBe('')

    // A version typed for it stays with it.
    await user.type(revision, 'abc123')
    await user.tab()
    await waitFor(() => expect(db.settings.openvino_model_revision).toBe('abc123'))
    expect(db.settings.openvino_model).toBe('OpenVINO/whisper-base-int8-ov')

    // A model from the list gets the version it is offered with.
    await user.clear(name)
    await user.type(name, best.openvino_model)
    await user.tab()
    await waitFor(() => expect(db.settings.openvino_model_revision).toBe(best.openvino_model_revision))
    expect(screen.getByRole('combobox', { name: 'Speech model' })).toHaveDisplayValue('Best quality')
  })
})
