// Screenshots of the mock mode for review: node scripts/screenshots.mjs [name-filter]
// Needs Playwright resolvable through NODE_PATH (it is not a dependency of the app). Uses the
// installed Microsoft Edge by default; set PW_CHANNEL=chromium for Playwright's own browser.
import { mkdir } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'

const require = createRequire(import.meta.url)
const { chromium } = require('playwright')

const root = fileURLToPath(new URL('..', import.meta.url))
const outDir = fileURLToPath(new URL('../screenshots/', import.meta.url))
const port = Number(process.env.SCREENSHOT_PORT ?? 5179)
const filter = process.argv[2] ?? ''

const WIDE = { width: 1440, height: 900 }
const THEMES = ['light', 'dark']

const closeDrawer = (page) => page.getByRole('button', { name: 'Transcript', exact: true }).click()

const openCopyForLlm = async (page) => {
  await page.getByRole('button', { name: 'More actions' }).click()
  await page.getByRole('menuitem', { name: 'Copy…' }).click()
  await page.getByRole('dialog', { name: 'Copy' }).getByText(/ characters$/).waitFor()
}

const PANES_MAX = { sidebar: 480, drawer: 640 }

const COMPARE_CLOUD_KEY = 'meetingnotes.compareCloudAcknowledged'

// Scrolls only the meeting page, as the app does; scrollIntoView would also move the frame around it.
const scrollPageTo = (locator) =>
  locator.evaluate((el) => {
    const page = el.closest('article')
    if (page) page.scrollTop += el.getBoundingClientRect().top - page.getBoundingClientRect().top - 16
  })

// Settings show one section at a time; an engine's card is picked in the Engine list.
const scrollSettingsTo = async (page, selector) => {
  if (selector.startsWith('#engine-')) {
    await page.getByLabel('Engine', { exact: true }).selectOption(selector.slice('#engine-'.length))
  } else {
    await page.evaluate((id) => {
      globalThis.location.hash = `#/settings/${id}`
    }, selector.slice(1))
  }
  await page.locator(selector).waitFor()
}

const startCompare = async (page) => {
  await page.getByRole('button', { name: 'Compare and combine' }).click()
  await page.getByRole('dialog', { name: /^Compare with/ }).getByRole('button', { name: 'Continue' }).click()
  await page.getByText(/^Comparing the notes/).waitFor()
}

// Never a real key: an obviously fake value, shown masked by the password field.
const FAKE_KEY = 'not-a-real-key-0000'

const retentionConfirm = async (page) => {
  await scrollSettingsTo(page, '#old-meetings')
  await page.getByRole('checkbox', { name: 'Delete old meetings' }).check()
  await page.getByRole('button', { name: /^Delete \d+ meeting/ }).waitFor()
}

const retentionMenu = async (page) => {
  await page.getByRole('button', { name: 'More actions' }).click()
  await page.getByRole('menuitem', { name: /^Unarchive/ }).waitFor()
}

const generalEngineErrors = async (page) => {
  await scrollSettingsTo(page, '#engine-openai')
  const card = page.getByRole('region', { name: 'llm.example.test' })
  const address = card.getByRole('textbox', { name: 'Address' })
  await address.fill('http://llm.example.test/v1')
  await address.blur()
  await card.getByText('Advanced', { exact: true }).click()
  await card.getByRole('textbox', { name: 'Context size (tokens)' }).fill('100')
  await card.getByRole('textbox', { name: 'Context size (tokens)' }).press('Enter')
  await card.getByText('At least 4096 tokens.', { exact: true }).waitFor()
}

const chooseOpenAi = async (page) => {
  await page.getByRole('radio', { name: 'OpenAI or another service' }).check()
  await page.getByRole('button', { name: 'OpenAI', exact: true }).click()
  await page.getByLabel('API key', { exact: true }).waitFor()
}

