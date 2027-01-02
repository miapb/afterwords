import { render, screen } from '@testing-library/react'
import axe from 'axe-core'
import { resetClient } from '../api/client'
import type { Scenario } from '../mocks/data'
import { createMockServer } from '../mocks/node'
import { App } from './App'
import { Providers } from './Providers'
import { createQueryClient } from './queryClient'

let stop: (() => void) | null = null

afterEach(() => {
  stop?.()
  stop = null
})

function renderApp(hash: string, scenario: Scenario) {
  window.location.hash = hash
  document.documentElement.lang = 'en'
  const { server } = createMockServer(scenario)
  server.listen({ onUnhandledFrame: 'error' })
  resetClient()
  const client = createQueryClient()
  const view = render(
    <Providers client={client}>
      <App />
    </Providers>,
  )
  stop = () => {
    view.unmount()
    client.clear()
    server.close()
  }
}

/** Names, roles and landmarks. Contrast and sizes need a real page: see tokens.test.ts. */
async function problems() {
  const { violations } = await axe.run(document, {
    runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa', 'best-practice'] },
    rules: {
      'color-contrast': { enabled: false },
      'target-size': { enabled: false },
    },
  })
  return violations.flatMap((v) => v.nodes.map((n) => `${v.id}: ${n.html.slice(0, 200)}`))
}

const words = (text: string) => text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim()

/** Buttons whose spoken name lacks the text on them, so voice control cannot find them. axe cannot tell without a real page. */
function misnamed() {
  return [...document.querySelectorAll('button[aria-label], a[aria-label], button[aria-labelledby], a[aria-labelledby]')].flatMap((el) => {
    const seen = el.cloneNode(true) as Element
    for (const hidden of seen.querySelectorAll('[aria-hidden="true"], .visually-hidden')) hidden.remove()
    const ids = el.getAttribute('aria-labelledby')?.split(' ') ?? []
    const name = el.getAttribute('aria-label') ?? ids.map((id) => document.getElementById(id)?.textContent ?? '').join(' ')
    return words(name).includes(words(seen.textContent)) ? [] : [`"${seen.textContent}" is named "${name}"`]
  })
}

describe('the automatic accessibility check', () => {
  it.each<[string, string, RegExp, Scenario]>([
    ['the front page', '#/', /^Your action items$/, 'default'],
    ['a meeting', '#/meetings/1', /^Weekly sync/, 'default'],
    ['the comparison', '#/meetings/10?tab=comparison', /^Differences/, 'default'],
    ['the action items', '#/action-items', /^Action items$/, 'default'],
    ['the settings', '#/settings', /^Settings$/, 'default'],
    ['usage and cost', '#/settings/usage', /^Usage and cost$/, 'default'],
    ['the first home page', '#/', /^Record your first meeting$/, 'empty'],
    ['a running recording', '#/meetings/9', /./, 'recording'],
    ['a meeting with things to check', '#/meetings/24', /^New website/, 'said'],
  ])('finds nothing on %s', async (_, hash, heading, scenario) => {
    renderApp(hash, scenario)
    await screen.findAllByRole('heading', { name: heading })
    // The side menu is where the tags are.
    if (scenario === 'default' && !hash.includes('settings')) await screen.findByRole('button', { name: /^Planning 5 meetings$/ })
    if (scenario === 'recording') await screen.findByRole('button', { name: 'Stop' })
    expect(await problems()).toEqual([])
    expect(misnamed()).toEqual([])
  })
})
