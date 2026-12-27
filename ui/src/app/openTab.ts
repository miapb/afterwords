import { screen, within } from '@testing-library/react'
import userEvent, { type UserEvent } from '@testing-library/user-event'

/** Opens one of the meeting's tabs, once the meeting has loaded. */
export async function openTab(user: UserEvent | null, name: string | RegExp) {
  await (user ?? userEvent.setup()).click(await screen.findByRole('tab', { name }))
}

/** Shows your notes beside the part shown, once the meeting has loaded; they have no tab of their own. */
export async function openNotes(user: UserEvent | null) {
  const toggle = await screen.findByRole('button', { name: 'Your notes beside' })
  if (toggle.getAttribute('aria-pressed') !== 'true') await (user ?? userEvent.setup()).click(toggle)
}

/** Picks recent or archived meetings from the side menu. */
export async function pickShown(user: UserEvent, name: string) {
  await user.click(screen.getByRole('button', { name: /^Meetings shown: / }))
  await user.click(within(screen.getByRole('menu', { name: 'Meetings shown' })).getByText(name))
}

/** Opens the list of who was in the meeting, once the meeting has loaded. */
export async function openParticipants(user: UserEvent) {
  await user.click(await screen.findByRole('button', { name: /^(Participants: |Add participants$)/ }))
  return within(screen.getByRole('dialog', { name: 'Participants' }))
}
