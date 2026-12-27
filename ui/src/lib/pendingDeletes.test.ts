import { ApiError } from '../api/errors'
import { PendingDeletes, UNDO_MS } from './pendingDeletes'

function setup(remove = vi.fn<(id: number) => Promise<void>>(() => Promise.resolve())) {
  const deletes = new PendingDeletes({ remove })
  return { deletes, remove }
}

describe('PendingDeletes', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('hides the meeting at once and sends the delete when the undo time is over', async () => {
    const { deletes, remove } = setup()
    deletes.schedule(5, 'Retro')
    expect(deletes.isHidden(5)).toBe(true)
    expect(deletes.get().pending).toEqual([{ id: 5, title: 'Retro', sending: false }])
    await vi.advanceTimersByTimeAsync(UNDO_MS - 1)
    expect(remove).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1)
    expect(remove).toHaveBeenCalledWith(5)
    expect(deletes.get().pending).toEqual([])
  })

  it('sends nothing after Undo', async () => {
    const { deletes, remove } = setup()
    const listener = vi.fn()
    deletes.subscribe(listener)
    deletes.schedule(5, 'Retro')
    expect(deletes.undo(5)).toBe(true)
    expect(deletes.isHidden(5)).toBe(false)
    await vi.advanceTimersByTimeAsync(UNDO_MS * 2)
    expect(remove).not.toHaveBeenCalled()
    expect(listener).toHaveBeenCalledTimes(2)
  })

  it('waits while the person is on Undo, and the whole undo time again after that', async () => {
    const { deletes, remove } = setup()
    deletes.schedule(5, 'Retro')
    await vi.advanceTimersByTimeAsync(UNDO_MS - 1)
    deletes.hold()
    deletes.schedule(6, 'Planning')
    await vi.advanceTimersByTimeAsync(UNDO_MS * 10)
    expect(remove).not.toHaveBeenCalled()
    deletes.release()
    await vi.advanceTimersByTimeAsync(UNDO_MS - 1)
    expect(remove).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1)
    expect(remove.mock.calls).toEqual([[5], [6]])
  })

  it('does not hold the next delete after Undo took the button away', async () => {
    const { deletes, remove } = setup()
    deletes.schedule(5, 'Retro')
    deletes.hold()
    expect(deletes.undoAll()).toEqual([5])
    deletes.schedule(6, 'Planning')
    await vi.advanceTimersByTimeAsync(UNDO_MS)
    expect(remove.mock.calls).toEqual([[6]])
  })

  it('cannot undo once the delete is sent', async () => {
    let finish: () => void = () => undefined
    const { deletes } = setup(vi.fn(() => new Promise<void>((resolve) => (finish = resolve))))
    deletes.schedule(5, 'Retro')
    await vi.advanceTimersByTimeAsync(UNDO_MS)
    expect(deletes.get().pending[0]?.sending).toBe(true)
    expect(deletes.undo(5)).toBe(false)
    finish()
    await vi.waitFor(() => expect(deletes.get().pending).toEqual([]))
  })

  it('sends every waiting delete at once when the window closes', async () => {
    const { deletes, remove } = setup()
    deletes.schedule(5, 'Retro')
    deletes.schedule(6, 'Planning')
    expect(await deletes.flushAll()).toBe(true)
    expect(remove.mock.calls).toEqual([[5], [6]])
    await vi.advanceTimersByTimeAsync(UNDO_MS)
    expect(remove).toHaveBeenCalledTimes(2)
  })

  it('shows the meeting again and keeps the reason when the delete fails', async () => {
    const { deletes } = setup(vi.fn(() => Promise.reject(new ApiError(500, 'database is locked'))))
    deletes.schedule(5, 'Retro')
    expect(await deletes.flushAll()).toBe(false)
    expect(deletes.isHidden(5)).toBe(false)
    expect(deletes.get().failure).toMatchObject({ id: 5, title: 'Retro' })
    deletes.dismissFailure()
    expect(deletes.get().failure).toBeNull()
  })

  it('treats a meeting that is already gone as deleted', async () => {
    const { deletes } = setup(vi.fn(() => Promise.reject(new ApiError(404, 'not found'))))
    deletes.schedule(5, 'Retro')
    expect(await deletes.flushAll()).toBe(true)
    expect(deletes.get()).toEqual({ pending: [], failure: null })
  })
})
