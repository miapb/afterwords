/// <reference types="vitest/config" />
import { defineConfig, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import { forPhone } from './src/phone/words.ts'

// Only for the built app: the dev server injects inline scripts that a strict policy would block.
const CSP = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self'",
  "img-src 'self' data:",
  "connect-src 'self' http://127.0.0.1:* ipc: http://ipc.localhost",
  "object-src 'none'",
  "base-uri 'none'",
  "form-action 'none'",
].join('; ')

function contentSecurityPolicy(): Plugin {
  return {
    name: 'content-security-policy',
    apply: 'build',
    transformIndexHtml: () => [
      { tag: 'meta', attrs: { 'http-equiv': 'Content-Security-Policy', content: CSP }, injectTo: 'head-prepend' },
    ],
  }
}

/** The app's own texts say "this phone" in the phone's build. */
function phoneWords(): Plugin {
  return {
    name: 'phone-words',
    enforce: 'pre',
    transform: (code, id) => (/\/ui\/src\/.*\.tsx?$/.test(id) && !id.endsWith('/phone/words.ts') ? { code: forPhone(code), map: null } : null),
  }
}

/** The page reaches under the clock and the bar at the bottom; `phone.css` keeps what is in it clear of them. */
function wholeScreen(): Plugin {
  return {
    name: 'whole-screen',
    transformIndexHtml: (html) => html.replace('initial-scale=1.0', 'initial-scale=1.0, viewport-fit=cover'),
  }
}

export default defineConfig(({ command, mode }) => {
  if (command === 'build' && mode === 'mock') throw new Error('Mock mode is for the dev server only; build without --mode mock.')
  // With the mock service: VITE_PHONE=1 in the environment.
  const phone = mode === 'phone' || process.env.VITE_PHONE === '1'
  return {
    plugins: [phone && phoneWords(), phone && wholeScreen(), react(), contentSecurityPolicy()],
    ...(mode === 'phone' && { define: { 'import.meta.env.VITE_PHONE': '"1"' } }),
    // The mock service worker is served in mock mode only, so it never ships in a build.
    publicDir: mode === 'mock' ? 'mock-public' : false,
    server: { port: 5173, strictPort: true, host: '127.0.0.1', fs: { allow: ['.', '../CHANGELOG.md', '../service/section-names.json'] } },
    // One ~500 kB bundle is fine for an app loaded from disk by the desktop shell.
    build: { chunkSizeWarningLimit: 700 },
    preview: { port: 4173, strictPort: true, host: '127.0.0.1' },
    test: {
      environment: 'jsdom',
      globals: true,
      setupFiles: ['./src/test/setup.ts'],
      // On a busy computer the first page alone takes seconds, so a limit only ends a test that hangs.
      testTimeout: 30_000,
      // Fixed zone with daylight saving, so the day-boundary tests mean the same on every PC.
      env: { TZ: 'Europe/Oslo' },
      // The contrast test reads the colours; other stylesheets stay empty in tests.
      css: { include: [/styles\/tokens\.css/, /\?raw/], modules: { classNameStrategy: 'non-scoped' } },
    },
  }
})
