import type { Page } from '@playwright/test'
import { expect, test } from '../../rig/app.ts'

const row = (page: Page, task: string) =>
  page.locator('li').filter({ hasText: task }).filter({ has: page.getByRole('combobox') })
const owner = (page: Page, task: string) => row(page, task).getByRole('combobox')
const people = (page: Page) => page.getByRole('listbox', { name: 'People' }).getByRole('option')

test.beforeEach(({ app }) => app.go('/action-items'))

test('"me" is shown with the own name, also in a meeting without one', async ({ app }) => {
  await expect(owner(app.page, 'Check the contrast')).toHaveValue('Signe Testesen')
  await expect(owner(app.page, 'Write the notes')).toHaveValue('Signe Testesen')
})

test('an owner is picked from the meeting, or found in another one by typing', async ({ app }) => {
  const { page } = app
  const logo = owner(page, 'Send the new logo')
  await logo.click()
  await expect(people(page)).toHaveText([/Signe Testesen/, /Ola Hansen/])
  await logo.fill('kari')
  await expect(people(page)).toHaveText([/Kari Nordmann\s*Bakery opening plan/])
  await people(page).click()
  await expect(logo).toHaveValue('Kari Nordmann')

  // Now one of this meeting's people.
  const contrast = owner(page, 'Check the contrast')
  await contrast.click()
  await expect(people(page)).toHaveText([/Signe Testesen/, /Kari Nordmann/, /Ola Hansen/])
})

test('a voice without a name is never offered as an owner', async ({ app }) => {
  const { page } = app
  const deposit = owner(page, 'Pay the deposit')
  await deposit.click()
  await expect(people(page).first()).toBeVisible()
  await expect(people(page).filter({ hasText: /Speaker \d/ })).toHaveCount(0)
  await deposit.fill('speaker')
  await expect(page.getByRole('listbox', { name: 'People' })).toBeHidden()
})

test('owner and meeting filters work together, and Reset takes both away', async ({ app }) => {
  const { page } = app
  const items = page.getByRole('main').getByRole('checkbox')
  const ownerFilter = page.getByLabel('Owner', { exact: true })
  const meetingFilter = page.getByLabel('Meeting', { exact: true })
  const reset = page.getByRole('button', { name: 'Reset filters' })
  await expect(items).toHaveCount(18)
  await expect(reset).toBeHidden()

  await ownerFilter.selectOption({ label: 'Unnamed speakers' })
  await expect(items).toHaveCount(3)
  await meetingFilter.selectOption({ index: 1 })
  await expect(items).toHaveCount(1)
  await ownerFilter.selectOption('*')
  await expect(items).toHaveCount(4)
  await reset.click()
  await expect(items).toHaveCount(18)
  await expect(ownerFilter).toHaveValue('*')
  await expect(meetingFilter).toHaveValue('*')
  await expect(reset).toBeHidden()
})

test('a finished item moves to Done, is still done after a new start, and can be opened again', async ({ app }) => {
  // Counted at once; the answer says that it is saved.
  const saved = app.page.waitForResponse((answer) => answer.request().method() === 'PATCH')
  await row(app.page, 'Order flour').getByRole('checkbox').click()
  await expect(app.page.locator('#sidebar').getByRole('button', { name: /^Action items/ })).toContainText('17')
  expect((await saved).ok()).toBe(true)
  await app.restart()
  await app.go('/action-items')
  const { page } = app
  const items = page.getByRole('main').getByRole('checkbox')
  await page.getByRole('button', { name: 'Done', exact: true }).click()
  await expect(items).toHaveCount(1)
  await row(page, 'Order flour').getByRole('checkbox').click()
  await page.getByRole('button', { name: 'Open', exact: true }).click()
  await expect(items).toHaveCount(18)
})

