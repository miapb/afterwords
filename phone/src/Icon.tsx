import type { ReactNode } from 'react'

// The drawings are those of the PC app (ui/src/components/Icon.tsx).
const PATHS = {
  back: <path d="M19 12H5m6-6-6 6 6 6" />,
  chevron: <path d="m10 7 5 5-5 5" />,
  done: <path d="m5 12 5 5 9-10" />,
  play: <path d="M7 4.8v14.4a1 1 0 0 0 1.5.86l11.6-7.2a1 1 0 0 0 0-1.72L8.5 3.94A1 1 0 0 0 7 4.8z" fill="currentColor" stroke="none" />,
  stop: <rect x="5" y="5" width="14" height="14" rx="2.5" fill="currentColor" stroke="none" />,
  settings: (
    <>
      <circle cx="12" cy="12" r="3" />
      <path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z" />
    </>
  ),
} satisfies Record<string, ReactNode>

export function Icon({ name, label }: { name: keyof typeof PATHS; label?: string }) {
  return (
    <svg className="icon" viewBox="0 0 24 24" role={label && 'img'} aria-label={label} aria-hidden={!label}>
      {PATHS[name]}
    </svg>
  )
}

/** Sound that turns into lines of text. */
export function LogoMark() {
  return (
    <svg className="mark" viewBox="4 6 25 20" aria-hidden="true">
      <g fill="var(--accent)">
        <rect x="5" y="13" width="2" height="6" rx="1" />
        <rect x="9" y="10" width="2" height="12" rx="1" />
        <rect x="13" y="7" width="2" height="18" rx="1" />
        <rect x="17" y="11" width="2" height="10" rx="1" />
      </g>
      <g fill="currentColor">
        <rect x="21" y="11" width="7" height="2" rx="1" />
        <rect x="21" y="15" width="7" height="2" rx="1" opacity=".75" />
        <rect x="21" y="19" width="5" height="2" rx="1" opacity=".5" />
      </g>
    </svg>
  )
}

/** The mark and the name, above the first pages. */
export function Brand() {
  return (
    <div className="brand">
      <LogoMark />
      AfterWords
    </div>
  )
}
