// The window's half of "PrinterPilot outside its window": what it does with what Rust hands it after a tray click, a model
// dropped on it, or a printerpilot:// link. Rust decided each one (`outside.rs`, pinned there); these tests pin that the
// window obeys, once, and says the refusals in the words Rust gave. No tray is shown, nothing is registered.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Arrived, MakeFlow, OutsideAction } from '../api'

type Call = { cmd: string; args: any }
const calls: Call[] = []
let handlers: Record<string, (args: any) => unknown> = {}
// What `outside_take` hands over, one batch per call.
let batches: OutsideAction[][] = []
let wake: (() => void) | null = null
let unlistened = 0

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args?: unknown) => {
    calls.push({ cmd, args })
    if (cmd === 'outside_take') return batches.shift() ?? []
    const h = handlers[cmd]
    if (!h) {
      if (cmd === 'picture') return { dataUrl: null, source: null, reason: 'none' }
      throw new Error(`unexpected command ${cmd}`)
    }
    return h(args)
  },
}))
vi.mock('@tauri-apps/api/event', () => ({
  listen: async (name: string, cb: () => void) => {
    if (name === 'outside-wake') wake = cb
    return () => {
      unlistened++
    }
  },
}))

import App from '../App'

const model = { id: 'm1', name: 'Dragon_Wing.3mf', format: '3MF', detail: '', problem: null, path: '/lib/Dragon_Wing.3mf' }
const inspection = { title: 'Dragon', subtitle: null, frameNote: '', tiles: [], slicerNote: null, warnings: [], notes: [], colours: [], parts: [], edit: null }
const detail = {
  id: 'u1', name: 'Snapmaker U1', colour: null, stateLabel: 'Ready', line: 'Ready', percent: null, jobTitle: null, facts: [], temps: [],
  tempsNote: null, alerts: [], charts: [], chartsNote: null, camera: null, abilities: null,
}

function app(first: OutsideAction[] = []) {
  batches = [first]
  handlers = {
    pair: () => ({ paired: true, viaRelay: false, needsACode: false, problem: null }),
    alerts_unread: () => 0,
    printers_screen: () => ({ cards: [], needsYou: [] }),
    printers: () => [],
    queue_next_up: () => [],
    printer_detail: (a: any) => ({ ...detail, id: a.printerId, name: a.printerId === 'a1' ? 'Bambu A1' : 'Snapmaker U1' }),
    modelwork_library: () => ({ countText: '1 model', models: [model], stepFiles: [], designs: [], othersNote: null, unreadableNote: null, empty: null }),
    modelwork_inspect: () => inspection,
    make_close: () => true,
    make_home: () => ({ title: 'Make', doors: [] }),
    ...handlers,
  }
  render(<App />)
}

const flow: MakeFlow = {
  session: 7, name: 'Dragon.stl', path: '/lib/Dragon.stl', phase: 'offer', loading: null, sentence: 'Pick a printer.', noOrigin: null,
  rows: [], colour: null, working: null, plan: null, refusal: null, failure: null, unavailable: null, canGoBack: false, tools: null as any,
}
const arrived = (over: Partial<Arrived> = {}): Arrived => ({ addedLine: 'Added to your Library.', name: 'Dragon.stl', path: '/lib/Dragon.stl', flow, ...over })

beforeEach(() => {
  // jsdom has no layout; Models scrolls the opened model into view.
  Element.prototype.scrollIntoView = () => {}
  calls.length = 0
  handlers = {}
  wake = null
  unlistened = 0
  batches = []
})
afterEach(cleanup)

