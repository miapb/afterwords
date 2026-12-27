import type { App } from '../../rig/app.ts'
import { hear, lost, type Said } from '../../rig/judge.ts'
import { expect, finished, mix, startRecording, stopRecording, test, written } from './record.ts'

const wait = (seconds: number) => new Promise((resolve) => setTimeout(resolve, seconds * 1000))

/** Gives the share that is missing of the lines `from` up to `to`, on each track. `said` is all that was played. */
async function listen(app: App, id: number, said: Said[]) {
  const lines = await written(app, id)
  console.log(lines.map((line) => `  ${line.start.toFixed(0).padStart(4)} s ${line.track.padEnd(6)} ${line.text}`).join('\n'))
  const heard = hear(said, lines)
  return (from: number, to: number) => {
    const part = heard.filter((line) => line.start >= said[from]!.start && line.end <= said[to - 1]!.end)
    return { mic: lost(part.filter((line) => line.track === 'mic')), system: lost(part.filter((line) => line.track === 'system')) }
  }
}

test('what is said during a pause is not written, and the rest is', async ({ app, sound }) => {
  const { said, ...scene } = mix(app, 'call')
  const id = await startRecording(app)
  const playing = await sound.play(scene.mic, scene.system)
  await wait(said[3]!.end)
  await app.page.getByRole('button', { name: 'Pause recording' }).click()
  await wait(said[7]!.end - said[3]!.end)
  await app.page.getByRole('button', { name: 'Resume recording' }).click()
  await wait(said[10]!.end - said[7]!.end + 0.5)
  await stopRecording(app)
  playing.stop()
  await finished(app, id)
  const missing = await listen(app, id, said.slice(0, 11))
  for (const [from, to] of [[0, 4], [8, 11]] as const) {
    expect(missing(from, to).mic).toBeLessThan(0.15)
    expect(missing(from, to).system).toBeLessThan(0.15)
  }
  expect(missing(4, 7).mic).toBeGreaterThan(0.8)
  expect(missing(4, 7).system).toBeGreaterThan(0.8)
})

test('a second recording starts straight after the first, and both are written', async ({ app, sound }) => {
  const { said, ...scene } = mix(app, 'call')
  const ids: number[] = []
  for (let turn = 0; turn < 2; turn++) {
    ids.push(await startRecording(app))
    const playing = await sound.play(scene.mic, scene.system)
    await wait(said[3]!.end + 0.5)
    await stopRecording(app)
    playing.stop()
  }
  expect(ids[0]).not.toBe(ids[1])
  for (const id of ids) {
    await finished(app, id)
    const missing = (await listen(app, id, said.slice(0, 4)))(0, 4)
    expect(missing.mic).toBeLessThan(0.15)
    expect(missing.system).toBeLessThan(0.15)
  }
})

test('a recording of two seconds ends well', async ({ app }) => {
  const id = await startRecording(app)
  await wait(2)
  await stopRecording(app)
  await finished(app, id)
})

test('when the headset is unplugged, the recording goes on with the other microphone', async ({ app, sound }) => {
  test.skip(process.platform === 'win32', 'the machines on GitHub have only one microphone')
  const { said, ...scene } = mix(app, 'call')
  const id = await startRecording(app)
  const playing = await sound.play(scene.mic, scene.system)
  await wait(said[5]!.end)
  sound.unplug()
  await wait(said[13]!.end - said[5]!.end + 0.5)
  await stopRecording(app)
  await playing.over
  await finished(app, id)
  const missing = await listen(app, id, said)
  expect(missing(0, 6).mic).toBeLessThan(0.15)
  // The change itself may cost a line.
  expect(missing(7, 14).mic).toBeLessThan(0.25)
  expect(missing(0, 14).system).toBeLessThan(0.15)
})

test('when the service is killed, the recording so far is still there', async ({ app, sound }) => {
  const { said, ...scene } = mix(app, 'call')
  const id = await startRecording(app)
  const playing = await sound.play(scene.mic, scene.system)
  await wait(said[7]!.end + 1)
  await app.crash()
  playing.stop()
  await finished(app, id)
  // The last seconds may not have reached the disk.
  const missing = (await listen(app, id, said.slice(0, 8)))(0, 6)
  expect(missing.mic).toBeLessThan(0.15)
  expect(missing.system).toBeLessThan(0.15)
})
