// The Jobs screen puts the three Print-details cards on a print's detail only when Rust says they are offered.
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

let detail: Record<string, unknown> = {}
const calls: string[] = []
const asked: any[] = []
let printerFiles: any = null
let elsewhere: any = null

const row = {
  key: 'sv08|p1', printerId: 'sv08', printId: 'p1', title: 'Boat', detail: null, printerName: 'SV08', when: 'Today',
  duration: '1h', outcome: 'Finished', outcomeTone: 'good', summary: null, thumb: { path: null, kind: null, mayHavePicture: false },
}
const base = {
  title: 'Boat', detail: null, headline: 'Finished', headlineTone: 'good', sections: [], hasLedgerRecord: true, printerName: 'SV08',
  hasPictures: false, thumb: row.thumb, ask: null, usable: null, bed: null,
}

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args?: any) => {
    calls.push(cmd)
    if (cmd === 'model_for_print') {
      asked.push(args)
      return args?.file === 'Boat_0.2mm.gcode' ? { kind: 'one', model: { id: 'm-1', name: 'Boat.3mf', path: '/lib/Boat.3mf', format: '3MF', detail: '', problem: null }, scale: null } : { kind: 'unsure', sentence: 'No match.' }
    }
    if (cmd === 'printer_files') return printerFiles
    if (cmd === 'print_elsewhere') {
      asked.push({ elsewhere: args })
      return elsewhere
    }
    if (cmd === 'history') return { rows: [row], countText: '1 print', problem: null }
    if (cmd === 'job_detail') return detail
    if (cmd === 'job_settings')
      return { recorded: false, title: 'Sliced with', note: '', noneWords: 'The hub recorded no slicer settings for this print.', keyHeading: '', keyLines: [], allHeading: '', searchPrompt: '', entries: [] }
    if (cmd === 'job_bed') return { title: 'The bed it printed on', state: 'unreachable', words: 'The hub couldn\'t reach the printer when this print began, so the bed wasn\'t read.', mesh: null, profile: null, whenNote: null }
    return null
  },
}))

import { JobsHistory as Jobs } from '../Jobs'
import { fireEvent } from '@testing-library/react'

beforeEach(() => {
  calls.length = 0
})
afterEach(() => cleanup())

describe('the Jobs detail', () => {
  // MUTATION: remove the three cards from Detail in Jobs.tsx -> red.
  it('shows the usable card, sliced-with and the bed when Rust offers them', async () => {
    detail = {
      ...base,
      usable: { question: 'How many parts came out usable?', attempted: 1, usable: 1, attemptedLabel: 'Printed: 1', usableLabel: 'Usable: 1', attemptedMin: 1, attemptedMax: 999, usableMin: 0, usableMax: 1, saveLabel: 'Save 1 of 1 usable' },
      bed: { title: 'The bed it printed on', state: 'unreachable', words: "The hub couldn't reach the printer when this print began, so the bed wasn't read." },
    }
    render(<Jobs />)
    await screen.findByTestId('usable-card')
    await screen.findByTestId('settings-none')
    await screen.findByTestId('bed-card')
    expect(screen.getByText("The hub couldn't reach the printer when this print began, so the bed wasn't read.")).toBeTruthy()
  })

  // MUTATION: render the cards unconditionally -> red.
  it('offers none of them when Rust does not (no ledger record)', async () => {
    detail = { ...base, hasLedgerRecord: false }
    render(<Jobs />)
    await screen.findByText(/kept no detailed record/)
    expect(screen.queryByTestId('usable-card')).toBeNull()
    expect(screen.queryByTestId('settings-card')).toBeNull()
    expect(screen.queryByTestId('bed-card')).toBeNull()
    expect(calls).not.toContain('job_settings')
    expect(calls).not.toContain('job_bed')
  })
})

describe('Print again (found by the Mac UX sweep, 2026-11-17)', () => {
  // MUTATION: ask model_for_print with the row's display title -> red: the hub keeps prints by FILE name, so it finds nothing.
  it("asks the hub which model the print was made from by the print's file, and offers Print again for it", async () => {
    asked.length = 0
    detail = { ...base, hasLedgerRecord: false, file: 'Boat_0.2mm.gcode', startedAt: '2026-11-14T08:00:00Z' }
    const opened: string[] = []
    render(<Jobs onOpenPage={(path) => opened.push(path)} />)
    fireEvent.click(await screen.findByTestId('job-print-again'))
    expect(opened).toEqual(['/lib/Boat.3mf'])
    expect(asked.map((a) => a.file)).toContain('Boat_0.2mm.gcode')
  })
})

