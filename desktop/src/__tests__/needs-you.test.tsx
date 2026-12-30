// The Printers screen's "Needs you" rows, as on the phone: the words and buttons Rust chose (`needs_you.rs`, pinned there),
// drawn here, and each button doing its one thing. The restart is never sent without the hub's card.
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { NeedsYouItem, PrinterCard } from '../api'

type Call = { cmd: string; args: any }
const calls: Call[] = []
let screenAnswer: { cards: PrinterCard[]; needsYou: NeedsYouItem[] }
let actAnswers: unknown[] = []

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args?: any) => {
    calls.push({ cmd, args })
    switch (cmd) {
      case 'printers_screen': return screenAnswer
      case 'queue_next_up': return []
      case 'needs_you_act': return actAnswers.shift()
      case 'needs_you_clear':
      case 'needs_you_dismiss': return null
      case 'plan_resume_words': return { intro: 'PrinterPilot does not resume a print by itself.', steps: ['Keep the bed hot.', 'Do not home the printer.', 'Open a chat with Claude.'], footnote: 'The bed reheat is what keeps this possible.' }
      case 'picture': return { dataUrl: null, source: null, reason: 'none' }
      default: return null
    }
  },
}))

import Printers from '../Printers'

const card = (over: Partial<PrinterCard>): PrinterCard => ({
  id: 'sv08', name: 'SV08 Max', group: 'needsYou', state_label: 'Error', line: 'Needs attention', percent: 34,
  job_title: 'Boat.gcode', can_start_now: false, why_not_startable: null, nozzle_c: 30, bed_c: 40, colour: null,
  running: false, print_name: null, layer_text: null, eta_text: null, camera: null, no_camera_text: null, photo_key: null,
  can_control: true, stopped_with_job: true, ...over,
})
const shutdown: NeedsYouItem = {
  printerId: 'sv08', printerName: 'SV08 Max', kind: 'error', message: 'The SV08 stopped itself at layer 71. The bed is cooling.',
  progressNote: 'Layer 71 of 210 · 34%', expectState: 'error', actions: ['restartAndReheat', 'planResume', 'openCamera', 'clearAlerts'],
}
const paused: NeedsYouItem = {
  printerId: 'u1', printerName: 'Snapmaker U1', kind: 'paused', message: 'Filament ran out.', progressNote: null,
  expectState: 'paused', actions: ['resume'],
}
const lost: NeedsYouItem = { printerId: 'a1', printerName: 'Bambu A1', kind: 'wentOffline', message: 'Lost contact. It was online a moment ago.', progressNote: null, expectState: 'offline', actions: ['retry', 'dismiss'] }

beforeEach(() => {
  calls.length = 0
  actAnswers = []
  screenAnswer = { cards: [card({})], needsYou: [shutdown, paused, lost] }
})
afterEach(() => cleanup())
const sent = (cmd: string) => calls.filter((c) => c.cmd === cmd)
const row = async (id: string) => within(await screen.findByTestId(`needs-you-${id}`))

