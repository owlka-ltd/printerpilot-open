// FILES: PREPARE A MODEL, ADD A G-CODE TO A QUEUE (review gap 14; Files.tsx said "no Prepare button is offered here").
// Pins: a model in the folder offers Prepare, which opens the one model page on THAT file and slices nothing; a G-code
// offers Add to queue only once he has said which printer it was sliced for, and sends the path WITH that printer.
// MUTATIONS at the bottom.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

let calls: { cmd: string; args: any }[] = []
let rows: any[] = []
let suggested: string[] = []
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any = {}) => {
    calls.push({ cmd, args })
    if (cmd === 'files') return { countText: `${rows.length} files`, folderPath: '/p', truncated: false, rows }
    if (cmd === 'printers') return [{ id: 'sv08', name: 'SV08 Max', can_start_now: true, why_not_startable: null, line: 'Ready' }]
    if (cmd === 'print_plan') return { suggested }
    if (cmd === 'queue_choices') return [{ id: 'q-all', name: 'All printers', feedsText: null }]
    if (cmd === 'queue_add_item') return { text: 'Added to All printers.' }
    if (cmd === 'make_fits') return { headline: '', objectsPerCopy: 1, estimateNote: null, problem: null, printers: [] }
    return null
  },
}))

import Files from '../Files'

const row = (name: string, over: any = {}) => ({ path: `/p/${name}`, name, detail: '1 MB', kind: null, kindWord: null, hasThumbnail: false, readyToPrint: false, canSlice: true, ...over })
const openRow = async (name: string) => {
  fireEvent.click(await screen.findByText(name))
  await screen.findByText('Print this file')
}

beforeEach(() => {
  calls = []
  suggested = []
})
afterEach(cleanup)

describe('Prepare from Files', () => {
  it('a model offers Prepare, which opens the model page on that file and slices nothing', async () => {
    rows = [row('Egg.3mf')]
    const opened: [string, string][] = []
    render(<Files onOpenPage={(p, n) => opened.push([p, n])} />)
    await openRow('Egg.3mf')
    fireEvent.click(screen.getByTestId('file-prepare'))
    expect(opened).toEqual([['/p/Egg.3mf', 'Egg.3mf']])
    expect(calls.some((c) => /^(slicing_start|make_slice|slice_start)/.test(c.cmd))).toBe(false)
  })

  it('a G-code is already prepared: no Prepare', async () => {
    rows = [row('Egg_SV08Max.gcode', { readyToPrint: true })]
    render(<Files onOpenPage={() => {}} />)
    await openRow('Egg_SV08Max.gcode')
    expect(screen.queryByTestId('file-prepare')).toBeNull()
  })
})

describe('Add a folder G-code to a queue', () => {
  it('waits for the printer it was sliced for, then sends the path with it', async () => {
    rows = [row('Egg.gcode', { readyToPrint: true })]
    render(<Files />)
    await openRow('Egg.gcode')
    await waitFor(() => expect(calls.some((c) => c.cmd === 'print_plan')).toBe(true))
    expect(screen.queryByTestId('file-addto')).toBeNull()
    fireEvent.change(screen.getByLabelText('Which printer was this file sliced for'), { target: { value: 'sv08' } })
    fireEvent.click(await screen.findByTestId('file-addto-queue'))
    fireEvent.click(await screen.findByTestId('file-addto-queue-q-all'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'queue_add_item')).toBe(true))
    expect(calls.find((c) => c.cmd === 'queue_add_item')!.args.source).toEqual({ path: '/p/Egg.gcode', preparedFor: 'sv08', name: 'Egg.gcode', queue: 'q-all' })
    expect(await screen.findByText('Added to All printers.')).toBeTruthy()
    // Nothing was started.
    expect(calls.some((c) => c.cmd === 'start_print')).toBe(false)
  })
})

// MUTATIONS (each run red, then restored): the Prepare block removed; AddTo shown before `madeFor`; `preparedFor` left out
// of the queue source.
