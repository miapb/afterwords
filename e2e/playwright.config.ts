import { defineConfig } from '@playwright/test'
import { INSTALLED } from './rig/paths.ts'

const ci = Boolean(process.env.CI)

export default defineConfig({
  outputDir: 'out/results',
  globalSetup: './rig/setup.ts',
  forbidOnly: ci,
  // A test that only passes the second time is a fault in the app or in the test, so it is not hidden.
  retries: 0,
  // Windows has one AfterWords and one sound card.
  workers: INSTALLED ? 1 : undefined,
  reporter: [['list'], ['html', { outputFolder: 'out/report', open: 'never' }]],
  expect: { timeout: 10_000 },
  // Scrollbars take their room here too, as they do in the app on Windows.
  use: { launchOptions: { ignoreDefaultArgs: ['--hide-scrollbars'] } },
  projects: [
    { name: 'invented meetings', testDir: 'tests/setup', testMatch: 'meetings.setup.ts' },
    { name: 'models', testDir: 'tests/setup', testMatch: 'models.setup.ts' },
    {
      name: 'click-through',
      testDir: 'tests/click-through',
      dependencies: ['invented meetings'],
      fullyParallel: true,
      timeout: INSTALLED ? 180_000 : 60_000,
    },
    {
      // Real time and the real speech model, so one at a time.
      name: 'recordings',
      testDir: 'tests/recordings',
      dependencies: ['models'],
      workers: 1,
      timeout: 12 * 60_000,
    },
    // Takes an hour and more, so only by its name: a workflow of its own runs it.
    { name: 'hour', testDir: 'tests/hour', dependencies: ['models'], workers: 1 },
    ...(INSTALLED
      ? [
          { name: 'installed', testDir: 'tests/installed', dependencies: ['invented meetings', 'models'], timeout: 12 * 60_000 },
          { name: 'update', testDir: 'tests/update', testMatch: 'update.spec.ts', timeout: 12 * 60_000 },
          { name: 'test-versions', testDir: 'tests/update', testMatch: 'test-versions.spec.ts', timeout: 12 * 60_000 },
          { name: 'release', testDir: 'tests/release', timeout: 12 * 60_000 },
        ]
      : []),
  ],
})
