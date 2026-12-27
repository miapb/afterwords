/**
 * Runs in the page before the app and stands in for the desktop shell, so the built interface runs in a
 * plain browser as it does in its own window. What the shell would do is asked of `window.rigShell`, which
 * the rig answers. `window.rigEmit` sends the page an event from the shell.
 */
export function desktopShell() {
  type Callback = (value: unknown) => void
  const callbacks = new Map<number, Callback>()
  const listeners = new Map<string, Set<number>>()
  let next = 1
  const page = window as unknown as Record<string, unknown> & {
    rigShell: (command: string, args: unknown) => Promise<unknown>
  }
  const own: Record<string, (args: Record<string, unknown>) => unknown> = {
    'plugin:event|listen': ({ event, handler }) => {
      const name = String(event)
      const set = listeners.get(name) ?? new Set()
      listeners.set(name, set.add(Number(handler)))
      return handler
    },
    'plugin:event|unlisten': ({ event, eventId }) => {
      listeners.get(String(event))?.delete(Number(eventId))
    },
    'plugin:window|is_maximized': () => false,
    'plugin:window|inner_size': () => ({ width: window.innerWidth * devicePixelRatio, height: window.innerHeight * devicePixelRatio }),
    'plugin:window|scale_factor': () => devicePixelRatio,
    // The browser of the tests has no zoom that a page can set; tests/installed/zoom.spec.ts tries the real one.
    'plugin:webview|set_webview_zoom': () => undefined,
  }
  page.isTauri = true
  page.__TAURI_EVENT_PLUGIN_INTERNALS__ = { unregisterListener: () => undefined }
  page.__TAURI_INTERNALS__ = {
    metadata: { currentWindow: { label: 'main' }, currentWebview: { windowLabel: 'main', label: 'main' } },
    transformCallback: (callback: Callback, once = false) => {
      const id = next++
      callbacks.set(id, (value) => {
        if (once) callbacks.delete(id)
        callback(value)
      })
      return id
    },
    unregisterCallback: (id: number) => callbacks.delete(id),
    invoke: async (command: string, args: Record<string, unknown> = {}) => {
      if (own[command]) return own[command](args)
      return page.rigShell(command, args)
    },
  }
  page.rigEmit = (event: string, payload: unknown) => {
    for (const id of listeners.get(event) ?? []) callbacks.get(id)?.({ event, id, payload })
  }
}
