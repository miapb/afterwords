import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useSettings } from '../api/queries'
import { AskFirst } from './AskFirst'
import { askForMicrophone, openPhoneSettings } from './recorder'

vi.mock('@tauri-apps/api/core', () => ({ isTauri: () => true }))
vi.mock('../api/queries', () => ({ useSettings: vi.fn() }))
vi.mock('./recorder', () => ({ askForMicrophone: vi.fn(), openPhoneSettings: vi.fn() }))

function ask(microphone: boolean, remind = true) {
  vi.mocked(askForMicrophone).mockResolvedValue({ microphone, notifications: true })
  vi.mocked(useSettings).mockReturnValue({ data: { remind_to_tell_others: remind } } as ReturnType<typeof useSettings>)
  const onStart = vi.fn()
  const onCancel = vi.fn()
  render(<AskFirst how={{}} onStart={onStart} onCancel={onCancel} />)
  return { onStart, onCancel, user: userEvent.setup() }
}

describe('before a recording on a phone', () => {
  it('leads to the settings when the microphone is refused, and does not start', async () => {
    vi.mocked(openPhoneSettings).mockResolvedValue(null)
    const { onStart, onCancel, user } = ask(false)
    await user.click(await screen.findByRole('button', { name: 'Open Settings' }))
    expect(openPhoneSettings).toHaveBeenCalled()
    await vi.waitFor(() => expect(onCancel).toHaveBeenCalled())
    expect(onStart).not.toHaveBeenCalled()
  })

  it('starts at once when nobody wants the reminder', async () => {
    const { onStart } = ask(true, false)
    await vi.waitFor(() => expect(onStart).toHaveBeenCalledWith({}, false))
  })
})
