import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { createServer, type Server } from 'node:http'
import type { AddressInfo } from 'node:net'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { chromium } from '@playwright/test'

/**
 * What a call does in a page: two ends of a real connection, with the computer's microphone at this end and a tone from
 * the other. The page asks what to do, so that a browser needs no remote control.
 */
const PAGE = `<!doctype html><title>Secret meeting title</title><script>
let track, sender, near, far, out, sound
const steps = {
  async join() {
    near = new RTCPeerConnection(); far = new RTCPeerConnection()
    near.onicecandidate = (e) => e.candidate && far.addIceCandidate(e.candidate)
    far.onicecandidate = (e) => e.candidate && near.addIceCandidate(e.candidate)
    near.ontrack = (e) => { out = new Audio(); out.srcObject = new MediaStream([e.track]); out.play() }
    sound = new AudioContext()
    const tone = sound.createOscillator(), send = sound.createMediaStreamDestination()
    tone.connect(send); tone.start(); far.addTrack(send.stream.getTracks()[0], send.stream)
    await steps.takeMicrophone()
    await near.setLocalDescription(); await far.setRemoteDescription(near.localDescription)
    await far.setLocalDescription(); await near.setRemoteDescription(far.localDescription)
  },
  async takeMicrophone() {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    track = stream.getTracks()[0]
    if (sender) await sender.replaceTrack(track); else sender = near.addTrack(track, stream)
  },
  async letGoOfMicrophone() { track.stop(); await sender.replaceTrack(null) },
  async leave() {
    track.stop(); near.close(); far.close(); await sound.close()
    out.pause(); out.srcObject = null; sender = track = null
  },
}
async function run() {
  for (;;) {
    const step = await (await fetch('/next')).text()
    const failed = step ? await steps[step]().then(() => '', String) : ''
    if (step) await fetch('/done', { method: 'POST', body: failed })
    else await new Promise((again) => setTimeout(again, 100))
  }
}
run()
</script>`

type Step = 'join' | 'letGoOfMicrophone' | 'takeMicrophone' | 'leave'

/** A pretend call in a real browser, with the real microphone and speakers of the machine. */
export class BrowserCall {
  readonly #server: Server
  #waiting = ''
  #finished: (failed: string) => void = () => undefined
  #close: () => Promise<void> = () => Promise.resolve()

  private constructor() {
    this.#server = createServer((request, response) => {
      if (request.url === '/next') {
        response.end(this.#waiting)
        this.#waiting = ''
      } else if (request.url === '/done') {
        let failed = ''
        request.on('data', (part) => (failed += String(part)))
        request.on('end', () => {
          response.end()
          this.#finished(failed)
        })
      } else {
        response.setHeader('content-type', 'text/html')
        response.end(PAGE)
      }
    })
  }

  /** `browser` is a channel of Playwright's, such as msedge, or the path of a Firefox. */
  static async open(browser: string, env: NodeJS.ProcessEnv) {
    const call = new BrowserCall()
    call.#server.listen(0, '127.0.0.1')
    await once(call.#server, 'listening')
    const address = `http://localhost:${(call.#server.address() as AddressInfo).port}/`
    const open = /firefox/i.test(browser) ? openFirefox : openChromium
    call.#close = await open(browser, address, { ...process.env, ...env })
    return call
  }

  async do(step: Step) {
    const failed = await new Promise<string>((resolve) => {
      this.#finished = resolve
      this.#waiting = step
      setTimeout(() => resolve('the page did not answer'), 30_000).unref()
    })
    if (failed) throw new Error(`${step}: ${failed}`)
  }

  async close() {
    await this.#close()
    this.#server.closeAllConnections()
    this.#server.close()
  }
}

async function openChromium(channel: string, address: string, env: NodeJS.ProcessEnv) {
  const browser = await chromium.launch({
    channel,
    env: env as Record<string, string>,
    // The call has to be heard: Playwright mutes a browser without a window.
    ignoreDefaultArgs: ['--mute-audio'],
    args: ['--use-fake-ui-for-media-stream', '--autoplay-policy=no-user-gesture-required'],
  })
  await (await browser.newPage()).goto(address)
  return () => browser.close()
}

async function openFirefox(path: string, address: string, env: NodeJS.ProcessEnv) {
  const profile = mkdtempSync(join(tmpdir(), 'aw-firefox-'))
  const choices = {
    'media.navigator.permission.disabled': true,
    'media.autoplay.default': 0,
    'browser.shell.checkDefaultBrowser': false,
    'browser.aboutwelcome.enabled': false,
    'datareporting.policy.dataSubmissionEnabled': false,
  }
  const lines = Object.entries(choices).map(([name, value]) => `user_pref(${JSON.stringify(name)}, ${JSON.stringify(value)});`)
  writeFileSync(join(profile, 'user.js'), lines.join('\n'))
  const firefox = spawn(path, ['-headless', '-no-remote', '-profile', profile, address], { env, stdio: 'ignore' })
  await once(firefox, 'spawn')
  return async () => {
    if (firefox.exitCode === null) {
      firefox.kill()
      await once(firefox, 'exit')
    }
    // Its other processes can still write there for a moment.
    rmSync(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 300 })
  }
}
