// THE ONE SHARED PRINTER ORDER on the Mac: drag a printer's tile onto another and the order changes on screen at once, is saved
// to the hub (`printers_set_order`), and if the save fails the screen says so and keeps the order. Fixtures only.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { PrinterCard } from '../api'

const calls: { cmd: string; args: any }[] = []
let hubOrder = ['max', 'h3c', 'u1']
let saveFails = false
let readsHang = false

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any) => {
    calls.push({ cmd, args })
    switch (cmd) {
      case 'printers_screen':
        if (readsHang) return new Promise(() => {})
        return { cards, needsYou: [], order: hubOrder }
      case 'printers_set_order':
        if (saveFails) throw 'The hub did not answer.'
        hubOrder = args.order
        return args.order
      case 'queue_next_up':
        return []
      case 'queue_view':
        return { ready: [], entries: [], queues: [], forecastBasis: null, oldHub: null, empty: null, printersNote: null }
      case 'history':
        return { rows: [], countText: '0 prints', problem: null }
      case 'printers_overview':
        return { at: null, skewMs: 0, thresholds: { amberS: 10, staleS: 30, lostS: 120 }, verdict: { tone: 'fine', headline: '', detail: null, firstPrinter: null }, printers: [], cards: [] }
      default:
        return null
    }
  },
}))

import JobsBoard from '../JobsBoard'
import PrintersHome from '../home/PrintersHome'
import { applyOrder, idFromPayload, moving, payloadOf } from '../printerOrderLogic'
import { effectiveOrder, resetPrinterOrderForTests, movePrinter, saveOrder } from '../printerOrder'
import { layoutHome } from '../home/layout'

const card = (id: string, name: string, over: Partial<PrinterCard> = {}): PrinterCard => ({
  id, name, group: 'ready', state_label: 'Ready', line: '', percent: null, job_title: null, can_start_now: true, why_not_startable: null, nozzle_c: null, bed_c: null,
  colour: null, running: false, print_name: null, layer_text: null, eta_text: null, camera: null, no_camera_text: null, photo_key: null, can_control: false, stopped_with_job: false, ...over,
})
// Each printer is printing something, so no group is empty (an empty Jobs screen draws no groups at all).
const busy = { group: 'onTrack' as const, state_label: 'Printing', running: true, print_name: 'A print', percent: 10 }
const cards: PrinterCard[] = [card('max', 'Sovol SV08 Max', busy), card('h3c', 'Bambu H3C', busy), card('u1', 'Snapmaker U1', busy)]

beforeEach(() => {
  calls.length = 0
  hubOrder = ['max', 'h3c', 'u1']
  saveFails = false
  readsHang = false
  resetPrinterOrderForTests()
})
afterEach(cleanup)

const dt = () => {
  const store: Record<string, string> = {}
  return { setData: (k: string, v: string) => (store[k] = v), getData: (k: string) => store[k] ?? '', effectAllowed: '', dropEffect: '' }
}
const groupIds = () => screen.getAllByTestId(/^jobs-group-/).map((e) => e.getAttribute('data-testid')!.replace('jobs-group-', ''))

