// DEAD ENDS AND PLAIN WORDS ON THE MAC (review, sections 2 and 5C): every message that tells him to do something has the
// button for it, and no raw HTTP number, exception name or "Confirm: gcode" reaches the screen.
//
// MUTATION lines (break the guarded code, watch this file go red, restore) are written above the test they cover.
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
let handlers: Record<string, (args: any) => unknown> = {}
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args?: any) => {
    calls.push({ cmd, args })
    const h = handlers[cmd]
    if (!h) {
      if (cmd === 'picture') return { dataUrl: null, source: null, reason: 'none' }
      throw new Error(`unexpected command ${cmd}`)
    }
    return h(args)
  },
}))

import Alerts from '../Alerts'
import Queue from '../Queue'
import Printers from '../Printers'
import { cardTitle, message, plainWords } from '../api'
import { saysPrepareAgain } from '../deadEnds'
import type { AlertRowView, NeedsYouItem, PrinterCard, QueueEntry, QueueView } from '../api'

const sent = (cmd: string) => calls.filter((c) => c.cmd === cmd)
beforeEach(() => {
  calls.length = 0
  handlers = {}
})
afterEach(() => cleanup())

describe('plain words', () => {
  // MUTATION: make `plainWords` return its input -> every line here goes red.
  it('turns raw HTTP numbers, exception names and decoder text into a sentence he can act on', () => {
    expect(plainWords('The hub returned an error (500).')).toBe('The hub could not do that just now. Try again in a moment.')
    expect(plainWords('printer refused: HTTP 400 {"x":1}')).toBe('The hub could not do that just now. Try again in a moment.')
    expect(plainWords('keyNotFound(CodingKeys(stringValue: "id"))')).toBe('The hub sent an answer this app could not read. Try again in a moment.')
    expect(plainWords('error decoding response body: expected value at line 1')).toBe('The hub sent an answer this app could not read. Try again in a moment.')
    expect(plainWords('TypeError: undefined is not a function')).toBe('Something went wrong in the app. Try again.')
    // The hub's own sentences are never rewritten.
    expect(plainWords('SV08 Max is printing right now. Wait.')).toBe('SV08 Max is printing right now. Wait.')
    expect(message(new Error('The hub returned an error (502).'))).not.toMatch(/502/)
    expect(message('status 503')).not.toMatch(/503/)
  })

  it('never shows "Confirm: gcode" or a blank headline on an approval card', () => {
    expect(cardTitle({ title: 'Confirm: gcode' })).toBe('Please check this first')
    expect(cardTitle({ title: '' })).toBe('Please check this first')
    expect(cardTitle({ title: 'Stop the print' })).toBe('Stop the print')
  })

  it('recognises the sentences that tell him to prepare again', () => {
    for (const t of ['Slice it again for a 50°C plate.', 'Prepare it again for one of them.', 'Re-slice the model for this printer.', 'Slice again for the loaded trays.'])
      expect(saysPrepareAgain(t), t).toBe(true)
    for (const t of ['SV08 Max is printing.', 'Try again in a moment.', '', null, undefined]) expect(saysPrepareAgain(t as string | null), String(t)).toBe(false)
  })
})

const alertRow = (over: Partial<AlertRowView>): AlertRowView => ({
  id: 'u1|a', printerId: 'u1', printerName: 'Snapmaker U1', jobName: null, jobPictureOf: null, category: 'errorCode',
  title: 'Printer error', advice: "Read the error on the printer's page. Clear it there before printing again.", text: 'The nozzle is clogged.',
  tone: 'bad', unread: false, recovered: false, atText: null, whenText: null, canDismiss: true, ...over,
})
const alertsScreen = (rows: AlertRowView[]) => ({ rows, earlier: [], unread: 0, canClear: true, emptyTitle: null, emptyMessage: null })