describe('outside the window', () => {
  // MUTATION: drop the 'openPrinter' case in App.applyOutside -> the printer is never asked for, red.
  it('a tray click or printerpilot://printer link opens that printer on the Printers tab', async () => {
    app([{ kind: 'openPrinter', id: 'u1' }])
    await waitFor(() => expect(calls.some((c) => c.cmd === 'printer_detail' && c.args?.printerId === 'u1')).toBe(true))
    expect(await screen.findByText('Snapmaker U1')).toBeTruthy()
    expect(document.querySelector('.rd-nav[aria-current="true"]')?.textContent).toContain('Printers')
  })

  // MUTATION: ask for the batch before the screen is paired, or never on mount -> a link that LAUNCHED the app is lost, red.
  it('takes what waited for it at start, once, and again each time Rust wakes it', async () => {
    app([])
    await waitFor(() => expect(wake).not.toBeNull())
    expect(calls.filter((c) => c.cmd === 'outside_take')).toHaveLength(1)
    batches = [[{ kind: 'openPrinter', id: 'a1' }]]
    wake!()
    await waitFor(() => expect(calls.some((c) => c.cmd === 'printer_detail' && c.args?.printerId === 'a1')).toBe(true))
    expect(calls.filter((c) => c.cmd === 'outside_take')).toHaveLength(2)
  })

  it('asks for nothing until the computer is paired', async () => {
    handlers = { pair: () => ({ paired: false, viaRelay: false, needsACode: true, problem: 'Type a code.' }) }
    app([{ kind: 'openPrinter', id: 'u1' }])
    await screen.findByText('Connect to your hub')
    expect(calls.some((c) => c.cmd === 'outside_take')).toBe(false)
  })

  it('stops listening when the window goes away', async () => {
    app([])
    await waitFor(() => expect(wake).not.toBeNull())
    cleanup()
    await waitFor(() => expect(unlistened).toBe(1))
  })

  // MUTATION: route openLibrary to the Printers tab (or ignore the id) -> the model is not marked, red.
  it('a model link opens the Library on that model, the route Make itself uses', async () => {
    app([{ kind: 'openLibrary', id: 'm1' }])
    const row = await screen.findByTestId('model-m1')
    expect(row.getAttribute('aria-current')).toBe('true')
  })

  // MUTATION: render Make instead of Dropped for the 'dropped' action -> the Prepare flow never opens, red.
  it('a dropped model opens Make on it, in the Prepare flow Rust already started', async () => {
    app([{ kind: 'dropped', arrived: arrived() }])
    expect(await screen.findByTestId('make-dropped')).toBeTruthy()
    expect(screen.getByText('Added to your Library.')).toBeTruthy()
    const prepare = await screen.findByTestId('make-prepare')
    expect(prepare.textContent).toContain('Dragon.stl')
    expect(prepare.textContent).toContain('/lib/Dragon.stl')
    expect(document.querySelector('.rd-nav[aria-current="true"]')?.textContent).toContain('Make')
    // Nothing is sliced or queued by arriving: the window asked for no such thing.
    expect(calls.some((c) => /slice|queue|start_print/.test(c.cmd) && c.cmd !== 'queue_next_up')).toBe(false)
  })

  it('a dropped model that has no flow says it was added and offers Done, which returns to Make', async () => {
    app([{ kind: 'dropped', arrived: arrived({ path: null, flow: null }) }])
    const done = await screen.findByRole('button', { name: 'Done' })
    fireEvent.click(done)
    await waitFor(() => expect(screen.queryByTestId('make-dropped')).toBeNull())
    expect(await screen.findByTestId('make-home')).toBeTruthy()
  })

  // MUTATION: drop the 'notice' case -> a refused drop or link vanishes silently, red.
  // MUTATION: dispatch chatFiles whatever the tab (or drop the case) -> the files vanish with nothing said, red.
  it('files Rust routed to Chat when Chat is not on screen are never lost in silence, and Chat stops taking drops', async () => {
    handlers = { chat_takes_drops: () => null }
    app([{ kind: 'chatFiles', staged: { files: [{ name: 'x.pdf', path: '/u/x.pdf', sizeBytes: 3 }], refused: null } }])
    const n = await screen.findByTestId('outside-notice')
    expect(n.textContent).toContain('Those files were not added')
    expect(n.getAttribute('role')).toBe('alert')
    expect(calls.find((c) => c.cmd === 'chat_takes_drops')?.args).toEqual({ on: false })
  })

  it('a refused drop or link is shown in the sentence Rust gave, as an alert, and OK dismisses it', async () => {
    const sentence = 'notes.pdf is not a model file. Drop a 3MF, STL or STEP file.'
    app([{ kind: 'notice', text: sentence, bad: true }])
    const n = await screen.findByTestId('outside-notice')
    expect(n.textContent).toContain(sentence)
    expect(n.getAttribute('role')).toBe('alert')
    fireEvent.click(screen.getByRole('button', { name: 'OK' }))
    expect(screen.queryByTestId('outside-notice')).toBeNull()
  })

  it('a plain note ("opens on the phone", "Adding ...") is a status, not an alert, and a result replaces it', async () => {
    app([{ kind: 'notice', text: 'Adding Dragon.stl to your Library...', bad: false }])
    const n = await screen.findByTestId('outside-notice')
    expect(n.getAttribute('role')).toBe('status')
    batches = [[{ kind: 'dropped', arrived: arrived({ path: null, flow: null }) }]]
    wake!()
    await screen.findByTestId('make-dropped')
    expect(screen.queryByTestId('outside-notice')).toBeNull()
  })
})
