import { expect, test, type App } from '../../rig/app.ts'
import { TITLE } from '../../rig/summary-service.ts'

interface Meeting {
  meeting: { title: string; status: string }
  note: string | null
  summary: { body_markdown: string } | null
}
const meeting = (app: App, id: number) => app.api<Meeting>('GET', `/meetings/${id}`)
const names = async (app: App, id: number) => {
  const { speakers } = await app.api<{ speakers: { label: string; display_name: string | null }[] }>('GET', `/meetings/${id}/transcript`)
  return Object.fromEntries(speakers.map((s) => [s.label, s.display_name]))
}

test('people get names: with Enter, by leaving the field, and Esc keeps the old one', async ({ app }) => {
  const { page } = app
  await app.go('/meetings/3')
  await page.getByRole('button', { name: /needs? (a )?name/ }).first().click()
  const list = page.getByRole('dialog').last()
  const field = (label: string) => list.getByRole('textbox', { name: `Name of ${label}` })
  await field('Speaker 1').fill('Nils Testmann')
  await field('Speaker 1').press('Enter')
  await field('Speaker 2').fill('Eva Prøve')
  await field('Speaker 3').click()
  await expect.poll(() => names(app, 3)).toMatchObject({ 'Speaker 1': 'Nils Testmann', 'Speaker 2': 'Eva Prøve' })
  await field('Speaker 3').fill('Not kept')
  await field('Speaker 3').press('Escape')
  await expect(list).toBeVisible()
  await field('Speaker 1').fill('')
  await field('Speaker 1').press('Enter')
  await expect.poll(() => names(app, 3)).toMatchObject({ 'Speaker 1': null, 'Speaker 2': 'Eva Prøve', 'Speaker 3': null })
  await expect(field('Speaker 1')).toHaveValue('Speaker 1')
})

test('a name typed just before clicking somewhere else is kept', async ({ app }) => {
  const { page } = app
  await app.go('/meetings/4')
  await page.getByRole('button', { name: /^Participants: / }).click()
  await page.getByRole('dialog').last().getByRole('textbox', { name: 'Name of Speaker 1' }).fill('Åse Endret')
  await page.mouse.click(700, 600)
  await expect.poll(() => names(app, 4)).toMatchObject({ 'Speaker 1': 'Åse Endret' })
})

test('typed notes are there after a new start', async ({ app }) => {
  const notes = () => app.page.getByRole('textbox', { name: 'Your notes' })
  const open = () => app.page.getByRole('button', { name: 'Notes', exact: true })
  await app.go('/meetings/2')
  await open().click()
  await notes().fill('Ærlig talt: ask about the blåbær')
  await expect.poll(async () => (await meeting(app, 2)).note).toBe('Ærlig talt: ask about the blåbær')
  await app.restart()
  await app.go('/meetings/2')
  await expect(open()).toBeVisible()
  if ((await open().getAttribute('aria-pressed')) === 'false') await open().click()
  await expect(notes()).toHaveValue('Ærlig talt: ask about the blåbær')
})

test('a new summary replaces the old one, and a name chosen by hand stays', async ({ app }) => {
  const { page } = app
  await app.go('/meetings/1')
  await app.api('POST', '/meetings/1/summaries', {})
  await expect(page.getByRole('main').getByText('The team went through the bakery opening.')).toBeVisible({ timeout: 30_000 })
  expect((await meeting(app, 1)).meeting.title).toBe('Bakery opening plan')
  expect(app.summaries.asked.map((q) => q.messages[0]?.content).join('\n')).not.toContain('naming a meeting')

  await page.getByRole('button', { name: /cost of this summary/ }).click()
  await expect(page.getByRole('dialog', { name: 'Cost' })).toContainText(/Tokens written\s*1,900/)
  await page.getByRole('button', { name: 'See all usage' }).click()
  await expect(page.getByText('By model')).toBeVisible()
})

test('a task opens the transcript where it was said, and one that was not said asks for a look', async ({ app }) => {
  const { page } = app
  await app.go('/meetings/1')
  await app.api('POST', '/meetings/1/summaries', {})
  const said = page.getByRole('button', { name: /^Open the transcript at .*: Call the oven supplier$/ })
  await page.getByRole('tab', { name: /^Action items/ }).click()
  await expect(said).toBeVisible({ timeout: 30_000 })
  await expect(page.getByRole('listitem').filter({ hasText: 'Order the flour' })).toContainText('Check the task: it was not found in the transcript.')
  await said.click()
  await expect(page.getByRole('complementary', { name: 'Transcript' })).toContainText('says line 0')
})

