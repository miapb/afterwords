import { timedFetch, TimeoutError } from './client'

describe('a request that takes too long', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('says that it took too long, not that it was aborted', async () => {
    // As in a browser: the fetch fails at the moment it is aborted.
    vi.stubGlobal(
      'fetch',
      (_: Request, { signal }: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          signal?.addEventListener('abort', () => reject(new DOMException('signal is aborted without reason', 'AbortError')))
        }),
    )
    await expect(timedFetch(10)(new Request('http://127.0.0.1/slow'))).rejects.toBeInstanceOf(TimeoutError)
  })
})
