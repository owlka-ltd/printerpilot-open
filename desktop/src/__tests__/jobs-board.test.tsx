// JOBS, grouped per printer (redesign, mockup mac-11). Pins: one group per printer in the Printers order, each with its own Now and
// Next; a STUCK job carries its fix button and Remove, and nothing on the screen skips past it (decision 3b); reordering stays
// inside one printer's group and queue. Fixtures only; nothing reaches a hub or a printer.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { PrinterCard, QueueEntry, QueueView } from '../api'

const calls: { cmd: string; args: any }[] = []
let queueNow: QueueView
let startProblem: any = null
let historyRows: any[] = []

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any) => {
    calls.push({ cmd, args })
    switch (cmd) {
      case 'printers_screen':
        return { cards, needsYou }
      case 'queue_view':
        return queueNow
      case 'history':
        return { rows: historyRows, countText: `${historyRows.length} prints`, problem: null }
      case 'queue_remove_entry':
        return { ...queueNow, entries: queueNow.entries.filter((e) => e.id !== args.entryId) }
      case 'model_page_source':
        return { path: '/lib/Poop tray.3mf', name: 'Poop tray.3mf' }
      case 'queue_start_entry':
        return { view: queueNow, problem: startProblem }
      case 'queue_move_entry_to':
        return queueNow
      case 'printers_overview':
        return overview
      default:
        return null
    }
  },
}))

import JobsBoard from '../JobsBoard'
import { UNDO_MS, resetPendingRemovals } from '../queueUndo'
import { canDrop, groupJobs, nextLine } from '../jobsLogic'

const card = (id: string, name: string, over: Partial<PrinterCard> = {}): PrinterCard => ({
  id, name, group: 'ready', state_label: 'Ready', line: '', percent: null, job_title: null, can_start_now: true, why_not_startable: null, nozzle_c: null, bed_c: null,
  colour: null, running: false, print_name: null, layer_text: null, eta_text: null, camera: null, no_camera_text: null, photo_key: null, can_control: false, stopped_with_job: false, ...over,
})
const cards: PrinterCard[] = [
  card('max', 'Sovol SV08 Max', { group: 'onTrack', state_label: 'Printing', running: true, print_name: 'Corkscrew tree ×6', percent: 62, eta_text: '1 h 48 m left · finishes 23:30' }),
  card('h3c', 'Bambu H3C', { group: 'needsYou', state_label: 'Paused', running: true, print_name: 'Borealis horns', percent: 41 }),
  card('u1', 'Snapmaker U1'),
]
const runout = {
  id: 'h3c|paused_runout|', printerId: 'h3c', printerName: 'Bambu H3C', kind: 'paused_runout', severity: 'paused', title: 'Bambu H3C paused: filament ran out',
  body: 'Tray 2 ran out.', at: null, alertId: null, short: 'paused, filament ran out',
  buttons: [{ action: 'load_filament', label: 'Load filament', style: 'primary', confirm: null, args: null }, { action: 'stop', label: 'Stop', style: 'danger', confirm: 'Stop and lose 2 h of printing?', args: null }],
}
const overview = {
  at: null, skewMs: 0, thresholds: { amberS: 10, staleS: 30, lostS: 120 }, verdict: { tone: 'needs', headline: '', detail: null, firstPrinter: 'h3c' },
  printers: [{ id: 'h3c', name: 'Bambu H3C', group: 'needs_you', heardAt: null, stale: false, rank: 1, short: '', cards: [runout] }], cards: [runout],
}
const needsYou = [{ printerId: 'h3c', printerName: 'Bambu H3C', kind: 'paused' as const, message: 'Filament ran out', progressNote: null, expectState: 'paused', actions: [] }]

