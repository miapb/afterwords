// The pictures in README.md and GUIDE.md, from the mock mode's invented sample data:
// node scripts/docs-images.mjs [name-filter]
// Writes ../docs/images/<name>.png at 1280x800, twice the pixels, light theme, and for the guide on the
// download page ../site/images/guide/<name>-light.webp and <name>-dark.webp. Needs Playwright
// resolvable through NODE_PATH (it is not a dependency of the app). Uses the installed Microsoft Edge
// by default; set PW_CHANNEL=chromium for Playwright's own browser, or chrome for Google Chrome.
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'
import { toWebp } from './to-webp.mjs'

const require = createRequire(import.meta.url)
const { chromium } = require('playwright')

const root = fileURLToPath(new URL('..', import.meta.url))
const outDir = fileURLToPath(new URL('../../docs/images/', import.meta.url))
const siteDir = fileURLToPath(new URL('../../site/images/guide/', import.meta.url))
const port = Number(process.env.SCREENSHOT_PORT ?? 5180)
const filter = process.argv[2] ?? ''

// Some sample meetings are in Norwegian, to test the app with. The pictures show them in English.
const ENGLISH = {
  'Ukentlig statusmøte med drift: kapasitet og vaktliste for desember': 'Weekly status with operations: capacity and on-call list for December',
  'Kaffeprat om flytting': 'Coffee chat about the move',
  'Arkitekturmøte: datamodell for tagger': 'Architecture: data model for tags',
  'Skrive migreringen': 'Write the migration',
  'Sjekke at æ, ø og å sorteres riktig': 'Check that names sort correctly',
  fredag: 'Friday',
  Drift: 'Operations',
  meg: 'me',
}

/** Changes the texts on the page itself, just before its picture is taken. */
function showInEnglish(english) {
  const walker = globalThis.document.createTreeWalker(globalThis.document.body, globalThis.NodeFilter.SHOW_TEXT)
  while (walker.nextNode()) {
    const node = walker.currentNode
    node.data = english[node.data] ?? node.data.replace(/^Drift(?=,)/, english.Drift)
  }
  for (const input of globalThis.document.querySelectorAll('input')) if (english[input.value]) input.value = english[input.value]
}

const SHOTS = [
  { name: 'front-page', path: '/#/' },
  { name: 'meeting', path: '/#/meetings/1' },
  {
    name: 'share-menu',
    path: '/#/meetings/1',
    act: async (page) => {
      await page.getByRole('button', { name: 'More actions' }).click()
      await page.getByRole('menu').waitFor()
    },
  },
  {
    name: 'recording',
    path: '/?scenario=recording#/meetings/9',
    // On from the start in the app, but not for the sample meeting.
    act: async (page) => {
      await page.getByRole('button', { name: 'Label speakers' }).click()
      await page.getByRole('checkbox', { name: 'Label speakers' }).click()
      await page.keyboard.press('Escape')
      await page.getByRole('button', { name: 'Speaker labels on' }).waitFor()
      await page.evaluate(() => globalThis.document.activeElement?.blur())
    },
  },
  {
    name: 'combined-summary',
    path: '/#/meetings/10?tab=combined',
    // The page opens scrolled down to the notes. The picture shows it from the top.
    act: async (page) => {
      await page.waitForTimeout(700)
      await page.evaluate(() => globalThis.document.querySelectorAll('*').forEach((el) => (el.scrollTop = 0)))
    },
  },
  { name: 'action-items', path: '/#/action-items' },
  {
    name: 'decision-log',
    path: '/#/meetings/1',
    act: async (page) => {
      await page.getByRole('tab', { name: 'Decisions' }).click()
      await page.getByRole('button', { name: 'Series: none' }).click()
      await page.getByRole('menuitem', { name: 'New series…' }).click()
      await page.getByRole('textbox', { name: 'Name of the series' }).fill('Release planning')
      await page.keyboard.press('Enter')
      await page.getByRole('button', { name: 'Add to the log' }).first().waitFor()
      for (let i = 0; i < 2; i++) await page.getByRole('button', { name: 'Add to the log' }).first().click()
      await page.getByRole('link', { name: 'Decision log', exact: true }).click()
    },
  },
  // Last, because it pastes two of the pictures above into the notes, as a person pastes screenshots.
  {
    name: 'notes-pictures',
    path: '/#/meetings/1',
    act: async (page) => {
      // With the transcript closed there is room for the notes beside the summary.
      await page.getByRole('button', { name: 'Transcript', exact: true }).click()
      await page.getByRole('button', { name: 'Your notes beside' }).click()
      const notes = page.getByRole('textbox', { name: 'Your notes' })
      const files = await Promise.all(
        ['action-items', 'decision-log'].map(async (name) => (await readFile(`${outDir}${name}.png`)).toString('base64')),
      )
      await notes.evaluate((el, pictures) => {
        const data = new globalThis.DataTransfer()
        pictures.forEach((base64, i) => {
          const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0))
          data.items.add(new File([bytes], `picture-${i + 1}.png`, { type: 'image/png' }))
        })
        el.dispatchEvent(new globalThis.ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }))
      }, files)
      await page.getByRole('button', { name: 'Delete picture 2' }).waitFor()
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
await mkdir(siteDir, { recursive: true })

const browser = await chromium.launch({ channel: process.env.PW_CHANNEL ?? 'msedge' })
try {
  for (const shot of SHOTS) {
    if (filter && !shot.name.includes(filter)) continue
    for (const colorScheme of ['light', 'dark']) {
      const context = await browser.newContext({
        viewport: { width: 1280, height: 800 },
        deviceScaleFactor: 2,
        colorScheme,
        locale: 'en-GB',
        timezoneId: 'Europe/Oslo',
      })
      const page = await context.newPage()
      page.on('pageerror', (error) => console.error(`page error: ${error.message}`))
      await page.goto(`http://127.0.0.1:${port}${shot.path}`)
      await page.waitForSelector('main')
      // The recorder's level stream stays open, so a recording page never goes network-idle.
      if (shot.path.includes('scenario=recording')) await page.getByRole('button', { name: 'Pause recording' }).waitFor()
      else await page.waitForLoadState('networkidle')
      await page.waitForTimeout(400)
      if (shot.act) await shot.act(page)
      await page.mouse.move(1279, 799)
      await page.waitForTimeout(700)
      await page.evaluate(showInEnglish, ENGLISH)
      const png = await page.screenshot()
      if (colorScheme === 'light') await writeFile(`${outDir}${shot.name}.png`, png)
      await writeFile(`${siteDir}${shot.name}-${colorScheme}.webp`, await toWebp(page, png))
      console.log(`${shot.name} ${colorScheme}`)
      await context.close()
    }
  }
} finally {
  await browser.close()
  await server.close()
}
