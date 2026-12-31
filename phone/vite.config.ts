/// <reference types="vitest/config" />
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  publicDir: false,
  server: { port: 5174, strictPort: true },
  // The oldest iPhone the app supports has iOS 17.
  build: { target: 'safari17' },
  test: {
    environment: 'jsdom',
    include: ['src/**/*.test.{ts,tsx}'],
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    env: { TZ: 'Europe/Oslo' },
  },
})
