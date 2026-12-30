// The console's Clear on the Mac: it empties what is shown, the printer's own log up to now included (the phone's
// `ConsoleModel.clear()` and its `clearedAt`). Previously, the Mac's Clear only dropped the lines sent from this
// screen, which are never drawn while the printer's log is on screen, so on every Klipper printer it did nothing at all
// (found by the Mac UX sweep, SweepMacControl). Nothing is deleted on the printer, and nothing is sent.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: Record<string, unknown> }[] = []
let log: { time: number; message: string; type: string }[] = []

const view = {
  printerId: 'voron',
  title: 'Console: Voron',
  offered: true,
  note: null,
  expectState: 'idle',
  stateLabel: 'Ready',
  safetyNote: 'Commands go straight to the printer.',
  emptyNote: 'Nothing sent yet.',
  placeholder: 'Type a G-code command',
  rowSubtitle: 'Send a command yourself',
  quick: [],
  choices: [{ id: 'voron', label: 'Voron' }],
}

let offered = true

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: Record<string, unknown>) => {
    calls.push({ cmd, args })
    if (cmd === 'printer_console') return offered ? view : { ...view, offered: false, note: 'Prusa cannot be reached right now, so nothing can be sent to it.' }
    if (cmd === 'panel_get' && args.route === 'console') return { ok: true, found: true, status: 200, body: { entries: log }, message: null }
    if (cmd === 'panel_get') return { ok: true, found: true, status: 200, body: { commands: [], count: 0, z_offset_save: null }, message: null }
    throw new Error(`unexpected command ${cmd}`)
  },
}))

import ConsoleRow from '../Console'

beforeEach(() => {
  calls.length = 0
  offered = true
  const t = Date.now() / 1000 - 60
  log = [
    { time: t, message: 'G28', type: 'command' },
    { time: t + 1, message: 'ok homed', type: 'response' },
  ]
})
afterEach(() => cleanup())

describe('the console’s Clear', () => {
  // MUTATION: Clear only empties the lines sent from this screen (the old behaviour) -> red.
  it('hides the printer’s log up to now, keeps showing what it logs afterwards, and sends nothing', async () => {
    render(<ConsoleRow printerId="voron" openSignal={1} />)
    expect((await screen.findByTestId('printer-log')).textContent).toContain('ok homed')
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }))
    await waitFor(() => expect(screen.queryByTestId('printer-log')).toBeNull())
    expect(screen.queryByText(/ok homed/)).toBeNull()
    log = [...log, { time: Date.now() / 1000 + 1, message: 'ok after clear', type: 'response' }]
    await waitFor(() => expect(screen.getByTestId('printer-log').textContent).toContain('ok after clear'), { timeout: 4000 })
    expect(screen.getByTestId('printer-log').textContent).not.toContain('ok homed')
    expect(calls.filter((c) => c.cmd === 'console_send')).toHaveLength(0)
  })
})

describe('a printer without a console', () => {
  // MUTATION: draw nothing when the console is not offered (More > Console was an empty panel) -> red.
  it('says why, in the words Rust chose, and offers nothing to send', async () => {
    offered = false
    render(<ConsoleRow printerId="prusa" />)
    expect((await screen.findByTestId('console-not-offered')).textContent).toBe('Prusa cannot be reached right now, so nothing can be sent to it.')
    expect(screen.queryByRole('button')).toBeNull()
  })
})
