import { expect, test } from '../../rig/app.ts'

test('a series gets a new name, and is deleted with its decisions while its meetings stay', async ({ app }) => {
  const { page } = app
  const series = await app.api<{ id: number }>('POST', '/series', { name: 'Shop plans' })
  await app.api('PUT', '/meetings/1/series', { series_id: series.id })
  await app.api('POST', '/meetings/1/decisions', { kind: 'agreed', text: 'Buy the oven in Voss' })
  await app.go('/meetings/1')
  await page.getByRole('button', { name: 'Series: Shop plans' }).click()
  await page.getByRole('menuitem', { name: 'Rename or delete series…' }).click()
  const name = page.getByRole('textbox', { name: 'Name of series Shop plans' })
  await name.fill('Bakery plans')
  await name.press('Enter')
  await page.getByRole('button', { name: 'Delete the series Bakery plans' }).click()
  const dialog = page.getByRole('dialog', { name: 'Delete the series “Bakery plans”?' })
  await expect(dialog).toContainText('Its decision log with 1 decision is deleted')
  await dialog.getByRole('button', { name: 'Delete series' }).click()
  await expect(page.getByText('No series yet.')).toBeVisible()
  await app.go('/meetings/1')
  await expect(page.getByRole('main').getByText('Buy the second oven from the Voss supplier.').first()).toBeVisible()
  await expect(page.getByRole('button', { name: 'Series: Bakery plans' })).toHaveCount(0)
})

test('the search finds a meeting by its series, also under a new name', async ({ app }) => {
  const { page } = app
  const series = await app.newSeries('Harbour club')
  await app.api('PUT', '/meetings/4/series', { series_id: series.id })
  await app.go('/')
  const box = page.getByPlaceholder('Search all meetings')
  const results = page.getByRole('list', { name: 'Search results' })
  await box.fill('harbour')
  await expect(results.getByRole('listitem').filter({ hasText: 'Series: Harbour club' })).toHaveCount(1)
  await expect(results.locator('mark')).toHaveText(['Harbour'])
  await app.api('PATCH', `/series/${String(series.id)}`, { name: 'Lighthouse club' })
  await expect(page.getByText('No meetings match “harbour”.')).toBeVisible()
  await box.fill('lighthouse')
  await results.getByRole('button').first().click()
  await expect(page.getByRole('main').getByRole('button', { name: 'Series: Lighthouse club', exact: true })).toBeVisible()
})

test('a new summary follows the type chosen on the meeting', async ({ app }) => {
  const { page } = app
  await app.go('/meetings/1')
  await page.getByRole('button', { name: 'Type: General' }).click()
  await page.getByRole('menuitemradio', { name: 'Retro' }).click()
  await page.getByRole('button', { name: 'Redo as Retro' }).click()
  await expect(page.getByRole('main').getByText('The team went through the bakery opening.')).toBeVisible({ timeout: 30_000 })
  await expect(page.getByRole('button', { name: 'Type: Retro' })).toBeVisible()
  expect(app.summaries.asked.map((q) => q.messages.map((message) => message.content).join('\n')).join('\n')).toContain('What went well')
})

test('a meeting shows what the earlier ones of its series left open', async ({ app }) => {
  const { page } = app
  const series = await app.newSeries('Weekly sync')
  for (const id of [4, 5]) await app.api('PUT', `/meetings/${id}/series`, { series_id: series.id })
  await app.go('/meetings/4')
  const since = page.getByRole('button', { name: /^Since last time/ })
  await expect(since).toContainText('2 decisions')
  if ((await since.getAttribute('aria-expanded')) === 'false') await since.click()
  await expect(page.getByRole('main').getByText('Follow up number 1')).toBeVisible()
  await expect(page.getByRole('list', { name: 'Decisions to go through in earlier meetings' }).getByRole('link')).toHaveCount(1)
})
