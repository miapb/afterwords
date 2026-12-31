import { Icon } from './Icon.tsx'
import { goHome } from './usePage.ts'

export function BackBar() {
  return (
    <div className="top">
      <button className="back" onClick={goHome}>
        <Icon name="back" />
        Home
      </button>
    </div>
  )
}
