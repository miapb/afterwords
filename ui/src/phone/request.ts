import { invoke } from '@tauri-apps/api/core'
import { forPhone } from './words'

/** Not an address: on a phone the service runs inside the app and has no port. */
export const PHONE_BASE_URL = 'http://phone.invalid'

const PASSED_ON = ['content-type', 'accept', 'if-match', 'if-none-match']
const WITHOUT_BODY = [204, 304]

/** As `fetch`, to the service inside the app. The command is in `phone/service/src/commands.rs`. */
export async function phoneFetch(request: Request): Promise<Response> {
  const { pathname, search } = new URL(request.url)
  const headers: Record<string, string> = { 'x-method': request.method, 'x-path': pathname + search }
  for (const name of PASSED_ON) {
    const value = request.headers.get(name)
    if (value !== null) headers[`x-${name}`] = value
  }
  const answer = await invoke<ArrayBuffer | number[]>('plugin:service|request', new Uint8Array(await request.arrayBuffer()), { headers })
  // An iPhone gives a list of numbers when the quick way between the page and the app failed.
  return readAnswer(Array.isArray(answer) ? Uint8Array.from(answer).buffer : answer)
}

/** Four bytes with the length of the head, the head as JSON, then the body. */
export function readAnswer(answer: ArrayBuffer): Response {
  const length = new DataView(answer).getUint32(0)
  const [status, headers] = JSON.parse(new TextDecoder().decode(new Uint8Array(answer, 4, length))) as [number, [string, string][]]
  if (WITHOUT_BODY.includes(status)) return new Response(null, { status, headers })
  const body = new Uint8Array(answer, 4 + length)
  // Only what went wrong is in the service's own words; the rest is what people said and wrote.
  return new Response(status >= 400 ? forPhone(new TextDecoder().decode(body)) : body, { status, headers })
}