describe('the rules', () => {
  // MUTATION: drop the printers the order does not name, or keep an id with no printer.
  it('applyOrder keeps every item once and appends the unnamed', () => {
    const items = ['a', 'b', 'c', 'd'].map((id) => ({ id }))
    expect(applyOrder(items, ['c', 'ghost', 'a', 'c']).map((x) => x.id)).toEqual(['c', 'a', 'b', 'd'])
    expect(applyOrder(items, []).map((x) => x.id)).toEqual(['a', 'b', 'c', 'd'])
  })
  // MUTATION: always insert before the target.
  it('moving follows the finger: down lands after, up lands before', () => {
    const ids = ['a', 'b', 'c', 'd']
    expect(moving(ids, 'a', 'c')).toEqual(['b', 'c', 'a', 'd'])
    expect(moving(ids, 'd', 'b')).toEqual(['a', 'd', 'b', 'c'])
    expect(moving(ids, 'a', 'a')).toBe(ids)
    expect(moving(ids, 'zz', 'a')).toBe(ids)
  })
  it('only our own drag is a printer', () => {
    expect(idFromPayload(payloadOf('u1'))).toBe('u1')
    expect(idFromPayload('u1')).toBeNull()
  })
  // MUTATION: ignore `order` in the home layout.
  it('the home sections keep the shared order inside each section', () => {
    const idle = ['max', 'h3c', 'u1'].map((id) => card(id, id))
    const ov = ['max', 'h3c', 'u1'].map((id) => ({ id, name: id, group: 'ok', heardAt: null, stale: false, rank: 9, short: '', cards: [] }))
    expect(layoutHome(ov as any, idle, ['u1', 'max', 'h3c']).ready).toEqual(['u1', 'max', 'h3c'])
    expect(layoutHome(ov as any, idle, ['h3c', 'u1']).ready).toEqual(['h3c', 'u1', 'max'])
  })
  // MUTATION: say the lead needs him whenever there is a lead. A printing printer with only a notice on it (notifications not
  // arriving) takes the big slot when nothing needs him, and the Mac sweep counted it as needing him (UX sweep).
  it('the big slot says whether it needs him or is only the first printer printing', () => {
    const notice = { id: 'n', severity: 'info' }
    const printing = card('max', 'max', { running: true })
    const onTrack = { id: 'max', name: 'max', group: 'on_track', heardAt: null, stale: false, rank: 9, short: '', cards: [notice] }
    const one = layoutHome([onTrack] as any, [printing], [])
    expect(one.lead).toBe('max')
    expect(one.leadNeedsYou).toBe(false)
    const ender = { id: 'ender', name: 'ender', group: 'needs_you', heardAt: null, stale: false, rank: 1, short: '', cards: [{ id: 'f', severity: 'fault' }] }
    const two = layoutHome([onTrack, ender] as any, [printing, card('ender', 'ender')], [])
    expect(two.lead).toBe('ender')
    expect(two.leadNeedsYou).toBe(true)
  })
})

describe('saving the order', () => {
  // MUTATION: never call the hub, or clear the unsaved order before the hub has it.
  it('shows at once and is sent to the hub', async () => {
    movePrinter(['max', 'h3c', 'u1'], 'u1', 'max')
    expect(effectiveOrder(['max', 'h3c', 'u1'])).toEqual(['u1', 'max', 'h3c'])
    await waitFor(() => expect(calls.find((c) => c.cmd === 'printers_set_order')?.args).toEqual({ order: ['u1', 'max', 'h3c'] }))
    await waitFor(() => expect(effectiveOrder(['x'])).toEqual(['x']))        // nothing waiting once the hub has it
  })
  // MUTATION: drop the unsaved order when the save fails.
  it('a failed save is said, keeps the order, and a retry sends it', async () => {
    saveFails = true
    movePrinter(['max', 'h3c', 'u1'], 'u1', 'max')
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'printers_set_order').length).toBe(1))
    await Promise.resolve()
    expect(effectiveOrder(['max', 'h3c', 'u1'])).toEqual(['u1', 'max', 'h3c'])
    saveFails = false
    await saveOrder()
    expect(hubOrder).toEqual(['u1', 'max', 'h3c'])
    expect(effectiveOrder(['q'])).toEqual(['q'])
  })
})

