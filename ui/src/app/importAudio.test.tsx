import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http } from 'msw'
import { MOCK_CONNECTION } from '../api/connection'
import { resetClient } from '../api/client'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

type DragHandler = (state: 'over' | 'left' | 'dropped', paths: string[]) => void
const shell = vi.hoisted(() => ({
  canPickFile: vi.fn(() => false),
  pickAudioFile: vi.fn<() => Promise<string | null>>(),
  onFileDrag: vi.fn<(handler: DragHandler) => Promise<() => void>>(() => Promise.resolve(() => undefined)),
}))
vi.mock('../shell/shell', async (original) => ({ ...(await original<typeof import('../shell/shell')>()), ...shell }))

let stop: (() => void) | null = null
const url = (path: string) => `${MOCK_CONNECTION.baseUrl}${path}`

afterEach(() => {
  stop?.()
  stop = null
  window.location.hash = ''
  localStorage.clear()
  shell.canPickFile.mockReturnValue(false)
  shell.pickAudioFile.mockReset()
  shell.onFileDrag.mockClear()
})

function renderApp() {
  const { server, db } = createMockServer('default')
  server.listen({ onUnhandledFrame: 'error' })
  resetClient()
  window.location.hash = '#/'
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
  return { db, server, user: userEvent.setup() }
}

async function openImport(user: ReturnType<typeof userEvent.setup>) {
  await screen.findAllByText('Weekly sync: release planning')
  await user.click(screen.getByRole('button', { name: 'More ways to start' }))
  await user.click(screen.getByRole('menuitem', { name: /^From an audio file/ }))
}

