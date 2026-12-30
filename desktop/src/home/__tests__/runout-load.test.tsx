// Load filament in a run-out pause loads (real-maker check): the run-out card's "Load filament" used to land on "No reel
// set up · Add one" on a plain Klipper printer, with no way to load except More > Macros.
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const sent: { cmd: string; args: Record<string, unknown> }[] = []
let state = 'paused'
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: Record<string, unknown>) => {
    sent.push({ cmd, args })
    if (cmd === 'panel_command') return { kind: 'sent', response: null }
    if (cmd === 'printer_send') {
      state = 'printing'
      return { kind: 'answered', outcome: { kind: 'sent', response: null } }
    }
    if (cmd === 'printers') return [{ id: 'g', state_key: state }]
    return null
  },
}))

import RunoutLoad, { runoutLoadLine } from '../RunoutLoad'
import { resetPresses } from '../Press'

beforeEach(() => {
  sent.length = 0
  state = 'paused'
  resetPresses()
})
afterEach(cleanup)

describe('which printers get the load', () => {
  it('one nozzle, a LOAD_FILAMENT macro, paused for a run-out: yes', () => {
    expect(runoutLoadLine(['LOAD_FILAMENT', 'RESUME'], 0, true)).toBe('LOAD_FILAMENT')
    expect(runoutLoadLine(['LOAD_FILAMENT'], 1, true)).toBe('LOAD_FILAMENT')
  })
  it('not paused for a run-out, no macro, unknown catalog, or several heads: no', () => {
    expect(runoutLoadLine(['LOAD_FILAMENT'], 1, false)).toBeNull()
    expect(runoutLoadLine(['RESUME'], 1, true)).toBeNull()
    expect(runoutLoadLine(null, 1, true)).toBeNull()
    expect(runoutLoadLine(['LOAD_FILAMENT'], 4, true)).toBeNull()
  })
})

describe('the button', () => {
  it('sends exactly LOAD_FILAMENT through the state-bound route, says it loaded, then offers Resume (MUTATION: openFilament only)', async () => {
    render(<RunoutLoad printerId="g" stateKey="paused" line="LOAD_FILAMENT" />)
    await act(async () => {
      fireEvent.click(screen.getByTestId('runout-load-button'))
    })
    const load = sent.find((s) => s.cmd === 'panel_command')
    expect(load?.args).toMatchObject({ printerId: 'g', expectState: 'paused', action: 'gcode', args: { line: 'LOAD_FILAMENT' } })
    expect(screen.getByTestId('runout-load-done').textContent).toContain('Loaded.')
    await act(async () => {
      fireEvent.click(screen.getByTestId('runout-resume'))
    })
    expect(sent.some((s) => s.cmd === 'printer_send')).toBe(true)
  })
})
