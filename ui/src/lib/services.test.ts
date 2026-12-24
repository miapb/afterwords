import { afterEach, expect, it, vi } from 'vitest'
import { ollamaGuide } from './services'

const LINUX = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/605.1.15 (KHTML, like Gecko)'
const WINDOWS = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'

const run = (agent: string) => {
  vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue(agent)
  vi.stubGlobal('isTauri', true)
}

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const words = () => ollamaGuide().steps.map((step) => step.text).join(' ')

it('sends people on Linux to the page and the commands for Linux', () => {
  run(LINUX)
  expect(ollamaGuide().steps[0]?.page?.url).toBe('https://ollama.com/download/linux')
  expect(words()).toContain('ollama pull qwen3:14b')
  // Ollama has no window there to choose a model in.
  expect(words()).not.toContain('message field')
})

it('keeps to the app on Windows', () => {
  run(WINDOWS)
  expect(ollamaGuide().steps[0]?.page?.url).toBe('https://ollama.com/download/windows')
  expect(words()).toContain('message field')
  expect(words()).not.toContain('terminal')
})
