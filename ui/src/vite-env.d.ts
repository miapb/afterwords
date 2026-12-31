/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_MEETINGNOTES_URL?: string
  readonly VITE_MEETINGNOTES_TOKEN?: string
  /** '1' in the phone's build. */
  readonly VITE_PHONE?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
