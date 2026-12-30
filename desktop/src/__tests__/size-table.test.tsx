// Size vs. how many fit. The logic is pure and pinned directly; the panel is driven through a mocked hub.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

let calls: { cmd: string; args: any }[] = []
let estimateWaits = 0
let estimateFails = false
let tableRefusal: any = null

const cap: Record<string, number> = { max: 500, u1: 270 }
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any = {}) => {
    calls.push({ cmd, args })
    if (cmd === 'make_size_table') {
      if (tableRefusal) return tableRefusal
      const rows = (args.scales as number[]).map((s) => ({ scale: s, fits: Math.max(0, Math.floor((cap[args.printer] / (60 * s)) ** 2 / 4)), largestMm: Math.round(150 * s) }))
      const all = rows.length === 17
      return { rows, insight: all ? 'Shrinking to 90% fits 8 instead of 5.' : null, problem: null, hidden: false }
    }
    if (cmd === 'make_size_estimate') {
      const asked = calls.filter((c) => c.cmd === 'make_size_estimate').length
      if (asked <= estimateWaits) return { state: 'running', message: null, rows: [], accuracy: null }
      if (estimateFails) return { state: 'failed', message: 'The slicer could not slice this one piece at this size.', rows: [], accuracy: null }
      return {
        state: 'done', message: null, accuracy: 'These are within about 25%.',
        rows: (args.scales as number[]).map((s) => ({ scale: s, grams: 80 * s ** 2.5, seconds: 17000 * s ** 1.9, basis: s === 0.6 ? 'calibrated' : 'slicer', calibrated: s === 0.6 })),
      }
    }
    if (cmd === 'make_fits_prepare') return { session: 7, name: 'Dragon', path: '/x/y.3mf', phase: 'offer' }
    return null
  },
}))

import { SizeTablePanel } from '../SizeTable'
import {
  askOrder, basisNote, buildRows, deltaLabel, duration, grams, insightFor, percent, sizeSteps, sweetSpotLabel,
} from '../sizeTableLogic'

const printers = [
  { printerId: 'max', name: 'SV08 Max', canPrepare: true },
  { printerId: 'u1', name: 'Snapmaker U1', canPrepare: true },
]

beforeEach(() => {
  calls = []
  estimateWaits = 0
  estimateFails = false
  tableRefusal = null
})
afterEach(cleanup)

describe('size table logic', () => {
  it('steps are 50% to 130% in fives, keep the current size, and ask the current size first', () => {
    const s = sizeSteps(1)
    expect([s[0], s[s.length - 1], s.length]).toEqual([0.5, 1.3, 17])
    expect(sizeSteps(0.93)).toContain(0.93)
    expect(askOrder(s, 1)[0][0]).toBe(1)
    expect(askOrder(s, 1).flat()).toHaveLength(17)
  })

  // MUTANT: mark every size with more than now, not just the biggest that gets each count.
  it('a sweet spot is the biggest size that gets more than now', () => {
    const counts = [[0.8, 9], [0.85, 9], [0.9, 8], [0.95, 5], [1, 5], [1.1, 4]].map(([scale, fits]) => ({ scale, fits, largestMm: null }))
    const rows = buildRows(counts, [], 1)
    expect(rows.filter((r) => r.isSweetSpot).map((r) => r.scale)).toEqual([0.85, 0.9])
    expect(rows.find((r) => r.scale === 0.85)!.delta).toBe(4)
    expect(rows.find((r) => r.scale === 1.1)!.delta).toBe(-1)
    expect(rows.find((r) => r.isCurrent)!.delta).toBeNull()
    expect(sweetSpotLabel(rows.find((r) => r.scale === 0.85)!)).toBe('85%: 9 fit (+4)')
  })

  // MUTANT: turn a missing estimate into 0 g / 0 s.
  it('plate figures are per-piece times the count, and no estimate means no number', () => {
    const counts = [{ scale: 0.9, fits: 8, largestMm: null }, { scale: 1, fits: 5, largestMm: null }]
    const est = [{ scale: 0.9, grams: 60, seconds: 14000, basis: 'slicer', calibrated: false }, { scale: 1, grams: 82, seconds: 17000, basis: 'slicer', calibrated: false }]
    const r = buildRows(counts, est, 1)
    expect([r[0].plateGrams, r[0].plateSeconds, r[1].plateGrams]).toEqual([480, 112000, 410])
    expect(buildRows(counts, [], 1)[0].plateGrams).toBeNull()
  })

  it('says times and weights rounded, and a blank as a dash', () => {
    expect([duration(2400), duration(5 * 3600), duration(5.4 * 3600), duration(31.2 * 3600), duration(100 * 3600), duration(96 * 3600)]).toEqual(['40 min', '5 h', '5.5 h', '31 h', '4 d 4 h', '4 d'])
    expect([duration(null), duration(0), grams(null), grams(82.4), grams(1234)]).toEqual(['–', '–', '–', '82 g', '1.2 kg'])
    expect([deltaLabel(4), deltaLabel(-2), deltaLabel(0), deltaLabel(null)]).toEqual(['+4', '−2', '', ''])
  })

  it('the headline reads the same as the hub and the phone', () => {
    const r = (p: [number, number][]) => p.map(([scale, fits]) => ({ scale, fits, largestMm: null }))
    expect(insightFor(r([[0.8, 9], [0.9, 8], [1, 5], [1.1, 5], [1.2, 4]]), 1)).toBe('Shrinking to 90% fits 8 instead of 5. Growing to 110% still fits 5.')
    expect(insightFor(r([[0.9, 5], [1, 5], [1.1, 4]]), 1)).toContain('no smaller size')
    expect(insightFor(r([[0.8, 3], [0.9, 1], [1, 0]]), 1)).toMatch(/^Too big at 100%: 90% is the largest/)
    expect(insightFor(r([[1, 0], [1.1, 0]]), 1)).toBe('It does not fit at any size in this table.')
  })

  it('the footnote names matched rows and admits a rough estimate', () => {
    const counts = [{ scale: 0.6, fits: 16, largestMm: null }, { scale: 1, fits: 5, largestMm: null }]
    const cal = buildRows(counts, [{ scale: 0.6, grams: 29, seconds: 8000, basis: 'history', calibrated: true }, { scale: 1, grams: 82, seconds: 17000, basis: 'slicer', calibrated: false }], 1)
    expect(basisNote(cal)).toContain('Matched to your past prints: 60%')
    const rough = buildRows(counts, [{ scale: 1, grams: 82, seconds: 17000, basis: 'rough', calibrated: false }], 1)
    expect(basisNote(rough)).toContain('could be well out')
    expect(basisNote(buildRows(counts, [], 1))).toBeNull()
    expect(percent(0.95)).toBe('95%')
  })
})

