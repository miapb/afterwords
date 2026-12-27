import { parse } from 'node:path'
import { powershell } from '../../rig/installed-app.ts'
import { expect, startRecording, stopRecording, test } from '../recordings/record.ts'

test('an almost full disk is told at the start of a recording, which goes on', async ({ app }) => {
  const root = parse(app.data).root
  const filler = `${root}afterwords-test-filler.bin`
  powershell(`fsutil file createnew '${filler}' ((Get-PSDrive ${root[0]}).Free - 300MB)`)
  try {
    await startRecording(app)
    await expect(app.page.getByText(/The disk is almost full\. It had room for/)).toBeVisible()
    expect((await app.api<{ active: boolean }>('GET', '/recording/status')).active).toBe(true)
    await stopRecording(app)
  } finally {
    powershell(`Remove-Item '${filler}'`)
  }
})