const entry = (id: string, name: string, target: string | null, over: Partial<QueueEntry> = {}): QueueEntry => ({
  id, position: 1, name, target: '', sizeText: '', transfer: null, problem: null, canMoveUp: true, canMoveDown: true, canRemove: true, queueId: `q-${target}`,
  kind: 'file', startable: true, needs: null, libraryId: null, url: null, site: null, plan: null, blockedReason: null, targetPrinterId: target, stuck: null, ...over,
})
function view(): QueueView {
  const entries = [
    entry('fidget', 'Fidget spinner ×12', 'max', { plan: { printerName: null, timeText: null, timeBasis: null, gramsText: null, doneText: 'Available after the trees, about 23:30', colours: [], colourNote: null, warnings: [] } }),
    entry('poop', 'Poop tray, left exit', 'h3c', {
      stuck: { reason: "Can't start: this file's bed is only 35°", fix: 'Prepare it again at 50° or more.', fixButton: { action: 'prepare_again', label: 'Prepare again at 50° or more' } },
    }),
    entry('behind', 'Cup', 'h3c', { blockedReason: "Waiting: Poop tray is ahead of it and can't start. Fix that job or remove it, and this one moves up." }),
    entry('slinky', 'Slinky slipper v2 ×2', 'u1'),
    entry('vase', 'Vase', 'u1', {
      stuck: { reason: 'The printer refused it: its door was open.', fix: 'Close the door.', fixButton: { action: 'retry', label: 'Try again' } },
    }),
    entry('any', 'Benchy', null, { queueId: 'q-all' }),
  ]
  return {
    ready: [{ entryId: 'slinky', printerId: 'u1', busy: false, message: '', transfer: null, notes: [], problem: null, caption: null, queueName: null }],
    entries,
    queues: [
      { id: 'q-max', name: 'SV08', feedsText: '', allPrinters: false, printerIds: ['max'], doneText: null, implicit: true, entryIds: ['fidget'] },
      { id: 'q-h3c', name: 'H3C', feedsText: '', allPrinters: false, printerIds: ['h3c'], doneText: null, implicit: true, entryIds: ['poop', 'behind'] },
      { id: 'q-u1', name: 'U1', feedsText: '', allPrinters: false, printerIds: ['u1'], doneText: null, implicit: true, entryIds: ['slinky', 'vase'] },
      { id: 'q-all', name: 'All', feedsText: '', allPrinters: true, printerIds: [], doneText: null, implicit: false, entryIds: ['any'] },
    ],
    forecastBasis: null, oldHub: null, empty: null, printersNote: null,
  }
}

beforeEach(() => {
  calls.length = 0
  queueNow = view()
  historyRows = []
})
afterEach(() => {
  cleanup()
  resetPendingRemovals()
  vi.useRealTimers()
})

describe('grouping (logic)', () => {
  // MUTATION: group by queue instead of printer, or drop the printers' order -> red.
  it('makes one group per printer in the Printers order, each with its own Now and Next, then the jobs for any printer', () => {
    const g = groupJobs(cards, needsYou, view())
    expect(g.map((x) => x.name)).toEqual(['Sovol SV08 Max', 'Bambu H3C', 'Snapmaker U1', 'Any printer'])
    expect(g[0].now).toMatchObject({ title: 'Corkscrew tree ×6', line: '62% · 1 h 48 m left · finishes 23:30', needsYou: false })
    expect(g[0].next.map((r) => [r.lead, r.line])).toEqual([['Next', 'available after the trees, about 23:30']])
    expect(g[1].now).toMatchObject({ needsYou: true, line: 'paused at 41% · Filament ran out' })
    expect(g[1].pill).toEqual({ text: 'Paused', tone: 'warn' })
    expect(g[2].next[0]).toMatchObject({ line: 'ready to start', startable: true })
    expect(g[3].next[0].entry.id).toBe('any')
  })

  // MUTATION: let a stuck job be startable, or drop its fix -> red.
  it('a stuck job says why in red with its fix, is never startable, and the job behind it says it waits', () => {
    const g = groupJobs(cards, needsYou, view())[1]
    expect(g.next[0]).toMatchObject({ stuck: true, tone: 'bad', startable: false, line: "can't start: this file's bed is only 35°", fix: { action: 'prepare_again', label: 'Prepare again at 50° or more' } })
    expect(g.next[1].line).toBe("waiting: Poop tray is ahead of it and can't start. Fix that job or remove it, and this one moves up.")
    expect(nextLine(entry('x', 'x', 'u1', { startable: false, needs: 'Not prepared yet.' }), false).line).toBe('not prepared yet.')
  })

  it('reorders only inside one printer and one queue', () => {
    const g = groupJobs(cards, needsYou, view())
    expect(canDrop(g[1], 'behind', 'poop')).toBe(true)
    expect(canDrop(g[1], 'behind', 'fidget')).toBe(false)
    expect(canDrop(g[1], 'poop', 'poop')).toBe(false)
  })
})

