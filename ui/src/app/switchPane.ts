/** F6 goes between the side menu and the page, as between the parts of a window in other Windows programs. */
export const isSwitchKey = (event: KeyboardEvent) =>
  event.key === 'F6' && !event.ctrlKey && !event.altKey && !event.metaKey && !event.defaultPrevented

const first = (inside: Element | null, selectors: readonly string[]) => {
  for (const selector of selectors) {
    const found = inside?.querySelector<HTMLElement>(selector)
    if (found) return found
  }
  return null
}

/** The open meeting in the list, or where Tab would enter the list; without a list, the page the menu is at. */
export function focusSideMenu(menuId: string) {
  const menu = document.getElementById(menuId)
  first(menu, [
    '[data-side-list] [data-meeting][aria-current="true"]:not([hidden] *)',
    '[data-side-list] [tabindex="0"]',
    '[data-search-result][aria-current="true"]',
    '[data-search-result]',
    '[aria-current]',
    'button',
  ])?.focus()
}

/** The open meeting's title, which also says which meeting it is; on other pages the page itself. */
export function focusPage(mainId: string) {
  const main = document.getElementById(mainId)
  const place = first(main, ['h1#meeting-title button', 'textarea#meeting-title']) ?? main
  place?.focus()
}