describe('importing an audio file', () => {
  it('takes a file dropped on the desktop window and refuses other kinds', async () => {
    shell.canPickFile.mockReturnValue(true)
    shell.pickAudioFile.mockResolvedValue('C:/Recordings/board.mp3')
    const { user } = renderApp()
    await openImport(user)
    const dialog = await screen.findByRole('dialog', { name: 'Import an audio file' })
    const drag = shell.onFileDrag.mock.calls.at(-1)?.[0]
    if (!drag) throw new Error('the dialog does not listen for drops')

    act(() => drag('dropped', ['C:/Recordings/notes.docx']))
    expect(within(dialog).getByRole('alert')).toHaveTextContent('That is not a WAV, MP3, FLAC, OGG, M4A or MP4 file.')
    expect(within(dialog).getByLabelText('File')).toHaveValue('C:/Recordings/board.mp3')

    act(() => drag('dropped', ['C:/Recordings/retro.OGG']))
    expect(within(dialog).getByLabelText('File')).toHaveValue('C:/Recordings/retro.OGG')
    expect(within(dialog).queryByRole('alert')).not.toBeInTheDocument()

    act(() => drag('dropped', ['C:/Recordings/New Recording 7.m4a']))
    expect(within(dialog).getByLabelText('File')).toHaveValue('C:/Recordings/New Recording 7.m4a')

    act(() => drag('dropped', ['C:/Recordings/notes.docx']))
    await user.type(within(dialog).getByLabelText('File'), 'x')
    expect(within(dialog).queryByRole('alert')).not.toBeInTheDocument()
  })

  it.each(['chosen', 'dropped'])('keeps a file that was %s in the dialog after a click outside', async (way) => {
    shell.canPickFile.mockReturnValue(true)
    shell.pickAudioFile.mockResolvedValueOnce('C:/Recordings/board.mp3').mockResolvedValue('C:/Recordings/retro.ogg')
    const { user } = renderApp()
    const clickOutside = (dialog: HTMLElement) => {
      dialog.getBoundingClientRect = () => new DOMRect(200, 200, 400, 300)
      fireEvent.mouseDown(dialog, { clientX: 20, clientY: 20 })
      fireEvent.click(dialog, { clientX: 20, clientY: 20 })
    }
    await openImport(user)
    const dialog = await screen.findByRole('dialog', { name: 'Import an audio file' })
    if (way === 'chosen') await user.click(within(dialog).getByRole('button', { name: 'Choose file' }))
    else act(() => shell.onFileDrag.mock.calls.at(-1)?.[0]('dropped', ['C:/Recordings/retro.ogg']))
    expect(within(dialog).getByLabelText('File')).toHaveValue('C:/Recordings/retro.ogg')
    clickOutside(dialog)
    expect(within(dialog).getByLabelText('File')).toHaveValue('C:/Recordings/retro.ogg')

    // The next import starts afresh.
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await openImport(user)
    clickOutside(await screen.findByRole('dialog', { name: 'Import an audio file' }))
    expect(screen.queryByRole('dialog', { name: 'Import an audio file' })).not.toBeInTheDocument()
  })

  it('imports the file picked in the desktop window and opens the meeting', async () => {
    shell.canPickFile.mockReturnValue(true)
    shell.pickAudioFile.mockResolvedValue('C:/Recordings/board.mp3')
    const { user, db } = renderApp()
    await openImport(user)
    const dialog = await screen.findByRole('dialog', { name: 'Import an audio file' })
    expect(within(dialog).getByLabelText('File')).toHaveValue('C:/Recordings/board.mp3')
    await user.type(within(dialog).getByLabelText('Title'), 'Board meeting')
    await user.selectOptions(within(dialog).getByLabelText('Meeting type'), 'Retro')
    await user.click(within(dialog).getByRole('button', { name: 'Import and transcribe' }))

    expect(await screen.findByRole('heading', { name: 'Board meeting', level: 1 })).toBeInTheDocument()
    const meeting = db.meetings.find((m) => m.title === 'Board meeting')
    expect(meeting).toMatchObject({ space: db.settings.default_space, recorded: true, type_id: db.templates.find((t) => t.label === 'Retro')?.id })
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Import an audio file' })).not.toBeInTheDocument())
  })

  it('opens nothing when the file dialog is cancelled', async () => {
    shell.canPickFile.mockReturnValue(true)
    shell.pickAudioFile.mockResolvedValue(null)
    const { user } = renderApp()
    await openImport(user)
    await waitFor(() => expect(shell.pickAudioFile).toHaveBeenCalled())
    expect(screen.queryByRole('dialog', { name: 'Import an audio file' })).not.toBeInTheDocument()
  })

  it('takes a typed path in a browser tab and shows why a file is refused', async () => {
    const { user, db } = renderApp()
    const before = db.meetings.length
    await openImport(user)
    const dialog = await screen.findByRole('dialog', { name: 'Import an audio file' })
    expect(within(dialog).queryByRole('button', { name: 'Choose file' })).not.toBeInTheDocument()
    const start = within(dialog).getByRole('button', { name: 'Import and transcribe' })
    expect(start).toBeDisabled()
    await user.type(within(dialog).getByLabelText('File'), 'C:/Recordings/call.wma')
    await user.click(start)
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Not imported: Only WAV, MP3, FLAC, OGG, M4A, MP4 files can be imported.')
    expect(db.meetings).toHaveLength(before)
  })

  it('keeps copying after the dialog is closed and lists the meeting without opening it', async () => {
    const { user, server } = renderApp()
    let finish: () => void = () => undefined
    const copying = new Promise<void>((resolve) => (finish = resolve))
    server.use(http.post(url('/meetings/import'), () => copying.then(() => undefined)))
    await openImport(user)
    const dialog = await screen.findByRole('dialog', { name: 'Import an audio file' })
    await user.type(within(dialog).getByLabelText('File'), 'C:/Recordings/late.wav')
    await user.click(within(dialog).getByRole('button', { name: 'Import and transcribe' }))

    expect(await within(dialog).findByRole('status')).toHaveTextContent('Closing this dialog does not stop the import.')
    await user.click(within(dialog).getByRole('button', { name: 'Close' }))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Import an audio file' })).not.toBeInTheDocument())

    finish()
    expect(await screen.findAllByText('Import late')).not.toHaveLength(0)
    expect(screen.queryByRole('heading', { name: 'Import late', level: 1 })).not.toBeInTheDocument()
  })
})
