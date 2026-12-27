import { expect, type App } from '../../rig/app.ts'
import { NOTES_SEEN } from '../../rig/base-app.ts'
import { appProcesses, appStarts, installedVersion, type InstalledApp } from '../../rig/installed-app.ts'

// Letters that are not in every character set, because they must survive too.
const TITLE = 'Åpning av bakeriet'
const NOTE = '# Kept by the update\n\n- Blåbær og kaffe'
const DECISION = 'Buy the oven in Voss'

/** What the meeting holds, in words that mean the same in both versions. */
async function kept(app: App, id: number) {
  const { meeting, note } = await app.api<{ meeting: { title: string; series_id: number }; note: string }>('GET', `/meetings/${id}`)
  const decisions = JSON.stringify(await app.api('GET', `/meetings/${id}/decisions`))
  return { title: meeting.title, note, series: meeting.series_id, decision: decisions.includes(DECISION) }
}

/** What the app calls a version. */
export const named = (version: string) => (version.includes('-') ? `Test version ${version}` : `AfterWords ${version}`)

export const choice = (app: App) => app.page.getByRole('checkbox', { name: 'Also get test versions' })

/** Looks for updates in the settings and takes the one that is `offered`. */
export async function takeUpdate(app: App, offered: string) {
  await app.go('/settings/updates')
  await app.page.getByRole('button', { name: 'Check for updates' }).click()
  await expect(app.page.getByText(`${named(offered)} is ready to install.`)).toBeVisible({ timeout: 40_000 })
  await app.page.locator('#updates').getByRole('button', { name: 'Restart and update' }).click()
}

/**
 * Makes a meeting in an app that was just installed, updates the app as a person does, and looks for the meeting in
 * the new one. `offered` is the version the app is offered, `installed` the one Windows shows after it. For a test
 * version it turns on the choice to get those.
 */
export async function updateFromInside(app: InstalledApp, offered: string, installed: string) {
  await app.api('PATCH', '/engines/openai', { base_url: app.summaries.url, model: 'invented' })
  await app.api('POST', '/setup', { default_engine: 'openai' })
  const { id } = await app.api<{ id: number }>('POST', '/meetings', { title: TITLE })
  await app.api('PUT', `/meetings/${id}/note`, { body_markdown: NOTE })
  const series = await app.api<{ id: number }>('POST', '/series', { name: 'Bakery meetings' })
  await app.api('PUT', `/meetings/${id}/series`, { series_id: series.id })
  await app.api('POST', `/meetings/${id}/decisions`, { kind: 'agreed', text: DECISION })
  const before = { title: TITLE, note: NOTE, series: series.id, decision: true }
  expect(await kept(app, id)).toEqual(before)

  await app.page.reload()
  const old = appStarts()
  const seen = await app.page.evaluate((key) => localStorage.getItem(key), NOTES_SEEN)
  if (offered.includes('-')) {
    await app.go('/settings/updates')
    if (!(await choice(app).isChecked())) await choice(app).click()
    await expect(choice(app)).toBeChecked()
  }
  await takeUpdate(app, offered)
  await expect
    .poll(() => appStarts().filter((start) => !old.includes(start)).length, { timeout: 7 * 60_000, intervals: [1000] })
    .toBe(1)
  await app.attach(appProcesses()[0]!)

  expect(installedVersion()).toBe(installed)
  expect(await kept(app, id)).toEqual(before)
  // Between two releases, dev has the version of the last one, and then nothing is new.
  if (seen !== installed) {
    const news = app.page.getByRole('dialog', { name: 'What’s new in AfterWords' })
    await expect(news.getByRole('heading', { name: `Version ${installed}` })).toBeVisible()
    await news.getByRole('button', { name: 'Close' }).click()
    await expect(news).toBeHidden()
  }
  await app.go(`/meetings/${id}`)
  await expect(app.page.getByRole('main').getByText(TITLE).first()).toBeVisible()
}
