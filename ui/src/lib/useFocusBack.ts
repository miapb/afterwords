import { useLayoutEffect, useRef, type RefObject } from 'react'

/**
 * For text on a button that turns into a field while it is edited. Call `closing` just before the field goes:
 * when the keyboard is in it, the focus moves to the button that comes back, and not to nothing.
 */
export function useFocusBack(editing: boolean, field: RefObject<HTMLElement | null>) {
  const button = useRef<HTMLButtonElement>(null)
  const goBack = useRef(false)
  useLayoutEffect(() => {
    if (!editing && goBack.current) button.current?.focus()
    goBack.current = false
  }, [editing])
  const closing = () => {
    goBack.current = field.current?.contains(document.activeElement) ?? false
  }
  return { button, closing }
}