const firstRunModels = async (page) => {
  await chooseOpenAi(page)
  await page.getByLabel('API key', { exact: true }).fill(FAKE_KEY)
  await page.getByRole('button', { name: 'Save key' }).click()
  await page.getByText(/^The key works/).waitFor()
  await page.getByRole('combobox', { name: 'Model' }).click()
  await page.getByRole('listbox', { name: 'Models' }).waitFor()
}

const firstRunDownload = async (page) => {
  await page.getByRole('button', { name: 'Download now' }).click()
  await page.getByText(/^Downloading, [1-9]\d* of/).waitFor()
}

const SHOTS = [
  { name: 'settings-engines', path: '/#/settings' },
  { name: 'settings-engines-general-errors', path: '/#/settings', act: generalEngineErrors },
  { name: 'settings-engines-local-general', path: '/?scenario=localgeneral#/settings', act: (page) => scrollSettingsTo(page, '#engine-openai') },
  { name: 'first-run', path: '/?scenario=firstrun#/' },
  { name: 'first-run-setting-up', path: '/?scenario=firstrun#/', act: chooseOpenAi },
  { name: 'first-run-models', path: '/?scenario=firstrun#/', act: firstRunModels },
  { name: 'first-run-speech-download', path: '/?scenario=firstrun#/', act: firstRunDownload },
  { name: 'narrow-720-settings-engines', path: '/#/settings', size: { width: 720, height: 700 } },
  { name: 'narrow-720-settings-engines-errors', path: '/#/settings', size: { width: 720, height: 700 }, act: generalEngineErrors },
  { name: 'narrow-720-first-run', path: '/?scenario=firstrun#/', size: { width: 720, height: 700 } },
  { name: 'narrow-720-first-run-setting-up', path: '/?scenario=firstrun#/', size: { width: 720, height: 700 }, act: chooseOpenAi },
  { name: 'meeting-drawer-open', path: '/#/meetings/1' },
  { name: 'meeting-drawer-closed', path: '/#/meetings/1', act: closeDrawer },
  { name: 'meeting-tab-action-items', path: '/#/meetings/1', act: (page) => page.getByRole('tab', { name: /^Action items/ }).click() },
  { name: 'meeting-tab-notes', path: '/#/meetings/1?tab=notes' },
  { name: 'meeting-tab-others', path: '/#/meetings/10?tab=others' },
  { name: 'side-menu-folded', path: '/#/meetings/1', folded: true },
  { name: 'side-menu-240', path: '/#/meetings/1', widths: { sidebar: 240 } },
  { name: 'search-no-drawer', path: '/#/meetings/1', drawer: false },
  { name: 'search-1100', path: '/#/meetings/1', size: { width: 1100, height: 800 }, drawer: false },
  { name: 'search-900', path: '/#/meetings/10', size: { width: 900, height: 760 } },
  { name: 'search-1100-ask', path: '/#/meetings/10?tab=ask', size: { width: 1100, height: 800 } },
  { name: 'search-1100-comparison', path: '/#/meetings/10?tab=comparison', size: { width: 1100, height: 800 } },
  { name: 'search-1280-ask', path: '/#/meetings/10?tab=ask', size: { width: 1280, height: 800 } },
  { name: 'search-900-typed', path: '/#/meetings/1?q=plan', size: { width: 900, height: 760 } },
  { name: 'search-1900', path: '/#/meetings/1', size: { width: 1900, height: 1000 } },
  { name: 'recording', path: '/?scenario=recording#/meetings/9' },
  { name: 'recording-no-signal', path: '/?scenario=nosignal#/meetings/9' },
  { name: 'processing', path: '/#/meetings/2' },
  { name: 'speech-download', path: '/?scenario=newpc#/meetings/2' },
  { name: 'summary-failed', path: '/#/meetings/3' },
  { name: 'queued', path: '/#/meetings/7' },
  { name: 'empty-first-run', path: '/?scenario=empty#/' },
  {
    name: 'first-run-done',
    path: '/?scenario=firstrun#/',
    act: async (page) => {
      await page.getByRole('radio', { name: 'Claude (API key)' }).check()
      await page.getByLabel('API key', { exact: true }).fill(FAKE_KEY)
      await page.getByRole('button', { name: 'Save key' }).click()
      await page.locator('button:not([aria-disabled])', { hasText: 'Finish' }).click()
      await page.getByText('Setup is done').waitFor()
    },
  },
  {
    name: 'first-run-later',
    path: '/?scenario=firstrun#/',
    act: async (page) => {
      await page.getByRole('button', { name: 'Set up later' }).click()
      await page.getByRole('button', { name: 'Set up an engine' }).waitFor()
    },
  },
  { name: 'narrow-720-empty-first-run', path: '/?scenario=empty#/', size: { width: 720, height: 700 } },
  { name: 'mid-1100-empty-first-run', path: '/?scenario=empty#/', size: { width: 1100, height: 760 } },
  { name: 'no-microphone', path: '/?scenario=nomic#/' },
  { name: 'search-results', path: '/#/meetings/1?q=migration' },
  { name: 'search-none', path: '/#/?q=zebra' },
  { name: 'settings', path: '/#/settings/recording' },
  { name: 'settings-usage', path: '/#/settings/usage' },
  { name: 'narrow-720-settings-usage', path: '/#/settings/usage', size: { width: 720, height: 900 } },
  {
    name: 'summary-cost',
    path: '/#/meetings/1',
    drawer: false,
    act: (page) => page.getByRole('button', { name: /cost of this summary$/ }).click(),
  },
  { name: 'settings-transcription', path: '/#/settings/transcription' },
  { name: 'action-items-select', path: '/#/action-items', act: async (page) => {
    await page.getByRole('button', { name: /^More: / }).first().click()
    await page.getByRole('menuitem', { name: 'Select' }).click()
  } },
  { name: 'meeting-list-day-folded', path: '/#/meetings/1', act: (page) => page.locator('button[data-day]').first().click() },
  { name: 'settings-export-logseq', path: '/#/settings', act: (page) => scrollSettingsTo(page, '#export') },
  { name: 'menu-settings-1100', path: '/#/settings', size: { width: 1100, height: 800 } },
  {
    name: 'menu-open',
    path: '/#/meetings/1',
    act: (page) => page.getByRole('button', { name: /^Summary engine:/ }).click(),
  },
  {
    name: 'decisions',
    path: '/#/meetings/1',
    act: async (page) => {
      await page.getByRole('tab', { name: 'Decisions' }).click()
      await page.getByRole('button', { name: 'Series: none' }).click()
      await page.getByRole('menuitem', { name: 'New series…' }).click()
      await page.getByRole('textbox', { name: 'Name of the series' }).fill('Release planning')
      await page.keyboard.press('Enter')
      await page.getByRole('button', { name: 'Add to the log' }).first().click()
      await page.getByRole('button', { name: /^Remove from the log/ }).waitFor()
    },
  },
  {
    name: 'decision-log',
    path: '/#/meetings/1',
    act: async (page) => {
      await page.getByRole('tab', { name: 'Decisions' }).click()
      await page.getByRole('button', { name: 'Series: none' }).click()
      await page.getByRole('menuitem', { name: 'New series…' }).click()
      await page.getByRole('textbox', { name: 'Name of the series' }).fill('Release planning')
      await page.keyboard.press('Enter')
      for (let i = 0; i < 2; i++) await page.getByRole('button', { name: 'Add to the log' }).first().click()
      await page.getByRole('link', { name: 'Decision log', exact: true }).click()
      await page.getByRole('button', { name: 'Export', exact: true }).click()
      await page.getByRole('dialog', { name: 'Export' }).waitFor()
    },
  },
  {
    name: 'export-menu',
    path: '/#/meetings/1',
    act: (page) => page.getByRole('button', { name: 'More actions' }).click(),
  },
  {
    // The page as the print dialog gets it.
    name: 'print-page',
    path: '/#/meetings/1',
    act: async (page) => {
      await page.evaluate(() => {
        globalThis.print = () => undefined
      })
      await page.getByRole('button', { name: 'More actions' }).click()
      await page.getByRole('menuitem', { name: 'Print or PDF…' }).click()
      await page.locator('.print-sheet').waitFor({ state: 'attached' })
      await page.emulateMedia({ media: 'print' })
      await page.setViewportSize({ width: 794, height: 1123 })
    },
  },
  {
    name: 'delete-confirm',
    path: '/#/meetings/5',
    act: async (page) => {
      await page.getByRole('button', { name: 'More actions' }).click()
      await page.getByRole('menuitem', { name: 'Delete…' }).click()
    },
  },
  {
    name: 'delete-undo-toast',
    path: '/#/meetings/5',
    act: async (page) => {
      await page.getByRole('button', { name: 'More actions' }).click()
      await page.getByRole('menuitem', { name: 'Delete…' }).click()
      await page.getByRole('dialog', { name: 'Delete this meeting?' }).getByRole('button', { name: 'Delete' }).click()
    },
  },
  {
    name: 'more-menu-export',
    path: '/#/meetings/1',
    act: (page) => page.getByRole('button', { name: 'More actions' }).click(),
  },
  {
    name: 'more-menu-export-busy',
    path: '/#/meetings/7',
    act: (page) => page.getByRole('button', { name: 'More actions' }).click(),
  },
  { name: 'copy-for-llm', path: '/#/meetings/1', act: openCopyForLlm },
  {
    name: 'copy-for-llm-long',
    path: '/#/meetings/1?tab=notes',
    act: async (page) => {
      await openCopyForLlm(page)
      // Notes long enough for the paste warning, typed into the mock.
      await page.keyboard.press('Escape')
      await page.getByRole('textbox', { name: 'Your notes' }).fill('A long line of notes. '.repeat(2400))
      await openCopyForLlm(page)
    },
  },
  {
    name: 'saved-path',
    path: '/#/meetings/1',
    act: async (page) => {
      await page.getByRole('button', { name: 'More actions' }).click()
      await page.getByRole('menuitem', { name: 'Save as Markdown file' }).click()
    },
  },
  {
    name: 'settings-export',
    path: '/#/settings',
    act: async (page) => {
      await scrollSettingsTo(page, '#export')
      const section = page.getByRole('region', { name: 'Export' })
      await section.getByRole('combobox', { name: 'Space' }).selectOption({ label: 'All' })
      await section.getByRole('combobox', { name: 'Tag' }).selectOption({ label: 'Team' })
      await section.getByRole('button', { name: 'Export' }).click()
      await section.getByText(/^Exported /).waitFor()
    },
  },
  { name: 'settings-spaces', path: '/#/settings', act: (page) => scrollSettingsTo(page, '#spaces') },
  {
    name: 'settings-spaces-remove',
    path: '/#/settings',
    act: async (page) => {
      await scrollSettingsTo(page, '#spaces')
      await page.getByRole('button', { name: 'Remove the space Personal' }).click()
    },
  },
  {
    name: 'narrow-720-settings-spaces',
    path: '/#/settings',
    size: { width: 720, height: 700 },
    act: (page) => scrollSettingsTo(page, '#spaces'),
  },
  { name: 'settings-code', path: '/#/settings', act: (page) => scrollSettingsTo(page, '#code') },
  { name: 'settings-backup', path: '/#/settings', act: (page) => scrollSettingsTo(page, '#backup') },
  { name: 'settings-backup-never', path: '/?scenario=nobackup#/settings', act: (page) => scrollSettingsTo(page, '#backup') },
  { name: 'settings-restore-undo', path: '/?scenario=restored#/settings', act: (page) => scrollSettingsTo(page, '#backup') },
  {
    name: 'settings-restore-dialog',
    path: '/#/settings',
    act: async (page) => {
      await scrollSettingsTo(page, '#backup')
      await page.getByRole('button', { name: /^Restore / }).first().click()
    },
  },
  { name: 'recovery', path: '/?scenario=damaged' },
  { name: 'recovery-no-copies', path: '/?scenario=nocopies' },
  {
    name: 'settings-backup-running',
    path: '/?scenario=backuprunning#/settings',
    act: (page) => scrollSettingsTo(page, '#backup'),
  },
  {
    name: 'settings-backup-failed',
    path: '/?scenario=backupfailed#/settings',
    act: (page) => scrollSettingsTo(page, '#backup'),
  },
  {
    name: 'settings-code-refused',
    path: '/#/settings',
    act: async (page) => {
      await scrollSettingsTo(page, '#code')
      const section = page.getByRole('region', { name: 'Code' })
      await section.getByRole('textbox', { name: 'Folder' }).fill('C:\\code\\release-tools')
      await section.getByRole('button', { name: 'Link folder' }).click()
      await section.getByText('This folder is linked already.').waitFor()
    },
  },
  {
    name: 'meeting-code',
    path: '/#/meetings/1',
    act: (page) => scrollPageTo(page.getByRole('heading', { name: 'Where in the code' })),
  },
  {
    name: 'meeting-code-stale',
    path: '/#/meetings/4',
    act: async (page) => {
      await closeDrawer(page)
      await scrollPageTo(page.getByRole('heading', { name: 'Where in the code' }))
    },
  },
  {
    name: 'code-insights',
    path: '/#/meetings/1',
    act: async (page) => {
      await closeDrawer(page)
      await scrollPageTo(page.getByRole('heading', { name: 'Where in the code' }))
    },
  },
  {
    name: 'code-insights-cloud-notice',
    path: '/#/meetings/1',
    act: async (page) => {
      await closeDrawer(page)
      await scrollPageTo(page.getByRole('heading', { name: 'Where in the code' }))
      await page.getByRole('button', { name: 'Write code insights' }).click()
      await page.getByRole('dialog', { name: /^Ask / }).waitFor()
    },
  },
  {
    name: 'code-insights-no-strong-match',
    path: '/#/meetings/4',
    act: async (page) => {
      await closeDrawer(page)
      await scrollPageTo(page.getByText('No match is strong enough to write code insights from.'))
    },
  },
  {
    name: 'code-insights-template',
    path: '/#/settings/templates',
    act: (page) => page.getByRole('textbox', { name: /^Code insights/ }).evaluate((el) => el.scrollIntoView({ block: 'center' })),
  },
  {
    name: 'narrow-720-code-insights',
    path: '/#/meetings/1',
    size: { width: 720, height: 900 },
    act: (page) => scrollPageTo(page.getByRole('heading', { name: 'Code insights' })),
  },
  { name: 'notes-only-empty', path: '/#/meetings/12' },
  {
    name: 'notes-add-form',
    path: '/#/meetings/12?tab=others',
    act: async (page) => {
      await page.getByRole('button', { name: 'Add notes' }).click()
      await page.getByRole('textbox', { name: 'Whose notes' }).fill('Colleague A')
      await page.getByRole('textbox', { name: 'Notes', exact: true }).fill('- Supplier can deliver in March\n- Price list follows next week')
    },
  },
  { name: 'notes-ready-to-compare', path: '/#/meetings/11?tab=others' },
  {
    name: 'compare-cloud-notice',
    path: '/#/meetings/11?tab=others',
    act: (page) => page.getByRole('button', { name: 'Compare and combine' }).click(),
  },
  { name: 'compare-running', path: '/#/meetings/11?tab=others', act: startCompare },
  {
    name: 'compare-notes-pointer',
    path: '/#/meetings/10?tab=combined',
    act: (page) => scrollPageTo(page.getByRole('region', { name: 'Combined summary' })),
  },
  { name: 'comparison-view', path: '/#/meetings/10?tab=comparison' },
  { name: 'comparison-view-no-drawer', path: '/#/meetings/10?tab=comparison', act: closeDrawer },
  {
    name: 'comparison-choices',
    path: '/#/meetings/10?tab=comparison',
    act: (page) => scrollPageTo(page.getByText(/left to choose/).first()),
  },
  {
    name: 'comparison-choices-no-drawer',
    path: '/#/meetings/10?tab=comparison',
    act: async (page) => {
      await closeDrawer(page)
      await scrollPageTo(page.getByText(/left to choose/).first())
    },
  },
  {
    name: 'comparison-choices-accepted',
    path: '/#/meetings/10?tab=comparison',
    act: async (page) => {
      await closeDrawer(page)
      await page.getByRole('button', { name: 'Accept suggestions' }).click()
      await page.getByText(/^1 left to choose/).first().waitFor()
      await scrollPageTo(page.getByText(/left to choose/).first())
    },
  },
  {
    name: 'comparison-choices-update',
    path: '/#/meetings/10?tab=comparison',
    act: async (page) => {
      await closeDrawer(page)
      await page.getByRole('button', { name: 'Accept suggestions' }).click()
      await scrollPageTo(page.getByRole('button', { name: 'Update combined summary with your choices' }))
    },
  },
  {
    name: 'comparison-choices-all-chosen',
    path: '/#/meetings/10?tab=comparison',
    act: async (page) => {
      await closeDrawer(page)
      await page.getByRole('button', { name: 'Accept suggestions' }).click()
      await page.getByRole('radiogroup', { name: 'When the board gets the plan' }).getByText('Keep both').click()
      await scrollPageTo(page.getByRole('button', { name: 'Update combined summary with your choices' }))
    },
  },
  {
    name: 'comparison-choices-three-no-recording',
    path: '/#/meetings/14?tab=comparison',
    act: (page) => scrollPageTo(page.getByText(/left to choose/).first()),
  },
  {
    name: 'narrow-720-comparison-choices',
    path: '/#/meetings/10?tab=comparison',
    size: { width: 720, height: 700 },
    act: (page) => scrollPageTo(page.getByText(/left to choose/).first()),
  },
  { name: 'comparison-three-sources', path: '/#/meetings/14?tab=comparison' },
  {
    name: 'comparison-filter-only-in-one',
    path: '/#/meetings/14?tab=comparison',
    act: (page) => page.getByRole('group', { name: 'Show' }).getByRole('button', { name: /^Only in one/ }).click(),
  },
  { name: 'comparison-none-failed', path: '/#/meetings/13?tab=comparison' },
  {
    name: 'compare-edited-confirm',
    path: '/#/meetings/10?tab=combined',
    act: async (page) => {
      await page.evaluate((key) => localStorage.setItem(key, 'true'), COMPARE_CLOUD_KEY)
      await page.getByRole('textbox', { name: 'Combined summary' }).press('End')
      await page.getByRole('textbox', { name: 'Combined summary' }).type(' Checked with the board.')
      await page.getByRole('button', { name: 'Compare again' }).click()
    },
  },
  { name: 'compare-failed', path: '/#/meetings/13' },
  { name: 'ask-thread', path: '/#/meetings/1?tab=ask' },
  { name: 'ask-empty', path: '/#/meetings/4?tab=ask' },
  { name: 'ask-answering', path: '/#/meetings/6?tab=ask' },
  { name: 'ask-failed', path: '/#/meetings/5?tab=ask' },
  {
    name: 'ask-cloud-notice',
    path: '/#/meetings/4?tab=ask',
    act: async (page) => {
      await page.getByRole('textbox', { name: 'Ask about this meeting' }).fill('When does the recording bar hide?')
      await page.getByRole('textbox', { name: 'Ask about this meeting' }).press('Enter')
      await page.getByRole('dialog', { name: /^Ask / }).waitFor()
    },
  },
  { name: 'narrow-1100-ask-empty', path: '/#/meetings/4?tab=ask', size: { width: 1100, height: 800 } },
  {
    name: 'compare-notes-changed',
    path: '/#/meetings/10',
    act: async (page) => {
      await page.getByRole('textbox', { name: 'Your notes' }).press('End')
      await page.getByRole('textbox', { name: 'Your notes' }).type('- Training dates follow')
      await page.getByRole('textbox', { name: 'Your notes' }).blur()
      await page.getByText('The notes have changed since this comparison was made.').waitFor()
    },
  },
  { name: 'narrow-720-comparison', path: '/#/meetings/10?tab=comparison', size: { width: 720, height: 700 } },
  { name: 'narrow-720-comparison-three', path: '/#/meetings/14?tab=comparison', size: { width: 720, height: 700 } },
  { name: 'narrow-720-notes-only', path: '/#/meetings/11', size: { width: 720, height: 700 } },
  {
    name: 'new-meeting-popover',
    path: '/#/',
    act: async (page) => {
      await page.getByRole('button', { name: 'More ways to start' }).click()
      await page.getByRole('menuitem', { name: 'Notes without a recording' }).click()
    },
  },
  { name: 'narrow-720-copy-for-llm', path: '/#/meetings/1', size: { width: 720, height: 700 }, act: openCopyForLlm },
  { name: 'narrow-1000', path: '/#/meetings/1', size: { width: 1000, height: 760 } },
  { name: 'narrow-760', path: '/#/meetings/1', size: { width: 760, height: 760 } },
  { name: 'narrow-720', path: '/#/meetings/1', size: { width: 720, height: 700 } },
  { name: 'narrow-720-recording', path: '/?scenario=recording#/meetings/9', size: { width: 720, height: 700 } },
  { name: 'narrow-720-settings', path: '/#/settings', size: { width: 720, height: 700 } },
  {
    name: 'narrow-720-settings-code',
    path: '/#/settings',
    size: { width: 720, height: 700 },
    act: (page) => scrollSettingsTo(page, '#code'),
  },
  {
    name: 'narrow-720-settings-backup-running',
    path: '/?scenario=backuprunning#/settings',
    size: { width: 720, height: 700 },
    act: (page) => scrollSettingsTo(page, '#backup'),
  },
  {
    name: 'narrow-720-meeting-code',
    path: '/#/meetings/1',
    size: { width: 720, height: 700 },
    act: (page) => scrollPageTo(page.getByRole('heading', { name: 'Where in the code' })),
  },
  {
    name: 'narrow-760-sidebar',
    path: '/#/meetings/1',
    size: { width: 760, height: 760 },
    act: (page) => page.getByRole('button', { name: 'Show meetings' }).click(),
  },
  { name: 'action-items', path: '/#/action-items' },
  {
    name: 'action-items-all',
    path: '/#/action-items',
    act: async (page) => {
      await page.getByRole('group', { name: 'Show' }).getByRole('button', { name: 'All' }).click()
      await page.getByRole('button', { name: /^Done/, expanded: false }).click()
    },
  },
  { name: 'action-items-owner', path: '/#/action-items', act: (page) => page.getByRole('combobox', { name: 'Owner' }).selectOption('me') },
  {
    name: 'action-items-editing',
    path: '/#/action-items',
    act: async (page) => {
      await page.getByRole('button', { name: /^More: Send the pilot plan/ }).click()
      await page.getByRole('menuitem', { name: 'Edit' }).click()
    },
  },
  { name: 'action-items-empty', path: '/?scenario=empty#/action-items' },
  {
    name: 'action-items-meeting',
    path: '/#/meetings/1',
    act: (page) => scrollPageTo(page.getByRole('heading', { name: 'Action items', exact: true }).last()),
  },
  { name: 'narrow-720-action-items', path: '/#/action-items', size: { width: 720, height: 700 } },
  { name: 'panes-sidebar-min', path: '/#/meetings/1', widths: { sidebar: 240 } },
  { name: 'panes-sidebar-max', path: '/#/meetings/1', widths: { sidebar: 480 } },
  { name: 'panes-drawer-min', path: '/#/meetings/1', widths: { drawer: 300 } },
  { name: 'panes-drawer-max', path: '/#/meetings/1', widths: { drawer: 640 } },
  { name: 'panes-max', path: '/#/meetings/1', widths: PANES_MAX },
  { name: 'narrow-1280-panes-max', path: '/#/meetings/1', size: { width: 1280, height: 800 }, widths: PANES_MAX },
  { name: 'narrow-1100-panes-max', path: '/#/meetings/4?tab=ask', size: { width: 1100, height: 800 }, widths: PANES_MAX },
  {
    name: 'narrow-1280-panes-max-comparison',
    path: '/#/meetings/10?tab=comparison',
    size: { width: 1280, height: 800 },
    widths: PANES_MAX,
  },
  {
    name: 'narrow-1280-panes-max-comparison-three',
    path: '/#/meetings/14?tab=comparison',
    size: { width: 1280, height: 800 },
    widths: PANES_MAX,
  },
  { name: 'narrow-1280-panes-max-action-items', path: '/#/action-items', size: { width: 1280, height: 800 }, widths: PANES_MAX },
  { name: 'retention-settings', path: '/?scenario=retention#/settings', act: (page) => scrollSettingsTo(page, '#old-meetings') },
  { name: 'retention-settings-confirm', path: '/?scenario=retention#/settings', act: retentionConfirm },
  {
    name: 'retention-list-archived',
    path: '/?scenario=retention#/meetings/20',
    act: (page) => page.getByRole('button', { name: 'Archived', exact: true }).click(),
  },
  { name: 'retention-meeting-menu', path: '/?scenario=retention#/meetings/20', act: retentionMenu },
  { name: 'retention-meeting-kept', path: '/?scenario=retention#/meetings/22' },
  {
    name: 'narrow-720-retention-settings-confirm',
    path: '/?scenario=retention#/settings',
    size: { width: 720, height: 700 },
    act: retentionConfirm,
  },
  { name: 'retention-panes-sidebar-min', path: '/?scenario=retention#/meetings/23', widths: { sidebar: 240 } },
  {
    name: 'panes-handle-focus',
    path: '/#/meetings/1',
    act: (page) => page.getByRole('separator', { name: 'Resize transcript' }).focus(),
  },
]

