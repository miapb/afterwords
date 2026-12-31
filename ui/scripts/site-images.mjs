// The pictures on the download page (../site) and in README.md, from the mock mode's invented sample data:
// node scripts/site-images.mjs [name-filter]
// Writes ../site/images/<name>-light.webp and <name>-dark.webp, twice the pixels. Needs Playwright the
// same way as docs-images.mjs does, and takes the same PW_CHANNEL and SCREENSHOT_PORT.
import { writeFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'
import { toWebp } from './to-webp.mjs'

const require = createRequire(import.meta.url)
const { chromium } = require('playwright')

const root = fileURLToPath(new URL('..', import.meta.url))
const outDir = fileURLToPath(new URL('../../site/images/', import.meta.url))
const port = Number(process.env.SCREENSHOT_PORT ?? 5181)
const filter = process.argv[2] ?? ''

const hideMenu = (page) => page.getByRole('button', { name: 'Hide the side menu' }).click()

/** Puts four sample meetings in a series, with a decision that changed and one that was dropped. */
async function seedDecisions(page) {
  await page.evaluate(async () => {
    const send = async (method, path, body) => {
      const response = await fetch(`http://127.0.0.1:8766${path}`, {
        method,
        headers: { authorization: 'Bearer mock-token-not-secret', 'content-type': 'application/json' },
        body: JSON.stringify(body),
      })
      if (!response.ok) throw new Error(`${path}: ${response.status}`)
      return response.status === 204 ? null : response.json()
    }
    const series = await send('POST', '/series', { name: 'Release planning' })
    const [budget, workshop, steering, sync] = [8, 11, 10, 1]
    for (const id of [budget, workshop, steering, sync]) await send('PUT', `/meetings/${id}/series`, { series_id: series.id })
    const decide = (meeting, body) => send('POST', `/meetings/${meeting}/decisions`, body)
    const release = await decide(budget, { kind: 'agreed', text: 'The release ships in February.' })
    const releaseId = release.recorded[0].decision_id
    const notes = await decide(workshop, { kind: 'agreed', text: 'Old notes are moved by hand.', person: 'Sam' })
    const notesId = notes.recorded.at(-1).decision_id
    await decide(steering, { kind: 'changed', decision_id: releaseId, text: 'The release ships in March.', person: 'Emma' })
    await decide(sync, { kind: 'dropped', decision_id: notesId, text: 'Old notes are moved by hand.' })
    await decide(sync, { kind: 'agreed', text: 'The export dialog moves to the next release.' })
    globalThis.location.hash = `#/decisions/${series.id}`
  })
  await page.getByRole('heading', { name: 'Release planning' }).waitFor()
  if (page.viewportSize().width > 800) await hideMenu(page)
  await page.getByRole('button', { name: /^D-1/ }).click()
}

/** From y down to just above the given text, so no row is cut through. */
const until = (text, { x, y, width }) => async (page) => {
  const box = await page.getByText(text).first().boundingBox()
  return { x, y, width, height: Math.round(box.y - 9 - y) }
}

// A tall window with a clip leaves the floating recording button out of a detail picture.
const SHOTS = [
  { name: 'meeting', path: '/#/meetings/1', width: 1360, height: 800, act: hideMenu, clip: until('Open questions', { x: 0, y: 0, width: 1350 }) },
  { name: 'meeting-phone', path: '/#/meetings/1', width: 740, height: 860, clip: until('Open questions', { x: 0, y: 0, width: 740 }) },
  {
    name: 'action-items',
    path: '/#/action-items',
    width: 1000,
    height: 1100,
    act: hideMenu,
    clip: until('Skrive migreringen', { x: 0, y: 60, width: 988 }),
  },
  {
    name: 'action-items-phone',
    path: '/#/action-items',
    width: 640,
    height: 1100,
    clip: until('Write empty-state text', { x: 24, y: 60, width: 606 }),
  },
  {
    name: 'decision-log',
    path: '/#/',
    width: 900,
    height: 1100,
    act: seedDecisions,
    clip: () => ({ x: 0, y: 60, width: 888, height: 622 }),
  },
  { name: 'decision-log-phone', path: '/#/', width: 700, height: 1100, act: seedDecisions, clip: () => ({ x: 0, y: 60, width: 690, height: 700 }) },
  {
    name: 'differences',
    path: '/#/meetings/10?tab=comparison',
    width: 1000,
    height: 1500,
    act: hideMenu,
    clip: async (page) => {
      const box = await page.getByRole('heading', { name: 'Differences' }).boundingBox()
      return { x: 24, y: box.y - 20, width: 716, height: 446 }
    },
  },
  {
    name: 'differences-phone',
    path: '/#/meetings/10?tab=comparison',
    width: 700,
    height: 1500,
    clip: async (page) => {
      const { y } = await page.getByRole('heading', { name: 'Differences' }).boundingBox()
      return until('Where the pilot starts', { x: 24, y: Math.round(y - 20), width: 660 })(page)
    },
  },
]

const server = await createServer({
  root,
  mode: 'mock',
  logLevel: 'warn',
  server: { port, strictPort: true, host: '127.0.0.1' },
})
await server.listen()

const browser = await chromium.launch({ channel: process.env.PW_CHANNEL ?? 'msedge' })
try {
  for (const shot of SHOTS) {
    if (filter && !shot.name.includes(filter)) continue
    for (const colorScheme of ['light', 'dark']) {
      const context = await browser.newContext({
        viewport: { width: shot.width, height: shot.height },
        deviceScaleFactor: 2,
        colorScheme,
        locale: 'en-GB',
        timezoneId: 'Europe/Oslo',
      })
      const page = await context.newPage()
      page.on('pageerror', (error) => console.error(`page error: ${error.message}`))
      await page.goto(`http://127.0.0.1:${port}${shot.path}`)
      await page.waitForSelector('main')
      await page.waitForLoadState('networkidle')
      await page.waitForTimeout(400)
      if (shot.act) await shot.act(page)
      await page.mouse.move(0, 0)
      await page.waitForTimeout(700)
      const file = `${outDir}${shot.name}-${colorScheme}.webp`
      await writeFile(file, await toWebp(page, await page.screenshot({ clip: await shot.clip?.(page) })))
      console.log(file)
      await context.close()
    }
  }
} finally {
  await browser.close()
  await server.close()
}
