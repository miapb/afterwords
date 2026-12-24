import type { InstalledApp } from '../../rig/installed-app.ts'
import { judgeTrack } from '../../rig/judge.ts'
import { expect, finished, mix, startRecording, test, written } from '../recordings/record.ts'

const [YES, NO] = ['6', '7']
const NOTE = 'Typed just before Quit: blåbær'
const wait = (seconds: number) => new Promise((resolve) => setTimeout(resolve, seconds * 1000))

test.describe('with meetings', () => {
  test.use({ start: 'meetings' })

  test('Quit in the tray menu saves what was typed a moment before', async ({ app }) => {
    const installed = app as InstalledApp
    await app.go('/meetings/2')
    await app.page.getByRole('button', { name: 'Your notes beside' }).click()
    // The note is also saved when nobody types for a moment. Held back here, so that Quit has to do it.
    await app.page.evaluate(() => {
      const later = window.setTimeout
      window.setTimeout = ((run: () => void, ms = 0) => later(run, ms < 500 ? ms : 1e9)) as typeof setTimeout
    })
    await app.page.getByRole('textbox', { name: 'Your notes' }).fill(NOTE)
    await wait(2)
    expect((await app.api<{ note: string }>('GET', '/meetings/2')).note).not.toBe(NOTE)
    installed.desktop('tray-quit')
    await installed.ended()
    expect(app.log).toContain('service stopped cleanly')
    await installed.open()
    expect((await app.api<{ note: string }>('GET', '/meetings/2')).note).toBe(NOTE)
  })
})

test('Quit during a recording asks first; No goes on, and Yes keeps what was recorded', async ({ app, sound }) => {
  const installed = app as InstalledApp
  const { said, mic, system } = mix(app, 'call')
  const question = () => expect.poll(() => installed.desktop('question'), { timeout: 20_000 }).toContain('A recording is running.')
  const id = await startRecording(app)
  const playing = await sound.play(mic, system)
  installed.desktop('tray-quit')
  await question()
  installed.desktop('answer', NO)
  await expect.poll(() => installed.desktop('question'), { timeout: 20_000 }).toBe('')
  await wait(said[3]!.end - (Date.now() - playing.started) / 1000)
  expect((await app.api<{ active: boolean }>('GET', '/recording/status')).active).toBe(true)
  installed.desktop('tray-quit')
  await question()
  installed.desktop('answer', YES)
  await installed.ended()
  playing.stop()

  await installed.open()
  await finished(app, id)
  const lines = await written(app, id)
  for (const track of ['mic', 'system'] as const) expect(judgeTrack(track, said.slice(0, 4), lines).lost, track).toBeLessThan(0.15)
})
