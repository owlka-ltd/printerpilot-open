// A press belongs to the PRINTER, not to the card that was tapped. Pausing a printing printer moves it from Printing to
// Needs you, which draws it as another card; the ending must follow it (Mac sweep: it vanished).
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

let state = 'printing'
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string) => {
    if (cmd === 'printer_send') {
      state = 'paused'
      return { kind: 'answered', outcome: { kind: 'sent', response: null } }
    }
    if (cmd === 'printers') return [{ id: 'p1', state_key: state }]
    return null
  },
}))

import { PressEnding, resetPresses, usePress } from '../Press'

function Tapped() {
  const p = usePress('p1', 'printing')
  return <button onClick={() => void p.send('pause', { kind: 'command', request: { kind: 'pause' } })}>Pause</button>
}
function Moved() {
  const p = usePress('p1', 'paused')
  return <PressEnding p={p} />
}

beforeEach(() => {
  state = 'printing'
  resetPresses()
})
afterEach(cleanup)

function Both() {
  const p = usePress('p1', 'printing')
  return (
    <>
      <button onClick={() => void p.send('pause', { kind: 'command', request: { kind: 'pause' } })}>Pause</button>
      <PressEnding p={p} />
    </>
  )
}

describe('closing an ending', () => {
  it('its x takes it away', async () => {
    render(<Both />)
    fireEvent.click(screen.getByText('Pause'))
    await screen.findByTestId('press-ending')
    fireEvent.click(screen.getByLabelText('Close'))
    expect(screen.queryByTestId('press-ending')).toBeNull()
  })
})

describe('a press follows its printer to whichever card draws it', () => {
  it('the card that was tapped goes; the card the printer moved to shows Done (MUTATION: keep the press in useState)', async () => {
    const tapped = render(<Tapped />)
    fireEvent.click(screen.getByText('Pause'))
    await act(async () => {})
    tapped.unmount() // the printer left Printing for Needs you
    render(<Moved />)
    expect((await screen.findByTestId('press-ending')).textContent).toMatch(/^Paused\. The printer confirmed at \d\d:\d\d:\d\d\./)
  })
})