describe('the Jobs screen', () => {
  // MUTATION: draw the groups in the cards' own (state) order instead of the shared order.
  it('draws one group per printer in the shared order', async () => {
    hubOrder = ['u1', 'max', 'h3c']
    render(<JobsBoard />)
    await waitFor(() => expect(groupIds()).toEqual(['u1', 'max', 'h3c']))
  })

  // MUTATION: make the drop do nothing, or let the screen wait for the hub before moving.
  it('dropping one printer on another reorders the screen and saves it', async () => {
    render(<JobsBoard />)
    await waitFor(() => expect(groupIds()).toEqual(['max', 'h3c', 'u1']))
    const data = dt()
    fireEvent.dragStart(screen.getByTestId('reorder-grip:u1'), { dataTransfer: data })
    fireEvent.dragOver(screen.getByTestId('jobs-tile:max'), { dataTransfer: data })
    fireEvent.drop(screen.getByTestId('jobs-tile:max'), { dataTransfer: data })
    await waitFor(() => expect(groupIds()).toEqual(['u1', 'max', 'h3c']))
    await waitFor(() => expect(calls.find((c) => c.cmd === 'printers_set_order')?.args).toEqual({ order: ['u1', 'max', 'h3c'] }))
  })

  it('on the Printers home, a saved order stays on screen until the hub is read again (MUTATION: show data.order once saved)', async () => {
    render(<PrintersHome bell={<span />} onOpenModel={() => {}} onOpenMake={() => {}} onOpenJobs={() => {}} onOpenSettings={() => {}} />)
    const tiles = () => [...document.querySelectorAll('[data-printer-id]')].map((e) => e.getAttribute('data-printer-id'))
    await waitFor(() => expect(tiles()).toEqual(['max', 'h3c', 'u1']))
    readsHang = true                                // the next read of the printers has not come back yet
    const data = dt()
    fireEvent.dragStart(screen.getByTestId('reorder-grip:u1'), { dataTransfer: data })
    fireEvent.dragOver(screen.getAllByTestId('reorder-tile').find((t) => t.getAttribute('data-printer-id') === 'h3c')!, { dataTransfer: data })
    fireEvent.drop(screen.getAllByTestId('reorder-tile').find((t) => t.getAttribute('data-printer-id') === 'h3c')!, { dataTransfer: data })
    await waitFor(() => expect(hubOrder).toEqual(['max', 'u1', 'h3c']))       // saved
    await new Promise((r) => setTimeout(r, 50))
    expect(tiles()).toEqual(['max', 'u1', 'h3c'])
  })

  it('a failed save puts a visible notice on the screen and leaves the order alone', async () => {
    saveFails = true
    render(<JobsBoard />)
    await waitFor(() => expect(groupIds()).toEqual(['max', 'h3c', 'u1']))
    const data = dt()
    fireEvent.dragStart(screen.getByTestId('reorder-grip:u1'), { dataTransfer: data })
    fireEvent.drop(screen.getByTestId('jobs-tile:max'), { dataTransfer: data })
    expect(await screen.findByTestId('printer-order-problem')).toBeTruthy()
    expect(groupIds()).toEqual(['u1', 'max', 'h3c'])
  })
})

describe('only the grip starts a reorder', () => {
  // MUTATION: put `draggable` back on the tile, so the timeline, camera and buttons inside it can start a drag.
  it('the tile is not draggable; its grip is, and a drag begun inside the tile does not lift it', async () => {
    render(<JobsBoard />)
    await waitFor(() => expect(groupIds()).toEqual(['max', 'h3c', 'u1']))
    const tile = screen.getByTestId('jobs-tile:u1')
    expect(tile.getAttribute('draggable')).toBeNull()
    expect(screen.getByTestId('reorder-grip:u1').getAttribute('draggable')).toBe('true')
    const data = dt()
    fireEvent.dragStart(tile.querySelector('.card')!, { dataTransfer: data })       // a drag begun on the card body
    fireEvent.drop(screen.getByTestId('jobs-tile:max'), { dataTransfer: data })
    await new Promise((r) => setTimeout(r, 50))
    expect(calls.find((c) => c.cmd === 'printers_set_order')).toBeUndefined()
    expect(groupIds()).toEqual(['max', 'h3c', 'u1'])
  })
})