test('a meeting without a name gets one from its summary', async ({ app }) => {
  await app.api('PATCH', '/meetings/2', { title: 'Meeting 2026-12-24 11:00' })
  await app.api('POST', '/meetings/2/summaries', {})
  await expect.poll(async () => (await meeting(app, 2)).meeting.title, { timeout: 30_000 }).toBe(TITLE)
})

test('the transcript and Ask open beside the meeting and close again', async ({ app }) => {
  const { page } = app
  await app.go('/meetings/1')
  const transcript = page.getByRole('complementary', { name: 'Transcript' })
  const toggle = page.getByRole('button', { name: 'Transcript', exact: true })
  await expect(toggle).toBeVisible()
  if ((await toggle.getAttribute('aria-pressed')) === 'false') await toggle.click()
  await expect(transcript).toContainText('the oven for the Bergen shop is late')
  // Three quick clicks end as one.
  await toggle.evaluate((button: HTMLElement) => [1, 2, 3].forEach(() => button.click()))
  await expect(transcript).toBeHidden()

  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await page.locator('#ask-field').fill('When do we open?')
  await page.locator('#ask-field').press('Enter')
  await expect(page.getByRole('list', { name: 'Questions and answers' })).toContainText('Open on 12 January', { timeout: 30_000 })
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await expect(page.locator('#ask-field')).toBeHidden()
})

