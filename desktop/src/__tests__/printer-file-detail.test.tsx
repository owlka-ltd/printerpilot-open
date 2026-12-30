// A file stored on a printer, in detail (the phone's `FileDetailSheet`): opened from the "Files on this printer" list. Every sentence
// and every "is this button offered" comes from Rust (`filedetail.rs`, pinned there); this pins what the screen does with it, and that
// the only writes it can make are the ones the person pressed.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

type Call = { cmd: string; args: any }
let calls: Call[] = []
let historyAnswer: () => unknown
let linked: unknown = null
let panelAnswers: unknown[] = []
let detailOver: any = {}

const confirm = (title: string, body: string, yes: string, no: string) => ({ title, body, yes, no })
const detail = (over: any = {}) => ({
  printerId: 'u1',
  printerName: 'Snapmaker U1',
  path: 'paddle.gcode',
  name: 'paddle.gcode',
  facts: [
    { label: 'Size', value: '4.2 MB' },
    { label: 'Est. time', value: '1h 15m' },
    { label: 'Filament', value: '37.5 g (12.5 m)' },
  ],
  canStart: true,
  canQueue: true,
  busyNote: null,
  canDelete: true,
  printButton: 'Print this file',
  queueButton: 'Add to a queue',
  seeModelButton: 'See the model',
  deleteButton: 'Delete from Snapmaker U1',
  deleteConfirm: confirm(
    'Delete paddle.gcode?',
    "This removes it from the printer's own storage and cannot be undone from here. Any copy on your Mac is not touched.",
    'Delete from Snapmaker U1',
    'Keep it',
  ),
  ...over,
})
const run = (id: string, outcome: string, when: string, tally: string | null = null) => ({
  key: `u1|${id}`, printerId: 'u1', printId: id, title: 'Paddle', detail: null, printerName: 'Snapmaker U1', when, duration: '1h 0m',
  outcome, outcomeTone: 'good', summary: null, thumb: { path: null, kind: 'gcode', mayHavePicture: false }, tally,
})
const recent = () => ({
  heading: 'Recent prints',
  canReprint: true,
  reprintButton: 'Re-print',
  rows: [
    { jobId: 'j1', file: 'old/paddle.gcode', title: 'Paddle', detail: null, status: 'Completed', tone: 'good', duration: '1h 1m', ended: 'Sun 18 Oct, 11:00',
    },
  ],
})

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any = {}) => {
    calls.push({ cmd, args })
    switch (cmd) {
      case 'printer_files':
        return { canStart: true, canQueue: true, canDelete: true, note: null, rows: [{ path: 'paddle.gcode', name: 'paddle.gcode', detail: '4.2 MB', modifiedText: '20 Oct 2026, 14:03' }] }
      case 'printer_recent_jobs':
        return recent()
      case 'printer_file_detail':
        return detail(detailOver)
      case 'printer_file_history':
        return historyAnswer()
      case 'print_files_read':
        return linked
      case 'model_for_print':
        return { kind: 'none' }
      case 'job_detail':
        return new Promise(() => {}) // the run's own detail is not what is under test
      case 'viewer_open':
        return new Promise(() => {})
      case 'panel_command':
        return panelAnswers.shift() ?? { kind: 'sent', response: null }
      case 'queue_choices':
        return []
      case 'printer_file_picture':
      case 'picture':
        return { dataUrl: null, source: null, reason: 'x', pending: false }
      default:
        throw new Error(`unexpected command ${cmd}`)
    }
  },
}))

import { PrinterFiles } from '../StartScreen'

const info: any = { id: 'u1', name: 'Snapmaker U1', expectState: 'idle', stateLabel: 'Idle', active: false, free: true, offline: false, watchOnly: false, capabilities: ['start', 'delete_files'], heads: [], hasBed: true, chamber: null, nozzleC: 20, bedC: 20, jobFile: null }
const onStart = vi.fn()

const openDetail = async () => {
  render(<PrinterFiles printerId="u1" info={info} onStart={onStart} />)
  fireEvent.click(await screen.findByTestId('printer-file-open-paddle.gcode'))
  await screen.findByTestId('file-detail')
  await screen.findByTestId('file-facts')
}
const writes = () => calls.filter((c) => c.cmd === 'panel_command' || c.cmd.startsWith('start_') || c.cmd === 'queue_add_item')

beforeEach(() => {
  calls = []
  onStart.mockReset()
  linked = null
  panelAnswers = []
  detailOver = {}
  historyAnswer = () => ({ heading: 'Print history (2 prints)', nothing: null, runs: [run('p2', 'Finished', '2 days ago', '1 pause'), run('p1', 'Failed', '5 days ago', '1 error')] })
})
afterEach(cleanup)

