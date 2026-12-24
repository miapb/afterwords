import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import { E2E, PYTHON } from './paths.ts'
import type { Sound } from './sound.ts'

/** Windows with the sound card and the microphone of windows/sound.ps1, which are the machine's defaults. */
export class WindowsSound implements Sound {
  readonly env = {}

  constructor() {
    // Anywhere else these are somebody's own microphone and sound.
    if (!process.env.GITHUB_ACTIONS) throw new Error('On Windows the recordings are only tested on a GitHub machine: Actions > Installed Windows app')
  }

  async play(mic: string, system: string) {
    const devices = ['Speakers (VB-Audio Virtual Cable)', mic, 'Speakers (Scream (WDM))', system]
    const player = spawn(PYTHON, [join(E2E, 'windows', 'play.py'), ...devices], { stdio: ['ignore', 'pipe', 'inherit'] })
    const over = once(player, 'exit').then(() => undefined)
    const first = await Promise.race([once(createInterface({ input: player.stdout }), 'line'), over])
    if (!first) throw new Error('The scene could not be played')
    return { started: Date.now(), over, stop: () => void player.kill() }
  }

  unplug(): never {
    throw new Error('This machine has only one microphone')
  }

  async stop() {}
}