describe('the Jobs screen', () => {
  // MUTATION: drop the stuck row's buttons, or add a skip -> red.
  it('draws the stuck row with its fix and Remove, and no way to skip past it', async () => {
    const opened: string[] = []
    render(<JobsBoard onOpenPage={(p) => opened.push(p)} />)
    const row = await screen.findByTestId('jobs-stuck-poop')
    expect(within(row).getByRole('button', { name: 'Prepare again at 50° or more' })).toBeTruthy()
    expect(within(row).getByRole('button', { name: 'Remove' })).toBeTruthy()
    expect(screen.queryByText(/skip/i)).toBeNull()
    expect(screen.queryByTestId('jobs-start-poop')).toBeNull()
    expect(screen.getByTestId('jobs-line-poop').textContent).toBe("can't start: this file's bed is only 35°")

    fireEvent.click(within(row).getByRole('button', { name: 'Prepare again at 50° or more' }))
    await waitFor(() => expect(opened).toEqual(['/lib/Poop tray.3mf']))
    expect(calls.find((c) => c.cmd === 'model_page_source')!.args).toEqual({ entryId: 'poop' })

    // ONE TAP, WITH UNDO: the row goes at once and nothing is sent until the Undo window passes.
    // MUTATION: send `queue_remove_entry` straight away in JobsBoard -> the Undo below restores a job the hub already lost.
    vi.useFakeTimers({ shouldAdvanceTime: true })
    fireEvent.click(within(row).getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(screen.queryByTestId('jobs-stuck-poop')).toBeNull())
    expect(calls.some((c) => c.cmd === 'queue_remove_entry')).toBe(false)
    fireEvent.click(await screen.findByTestId('queue-undo-poop'))
    expect(await screen.findByTestId('jobs-stuck-poop')).toBeTruthy()
    await act(async () => void vi.advanceTimersByTime(UNDO_MS + 100))
    expect(calls.some((c) => c.cmd === 'queue_remove_entry')).toBe(false)
    // Removed again and left alone: once the window passes the hub is asked, once.
    fireEvent.click(within(await screen.findByTestId('jobs-stuck-poop')).getByRole('button', { name: 'Remove' }))
    await act(async () => void vi.advanceTimersByTime(UNDO_MS + 100))
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'queue_remove_entry' && c.args.entryId === 'poop')).toHaveLength(1))
    expect(screen.queryByTestId('queue-undo-poop')).toBeNull()
    vi.useRealTimers()
  })

  it('offers Start only on the job the hub offered, through the queue start path', async () => {
    render(<JobsBoard />)
    fireEvent.click(await screen.findByTestId('jobs-start-slinky'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'queue_start_entry')).toBe(true))
    expect(calls.find((c) => c.cmd === 'queue_start_entry')!.args).toEqual({ entryId: 'slinky', printerId: 'u1', sendAnyway: false })
    expect(screen.queryByTestId('jobs-start-fidget')).toBeNull()
    expect(calls.some((c) => c.cmd === 'printer_command')).toBe(false)
  })

  // MUTATION: drop the hub's card from the Now row -> no Load filament -> red. Stop must still ask first.
  it('a paused printer’s Now row carries the hub’s card buttons: Load filament opens its Filament section, Stop asks first', async () => {
    const opened: [string, string | undefined][] = []
    render(<JobsBoard onOpenPrinter={(id, section) => opened.push([id, section])} />)
    const row = await screen.findByTestId('jobs-card-h3c')
    fireEvent.click(within(row).getByRole('button', { name: /Load filament/ }))
    expect(opened).toEqual([['h3c', 'filament']])
    fireEvent.click(within(row).getByRole('button', { name: /Stop/ }))
    expect(await screen.findByText('Stop and lose 2 h of printing?')).toBeTruthy()
    expect(calls.some((c) => c.cmd === 'printer_send' || c.cmd === 'printer_command')).toBe(false)
    expect(screen.getByTestId('jobs-manage')).toBeTruthy()
    expect(screen.getByTestId('jobs-manage')).toBeTruthy()
    expect(screen.getByTestId('jobs-add')).toBeTruthy()
  })
})

describe('a refused Start (review 2026-11-15)', () => {
  // MUTATION: draw no button for fix_action "retry", or send it anywhere but the queue's own Start -> red.
  it('offers Try again, the queue’s own Start for that job, with Remove beside it', async () => {
    render(<JobsBoard />)
    const row = await screen.findByTestId('jobs-stuck-vase')
    expect(within(row).getByRole('button', { name: 'Remove' })).toBeTruthy()
    fireEvent.click(within(row).getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'queue_start_entry')).toBe(true))
    expect(calls.find((c) => c.cmd === 'queue_start_entry')!.args).toEqual({ entryId: 'vase', printerId: 'u1', sendAnyway: false })
  })

  // MUTATION: put `!p` back on the Try again button -> after a second refusal only Remove is left (round-2 review).
  it('keeps Try again after Try again is refused again', async () => {
    startProblem = { text: 'Not started: the U1 is busy.', stops: [], canSendAnyway: false, needsTrayConfirmation: false }
    try {
      render(<JobsBoard />)
      const row = await screen.findByTestId('jobs-stuck-vase')
      fireEvent.click(within(row).getByRole('button', { name: 'Try again' }))
      await screen.findByText('Not started: the U1 is busy.')
      const again = within(screen.getByTestId('jobs-stuck-vase')).getByRole('button', { name: 'Try again' })
      const before = calls.filter((c) => c.cmd === 'queue_start_entry').length
      fireEvent.click(again)
      await waitFor(() => expect(calls.filter((c) => c.cmd === 'queue_start_entry').length).toBe(before + 1))
    } finally {
      startProblem = null
    }
  })
})