describe('the file detail sheet', () => {
  // MUTATION: drop the row's open button or the facts card in FileDetail.tsx -> red.
  it('opens from a file row, shows the facts and the print history, and has read only', async () => {
    await openDetail()
    expect(screen.getByTestId('file-detail-name').textContent).toBe('paddle.gcode')
    expect(screen.getByText('37.5 g (12.5 m)')).toBeTruthy()
    expect(await screen.findByText('Print history (2 prints)')).toBeTruthy()
    expect(screen.getByTestId('file-run-p2').textContent).toContain('1 pause')
    expect(screen.getByTestId('file-run-p1').textContent).toContain('1 error')
    expect(writes()).toEqual([])
    expect(calls.filter((c) => c.cmd === 'printer_file_detail').map((c) => c.args)).toEqual([{ printerId: 'u1', path: 'paddle.gcode' }])
    expect(calls.filter((c) => c.cmd === 'printer_file_history').map((c) => c.args)).toEqual([{ printerId: 'u1', path: 'paddle.gcode' }])
  })

  // MUTATION: render the empty and the failed history as the same sentence, or swallow the rejection -> red.
  it('says "no recorded print" and "could not load" in different words, and the second can be retried', async () => {
    historyAnswer = () => ({ heading: 'Print history', nothing: 'This hub has no recorded print of this file.', runs: [] })
    await openDetail()
    expect((await screen.findByTestId('file-history-empty')).textContent).toBe('This hub has no recorded print of this file.')
    cleanup()
    calls = []
    let fail = true
    historyAnswer = () => {
      if (fail) throw "This file's print history couldn't be loaded. The recorder is busy."
      return { heading: 'Print history', nothing: 'This hub has no recorded print of this file.', runs: [] }
    }
    await openDetail()
    expect((await screen.findByTestId('file-history-problem')).textContent).toContain("couldn't be loaded. The recorder is busy.")
    expect(screen.queryByTestId('file-history-empty')).toBeNull()
    fail = false
    fireEvent.click(screen.getByTestId('file-history-retry'))
    await screen.findByTestId('file-history-empty')
    expect(calls.filter((c) => c.cmd === 'printer_file_history').length).toBe(2)
  })

  // MUTATION: make Print send anything, or put a question in front of the start screen -> red.
  it('Print this file opens the start screen at once, asks nothing itself, and sends nothing', async () => {
    await openDetail()
    fireEvent.click(screen.getByTestId('file-print'))
    expect(onStart).toHaveBeenCalledWith({ from: 'file', printerId: 'u1', path: 'paddle.gcode' })
    expect(screen.queryByText(/Start printing paddle.gcode/)).toBeNull()
    expect(writes()).toEqual([])
  })

  // MUTATION: send the delete before the answer, or on "Keep it" -> red.
  it('Delete asks in the phone\'s words, "Keep it" sends nothing, and a yes sends delete_file for that one path', async () => {
    await openDetail()
    fireEvent.click(screen.getByTestId('file-delete'))
    expect(screen.getByText(/cannot be undone from here/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Keep it' }))
    expect(writes()).toEqual([])
    fireEvent.click(screen.getByTestId('file-delete'))
    fireEvent.click((() => { const b = screen.getAllByRole('button', { name: 'Delete from Snapmaker U1' }); return b[b.length - 1] })())
    await waitFor(() => expect(writes().length).toBe(1))
    expect(writes()[0]).toEqual({ cmd: 'panel_command', args: { printerId: 'u1', expectState: 'idle', action: 'delete_file', args: { path: 'paddle.gcode' }, confirmToken: null } })
    // The sheet closes and the list says what happened.
    expect((await screen.findByTestId('file-deleted')).textContent).toBe('paddle.gcode was deleted from Snapmaker U1.')
    expect(screen.queryByTestId('file-detail')).toBeNull()
  })

  // MUTATION: ignore canStart / canDelete from Rust, or drop the printing-file check -> red.
  it('offers only the buttons Rust says, and never Delete for the file that is printing', async () => {
    detailOver = { canStart: false, canQueue: false, canDelete: false }
    await openDetail()
    expect(screen.queryByTestId('file-print')).toBeNull()
    expect(screen.queryByTestId('file-detail-addto')).toBeNull()
    expect(screen.queryByTestId('file-delete')).toBeNull()
    cleanup()
    // Busy printer (real-maker check): no Print, but the reason and the queue. MUTATION: gate AddTo on canStart.
    detailOver = { canStart: false, canQueue: true, busyNote: 'This printer is busy with a print.' }
    await openDetail()
    expect(screen.queryByTestId('file-print')).toBeNull()
    expect(screen.getByTestId('file-busy-note').textContent).toContain('busy with a print')
    expect(screen.getByTestId('file-detail-addto')).toBeTruthy()
    cleanup()
    detailOver = {}
    render(<PrinterFiles printerId="u1" info={{ ...info, active: true, jobFile: 'paddle.gcode' }} onStart={onStart} />)
    fireEvent.click(await screen.findByTestId('printer-file-open-paddle.gcode'))
    await screen.findByTestId('file-facts')
    expect(screen.getByTestId('file-print')).toBeTruthy()
    expect(screen.queryByTestId('file-delete')).toBeNull()
  })

  // MUTATION: show See the model without a model found -> red.
  it('See the model is offered only when a model can be found, and opens the viewer on it', async () => {
    await openDetail()
    expect(screen.queryByTestId('file-see-model')).toBeNull()
    cleanup()
    linked = { source: { path: '/p/paddle.3mf', name: 'paddle.3mf' } }
    await openDetail()
    fireEvent.click(await screen.findByTestId('file-see-model'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'viewer_open')).toBe(true))
    const open = calls.find((c) => c.cmd === 'viewer_open')!
    expect(open.args.source.path).toBe('/p/paddle.3mf')
    expect(open.args.printerId).toBe('u1')
    expect(writes()).toEqual([])
  })
})

describe('recent prints', () => {
  // MUTATION: start a different path than the one the printer recorded, or send anything -> red.
  it('lists the printer\'s recent prints; Re-print opens the start screen for the recorded path and sends nothing', async () => {
    render(<PrinterFiles printerId="u1" info={info} onStart={onStart} />)
    const row = await screen.findByTestId('recent-print-j1')
    expect(row.textContent).toContain('Completed · 1h 1m · Sun 18 Oct, 11:00')
    fireEvent.click(screen.getByTestId('reprint-j1'))
    expect(onStart).toHaveBeenCalledWith({ from: 'file', printerId: 'u1', path: 'old/paddle.gcode' })
    expect(screen.queryByText(/again\?/)).toBeNull()
    expect(writes()).toEqual([])
  })
})
