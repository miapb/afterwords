import { MOCK_CONNECTION } from '../api/connection'
import { createMockServer } from '../mocks/node'
import { requests } from '../mocks/requests'

describe('the requests of a test', () => {
  it('stay in the test, also after the mock service stopped', async () => {
    const url = `${MOCK_CONNECTION.baseUrl}/nobody-knows`
    const ask = () => fetch(url, { headers: { authorization: `Bearer ${MOCK_CONNECTION.token}` } })
    // The words of setup.ts. The mock service says "fetch failed".
    await expect(ask()).rejects.toThrow('Failed to fetch')
    const { server } = createMockServer()
    server.listen({ onUnhandledFrame: 'error' })
    await expect(ask()).rejects.toThrow('fetch failed')
    // Left here, it would fail the test.
    expect(requests.unanswered.splice(0)).toEqual([`GET ${url}`])
    server.close()
    await expect(ask()).rejects.toThrow('Failed to fetch')
  })
})
