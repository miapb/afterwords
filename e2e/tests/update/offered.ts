import { mkdirSync } from 'node:fs'
import { basename, resolve } from 'node:path'
import { test as base } from '../../rig/app.ts'
import { offerUpdate, VERSION } from '../../rig/update-offer.ts'

/** The installer of this version, which is what the app is offered, under another number. */
const SETUP = resolve(process.env.E2E_UPDATE ?? '')
export const THIS_VERSION = /_(\d[\w.-]*?)_/.exec(basename(SETUP))?.[1] ?? ''

/** An installed app that is offered this version as the update `offered`. */
export const test = base.extend<{ offered: string; offer: Awaited<ReturnType<typeof offerUpdate>> }>({
  offered: [VERSION, { option: true }],
  offer: async ({ offered }, use, testInfo) => {
    const folder = testInfo.outputPath('offer')
    mkdirSync(folder, { recursive: true })
    const offer = await offerUpdate(SETUP, folder, offered)
    await use(offer)
    offer.stop()
  },
  // The installer opens the new app without what the test told the old one, so the meetings are where they are
  // for everyone.
  env: async ({ offer }, use) => use({ ...offer.env, MEETINGNOTES_DATA_DIR: undefined }),
  start: 'new',
})
