import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { PendingDeletes, UNDO_MS } from '../../lib/pendingDeletes'
import { DeleteToast } from './DeleteToast'
import { PendingDeletesContext } from './pendingDeletesContext'

describe('the message after Delete', () => {
  beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }))
  afterEach(() => vi.useRealTimers())

  function setup() {
    const remove = vi.fn(() => Promise.resolve())
    const deletes = new PendingDeletes({ remove })
    render(
      <PendingDeletesContext value={deletes}>
        <DeleteToast onUndone={() => undefined} focusAfter={() => undefined} />
        <button type="button">Elsewhere</button>
      </PendingDeletesContext>,
    )
    act(() => deletes.schedule(5, 'Retro'))
    const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))
    return { remove, wait, user: userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) }) }
  }

  it('stays while the keyboard is on Undo, and closes some time after it left', async () => {
    const { remove, wait, user } = setup()
    await user.tab()
    expect(screen.getByRole('button', { name: 'Undo' })).toHaveFocus()
    await wait(UNDO_MS * 5)
    expect(screen.getByRole('button', { name: 'Undo' })).toHaveFocus()
    expect(remove).not.toHaveBeenCalled()

    await user.tab()
    expect(screen.getByRole('button', { name: 'Elsewhere' })).toHaveFocus()
    await wait(UNDO_MS / 2)
    expect(screen.getByRole('button', { name: 'Undo' })).toBeInTheDocument()
    await wait(UNDO_MS)
    expect(screen.queryByRole('button', { name: 'Undo' })).not.toBeInTheDocument()
    expect(remove).toHaveBeenCalledTimes(1)
  })

  it('closes by itself when nobody goes to Undo, though the message took the focus', async () => {
    const { remove, wait } = setup()
    expect(screen.getByRole('status')).toHaveFocus()
    await wait(UNDO_MS)
    expect(screen.queryByRole('button', { name: 'Undo' })).not.toBeInTheDocument()
    expect(remove).toHaveBeenCalledTimes(1)
  })
})
