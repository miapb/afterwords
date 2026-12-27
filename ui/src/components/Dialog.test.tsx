import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { Dialog } from './Dialog'

const OUTSIDE = { clientX: 20, clientY: 20 }
const INSIDE = { clientX: 300, clientY: 300 }
const closed = vi.fn()

/** jsdom has no layout, so the box gets a place of its own: 200 to 600 across, 200 to 500 down. */
function show(closeOutside?: boolean) {
  function Page() {
    const [open, setOpen] = useState(true)
    return (
      <>
        <button onClick={() => setOpen(true)}>Open</button>
        <Dialog
          open={open}
          title="Rename"
          closeOutside={closeOutside}
          onClose={() => {
            closed()
            setOpen(false)
          }}
        >
          <label>
            Name <input defaultValue="Kari" />
          </label>
        </Dialog>
      </>
    )
  }
  render(<Page />)
  const dialog = screen.getByRole('dialog', { name: 'Rename' })
  dialog.getBoundingClientRect = () => new DOMRect(200, 200, 400, 300)
  return dialog
}

function click(dialog: HTMLElement, from: typeof OUTSIDE, to = from) {
  fireEvent.mouseDown(dialog, from)
  fireEvent.mouseUp(dialog, to)
  fireEvent.click(dialog, to)
}

afterEach(() => closed.mockClear())

describe('a click outside a dialog', () => {
  it('closes it, once', () => {
    const dialog = show()
    click(dialog, OUTSIDE)
    expect(dialog).not.toHaveAttribute('open')
    expect(closed).toHaveBeenCalledOnce()
  })

  it('is not a click on the edge around its text', () => {
    const dialog = show()
    click(dialog, INSIDE)
    expect(dialog).toHaveAttribute('open')
  })

  it('is not text selected with the mouse, in either direction', () => {
    const dialog = show()
    click(dialog, INSIDE, OUTSIDE)
    click(dialog, OUTSIDE, INSIDE)
    expect(dialog).toHaveAttribute('open')
  })

  it('keeps what was typed, until it is opened again', async () => {
    const user = userEvent.setup()
    const dialog = show()
    const name = screen.getByRole('textbox', { name: 'Name' })
    await user.type(name, ' Ek')
    click(dialog, OUTSIDE)
    expect(dialog).toHaveAttribute('open')
    expect(name).toHaveValue('Kari Ek')

    await user.keyboard('{Escape}')
    expect(dialog).not.toHaveAttribute('open')
    await user.click(screen.getByText('Open'))
    expect(dialog).toHaveAttribute('open')
    click(dialog, OUTSIDE)
    expect(dialog).not.toHaveAttribute('open')
  })

  it('does nothing while closing would stop something', () => {
    const dialog = show(false)
    click(dialog, OUTSIDE)
    expect(dialog).toHaveAttribute('open')
  })
})
