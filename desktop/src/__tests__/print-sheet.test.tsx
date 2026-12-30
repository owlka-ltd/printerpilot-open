// THE PRINT SHEET (mac-10): Start grey until the plate box is ticked; Start goes through the queue's own start; and a Start
// the hub refuses AFTER the file was added says where the file is (review). Fixtures only.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any) => {
    calls.push({ cmd, args })
    if (cmd === 'queue_view') return { entries: [], ready: [], queues: [] }
    if (cmd === 'model_page_queue') return { entryId: 'e1', note: 'Added to the U1’s queue.' }
    if (cmd === 'queue_start_entry')
      return { view: null, problem: { text: 'The printer refused it.', stops: [{ sentence: 'Its door is open.', fix: 'Close the door.' }], canSendAnyway: false } }
    return null
  },
}))

import PrintSheet from '../PrintSheet'

const loaded = { printerId: 'u1', printerName: 'Snapmaker U1', shortName: 'U1', heads: [], sentence: null, fingerprint: 'a', stateWord: 'Ready', canStartNow: true, whyNotNow: null, cameraId: null, online: true }
const preview = { slicedJob: 's1', printerId: 'u1', printerName: 'Snapmaker U1', figures: [], checks: [], bedC: 60, plate: null, timeText: '1 h 2 min', picture: '', layers: null }

beforeEach(() => {
  calls.length = 0
})
afterEach(cleanup)

describe('the print sheet', () => {
  // MUTATION: say "Nothing was printed" with no word of the queue -> red.
  it('keeps Start grey until the plate is ticked, and a refusal after the file was added says it is in the queue, with the fix', async () => {
    render(<PrintSheet name="Egg" copies={1} preview={preview} loaded={loaded} colours={[]} onClose={() => {}} onDifferentPrinter={() => {}} onSent={() => {}} />)
    const start = screen.getByTestId('print-start') as HTMLButtonElement
    expect(start.disabled).toBe(true)
    fireEvent.click(screen.getByLabelText('I can see the plate is clear'))
    expect(start.disabled).toBe(false)
    fireEvent.click(start)
    const title = await screen.findByTestId('print-problem-title')
    expect(title.textContent).toBe('Not started. It is in the U1’s queue: The printer refused it.')
    expect(screen.getByTestId('print-problem').textContent).toContain('Its door is open. Close the door.')
    expect(calls.filter((c) => c.cmd === 'model_page_queue')).toHaveLength(1)
    expect(calls.find((c) => c.cmd === 'queue_start_entry')!.args).toEqual({ entryId: 'e1', printerId: 'u1', sendAnyway: false })
    // Trying again starts the job already in the queue; it never adds a second copy.
    fireEvent.click(start)
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'queue_start_entry')).toHaveLength(2))
    expect(calls.filter((c) => c.cmd === 'model_page_queue')).toHaveLength(1)
  })
})

describe('the printer stops being free while the sheet is open (found by the Mac UX sweep, 2026-11-17)', () => {
  // MUTATION: drop the effect that moves the choice to the queue -> red: Print now stays chosen, disabled, Start greyed.
  it('moves the choice to the queue', async () => {
    const props = { name: 'Egg', copies: 1, preview, colours: [], onClose: () => {}, onDifferentPrinter: () => {}, onSent: () => {} }
    const { rerender } = render(<PrintSheet {...props} loaded={loaded} />)
    expect((screen.getByTestId('print-now').querySelector('input') as HTMLInputElement).checked).toBe(true)
    rerender(<PrintSheet {...props} loaded={{ ...loaded, canStartNow: false, whyNotNow: 'U1 is printing.' }} />)
    await waitFor(() => expect((screen.getByTestId('print-queue').querySelector('input') as HTMLInputElement).checked).toBe(true))
    expect((screen.getByTestId('print-start') as HTMLButtonElement).disabled).toBe(false)
  })
})