describe('Alerts rows', () => {
  // MUTATION: drop <RowActions/> from Row -> no Clear, no Open printer.
  it('an error row whose advice says "clear it there" has Clear on the row, and it clears that printer', async () => {
    let rows = [alertRow({})]
    handlers.alerts_view = () => alertsScreen(rows)
    handlers.alerts_mark_read = () => null
    handlers.needs_you_clear = () => {
      rows = []
      return null
    }
    const opened: string[] = []
    render(<Alerts onOpenPrinter={(id) => opened.push(id)} onUnread={() => {}} />)
    const row = within(await screen.findByTestId('alert-u1|a'))
    fireEvent.click(row.getByRole('button', { name: 'Open printer' }))
    expect(opened).toEqual(['u1'])
    fireEvent.click(row.getByRole('button', { name: 'Clear this error' }))
    await waitFor(() => expect(sent('needs_you_clear')).toHaveLength(1))
    expect(sent('needs_you_clear')[0].args).toEqual({ printerId: 'u1' })
    await waitFor(() => expect(screen.queryByTestId('alert-u1|a')).toBeNull())
  })

  it('a resolved row has no buttons, and a non-error row has Open printer but no Clear', async () => {
    handlers.alerts_view = () => alertsScreen([alertRow({ id: 'a', category: 'printerOffline', title: 'Printer offline' }), alertRow({ id: 'b', recovered: true, title: 'Resolved', advice: null })])
    handlers.alerts_mark_read = () => null
    render(<Alerts onOpenPrinter={() => {}} onUnread={() => {}} />)
    const a = within(await screen.findByTestId('alert-a'))
    expect(a.getByRole('button', { name: 'Open printer' })).toBeTruthy()
    expect(a.queryByRole('button', { name: 'Clear this error' })).toBeNull()
    const b = within(screen.getByTestId('alert-b'))
    expect(b.queryByRole('button')).toBeNull()
  })

  // C13: "try again in a moment" has a Try again button, and it reads again at once.
  // MUTATION: drop the RetryButton from the Alerts error box.
  it('a failed read says try again and offers it', async () => {
    let n = 0
    handlers.alerts_view = () => {
      if (n++ === 0) throw new Error('The hub returned an error (500).')
      return alertsScreen([alertRow({})])
    }
    handlers.alerts_mark_read = () => null
    render(<Alerts onOpenPrinter={() => {}} onUnread={() => {}} />)
    const box = await screen.findByRole('alert')
    expect(box.textContent).not.toMatch(/500/)
    expect(box.textContent).toContain('Try again in a moment')
    fireEvent.click(within(box).getByTestId('alerts-retry'))
    await screen.findByTestId('alert-u1|a')
  })
})

const card = (over: Partial<PrinterCard>): PrinterCard =>
  ({
    id: 'sv08', name: 'SV08 Max', group: 'needsYou', state_label: 'Error', line: 'Needs attention', percent: null, job_title: null,
    can_start_now: false, why_not_startable: null, nozzle_c: 30, bed_c: 40, colour: null, running: false, print_name: null, layer_text: null,
    eta_text: null, camera: null, no_camera_text: null, photo_key: null, can_control: true, stopped_with_job: false, ...over,
  }) as PrinterCard

