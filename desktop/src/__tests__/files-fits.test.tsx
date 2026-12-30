// The Files screen's "Print this file" sheet shows how many fit on each printer for a model file (counts only: the fits
// panel offers no Prepare N; the sheet's own Prepare opens the model page, where copies are chosen).
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

let calls: { cmd: string; args: any }[] = []
let rows: any[] = []
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any = {}) => {
    calls.push({ cmd, args })
    if (cmd === 'files') return { countText: `${rows.length} files in your PrinterPilot folder`, folderPath: '/p', truncated: false, rows }
    if (cmd === 'printers') return []
    if (cmd === 'make_fits')
      return {
        headline: 'Fits 5 on the SV08 Max', objectsPerCopy: 1, estimateNote: null, problem: null,
        printers: [{ printerId: 'max', name: 'SV08 Max', fits: 5, reason: null, bed: null, copies: [], keptClear: [], estimateLine: null, long: null, canPrepare: true }],
      }
    return null
  },
}))

import Files from '../Files'
import { forgetFits } from '../Fits'

const row = (name: string, over: any = {}) => ({ path: `/p/${name}`, name, detail: '1 MB', kind: null, kindWord: null, hasThumbnail: false, readyToPrint: false, canSlice: true, ...over })

beforeEach(() => {
  calls = []
  forgetFits()
})
afterEach(cleanup)

const openRow = async (name: string) => {
  fireEvent.click(await screen.findByText(name))
  await screen.findByText('Print this file')
}

describe('fits on the file sheet', () => {
  // MUTATION: remove the <FitsLine> block from PrintSheet in Files.tsx -> red.
  it('a model file shows the count line and asks the hub about that path, with no Prepare', async () => {
    rows = [row('Egg.3mf')]
    render(<Files />)
    await openRow('Egg.3mf')
    const line = await screen.findByTestId('fits-line')
    expect(line.textContent).toBe('Fits 5 on the SV08 Max')
    expect(calls.filter((c) => c.cmd === 'make_fits').map((c) => c.args.path)).toEqual(['/p/Egg.3mf'])
    fireEvent.click(line)
    await screen.findByTestId('fits-panel')
    expect(screen.queryByTestId('fits-prepare-max')).toBeNull()
  })

  // MUTATION: drop the `!row.readyToPrint` test -> a sliced file is asked about, red.
  it('an already-sliced file (ready to print) is not asked about, even one named like a model', async () => {
    rows = [row('Egg.gcode.3mf', { readyToPrint: true, canSlice: true })]
    render(<Files />)
    await openRow('Egg.gcode.3mf')
    await waitFor(() => expect(calls.some((c) => c.cmd === 'print_plan')).toBe(true))
    expect(calls.some((c) => c.cmd === 'make_fits')).toBe(false)
    expect(screen.queryByTestId('fits-line')).toBeNull()
  })
})
