import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { TitleEditor } from './TitleEditor'

async function openEditor(title: string) {
  const onSave = vi.fn(() => Promise.resolve())
  const user = userEvent.setup()
  const { rerender } = render(<TitleEditor language={null} title={title} onSave={onSave} />)
  await user.click(screen.getByRole('button', { name: title }))
  const field = screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Title' })
  return { user, field, onSave, setTitle: (next: string) => rerender(<TitleEditor language={null} title={next} onSave={onSave} />) }
}

describe('the title of a meeting', () => {
  it('saves the same words when the person types them, so the app leaves them alone', async () => {
    const { user, field, onSave } = await openEditor('Release planning')
    await user.clear(field)
    await user.type(field, 'Release planning{Enter}')
    expect(onSave).toHaveBeenCalledExactlyOnceWith('Release planning')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Release planning' })).toBeInTheDocument())
  })

  it('saves what was typed when the person clicks somewhere else', async () => {
    const { user, field, onSave } = await openEditor('Release planning')
    await user.type(field, ' for March')
    await user.tab()
    expect(onSave).toHaveBeenCalledExactlyOnceWith('Release planning for March')
  })

  it('does not put back the old title when the app wrote a new one below an open field', async () => {
    const { user, onSave, setTitle } = await openEditor('A talk')
    setTitle('Release planning')
    await user.tab()
    expect(onSave).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Release planning' })).toBeInTheDocument()
  })

  it('saves nothing when the field is empty', async () => {
    const { user, field, onSave } = await openEditor('A talk')
    await user.clear(field)
    await user.keyboard('{Enter}')
    expect(onSave).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'A talk' })).toBeInTheDocument()
  })
})
