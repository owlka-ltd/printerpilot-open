// C3 / C4 / C37 (review): "open PrinterPilot to restart it" lands on the printer's page, so the page has the Restart button,
// the same one the Printers list shows, going through the same path (`needs_you_act`, the hub's card first).
//
// MUTATION: drop the <NeedsYouRows/> block from PrinterDetail.tsx -> the first test goes red.
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
let needsYou: any[] = []
let actAnswers: any[] = []
const detail = {
  id: 'sv08', name: 'SV08 Max', colour: null, stateLabel: 'Error', line: 'Stopped', percent: null, jobTitle: null,
  facts: [], temps: [], tempsNote: null, alerts: [], charts: [], chartsNote: null, camera: null,
}
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any) => {
    calls.push({ cmd, args })
    if (cmd === 'printer_detail') return detail
    if (cmd === 'printers_screen') return { cards: [], needsYou }
    if (cmd === 'needs_you_act') return actAnswers.shift()
    if (cmd === 'panel_get') return { ok: false, found: false, status: 404, body: null, message: null }
    if (cmd === 'printer_controls') return { offered: false }
    if (cmd === 'picture') return { dataUrl: null, source: null, reason: 'none' }
    return null
  },
}))

import PrinterDetail from '../PrinterDetail'

const stopped = { printerId: 'sv08', printerName: 'SV08 Max', kind: 'error', message: 'The printer stopped itself. It needs a restart.', progressNote: null, expectState: 'error', actions: ['restartAndReheat'] }
const elsewhere = { ...stopped, printerId: 'u1', printerName: 'Snapmaker U1' }

beforeEach(() => {
  calls.length = 0
  needsYou = [stopped, elsewhere]
  actAnswers = []
})
afterEach(cleanup)

describe('the printer page', () => {
  it("has Restart for THIS printer's shutdown, sends nothing until the hub's card is accepted, and shows no other printer's row", async () => {
    actAnswers = [{ kind: 'needsConfirm', token: 'tok-r', card: { title: 'Confirm: gcode', whatHappens: 'Restarts the printer firmware.', whyRisky: 'A print in progress is lost.' } }]
    render(<PrinterDetail printerId="sv08" onBack={() => {}} />)
    const rows = within(await screen.findByTestId('printer-needs-you'))
    expect(rows.getByText('The printer stopped itself. It needs a restart.')).toBeTruthy()
    expect(rows.queryByText('Snapmaker U1')).toBeNull()
    fireEvent.click(rows.getByRole('button', { name: 'Restart and reheat the bed' }))
    await screen.findByText('Please check this first')
    expect(screen.queryByText('Confirm: gcode')).toBeNull()
    const acts = calls.filter((c) => c.cmd === 'needs_you_act')
    expect(acts).toHaveLength(1)
    expect(acts[0].args).toEqual({ printerId: 'sv08', expectState: 'error', action: 'restartAndReheat', confirmToken: null })
  })

  it('has no Needs-you block when the printer has no problem', async () => {
    needsYou = [elsewhere]
    render(<PrinterDetail printerId="sv08" onBack={() => {}} />)
    await screen.findByText('SV08 Max')
    await waitFor(() => expect(calls.some((c) => c.cmd === 'printers_screen')).toBe(true))
    expect(screen.queryByTestId('printer-needs-you')).toBeNull()
  })
})
