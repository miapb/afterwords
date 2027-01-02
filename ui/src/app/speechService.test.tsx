import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { resetClient } from '../api/client'
import { recordingNotice } from '../lib/recordingNotice'
import type { Scenario } from '../mocks/data'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  vi.restoreAllMocks()
  localStorage.clear()
})

function renderApp(hash: string, scenario: Scenario = 'default') {
  const { server, db } = createMockServer(scenario)
  const sent: string[] = []
  server.events.on('request:start', ({ request }) => {
    if (request.method !== 'GET') sent.push(`${request.method} ${new URL(request.url).pathname}`)
  })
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
  return { db, sent, user: userEvent.setup() }
}

const settings = () => screen.findByRole('region', { name: 'Transcription' })
const thisPc = (section: HTMLElement) => within(section).findByRole('radio', { name: /^This PC/ })
const soniox = (section: HTMLElement) => within(section).findByRole('radio', { name: /^Soniox/ })
const question = () => screen.findByRole('dialog', { name: 'Send the sound of your meetings to Soniox?' })

describe('a service that turns speech into text', () => {
  it('is off, and is used only after a key and a yes', async () => {
    const { db, user } = renderApp('#/settings/transcription')
    const section = await settings()
    expect(await thisPc(section)).toBeChecked()
    expect(within(section).getByRole('checkbox', { name: 'Transcribe while recording' })).toBeVisible()

    await user.click(await soniox(section))
    expect(db.settings.transcription).toBe('this_pc')
    expect(screen.queryByRole('dialog')).toBeNull()
    await user.type(within(section).getByLabelText('API key'), 'invented-key-0000')
    await user.click(within(section).getByRole('button', { name: 'Save key' }))

    const dialog = await question()
    expect(dialog).toHaveTextContent('api.soniox.com')
    expect(db.settings.transcription).toBe('this_pc')
    await user.click(within(dialog).getByRole('button', { name: 'Send to Soniox' }))
    await waitFor(() => expect(db.settings.transcription).toBe('soniox'))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(await soniox(section)).toBeChecked()
    // They are about this PC's own transcription.
    await waitFor(() => expect(within(section).queryByRole('checkbox', { name: 'Transcribe while recording' })).toBeNull())
    expect(within(section).queryByRole('combobox', { name: 'Speech model' })).toBeNull()
  })

  it.each(['the button', 'Escape'])('stays off when the question is closed with %s', async (how) => {
    const { db, user, sent } = renderApp('#/settings/transcription')
    db.speechKeySet = true
    const section = await settings()
    await user.click(await soniox(section))
    const dialog = await question()
    if (how === 'Escape') dialog.dispatchEvent(new Event('close'))
    else await user.click(within(dialog).getByRole('button', { name: 'Keep it on this PC' }))
    await waitFor(async () => expect(await thisPc(section)).toBeChecked())
    expect(db.settings.transcription).toBe('this_pc')
    expect(sent.filter((s) => s.includes('speech-service'))).toEqual([])
  })

  it('says when sound is still to be deleted there, also after going back to this PC', async () => {
    const { db } = renderApp('#/settings/transcription')
    db.speechSoundLeft = true
    const section = await settings()
    expect(await within(section).findByText(/Soniox still has sound or text of a meeting/)).toBeVisible()
    expect(await thisPc(section)).toBeChecked()
  })

  it('keeps a refused key out, and says why', async () => {
    const { db, user } = renderApp('#/settings/transcription')
    const section = await settings()
    await user.click(await soniox(section))
    await user.type(within(section).getByLabelText('API key'), 'refused-key-0000')
    await user.click(within(section).getByRole('button', { name: 'Save key' }))
    expect(await within(section).findByText('The service refused the key, so it was not saved.')).toBeVisible()
    expect(db.speechKeySet).toBe(false)
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it.each(['This PC', 'the key'])('goes back at once with %s', async (how) => {
    const { db, user } = renderApp('#/settings/transcription', 'online')
    const section = await settings()
    expect(await soniox(section)).toBeChecked()
    if (how === 'This PC') await user.click(await thisPc(section))
    else {
      await user.click(within(section).getByRole('button', { name: 'Remove' }))
      await user.click(within(await screen.findByRole('dialog', { name: 'Remove the saved key?' })).getByRole('button', { name: 'Remove' }))
    }
    await waitFor(() => expect(db.settings.transcription).toBe('this_pc'))
    await waitFor(async () => expect(await thisPc(section)).toBeChecked())
  })

  it('is named on the page of a running recording and in the notice', async () => {
    const { user } = renderApp('#/meetings/9', 'online')
    const copy = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue(undefined)
    const where = await screen.findByText('After Stop, sound goes to Soniox, text to api.anthropic.com')
    expect(where.parentElement?.title).toMatch(/^After Stop, the parts of the recording with speech are sent to Soniox \(api\.soniox\.com\)/)
    expect(where.parentElement?.title).not.toContain('No sound')
    expect(await screen.findByText('Tell the others that you record, and that Soniox gets the sound')).toBeVisible()
    expect(screen.getByText('After you stop recording, the sound is sent to Soniox, which writes the transcript.')).toBeVisible()
    await user.click(await screen.findByRole('button', { name: 'Copy notice' }))
    expect(copy).toHaveBeenCalledWith(recordingNotice({ name: 'Soniox', host: 'api.soniox.com' }))
    expect(copy.mock.calls[0]?.[0]).toContain('The sound is turned into text by Soniox, a service on the internet.')
  })

  it('is named in the meeting whose sound it got, also when it is no longer used', async () => {
    const { db } = renderApp('#/meetings/1', 'online')
    db.settings.transcription = 'this_pc'
    const where = await screen.findByTitle(/Sound of this meeting was sent to Soniox \(api\.soniox\.com\)/)
    expect(where.title).not.toContain('No sound')
  })

  it.each([
    ['Retry with Soniox', false],
    ['Transcribe on this PC', true],
  ])('leaves the next step to the person after a failure: %s', async (name, here) => {
    const { db, user } = renderApp('#/meetings/3', 'online')
    const status = await screen.findByRole('region', { name: 'Status' })
    expect(status).toHaveTextContent('The Soniox account has no credit left')
    await user.click(await within(status).findByRole('button', { name }))
    await waitFor(() => expect(db.jobs.filter((j) => j.meeting_id === 3).at(-1)).toMatchObject({ step: 'transcribe', on_this_pc: here }))
  })

  it('offers no other way after a failure on this PC', async () => {
    renderApp('#/meetings/3')
    const status = await screen.findByRole('region', { name: 'Status' })
    await within(status).findByRole('button', { name: 'Retry' })
    expect(within(status).queryByRole('button', { name: 'Transcribe on this PC' })).toBeNull()
  })

  it('counts the sound in Usage and cost', async () => {
    renderApp('#/settings/usage', 'online')
    const models = await screen.findByRole('table', { name: 'By model' })
    expect(within(models).getByRole('row', { name: /^stt-async-v6/ })).toHaveTextContent('51 min–About $0.09')
    expect(within(screen.getByRole('table', { name: 'By what it was for' })).getByRole('row', { name: /^Transcription/ })).toBeVisible()
  })
})
