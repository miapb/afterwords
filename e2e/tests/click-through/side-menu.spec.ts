import { expect, test } from '../../rig/app.ts'

test('search finds a line of a transcript and opens it there', async ({ app }) => {
  const { page } = app
  const search = page.getByPlaceholder('Search all meetings')
  const results = page.getByRole('region', { name: 'Search' })
  // These words are only in the transcripts.
  await search.fill('line 7: the oven')
  await results.getByRole('listitem').filter({ hasText: 'Bakery opening plan' }).getByRole('button', { name: /line 7/ }).click()
  const line = page.getByRole('main').getByText(/^Speaker 1 says line 7: /)
  await expect(line).toBeInViewport()
  await expect(page.getByRole('main').getByText('Bakery opening plan').first()).toBeVisible()
  await search.fill('no such word anywhere')
  await expect(results.getByText(/^No|Nothing/).first()).toBeVisible()
})

test('a tag filters the meetings, and the filter can be taken away', async ({ app }) => {
  const tag = app.page.getByRole('button', { name: /^Design \d/ })
  await tag.click()
  await expect(tag).toHaveAttribute('aria-pressed', 'true')
  await expect(app.page.locator('#sidebar').getByText('Bakery opening plan')).toBeHidden()
  await tag.click()
  await expect(app.page.locator('#sidebar').getByText('Bakery opening plan')).toBeVisible()
})

test('a right click on a meeting deletes it, and the delete can be undone', async ({ app }) => {
  const { page } = app
  const meeting = page.locator('#sidebar').getByText('Bakery opening plan')
  await meeting.click({ button: 'right' })
  await page.getByRole('menuitem', { name: 'Delete' }).click()
  await page.getByRole('dialog', { name: 'Delete this meeting?' }).getByRole('button', { name: 'Delete' }).click()
  await expect(meeting).toBeHidden()
  await page.getByRole('button', { name: 'Undo' }).click()
  await expect(meeting).toBeVisible()
})

test('the width is dragged, and Enter on the edge sets it back', async ({ app }) => {
  const { page } = app
  await expect(page.getByText('Latest meeting')).toBeVisible()
  const edge = page.getByRole('separator', { name: 'Resize meeting list' })
  const before = Number(await edge.getAttribute('aria-valuenow'))
  const box = (await edge.boundingBox())!
  // Waits until nothing lies over the edge any more, as in the first moment after the start.
  await edge.hover({ position: { x: box.width / 2, y: 300 } })
  await page.mouse.down()
  await page.mouse.move(box.x + 84, box.y + 300, { steps: 6 })
  await page.mouse.up()
  await expect.poll(async () => Number(await edge.getAttribute('aria-valuenow'))).toBeGreaterThan(before + 60)
  await edge.press('Enter')
  await expect(edge).toHaveAttribute('aria-valuenow', String(before))
})

test('the reminder to back up can be put away', async ({ app }) => {
  const reminder = app.page.getByText('Back up your meetings')
  await expect(reminder).toBeVisible()
  await reminder.locator('xpath=following::button[1]').click()
  await expect(reminder).toBeHidden()
})

test('long lists scroll by themselves, and the window never does', async ({ app }) => {
  const { page } = app
  const last = page.locator('#sidebar').getByText('Weekly sync').last()
  await expect(last).toBeVisible()
  for (let i = 0; i < 25; i++) await app.api('POST', '/meetings', { title: `Meeting number ${i}` })
  await expect(page.locator('#sidebar').getByText('Meeting number 24')).toBeVisible()
  await expect(last).not.toBeInViewport()
  const places = { '/': 'Latest meeting', '/action-items': 'Follow up number 8', '/settings/recording': 'Recording', '/meetings/1': 'Buy the second oven' }
  for (const [place, text] of Object.entries(places)) {
    await app.go(place)
    await expect(page.getByRole('main').getByText(text).first()).toBeVisible()
    await page.mouse.move(150, 320)
    for (let i = 0; i < 20; i++) await page.mouse.wheel(0, 400)
    if (place === '/') await expect(last).toBeInViewport()
    await page.mouse.move(800, 420)
    for (let i = 0; i < 20; i++) await page.mouse.wheel(0, 400)
    const scrolled = await page.evaluate(() => {
      const top = document.documentElement
      return [top.scrollTop, document.body.scrollTop, document.getElementById('root')!.scrollTop, top.scrollHeight - innerHeight]
    })
    expect(scrolled, place).toEqual([0, 0, 0, 0])
  }
})