const server = await createServer({
  root,
  mode: 'mock',
  logLevel: 'warn',
  server: { port, strictPort: true, host: '127.0.0.1' },
})
await server.listen()
await mkdir(outDir, { recursive: true })

const browser = await chromium.launch({ channel: process.env.PW_CHANNEL ?? 'msedge' })
try {
  for (const theme of THEMES) {
    for (const shot of SHOTS) {
      if (filter && !shot.name.includes(filter)) continue
      // A new context each time, so the stored drawer state and pending deletes start fresh.
      const context = await browser.newContext({ viewport: shot.size ?? WIDE, colorScheme: theme })
      if (shot.widths) {
        await context.addInitScript((widths) => localStorage.setItem('meetingnotes.paneWidths', JSON.stringify(widths)), {
          sidebar: 300,
          drawer: 360,
          ...shot.widths,
        })
      }
      if (shot.folded) await context.addInitScript(() => localStorage.setItem('meetingnotes.sidebarFolded', 'true'))
      if (shot.drawer === false) await context.addInitScript(() => localStorage.setItem('meetingnotes.transcriptOpen', 'false'))
      const page = await context.newPage()
      page.on('pageerror', (error) => console.error(`page error: ${error.message}`))
      await page.goto(`http://127.0.0.1:${port}${shot.path}`)
      await page.waitForSelector('main')
      // The recorder's level stream stays open, so a recording page never goes network-idle.
      if (/scenario=(recording|nosignal)/.test(shot.path)) await page.getByRole('button', { name: 'Pause recording' }).waitFor()
      else await page.waitForLoadState('networkidle')
      await page.waitForTimeout(400)
      if (shot.act) await shot.act(page)
      await page.waitForTimeout(700)
      const file = `${outDir}${shot.name}-${theme}.png`
      await page.screenshot({ path: file })
      console.log(file)
      await context.close()
    }
  }
} finally {
  await browser.close()
  await server.close()
}
