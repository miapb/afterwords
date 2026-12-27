import { useRef, useState, type ChangeEvent, type KeyboardEvent } from 'react'

/**
 * A name edited where it stands: Enter saves it and the keyboard stays in the field, and leaving the field saves
 * it too, once. Emptied or refused, the field shows the name it still has. The result goes on the input.
 */
export function useNameField(saved: string, rename: (name: string) => Promise<unknown>) {
  const [value, setValue] = useState(saved)
  // The name on its way: the page has the old one until the service has answered and the list is fetched again.
  const sent = useRef<{ from: string; to: string } | null>(null)
  const save = () => {
    const typed = value.trim()
    const current = sent.current?.from === saved ? sent.current.to : saved
    if (!typed) setValue(current)
    else if (typed !== current) {
      const before = sent.current
      const now = { from: saved, to: typed }
      sent.current = now
      rename(typed).catch(() => {
        if (sent.current !== now) return
        sent.current = before
        // Not what was typed since then.
        setValue((shown) => (shown.trim() === typed ? current : shown))
      })
    }
  }
  return {
    value,
    onChange: (e: ChangeEvent<HTMLInputElement>) => setValue(e.target.value),
    onBlur: save,
    onKeyDown: (e: KeyboardEvent) => {
      if (e.key === 'Enter') save()
    },
  }
}