test('the buttons of a meeting keep their words beside the transcript, and stay when the page scrolls', async ({ app }) => {
  const { page } = app
  await page.setViewportSize({ width: 1280, height: 800 })
  await app.go('/meetings/1')
  const transcript = page.getByRole('button', { name: 'Transcript', exact: true })
  await expect(transcript).toBeVisible()
  if ((await transcript.getAttribute('aria-pressed')) === 'false') await transcript.click()
  const bar = page.locator('main header')
  for (const word of ['Notes', 'Ask', 'Transcript']) {
    const box = await bar.getByText(word, { exact: true }).boundingBox()
    expect(box?.width).toBeGreaterThan(15)
  }
  await page.locator('main article').evaluate((article) => (article.scrollTop = article.scrollHeight))
  await expect(transcript).toBeInViewport({ ratio: 1 })

  // The smallest window: nothing is wider than it, and the buttons are still there by name.
  await page.setViewportSize({ width: 720, height: 800 })
  for (const name of ['Notes', 'Ask', 'Transcript', 'More actions']) {
    await expect(page.getByRole('button', { name, exact: true })).toBeInViewport({ ratio: 1 })
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(720)
})

for (const width of [1280, 960]) {
  test(`a search does not cover the buttons of the meeting it opened, ${String(width)} wide`, async ({ app }) => {
    const { page } = app
    await page.setViewportSize({ width, height: 800 })
    await app.go('/meetings/1')
    const transcript = page.getByRole('button', { name: 'Transcript', exact: true })
    await expect(transcript).toBeVisible()
    if ((await transcript.getAttribute('aria-pressed')) === 'true') await transcript.click()
    const field = page.getByRole('searchbox', { name: 'Search meetings' })
    await field.click()
    await field.fill('oven')
    await page.locator('[data-search-result]').first().click()
    await expect(field).toHaveValue('oven')
    await page.getByRole('button', { name: 'More actions' }).click()
    await page.keyboard.press('Escape')
    const ask = page.getByRole('button', { name: 'Ask', exact: true })
    await ask.click()
    await expect(ask).toHaveAttribute('aria-pressed', 'true')
    // Beside the page the field is above the panel, with its words to read.
    if (width < 1100) return
    const colors = await field.evaluate((input) => {
      const box = input.closest('[role="search"]')
      return [getComputedStyle(input).color, box && getComputedStyle(box).backgroundColor]
    })
    expect(colors[0]).not.toBe(colors[1])
  })
}

test('a note that was not saved can be tried again, with the transcript beside it', async ({ app }) => {
  const { page } = app
  await page.setViewportSize({ width: 1180, height: 800 })
  await app.go('/meetings/1')
  const transcript = page.getByRole('button', { name: 'Transcript', exact: true })
  await expect(transcript).toBeVisible()
  if ((await transcript.getAttribute('aria-pressed')) === 'false') await transcript.click()
  const notes = page.getByRole('button', { name: 'Notes', exact: true })
  if ((await notes.getAttribute('aria-pressed')) === 'false') await notes.click()
  const put = /\/meetings\/1\/note/
  await page.route(put, (route) => (route.request().method() === 'GET' ? route.continue() : route.abort()))
  await page.getByRole('textbox', { name: 'Your notes' }).fill('Ask about the oven')
  const again = page.locator('main header').getByRole('button', { name: 'Try again' })
  await expect(again).toBeVisible({ timeout: 15_000 })
  await page.unroute(put)
  await again.click()
  await expect.poll(async () => (await meeting(app, 1)).note).toBe('Ask about the oven')
})

test('in a low window the summary starts in view', async ({ app }) => {
  const { page } = app
  await page.setViewportSize({ width: 960, height: 516 })
  await app.go('/meetings/1')
  await expect(page.getByRole('tabpanel').getByRole('paragraph').first()).toBeInViewport({ ratio: 1 })
  for (const name of [/^(Tags: |Add tags)/, /^Participants: /]) {
    await expect(page.getByRole('button', { name })).toBeInViewport({ ratio: 1 })
  }
  // A line each, so they are easy to tell apart.
  const tops = await page.getByRole('main').locator('dl dt').evaluateAll((labels) => labels.map((label) => label.getBoundingClientRect().top))
  expect(tops.length).toBeGreaterThan(3)
  expect(new Set(tops).size).toBe(tops.length)
})

test('a deleted meeting can be brought back, and is gone for good after that', async ({ app }) => {
  const { page } = app
  await app.go('/meetings/2')
  const remove = async () => {
    await page.getByRole('button', { name: 'More actions' }).click()
    await page.getByRole('menuitem', { name: /^Delete/ }).click()
    await page.getByRole('dialog', { name: 'Delete this meeting?' }).getByRole('button', { name: /^Delete/ }).click()
  }
  await remove()
  await page.getByRole('button', { name: 'Undo' }).click()
  await app.go('/meetings/2')
  await expect(page.getByRole('main').getByText('Design review').first()).toBeVisible()
  await remove()
  await expect.poll(async () => (await app.api<{ title: string }[]>('GET', '/meetings')).map((m) => m.title), { timeout: 30_000 })
    .not.toContain('Design review')
})

test('a decision is added to the log of its series, and found there', async ({ app }) => {
  const { page } = app
  const series = await app.newSeries('Shop plans')
  await app.api('PUT', '/meetings/1/series', { series_id: series.id })
  await app.go('/meetings/1')
  await page.getByRole('tab', { name: /^Decisions/ }).click()
  await page.getByRole('button', { name: 'Add decision' }).click()
  const form = page.getByRole('form', { name: 'Add a decision' })
  await form.getByRole('textbox', { name: 'What was decided' }).fill('Paint the shop blue')
  await form.getByRole('button', { name: 'Add to the log' }).click()
  await expect(form).toBeHidden()
  await app.go('/decisions')
  await expect(page.getByRole('main').getByText('Paint the shop blue').first()).toBeVisible()
})

test('a changed date moves the decisions and standup updates of the meeting', async ({ app }) => {
  const { page } = app
  const [first, second] = [5, 6]
  const series = await app.newSeries('Shop standup', 'Standup')
  for (const id of [first, second]) await app.api('PUT', `/meetings/${id}/series`, { series_id: series.id })
  const day = (id: number, date: string) => app.api('PATCH', `/meetings/${id}`, { started_at: `${date}T10:00:00+01:00` })
  await day(first, '2026-11-02')
  await day(second, '2026-11-09')
  await app.api('POST', `/meetings/${first}/decisions`, { kind: 'agreed', text: 'Buy the oven in Voss' })
  const log = () => app.api<{ id: number; versions: { kind: string; decided_on: string }[] }[]>('GET', `/series/${series.id}/decisions`)
  const [decision] = await log()
  await app.api('POST', `/meetings/${second}/decisions`, { kind: 'dropped', text: 'Not from Voss after all', decision_id: decision?.id })
  const versions = async () => (await log())[0]?.versions.map((v) => `${v.kind} ${v.decided_on}`)
  expect(await versions()).toEqual(['dropped 2026-11-09', 'agreed 2026-11-02'])
  await day(first, '2026-11-16')
  expect(await versions()).toEqual(['agreed 2026-11-16', 'dropped 2026-11-09'])
  await app.go('/decisions')
  await expect(page.getByRole('main').getByText('Buy the oven in Voss').first()).toBeVisible()
})