describe('Print again is the same printer; another printer is a second door', () => {
  const ELSEWHERE = {
    printed_on: { id: 'sv08', name: 'SV08' },
    model: { path: '/lib/Boat.3mf', name: 'Boat' },
    no_model: null,
    colours_needed: 1,
    any: true,
    printers: [
      { id: 'voron', name: 'Voron 2.4', state: 'idle', online: true, can: true, when: 'now', why: null, note: null,
        colours: [{ tool: 0, hex: '#D32F2F', name: 'red', material: 'ABS' }], colours_text: 'Red ABS' },
      { id: 'prusa', name: 'Prusa MK4', state: 'offline', online: false, can: false, when: null,
        why: "Offline, so it can't take a print just now.", note: null, colours: [], colours_text: 'Offline' },
    ],
  }
  beforeEach(() => {
    asked.length = 0
    printerFiles = null
    elsewhere = ELSEWHERE
    detail = { ...base, hasLedgerRecord: false, file: 'Boat_0.2mm.gcode', startedAt: '2026-11-14T08:00:00Z' }
  })

  // MUTATION: Print again opening the model page with no printer (a choice first) -> red: it opens on the printer it printed on.
  it('Print again with only the model opens the model page on the printer it was printed on', async () => {
    const opened: any[] = []
    render(<Jobs onOpenPage={(...a) => opened.push(a)} />)
    fireEvent.click(await screen.findByTestId('job-print-again'))
    expect(opened).toEqual([['/lib/Boat.3mf', 'Boat', 'sv08']])
  })

  // MUTATION: Print again ignoring the printer's own copy -> red: a free printer that still has the file gets its start sheet.
  it("Print again uses the printer's own copy when it still has the file", async () => {
    printerFiles = { canStart: true, canQueue: true, canDelete: false, note: null, rows: [{ path: 'Boat_0.2mm.gcode', name: 'Boat_0.2mm.gcode' }] }
    render(<Jobs onOpenPage={() => {}} />)
    expect((await screen.findByTestId('job-print-again-file')).textContent).toContain('Print again')
    expect(screen.queryByTestId('job-print-again')).toBeNull()
  })

  // MUTATION: asking the hub before the door is opened (slows Print again), or Optimise not naming the chosen printer -> red.
  it('lists the other printers only when asked, and Optimise opens the model page on the chosen one', async () => {
    const opened: any[] = []
    render(<Jobs onOpenPage={(...a) => opened.push(a)} />)
    const door = await screen.findByTestId('job-print-elsewhere')
    expect(asked.some((a) => a.elsewhere)).toBe(false)
    fireEvent.click(door)
    expect(await screen.findByTestId('job-elsewhere-voron')).toBeTruthy()
    expect(asked.find((a) => a.elsewhere).elsewhere).toEqual({ printerId: 'sv08', file: 'Boat_0.2mm.gcode', startedAt: '2026-11-14T08:00:00Z' })
    expect(screen.getByTestId('job-elsewhere-colours-voron').textContent).toBe('Red ABS')
    expect(screen.getByTestId('job-elsewhere-why-prusa').textContent).toContain('Offline')
    expect(screen.queryByTestId('job-elsewhere-optimise-prusa')).toBeNull()
    fireEvent.click(screen.getByTestId('job-elsewhere-optimise-voron'))
    expect(opened).toEqual([['/lib/Boat.3mf', 'Boat', 'voron']])
  })

  // MUTATION: offering a printer when the hub has no model to re-slice -> red.
  it('says why when there is no model to prepare for another printer, and offers none', async () => {
    elsewhere = { ...ELSEWHERE, model: null, no_model: 'The hub has only the printed file for this print.', any: false,
      printers: ELSEWHERE.printers.map((p) => ({ ...p, can: false, why: 'No model to prepare for this printer.' })) }
    render(<Jobs onOpenPage={() => {}} />)
    fireEvent.click(await screen.findByTestId('job-print-elsewhere'))
    expect((await screen.findByTestId('job-elsewhere-no-model')).textContent).toContain('only the printed file')
    expect(screen.queryByTestId('job-elsewhere-optimise-voron')).toBeNull()
  })
})
