import { expect, test } from '../../rig/app.ts'

test.use({ start: 'new' })

const heading = { name: 'Choose a summary engine' }

test('a new install opens the setup, and it can be finished and does not come back', async ({ app }) => {
  const { page } = app
  await expect(page.getByRole('heading', heading)).toBeVisible()
  await page.getByRole('radio', { name: 'OpenAI or another service' }).click()
  await expect(page.getByRole('button', { name: 'Finish' })).toHaveAttribute('aria-disabled', 'true')

  await page.getByRole('button', { name: 'Another service' }).click()
  const address = page.getByRole('textbox', { name: 'Address' })
  await address.fill(app.summaries.url)
  await address.press('Enter')
  await expect(page.getByText('Click to see the models')).toBeVisible()
  await page.getByLabel('Model', { exact: true }).click()
  const model = page.getByRole('option', { name: /^invented-large/ })
  await expect(model).toBeVisible()
  await model.click()
  await page.getByRole('button', { name: 'Test', exact: true }).click()
  await expect(page.getByText(/^Works \(/)).toBeVisible()

  await page.getByRole('button', { name: 'Finish' }).click()
  await expect(page.getByRole('heading', heading)).toBeHidden()
  await app.restart()
  await expect(app.page.locator('#sidebar').getByRole('button', { name: 'More ways to start' })).toBeVisible()
  await expect(app.page.getByRole('heading', heading)).toBeHidden()
})

test('each choice shows how to get started, and its links open in the browser', async ({ app }) => {
  const { page } = app
  await page.getByRole('radio', { name: 'OpenAI or another service' }).click()
  for (const service of ['OpenAI', 'OpenRouter', 'Groq', 'Mistral']) {
    const choice = page.getByRole('group', { name: 'Service' }).getByRole('button', { name: service, exact: true })
    await choice.click()
    await expect(choice).toHaveAttribute('aria-pressed', 'true')
    await expect(page.getByRole('heading', { name: `Set up ${service}` })).toBeVisible()
  }
  await page.getByRole('radio', { name: 'Claude (API key)' }).click()
  await page.getByRole('link', { name: 'Open the Claude Console' }).or(page.getByRole('button', { name: 'Open the Claude Console' })).click()
  await expect.poll(() => app.opened).toEqual(['https://platform.claude.com/'])
})

test('a key that is refused is saved, and the app says that it does not work', async ({ app }) => {
  const { page } = app
  await page.getByRole('radio', { name: 'OpenAI or another service' }).click()
  await page.getByRole('button', { name: 'Another service' }).click()
  const address = page.getByRole('textbox', { name: 'Address' })
  await address.fill(app.summaries.url)
  await address.press('Enter')
  app.summaries.failWith = 401
  await page.locator('input[type=password]').fill('not-a-real-key-0000')
  await page.getByRole('button', { name: 'Save key' }).click()
  await expect(page.getByText(/^Key saved, but the check failed: .*key/)).toBeVisible()

  // Also after a restart it is not ready, until a key works.
  const refused = /^The key was refused\./
  await expect(page.getByText(refused)).toBeVisible()
  await app.restart()
  // The installed app has a new page after a restart.
  await app.page.getByRole('radio', { name: '127.0.0.1' }).click()
  await expect(app.page.getByText(refused)).toBeVisible()
  await expect(app.page.getByRole('button', { name: 'Finish' })).toHaveAttribute('aria-disabled', 'true')
})
