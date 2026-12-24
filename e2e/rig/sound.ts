import { execFileSync, spawn, type ChildProcess } from 'node:child_process'
import { once } from 'node:events'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

/** A computer with a headset and nobody at it: what a test plays is what its microphone and its speakers hear. */
export interface Sound {
  /** What the service needs to find these devices. */
  readonly env: NodeJS.ProcessEnv
  /** Plays both files at once. Gives the moment they started, and ends when they are over or stopped. */
  play(mic: string, system: string): Promise<{ started: number; over: Promise<void>; stop: () => void }>
  /** Takes the headset away, so that the computer goes on with its built-in microphone. */
  unplug(): void
  stop(): Promise<void>
}

/** Linux: a PulseAudio server for this test alone, so nothing is heard and nothing of the PC is recorded. */
export class PulseSound implements Sound {
  readonly env: NodeJS.ProcessEnv
  readonly #folder: string
  readonly #server: ChildProcess
  #headset = ''

  private constructor(folder: string) {
    this.#folder = folder
    this.env = {
      PULSE_SERVER: `unix:${join(folder, 'pulse')}`,
      XDG_RUNTIME_DIR: folder,
      PULSE_RUNTIME_PATH: folder,
      PULSE_STATE_PATH: folder,
      // Nothing listens there, so this server never talks to the desktop's own.
      DBUS_SESSION_BUS_ADDRESS: `unix:path=${join(folder, 'no-bus')}`,
    }
    // Without norewinds, a device takes its sound two seconds at a time, and hears a test up to two seconds late.
    const modules = [
      `module-native-protocol-unix auth-anonymous=1 socket=${join(folder, 'pulse')}`,
      'module-null-sink sink_name=speakers norewinds=1 sink_properties=device.description=Speakers',
      'module-null-sink sink_name=voice norewinds=1',
      'module-remap-source source_name=builtin master=voice.monitor source_properties=device.description=Built-in',
    ]
    this.#server = spawn('pulseaudio', ['--daemonize=no', '--exit-idle-time=-1', '-n', ...modules.flatMap((module) => ['-L', module])], {
      env: { ...process.env, ...this.env },
      stdio: 'ignore',
    })
  }

  static async start() {
    // Not in the test's folder: the path of a socket may only be about 100 characters long.
    const sound = new PulseSound(mkdtempSync(join(tmpdir(), 'aw-sound-')))
    try {
      await sound.#ready()
    } catch (error) {
      await sound.stop()
      throw error
    }
    return sound
  }

  async #ready() {
    let problem = null as Error | null
    this.#server.on('error', (error) => (problem = error))
    for (let tries = 0; ; tries++) {
      try {
        this.#pactl('info')
        break
      } catch (error) {
        if (problem) throw new Error('The recording tests need PulseAudio, see e2e/README.md', { cause: problem })
        if (tries > 50) throw error
        await new Promise((resolve) => setTimeout(resolve, 100))
      }
    }
    this.#headset = this.#pactl('load-module', 'module-remap-source', 'source_name=headset', 'master=voice.monitor', 'source_properties=device.description=Headset').trim()
    this.#pactl('set-default-sink', 'speakers')
    this.#pactl('set-default-source', 'headset')
  }

  async play(mic: string, system: string) {
    const players = Object.entries({ voice: mic, speakers: system }).map(([device, file]) =>
      spawn('paplay', [`--device=${device}`, file], { env: { ...process.env, ...this.env }, stdio: 'ignore' }),
    )
    const over = Promise.all(players.map((player) => once(player, 'exit'))).then(() => undefined)
    await Promise.all(players.map((player) => once(player, 'spawn')))
    return { started: Date.now(), over, stop: () => players.forEach((player) => player.kill()) }
  }

  unplug() {
    this.#pactl('unload-module', this.#headset)
    this.#pactl('set-default-source', 'builtin')
  }

  async stop() {
    // It still writes in its folder while it ends. Without a number it never started.
    if (this.#server.pid !== undefined && this.#server.exitCode === null && this.#server.signalCode === null) {
      this.#server.kill()
      await once(this.#server, 'exit')
    }
    rmSync(this.#folder, { recursive: true, force: true })
  }

  #pactl(...args: string[]) {
    return execFileSync('pactl', args, { env: { ...process.env, ...this.env }, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] })
  }
}
