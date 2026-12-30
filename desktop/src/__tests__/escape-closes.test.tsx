// Escape closes the topmost dialog or overlay through its own way out (real-maker check: it closed neither the New reel
// box nor the camera). MUTATION: drop installEscape, or let wayOut press any button -> red.
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { useEffect, useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { installEscape, wayOut } from '../escape'

afterEach(cleanup)

function Two() {
  const [outer, setOuter] = useState(true)
  const [inner, setInner] = useState(true)
  const [deleted, setDeleted] = useState(false)
  useEffect(() => installEscape(), [])
  return (
    <div>
      {deleted && <span>deleted</span>}
      {outer && (
        <div data-escape-scope data-testid="camera">
          <button onClick={() => setOuter(false)} data-escape-close>
            Close camera
          </button>
        </div>
      )}
      {inner && (
        <div role="dialog" aria-label="New reel" data-testid="reel">
          <button onClick={() => setDeleted(true)}>Delete</button>
          <button onClick={() => setInner(false)}>Close</button>
        </div>
      )}
    </div>
  )
}

const esc = async () => {
  await act(async () => {
    fireEvent.keyDown(document.body, { key: 'Escape' })
    await new Promise((r) => setTimeout(r, 5))
  })
}

describe('Escape', () => {
  it('closes the topmost first, then the one under it, and never presses a confirm', async () => {
    render(<Two />)
    await esc()
    expect(screen.queryByTestId('reel')).toBeNull()
    expect(screen.getByTestId('camera')).toBeTruthy()
    expect(screen.queryByText('deleted')).toBeNull()
    await esc()
    expect(screen.queryByTestId('camera')).toBeNull()
  })

  it('stands aside when a component handled it, and a dialog with no way out stays open', async () => {
    const close = vi.fn()
    function Own() {
      useEffect(() => installEscape(), [])
      useEffect(() => {
        const k = (e: KeyboardEvent) => e.key === 'Escape' && e.preventDefault()
        window.addEventListener('keydown', k)
        return () => window.removeEventListener('keydown', k)
      }, [])
      return (
        <div role="dialog">
          <button onClick={close}>Close</button>
        </div>
      )
    }
    render(<Own />)
    await esc()
    expect(close).not.toHaveBeenCalled()
    const d = document.createElement('div')
    d.setAttribute('role', 'dialog')
    d.innerHTML = '<button>Start printing</button><button>Do it</button>'
    expect(wayOut(d)).toBeNull()
  })
})