describe('Needs you on the Printers screen', () => {
  // MUTATION: render the needsYou cards instead of the rows (drop NeedsYouRows) -> red.
  it('shows each problem in words with its buttons, and keeps the stopped print card beneath', async () => {
    render(<Printers onOpenModel={() => {}} onOpenLibrary={() => {}} />)
    const r = await row('sv08')
    expect(r.getByText('The SV08 stopped itself at layer 71. The bed is cooling.')).toBeTruthy()
    expect(r.getByText('Layer 71 of 210 · 34%')).toBeTruthy()
    expect(r.getByRole('button', { name: 'Restart and reheat the bed' })).toBeTruthy()
    expect(r.getByRole('button', { name: 'Plan a resume' })).toBeTruthy()
    expect(r.getByRole('button', { name: 'Dismiss' })).toBeTruthy()
    // No camera on this printer's card, so no Open camera button that would do nothing.
    expect(r.queryByRole('button', { name: 'Open camera' })).toBeNull()
    expect((await row('u1')).getByRole('button', { name: 'Resume' })).toBeTruthy()
    expect((await row('a1')).getByRole('button', { name: 'Dismiss' })).toBeTruthy()
    expect(screen.getAllByTestId('plain-card')).toHaveLength(1)
  })

  it('a card that is in Needs you only because of a warning is not drawn there twice', async () => {
    screenAnswer = { cards: [card({ stopped_with_job: false, state_label: 'Printing' })], needsYou: [] }
    render(<Printers onOpenModel={() => {}} onOpenLibrary={() => {}} />)
    await waitFor(() => expect(sent('printers_screen').length).toBeGreaterThan(0))
    expect(screen.queryByText('Needs you')).toBeNull()
  })

  // MUTATION: send the restart without waiting for the hub's card, or resend without its token -> red.
  it('Restart and reheat shows the hub card and resends only on Do it, with the token', async () => {
    actAnswers = [
      { kind: 'needsConfirm', token: 'tok-r', card: { title: 'Confirm: restart SV08 Max', whatHappens: 'Restarts the printer firmware.', whyRisky: 'Any print in progress is lost.' } },
      { kind: 'sent', response: null },
    ]
    render(<Printers onOpenModel={() => {}} onOpenLibrary={() => {}} />)
    fireEvent.click((await row('sv08')).getByRole('button', { name: 'Restart and reheat the bed' }))
    // The hub's "Confirm: ..." label is an engineer's word: the card leads with plain words and the hub's own sentence.
    await screen.findByText('Please check this first')
    expect(screen.queryByText(/^Confirm:/)).toBeNull()
    expect(screen.getByText('Restarts the printer firmware.')).toBeTruthy()
    expect(sent('needs_you_act')).toHaveLength(1)
    expect(sent('needs_you_act')[0].args).toEqual({ printerId: 'sv08', expectState: 'error', action: 'restartAndReheat', confirmToken: null })
    fireEvent.click(screen.getByRole('button', { name: 'Do it' }))
    await waitFor(() => expect(sent('needs_you_act')).toHaveLength(2))
    expect(sent('needs_you_act')[1].args).toEqual({ printerId: 'sv08', expectState: 'error', action: 'restartAndReheat', confirmToken: 'tok-r' })
    await screen.findByText(/Restarting/)
  })

  it('Resume sends resume with the state on screen', async () => {
    actAnswers = [{ kind: 'sent', response: null }]
    render(<Printers onOpenModel={() => {}} onOpenLibrary={() => {}} />)
    fireEvent.click((await row('u1')).getByRole('button', { name: 'Resume' }))
    await waitFor(() => expect(sent('needs_you_act')).toHaveLength(1))
    expect(sent('needs_you_act')[0].args).toEqual({ printerId: 'u1', expectState: 'paused', action: 'resume', confirmToken: null })
  })

  it('Dismiss clears that printer, Dismiss forgets the lost contact, and both read the screen again', async () => {
    render(<Printers onOpenModel={() => {}} onOpenLibrary={() => {}} />)
    fireEvent.click((await row('sv08')).getByRole('button', { name: 'Dismiss' }))
    await waitFor(() => expect(sent('needs_you_clear')).toEqual([{ cmd: 'needs_you_clear', args: { printerId: 'sv08' } }]))
    const before = sent('printers_screen').length
    fireEvent.click((await row('a1')).getByRole('button', { name: 'Dismiss' }))
    await waitFor(() => expect(sent('needs_you_dismiss')).toEqual([{ cmd: 'needs_you_dismiss', args: { printerId: 'a1' } }]))
    await waitFor(() => expect(sent('printers_screen').length).toBeGreaterThan(before))
    expect(sent('needs_you_act')).toHaveLength(0)
  })

  it('Plan a resume explains, in the phone words, and touches no printer', async () => {
    render(<Printers onOpenModel={() => {}} onOpenLibrary={() => {}} />)
    fireEvent.click((await row('sv08')).getByRole('button', { name: 'Plan a resume' }))
    await screen.findByText('Resuming SV08 Max is done with Claude in chat')
    await screen.findByText('Do not home the printer.')
    fireEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(sent('needs_you_act')).toHaveLength(0)
  })
})