test('a new summary keeps the ticks, each on its own task', async ({ app }) => {
  const { page } = app
  const rows = page.getByRole('main').getByRole('listitem').filter({ has: page.getByRole('combobox') })
  // Read in one go, since the list changes while it is read.
  const list = async () =>
    (
      await rows.evaluateAll((found) =>
        found.map((one) => {
          const [box, owner] = ['input[type=checkbox]', '[role=combobox]'].map((part) => one.querySelector<HTMLInputElement>(part))
          return `${box?.checked ? 'done' : 'open'}: ${one.querySelector('label')?.textContent}, ${owner?.value}`
        }),
      )
    ).sort()
  const redo = async (...tasks: string[]) => {
    app.summaries.summary = ['## Summary', 'The team packs.', '', '## Action items', ...tasks.map((task) => `- ${task} - 2027-01-04`)].join('\n')
    await page.getByRole('button', { name: 'More actions', exact: true }).click()
    await page.getByRole('menuitem', { name: 'Redo summary' }).click()
    await page.getByRole('dialog', { name: 'Redo the summary' }).getByRole('button', { name: 'Redo' }).click()
  }
  await app.go('/meetings/1')
  await page.getByRole('tab', { name: /^Action items/ }).click()
  await redo('Fill in the form - Ola', 'Fill in the form - Kari', 'Pack the boxes - Ola')
  await expect.poll(list, { timeout: 30_000 }).toEqual(['open: Fill in the form, Kari', 'open: Fill in the form, Ola', 'open: Pack the boxes, Ola'])

  const tick = async (task: string) => {
    const saved = page.waitForResponse((answer) => answer.request().method() === 'PATCH')
    await page.getByRole('checkbox', { name: task }).first().click()
    expect((await saved).ok()).toBe(true)
  }
  await tick('Fill in the form')
  await tick('Pack the boxes')
  await expect.poll(list).toEqual(['done: Fill in the form, Ola', 'done: Pack the boxes, Ola', 'open: Fill in the form, Kari'])

  await redo('Fill in the form - Kari', 'Fill in the form - Ola', 'Pack boxes - Ola')
  await expect.poll(list, { timeout: 30_000 }).toEqual(['done: Fill in the form, Ola', 'done: Pack boxes, Ola', 'open: Fill in the form, Kari'])
})

test('several items are picked from the menu of a row', async ({ app }) => {
  const { page } = app
  const menus = row(page, 'Print the menus')
  await menus.hover()
  await menus.getByRole('button', { name: /more|menu|actions/i }).last().click()
  await page.getByRole('menuitem', { name: 'Select', exact: true }).click()
  await expect(page.getByRole('checkbox', { name: /^Select: /, checked: true })).toHaveCount(1)
})

test('a shared item is found under each of its people, and an unsure owner can still be read', async ({ app }) => {
  const { page } = app
  const actions = `- Kari Nordmann - Taste the bread - week 2
- Paint the sign - Kari Nordmann og Ola Hansen - next week
- Rent a van - the design team - Friday`
  app.summaries.summary = `## Summary\nBread.\n\n## Action items\n${actions}\n`
  await app.api('POST', '/meetings/1/summaries', {})
  await expect(owner(page, 'Paint the sign')).toHaveValue('Kari Nordmann og Ola Hansen', { timeout: 30_000 })
  await expect(row(page, 'Paint the sign')).toContainText('next week')
  await page.getByLabel('Owner', { exact: true }).selectOption({ label: 'Ola Hansen' })
  await expect(row(page, 'Paint the sign')).toBeVisible()
  await expect(row(page, 'Taste the bread')).toBeHidden()
  await page.getByLabel('Owner', { exact: true }).selectOption({ label: 'Kari Nordmann' })
  await expect(row(page, 'Taste the bread')).toBeVisible()

  // Nothing is lost in the list, so the summary leaves the section to it.
  await app.go('/meetings/1')
  await expect(page.getByText('Bread.')).toBeVisible()
  await expect(page.getByText('Rent a van - the design team - Friday')).toBeHidden()
  await page.getByRole('tab', { name: /^Action items/ }).click()
  await expect(page.getByText('Rent a van')).toBeVisible()
  await page.getByRole('tab', { name: 'Summary', exact: true }).click()
  app.summaries.summary = `## Summary\nBread.\n\n## Action items\n${actions}\n- Call the baker - Ola or Kari - Friday\n`
  await app.api('POST', '/meetings/1/summaries', {})
  await expect(page.getByText('Call the baker - Ola or Kari - Friday')).toBeVisible({ timeout: 30_000 })
})