describe('the Now row on the right (found by the Mac UX sweep, 2026-11-17)', () => {
  // MUTATION: let "Now" fall back to the printer's newest history row of any outcome -> red: a finished print drawn as now.
  it("shows the printer's live print, never its last finished one, while the history has no Printing now row yet", async () => {
    historyRows = [{
      key: 'max|old', printerId: 'max', printId: 'old', title: 'Finished dragon from last week', detail: null, printerName: 'Sovol SV08 Max',
      when: '3 days ago', duration: '2h', outcome: 'Cancelled', outcomeTone: 'bad', summary: null, thumb: { kind: 'gcode' },
    }]
    render(<JobsBoard />)
    const right = await screen.findByTestId('jobs-now-detail')
    expect(within(right).getAllByText('Corkscrew tree ×6').length).toBeGreaterThan(0)
    expect(within(screen.getByTestId('jobs-detail')).queryByText('Finished dragon from last week')).toBeNull()
    // and the history is read again at once rather than up to 30 s later
    fireEvent.click(screen.getByTestId('jobs-now-max'))
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'history').length).toBeGreaterThan(1))
  })
})

describe('the Now row of a printer a fault stopped (found by the Mac UX sweep, 2026-11-17)', () => {
  // MUTATION: drop the fallback -> red (no picture on the shut-down printer's row); let it take any outcome -> red (a
  // finished print drawn as Now).
  const ender = card('ender', 'Ender 3 V3', { group: 'needsYou', state_label: 'Error', running: false })
  const row = (outcome: string, title: string) => ({
    key: `ender|${outcome}`, printerId: 'ender', printId: `p-${outcome}`, title, detail: null, printerName: 'Ender 3 V3',
    when: '6 hours ago', duration: '1h', outcome, outcomeTone: 'bad', summary: null, thumb: { kind: 'model' },
  })
  const shutDown = { printerId: 'ender', printerName: 'Ender 3 V3', kind: 'shutdown' as const, message: 'Shut down: a heater was not warming up', progressNote: null, expectState: 'error', actions: [] }
  beforeEach(() => {
    cards.push(ender)
    needsYou.push(shutDown as any)
  })
  afterEach(() => {
    cards.splice(cards.indexOf(ender), 1)
    needsYou.splice(needsYou.indexOf(shutDown as any), 1)
  })
  it('shows the picture of the print the fault stopped', async () => {
    historyRows = [row('Failed', 'Calibration cube')]
    render(<JobsBoard />)
    const now = await screen.findByTestId('jobs-now-ender')
    await waitFor(() => expect(within(now).queryByTestId(/^file-picture/)).not.toBeNull())
  })
  it('never shows a finished print as Now', async () => {
    historyRows = [row('Finished', 'Calibration cube')]
    render(<JobsBoard />)
    const now = await screen.findByTestId('jobs-now-ender')
    await new Promise((r) => setTimeout(r, 300))
    expect(within(now).queryByTestId(/^file-picture/)).toBeNull()
  })
})

describe('keyboard (found by the Mac UX sweep, 2026-11-17)', () => {
  // MUTATION: drop the rows' onKeyDown -> red: a focused div role=button ignores Enter and Space.
  it('Enter or Space on a focused Now or Next row selects it, as a click does', async () => {
    render(<JobsBoard />)
    const now = await screen.findByTestId('jobs-now-max')
    const next = await screen.findByTestId('jobs-next-fidget')
    fireEvent.keyDown(next, { key: 'Enter' })
    await waitFor(() => expect(next.getAttribute('aria-selected')).toBe('true'))
    fireEvent.keyDown(now, { key: ' ' })
    await waitFor(() => expect(now.getAttribute('aria-selected')).toBe('true'))
    expect(next.getAttribute('aria-selected')).toBe('false')
  })
})

describe('a notice on a printing printer (found by the Mac UX sweep, 2026-11-17)', () => {
  // MUTATION: say "paused at" for every needs-you item -> red.
  it('reads as printing, not paused, when the printer is still printing', () => {
    const alert = { printerId: 'max', printerName: 'Sovol SV08 Max', kind: 'alert' as const, message: 'Print notifications are not reaching your phone', progressNote: null, expectState: 'printing', actions: [] }
    const g = groupJobs(cards, [alert], view())[0]
    expect(g.now?.line).toBe('62% · Print notifications are not reaching your phone')
    expect(groupJobs(cards, needsYou, view())[1].now?.line).toBe('paused at 41% · Filament ran out')
  })
})