test('the meetings and the tags both have room in an ordinary window', async ({ app }) => {
  const { page } = app
  for (let i = 0; i < 30; i++) {
    const tag = (await app.api('POST', '/tags', { name: `Topic ${i}` })) as { id: number }
    await app.api('PUT', `/meetings/${(i % 5) + 1}/tags/${tag.id}`)
  }
  await app.go('/')
  const menu = page.locator('#sidebar')
  const reminder = menu.getByText('Back up your meetings')
  await expect(reminder).toBeVisible()
  const tags = menu.getByRole('region', { name: 'Tags' })
  const tagRows = tags.locator('[aria-pressed]')
  const meetings = menu.locator('[data-side-list] li')
  // How many rows stand whole inside the part that scrolls.
  const whole = (rows: typeof tagRows) =>
    rows.evaluateAll((all) => {
      const area = (row: Element) => {
        let e = row.parentElement!
        while (getComputedStyle(e).overflowY !== 'auto') e = e.parentElement!
        return e.getBoundingClientRect()
      }
      return all.filter((row) => row.getBoundingClientRect().bottom <= area(row).bottom + 0.5).length
    })
  await expect.poll(() => whole(meetings)).toBeGreaterThanOrEqual(4)
  await tags.getByRole('button', { name: /^Show all \d/ }).click()
  await expect(tags.getByRole('button', { name: 'Show fewer' })).toBeVisible()
  await expect.poll(() => whole(meetings), 'meetings beside all tags').toBeGreaterThanOrEqual(4)
  const seen = await whole(tagRows)
  expect(seen, 'tags').toBeGreaterThanOrEqual(4)
  // Part of the next tag shows that there are more.
  const next = (await tagRows.nth(seen).boundingBox())!
  const rows = (await tagRows.first().locator('xpath=..').boundingBox())!
  expect(rows.y + rows.height - next.y, 'the next tag').toBeGreaterThan(8)
  expect(await menu.locator('> div').first().evaluate((e) => e.scrollHeight - e.clientHeight), 'the menu itself').toBe(0)
  expect(await page.evaluate(() => document.documentElement.scrollHeight - innerHeight), 'the window').toBe(0)

  // Without the reminder the tags get what it took.
  await menu.getByRole('button', { name: 'Hide until tomorrow' }).click()
  await expect(reminder).toBeHidden()
  await expect.poll(() => whole(tagRows), 'tags without the reminder').toBeGreaterThanOrEqual(6)
  expect(await whole(meetings), 'meetings without the reminder').toBeGreaterThanOrEqual(4)
  // A chosen tag from further down stays in view after the four that are always shown.
  const chosen = tags.getByRole('button', { name: /^Topic 9 / })
  await chosen.click()
  await tags.getByRole('button', { name: 'Show fewer' }).click()
  await expect(tagRows).toHaveCount(5)
  await expect(chosen).toHaveAttribute('aria-pressed', 'true')
  await expect.poll(() => whole(tagRows), 'the chosen tag').toBe(5)
})

test.describe('in a low window, or at a large size', () => {
  // The smallest window at normal size, and one of 1280 by 820 at 150 and at 175 %, and one a little lower than the first start.
  for (const [width, height] of [[720, 600], [853, 547], [731, 468], [1280, 770]] as const) {
    test(`everything in the side menu can be reached, ${width} by ${height}`, async ({ app }) => {
      const { page } = app
      const series = await app.newSeries('Shop standup', 'Standup')
      await app.api('PUT', '/meetings/5/series', { series_id: series.id })
      await page.setViewportSize({ width, height })
      await app.go('/')
      const menu = page.locator('#sidebar')
      if (!(await menu.isVisible())) await page.getByRole('button', { name: 'Show the side menu' }).first().click()
      await expect(menu.getByText('Back up your meetings')).toBeVisible()
      await expect(menu.getByRole('button', { name: 'Standup log' })).toBeVisible()
      const field = page.getByPlaceholder('Search all meetings')
      if (!(await field.isVisible())) await page.getByRole('button', { name: 'Search all meetings' }).click()
      await field.fill('oven')
      const results = page.getByRole('list', { name: 'Search results' })
      await results.getByRole('button').last().click({ trial: true })
      expect((await results.locator('xpath=..').boundingBox())!.height, 'room for the results').toBeGreaterThan(80)
      await field.fill('')
      const tag = menu.getByRole('region', { name: 'Tags' }).getByRole('button', { name: /^Weekly/ })
      await expect(tag).toBeVisible()
      await tag.click()
      await expect(tag).toHaveAttribute('aria-pressed', 'true')
      await tag.click()
      const list = menu.locator('[data-side-list]')
      expect((await list.boundingBox())!.height, 'room for the meetings').toBeGreaterThanOrEqual(120)
      await list.getByText('Weekly sync').last().click({ trial: true })
      const settings = menu.getByRole('button', { name: 'Settings', exact: true })
      await menu.getByRole('button', { name: 'Meetings', exact: true }).hover()
      await page.mouse.wheel(0, 1000)
      await expect.poll(async () => Math.ceil((await settings.boundingBox())!.y + (await settings.boundingBox())!.height)).toBeLessThanOrEqual(height)
      await settings.click()
      await expect(page).toHaveURL(/#\/settings/)
    })
  }
})