describe('the size table panel', () => {
  const open = (onFlow?: any) => render(<SizeTablePanel path="/lib/Dragon.3mf" name="Dragon" printers={printers} onFlow={onFlow} onClose={() => {}} pollMs={5} />)

  // MUTATION: ask for every size in one request -> the table no longer fills as it goes (and the chunk assertion goes red).
  it('fills the table from the current size outward, then shows the headline, time and weight', async () => {
    open()
    await screen.findByTestId('size-row-100')
    await waitFor(() => expect(screen.getByTestId('size-insight').textContent).toBe('Shrinking to 90% fits 8 instead of 5.'))
    await waitFor(() => expect(screen.getByTestId('size-accuracy')).toBeTruthy())
    const asked = calls.filter((c) => c.cmd === 'make_size_table')
    expect(asked[0].args.scales[0]).toBe(1)
    expect(asked.length).toBeGreaterThan(2)
    expect(asked[asked.length - 1].args.scales).toHaveLength(17)
    expect(asked.every((c) => c.args.printer === 'max' && c.args.path === '/lib/Dragon.3mf')).toBe(true)
    expect(screen.getAllByTestId(/^size-row-/)).toHaveLength(17)
    expect(screen.getByTestId('size-row-100').textContent).toContain('now')
    expect(screen.getByTestId('size-sweet')).toBeTruthy()
  })

  it('asks again until the slicer is done', async () => {
    estimateWaits = 2
    open()
    await waitFor(() => expect(screen.queryByTestId('size-estimate-working')).toBeNull(), { timeout: 3000 })
    expect(calls.filter((c) => c.cmd === 'make_size_estimate')).toHaveLength(3)
  })

  // MUTATION: leave the "working" line up for ever when the slice fails -> red.
  it('a refused slice leaves the counts and says why, with no invented numbers', async () => {
    estimateFails = true
    open()
    expect((await screen.findByTestId('size-estimate-unavailable')).textContent).toContain('could not slice')
    expect(screen.getAllByTestId(/^size-row-/).length).toBeGreaterThan(0)
    expect(screen.getByTestId('size-row-100').textContent).not.toMatch(/ g|\d h/)
  })

  it('changing printer asks again for that printer and clears the old rows', async () => {
    open()
    await screen.findByTestId('size-row-100')
    fireEvent.change(screen.getByTestId('size-printer'), { target: { value: 'u1' } })
    await waitFor(() => expect(calls.some((c) => c.cmd === 'make_size_table' && c.args.printer === 'u1')).toBe(true))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'make_size_estimate' && c.args.printer === 'u1')).toBe(true))
  })

  it('an older hub says so instead of an empty table', async () => {
    tableRefusal = { rows: [], insight: null, problem: null, hidden: true }
    open()
    expect((await screen.findByTestId('size-problem')).textContent).toContain('Update the PrinterPilot hub')
  })

  // MUTATION: send the plate without the size -> the new file is at 100% and this goes red.
  it('tapping a row offers "Prepare N at X%" and prepares at that size', async () => {
    const flows: any[] = []
    open((f: any) => flows.push(f))
    fireEvent.click(await screen.findByTestId('size-row-90'))
    const button = await screen.findByTestId('size-prepare')
    // the mock hub's own count at 90% on the SV08
    expect(button.textContent).toBe('Prepare 21 at 90%')
    fireEvent.click(button)
    await waitFor(() => expect(flows).toHaveLength(1))
    const sent = calls.find((c) => c.cmd === 'make_fits_prepare')!
    expect(sent.args).toMatchObject({ path: '/lib/Dragon.3mf', name: 'Dragon', printer: 'max', count: 21, scale: 0.9 })
  })

  it('has no Prepare button where Prepare is not offered', async () => {
    open()
    fireEvent.click(await screen.findByTestId('size-row-90'))
    await screen.findByTestId('size-picked')
    expect(screen.queryByTestId('size-prepare')).toBeNull()
  })
})
