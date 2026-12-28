export interface PendingDelete {
  id: number
  title: string
  /** The delete has been sent; it can no longer be undone. */
  sending: boolean
}

export interface DeleteFailure {
  id: number
  title: string
  error: unknown
}

export interface PendingDeletesState {
  pending: readonly PendingDelete[]
  failure: DeleteFailure | null
}

interface Options {
  remove: (meetingId: number) => Promise<void>
  delayMs?: number
}

export const UNDO_MS = 6000

/**
 * Deletes that wait so they can be undone. The meeting is hidden at once; the service's delete is
 * sent when the wait is over, or at once by flushAll when the window closes.
 */
export class PendingDeletes {
  private readonly timers = new Map<number, ReturnType<typeof setTimeout>>()
  private readonly listeners = new Set<() => void>()
  private readonly remove: Options['remove']
  private readonly delayMs: number
  private held = false
  private state: PendingDeletesState = { pending: [], failure: null }

  constructor({ remove, delayMs = UNDO_MS }: Options) {
    this.remove = remove
    this.delayMs = delayMs
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  get = (): PendingDeletesState => this.state

  isHidden(meetingId: number): boolean {
    return this.state.pending.some((p) => p.id === meetingId)
  }

  schedule(meetingId: number, title: string) {
    if (this.isHidden(meetingId)) return
    this.set({ pending: [...this.state.pending, { id: meetingId, title, sending: false }], failure: null })
    if (!this.held) this.startTimer(meetingId)
  }

  /** Nothing is sent while the person is on Undo; flushAll still sends when the window closes. */
  hold() {
    this.held = true
    for (const { id } of this.state.pending) this.clearTimer(id)
  }

  /** The person left Undo, so the wait starts again from the beginning. */
  release() {
    if (!this.held) return
    this.held = false
    for (const { id, sending } of this.state.pending) if (!sending) this.startTimer(id)
  }

  /** False when it is too late: the delete was already sent. */
  undo(meetingId: number): boolean {
    const entry = this.state.pending.find((p) => p.id === meetingId)
    if (!entry || entry.sending) return false
    this.clearTimer(meetingId)
    this.set({ ...this.state, pending: this.state.pending.filter((p) => p.id !== meetingId) })
    return true
  }

  /** Undoes every delete not yet sent; returns their ids. */
  undoAll(): number[] {
    const waiting = this.state.pending.filter((p) => !p.sending).map((p) => p.id)
    for (const id of waiting) this.clearTimer(id)
    if (waiting.length > 0) this.set({ ...this.state, pending: this.state.pending.filter((p) => p.sending) })
    return waiting
  }

  dismissFailure() {
    if (this.state.failure) this.set({ ...this.state, failure: null })
  }

  /** Sends every waiting delete now; true when the service did all of them. */
  async flushAll(): Promise<boolean> {
    const waiting = this.state.pending.filter((p) => !p.sending).map((p) => p.id)
    const results = await Promise.all(waiting.map((id) => this.send(id)))
    return results.every(Boolean)
  }

  private async send(meetingId: number): Promise<boolean> {
    const entry = this.state.pending.find((p) => p.id === meetingId)
    if (!entry || entry.sending) return true
    this.clearTimer(meetingId)
    this.set({ ...this.state, pending: this.state.pending.map((p) => (p.id === meetingId ? { ...p, sending: true } : p)) })
    try {
      await this.remove(meetingId)
      this.set({ ...this.state, pending: this.state.pending.filter((p) => p.id !== meetingId) })
      return true
    } catch (error) {
      this.set({
        pending: this.state.pending.filter((p) => p.id !== meetingId),
        failure: isGone(error) ? null : { id: meetingId, title: entry.title, error },
      })
      return isGone(error)
    }
  }

  private startTimer(meetingId: number) {
    this.timers.set(
      meetingId,
      setTimeout(() => void this.send(meetingId), this.delayMs),
    )
  }

  private clearTimer(meetingId: number) {
    clearTimeout(this.timers.get(meetingId))
    this.timers.delete(meetingId)
  }

  private set(next: PendingDeletesState) {
    this.state = next
    // Undo is gone from the page then, and a button that is taken away does not always say it lost the focus.
    if (next.pending.every((p) => p.sending)) this.held = false
    for (const listener of this.listeners) listener()
  }
}

export function isGone(error: unknown): boolean {
  return typeof error === 'object' && error !== null && 'status' in error && error.status === 404
}
