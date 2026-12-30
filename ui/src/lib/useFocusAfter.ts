import { useCallback, type RefCallback } from 'react'

/**
 * For a button that goes away once it is pressed: when the keyboard is on it, or in what the ref is on, `focusNext`
 * says where it goes on, instead of nowhere. `focusNext` stays the same between renders.
 */
export function useFocusAfter(focusNext: () => void): RefCallback<HTMLElement> {
  return useCallback(
    (el: HTMLElement | null) => {
      if (!el) return
      return () => {
        if (!el.contains(document.activeElement)) return
        // Once the page is as it will be, and only when nothing there took the focus.
        queueMicrotask(() => {
          if (document.activeElement === document.body) focusNext()
        })
      }
    },
    [focusNext],
  )
}
