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
    await page.mouse.move(150, 420)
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
