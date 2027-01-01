import { invoke } from '@tauri-apps/api/core'
import { PHONE_BASE_URL, phoneFetch, readAnswer } from './request'

vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn() }))

/** As `phone/service/src/commands.rs` writes it. */
function answer(status: number, headers: [string, string][], body: string): ArrayBuffer {
  const head = new TextEncoder().encode(JSON.stringify([status, headers]))
  const text = new TextEncoder().encode(body)
  const all = new Uint8Array(4 + head.length + text.length)
  new DataView(all.buffer).setUint32(0, head.length)
  all.set(head, 4)
  all.set(text, 4 + head.length)
  return all.buffer
}

describe('asking the service inside the phone’s app', () => {
  it('passes the request on and reads the answer', async () => {
    vi.mocked(invoke).mockResolvedValue(answer(200, [['content-type', 'application/json'], ['etag', '"3"']], '{"title":"Møte on this PC"}'))
    const response = await phoneFetch(
      new Request(`${PHONE_BASE_URL}/meetings/1?full=1`, { method: 'PATCH', headers: { 'content-type': 'application/json', 'if-match': '"2"' }, body: '{"title":"Møte"}' }),
    )
    const [command, body, options] = vi.mocked(invoke).mock.calls[0] ?? []
    expect(command).toBe('plugin:service|request')
    expect(new TextDecoder().decode(body as Uint8Array)).toBe('{"title":"Møte"}')
    expect(options).toEqual({
      headers: { 'x-method': 'PATCH', 'x-path': '/meetings/1?full=1', 'x-content-type': 'application/json', 'x-if-match': '"2"' },
    })
    expect(response.headers.get('etag')).toBe('"3"')
    // What people wrote stays as it is.
    expect(await response.json()).toEqual({ title: 'Møte on this PC' })
  })

  it('reads an answer that comes as numbers', async () => {
    vi.mocked(invoke).mockResolvedValue([...new Uint8Array(answer(200, [], '[]'))])
    expect(await (await phoneFetch(new Request(`${PHONE_BASE_URL}/meetings`))).json()).toEqual([])
  })

  it('says phone in what went wrong', async () => {
    const response = readAnswer(answer(409, [], '{"detail":"The model is not on this PC."}'))
    expect(response.status).toBe(409)
    expect(await response.json()).toEqual({ detail: 'The model is not on this phone.' })
  })

  it('reads an answer without a body', async () => {
    const response = readAnswer(answer(204, [], ''))
    expect(response.status).toBe(204)
    expect(await response.text()).toBe('')
  })
})
