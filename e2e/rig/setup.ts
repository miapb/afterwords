import { join } from 'node:path'
import { DIST, INSTALLED, need, PYTHON } from './paths.ts'

/** Says at once what is missing, before any test starts. */
export default function setup() {
  if (INSTALLED) {
    // The tests delete what the app's window remembers, change its program and fill the disk.
    if (!process.env.GITHUB_ACTIONS) throw new Error('The installed app is only tested on a GitHub machine: Actions > Installed Windows app')
    return need(PYTHON, 'E2E_INSTALLED is not the folder of an installed AfterWords')
  }
  need(PYTHON, 'run "uv sync --frozen --extra openvino --extra claude-api --extra secrets" in service/')
  need(join(DIST, 'index.html'), 'run "npm ci" and "npm run build" in ui/')
}