describe('Needs you', () => {
  // C5. MUTATION: drop the 'Mark as dealt with' relabel -> the row says "Dismiss".
  it('an error row that cannot be cleared has "Mark as dealt with"', async () => {
    const item: NeedsYouItem = { printerId: 'sv08', printerName: 'SV08 Max', kind: 'error', message: 'Stopped with an error.', progressNote: null, expectState: 'error', actions: ['dismiss'] }
    handlers.printers_screen = () => ({ cards: [card({})], needsYou: [item] })
    handlers.queue_next_up = () => []
    handlers.needs_you_dismiss = () => null
    render(<Printers onOpenModel={() => {}} onOpenLibrary={() => {}} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Mark as dealt with' }))
    await waitFor(() => expect(sent('needs_you_dismiss')).toHaveLength(1))
    expect(sent('needs_you_dismiss')[0].args).toEqual({ printerId: 'sv08' })
  })
})

describe('Printers screen retry', () => {
  it('a failed read keeps no raw number on screen and offers Try again', async () => {
    let n = 0
    handlers.printers_screen = () => {
      if (n++ === 0) throw 'The hub returned an error (500).'
      return { cards: [card({ group: 'ready' })], needsYou: [] }
    }
    handlers.queue_next_up = () => []
    render(<Printers onOpenModel={() => {}} onOpenLibrary={() => {}} />)
    const box = await screen.findByRole('alert')
    expect(box.textContent).not.toMatch(/500/)
    fireEvent.click(within(box).getByTestId('printers-retry'))
    await waitFor(() => expect(n).toBeGreaterThan(1))
  })
})

const entry = (id: string, over: Partial<QueueEntry> = {}): QueueEntry => ({
  id, position: 1, name: 'Owl Nightlight', target: 'Prints on SV08 Max', sizeText: '3.4 MB', transfer: null, problem: null, canMoveUp: false,
  canMoveDown: false, canRemove: true, queueId: '', kind: 'file', startable: true, needs: null, libraryId: 'lib-1', url: null, site: null, plan: null, ...over,
})
const queueView = (over: Partial<QueueView>): QueueView => ({
  ready: [], entries: [], queues: [{ id: '', name: 'Queue', feedsText: '', allPrinters: false, printerIds: [], doneText: null, implicit: true, entryIds: ['E1'] }],
  forecastBasis: null, oldHub: null, empty: null, printersNote: null, ...over,
})

describe('Queue rows', () => {
  // C9. MUTATION: drop the blockedReason line from Row -> the row says nothing.
  it("shows the hub's reason a job has no Start, and nothing when the hub sent none", async () => {
    handlers.queue_view = () =>
      queueView({ entries: [entry('E1', { blockedReason: "Can't start yet: SV08 Max is printing." })] })
    render(<Queue />)
    expect((await screen.findByTestId('queue-blocked-E1')).textContent).toBe("Can't start yet: SV08 Max is printing.")
    cleanup()
    handlers.queue_view = () => queueView({ entries: [entry('E1')] })
    render(<Queue />)
    await screen.findByTestId('queue-entry-E1')
    expect(screen.queryByTestId('queue-blocked-E1')).toBeNull()
  })

  // C7 / C25. MUTATION: drop the Prepare again button from ReadyCard -> red.
  it('a Start refusal that says "slice it again" has Prepare again, which opens the Prepare flow for that job', async () => {
    handlers.queue_view = () =>
      queueView({
        entries: [entry('E1')],
        ready: [{ entryId: 'E1', printerId: 'sv08', busy: false, message: 'SV08 Max is free. Start Owl Nightlight?', transfer: null, notes: [], problem: 'This file heats the bed to only 35°C. Slice it again for a 50°C plate.', caption: null, queueName: null }],
      })
    handlers.modelwork_library = () => ({ models: [], problem: null })
    render(<Queue />)
    fireEvent.click(await screen.findByTestId('queue-prepare-again-E1'))
    await screen.findByTestId('queue-prepare-sheet-E1')
    expect(sent('queue_start_entry')).toHaveLength(0)
  })

  it('a ready card with an ordinary reason has no Prepare again', async () => {
    handlers.queue_view = () =>
      queueView({
        entries: [entry('E1')],
        ready: [{ entryId: 'E1', printerId: 'sv08', busy: false, message: 'SV08 Max is free.', transfer: null, notes: [], problem: 'SV08 Max is printing.', caption: null, queueName: null }],
      })
    render(<Queue />)
    await screen.findByTestId('queue-ready-E1')
    expect(screen.queryByTestId('queue-prepare-again-E1')).toBeNull()
  })
})
