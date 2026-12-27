import { getCurrentWebview } from '@tauri-apps/api/webview'
import { getCurrentWindow } from '@tauri-apps/api/window'
import { useEffect, useRef, useState } from 'react'
import { fittingZoom, nextZoom, readZoom, writeZoom, zoomStep } from '../lib/zoom'
import styles from './WindowZoom.module.css'

const SHOWN_MS = 1500

/** The window's width at normal size, whatever the zoom is now. Null while it is minimized. */
async function windowWidth(): Promise<number | null> {
  const win = getCurrentWindow()
  const [size, scale] = await Promise.all([win.innerSize(), win.scaleFactor()])
  return size.width > 0 ? size.width / scale : null
}

/** Ctrl with +, - and 0 for the desktop window, as in a browser, and a short note of the new size. */
export function WindowZoom() {
  const [shown, setShown] = useState<{ zoom: number } | null>(null)
  const note = useRef<HTMLDivElement>(null)

  useEffect(() => {
    let active = true
    let chosen = readZoom(window.localStorage)
    let width = Infinity
    let current: number | null = null

    const apply = () => {
      const zoom = fittingZoom(chosen, width)
      if (zoom === current) return
      current = zoom
      getCurrentWebview().setZoom(zoom).catch(() => undefined)
    }
    const measure = () =>
      void windowWidth()
        .then((measured) => {
          if (active && measured !== null) width = measured
        })
        .catch(() => undefined)
        .then(() => {
          if (active) apply()
        })
    const onKey = (event: KeyboardEvent) => {
      const step = zoomStep(event)
      if (!step) return
      event.preventDefault()
      const before = fittingZoom(chosen, width)
      const next = fittingZoom(nextZoom(before, step), width)
      // With no room for a larger size, the one chosen in a wider window stays chosen.
      if (step !== 'in' || next !== before) {
        chosen = next
        writeZoom(window.localStorage, chosen)
      }
      apply()
      setShown({ zoom: next })
    }

    measure()
    const stop = getCurrentWindow().onResized(measure)
    window.addEventListener('keydown', onKey, true)
    return () => {
      active = false
      void stop.then((unlisten) => unlisten())
      window.removeEventListener('keydown', onKey, true)
    }
  }, [])

  useEffect(() => {
    if (!shown) return
    const box = note.current
    // A popover lies over an open dialog too.
    box?.showPopover()
    const timer = setTimeout(() => setShown(null), SHOWN_MS)
    return () => {
      clearTimeout(timer)
      box?.hidePopover()
    }
  }, [shown])

  const text = shown && `Size ${Math.round(shown.zoom * 100)}%`
  return (
    <>
      <span className="visually-hidden" role="status">
        {text}
      </span>
      <div ref={note} popover="manual" className={styles.note} aria-hidden="true">
        {text}
      </div>
    </>
  )
}
