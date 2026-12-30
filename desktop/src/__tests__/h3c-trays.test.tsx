// THE BAMBU H3C ON THE MAC: the queue's tray picker, the Slice screen's Trays section, the PrintTools card and nine
// swatches / nine nozzle rows without cramping. Rust decodes the hub's answers (`trays.rs`, `print_tools.rs`); these pin
// the rules in `trayPick.ts` and what the window sends.
//
// MUTATION lines (break the guarded code, watch this go red, restore) are written above the test they cover.
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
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

import Queue from '../Queue'
import PrintTools from '../PrintTools'
import Filament from '../Filament'
import type { MaterialSwatch, PrintToolRow, QueueView, TrayChoice, TrayPlan } from '../api'
import {
  colourMismatch,
  everyRowChosen,
  initialChoice,
  mismatchQuestion,
  mismatches,
  optionState,
  sliceDefaults,
  sliceTrays,
  traysMap,
} from '../trayPick'
import Slice, { trayHeldBack } from '../Slice'
import LiveControls from '../LiveControls'
import type { ControlsView, FileRow, SliceSetup } from '../api'

const sent = (cmd: string) => calls.filter((c) => c.cmd === cmd)

beforeEach(() => {
  calls.length = 0
  handlers = {}
})
afterEach(() => cleanup())

const tray = (slot: number, o: Partial<TrayChoice> = {}): TrayChoice => ({
  slot, label: `AMS 1, slot ${slot + 1}`, colourHex: '#FFFFFF', material: 'PLA Basic', type: 'PLA', tool: slot, remainingPct: 80, addressable: true, ...o,
})

/** Two colours: white PLA sliced for PrintTool 1, red PLA sliced for PrintTool 3. Trays 0 (white), 2 (red), 3 (red PETG),
 * 16 (blue, AMS kind unknown). The hub's per-tray verdicts are in `options`. */
const plan = (): TrayPlan => ({
  file: 'owl.gcode',
  note: null,
  labelsMissing: false,
  trays: [
    tray(0),
    tray(2, { colourHex: '#FF0000' }),
    tray(3, { colourHex: '#FF0000', type: 'PETG', material: 'PETG' }),
    tray(16, { label: 'AMS 2, slot 1', colourHex: '#0000FF', tool: null, addressable: false }),
  ],
  rows: [
    {
      filament: 1, tool: 0, label: 'Colour 1', needsHex: '#FFFFFF', needsType: 'PLA', slicedForTool: 0, suggestedSlot: 0,
      options: [
        { slot: 0, colourBand: 'identical', typeOk: true, toolOk: true },
        { slot: 2, colourBand: 'look', typeOk: true, toolOk: true },
        { slot: 3, colourBand: 'look', typeOk: false, toolOk: false },
        { slot: 16, colourBand: null, typeOk: true, toolOk: true },
      ],
    },
    {
      filament: 3, tool: 2, label: 'Colour 2', needsHex: '#EE1111', needsType: 'PLA', slicedForTool: 2, suggestedSlot: 3,
      options: [
        { slot: 0, colourBand: 'look', typeOk: true, toolOk: false },
        { slot: 2, colourBand: 'near', typeOk: true, toolOk: true },
        { slot: 3, colourBand: 'near', typeOk: false, toolOk: true },
        { slot: 16, colourBand: 'look', typeOk: true, toolOk: true },
      ],
    },
  ],
})

describe('the tray picker’s rules (trayPick.ts)', () => {
  // MUTATION: drop the typeOk / toolOk / addressable checks in `optionState` -> red.
  it('shows but will not choose a tray of the wrong material, PrintTool, or unknown AMS, and says why', () => {
    const p = plan()
    const [white, red, petg, blue] = p.trays
    expect(optionState(p.rows[0], white)).toEqual({ selectable: true, reason: null })
    expect(optionState(p.rows[1], petg)).toEqual({ selectable: false, reason: "Material doesn't match: PLA needed, PETG loaded" })
    expect(optionState(p.rows[1], white)).toEqual({ selectable: false, reason: 'Feeds PrintTool 1; this colour was sliced for PrintTool 3' })
    expect(optionState(p.rows[0], blue).selectable).toBe(false)
    expect(optionState(p.rows[0], blue).reason).toContain("didn't say what kind of AMS")
    expect(optionState(p.rows[1], red).selectable).toBe(true)
  })

  // MUTATION: treat a null band as close enough, or drop `near` from COLOUR_OK -> red.
  it('asks about colour only outside identical/same/same_shade/near, and null counts as different', () => {
    for (const b of ['identical', 'same', 'same_shade', 'near']) expect(colourMismatch(b)).toBe(false)
    for (const b of ['same_family', 'look', null, undefined]) expect(colourMismatch(b)).toBe(true)
  })

  it('pre-selects the hub’s suggestion only when it can be chosen, else leaves a gap', () => {
    // Colour 2's suggestion (tray 3) holds PETG: not choosable, so a gap the customer fills.
    expect(initialChoice(plan())).toEqual([0, null])
    expect(everyRowChosen(plan(), [0, null])).toBe(false)
    expect(everyRowChosen(plan(), [0, 2])).toBe(true)
    expect(everyRowChosen(plan(), [0, 3])).toBe(false)
  })

  // MUTATION: key `trays` by row index or tool instead of the hub's filament number -> red.
  it('builds trays as filament number -> tray slot, and nothing while a row is empty', () => {
    expect(traysMap(plan(), [0, 2])).toEqual({ '1': 0, '3': 2 })
    expect(traysMap(plan(), [0, null])).toBeNull()
  })

  it('names the colours in the use-anyway question', () => {
    const ms = mismatches(plan(), [2, 2])
    expect(ms).toHaveLength(1)
    expect(mismatchQuestion(ms)).toBe('Colour 1 needs #FFFFFF, but AMS 1, slot 3 holds #FF0000. Print with that tray anyway?')
    expect(mismatches(plan(), [0, 2])).toEqual([])
  })

  it('slicing: colour i starts on the i-th addressable tray; Slice needs every colour on a usable tray', () => {
    const ts = [tray(16, { addressable: false }), tray(2), tray(5)]
    expect(sliceDefaults(1, ts)).toEqual([2])
    expect(sliceDefaults(0, ts)).toEqual([2])
    expect(sliceDefaults(3, ts)).toEqual([2, 5, null])
    expect(sliceTrays([2], ts)).toEqual([2])
    expect(sliceTrays([null], ts)).toBeNull()
    expect(sliceTrays([16], ts)).toBeNull()
    expect(trayHeldBack({ view: null, chosen: [], onPick: () => {} })).toBe('Reading which trays are loaded…')
    expect(trayHeldBack({ view: { trays: [], problem: 'The hub could not read which trays are loaded.' }, chosen: [], onPick: () => {} })).toContain('could not read')
    expect(trayHeldBack({ view: { trays: ts, problem: null }, chosen: [null], onPick: () => {} })).toBe('Choose a loaded tray for every colour to slice.')
    expect(trayHeldBack({ view: { trays: ts, problem: null }, chosen: [2], onPick: () => {} })).toBeNull()
  })
})

// ------------------------------------------------------------------ the queue's Start

const ready = (): QueueView => ({
  ready: [{ entryId: 'E1', printerId: 'h3c', busy: false, message: 'H3C is free. Start Owl?', transfer: null, notes: [], problem: null, caption: null, queueName: null }],
  entries: [], queues: [], forecastBasis: null, oldHub: null, empty: null, printersNote: null,
})

describe('Start on a printer whose start needs a tray mapping', () => {
  // MUTATION: call queue_start_entry before (or without) queue_tray_plan, or send `trays` on the plain path -> red.
  it('reads first, opens the picker, and the picker’s Start sends the trays', async () => {
    handlers.queue_view = () => ready()
    let release: (p: TrayPlan) => void = () => {}
    handlers.queue_tray_plan = () => new Promise<TrayPlan>((r) => (release = r))
    handlers.queue_start_entry = () => ({ view: ready(), problem: null })
    render(<Queue />)
    fireEvent.click(await screen.findByTestId('queue-start-E1'))
    // Answered at once, before the read comes back.
    expect(screen.getByTestId('queue-checking-E1')).toBeTruthy()
    expect((screen.getByTestId('queue-start-E1') as HTMLButtonElement).disabled).toBe(true)
    expect(sent('queue_tray_plan')[0].args).toEqual({ entryId: 'E1', printerId: 'h3c' })
    release(plan())
    await screen.findByTestId('tray-picker')
    expect(sent('queue_start_entry')).toHaveLength(0)
    // Colour 2 has no tray yet: Start is off.
    expect((screen.getByTestId('tray-picker-start') as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByTestId('tray-option-3-3') as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByTestId('tray-option-3-3').textContent).toContain("Material doesn't match: PLA needed, PETG loaded")
    expect(screen.getByTestId('tray-option-3-0').textContent).toContain('Feeds PrintTool 1; this colour was sliced for PrintTool 3')
    fireEvent.click(screen.getByTestId('tray-option-3-2'))
    fireEvent.click(screen.getByTestId('tray-picker-start'))
    await waitFor(() => expect(sent('queue_start_entry')).toHaveLength(1))
    expect(sent('queue_start_entry')[0].args).toEqual({
      entryId: 'E1', printerId: 'h3c', sendAnyway: false, trays: { trays: { '1': 0, '3': 2 }, allowColourMismatch: false },
    })
    await waitFor(() => expect(screen.queryByTestId('tray-picker')).toBeNull())
  })

  it('a different colour is confirmed by name before use-anyway is sent', async () => {
    handlers.queue_view = () => ready()
    handlers.queue_tray_plan = () => plan()
    handlers.queue_start_entry = () => ({ view: ready(), problem: null })
    render(<Queue />)
    fireEvent.click(await screen.findByTestId('queue-start-E1'))
    await screen.findByTestId('tray-picker')
    fireEvent.click(screen.getByTestId('tray-option-1-2')) // red for white
    fireEvent.click(screen.getByTestId('tray-option-3-2'))
    fireEvent.click(screen.getByTestId('tray-picker-start'))
    expect(screen.getByTestId('tray-picker-mismatch').textContent).toContain('Colour 1 needs #FFFFFF, but AMS 1, slot 3 holds #FF0000')
    expect(sent('queue_start_entry')).toHaveLength(0)
    fireEvent.click(screen.getByTestId('tray-picker-use-anyway'))
    await waitFor(() => expect(sent('queue_start_entry')).toHaveLength(1))
    expect(sent('queue_start_entry')[0].args.trays).toEqual({ trays: { '1': 2, '3': 2 }, allowColourMismatch: true })
  })

  it('a refusal stays inside the picker in the hub’s words, and a colour refusal offers use-anyway there', async () => {
    handlers.queue_view = () => ready()
    handlers.queue_tray_plan = () => plan()
    const refusals = [
      { text: 'Filament 3 was sliced as #EE1111 and the tray chosen holds #FF0000. Choose the matching tray, or say to use this colour anyway.', stops: [], canSendAnyway: false, needsTrayConfirmation: false, colourMismatch: true },
      { text: 'PrinterPilot cannot start prints on H3C yet.', stops: [], canSendAnyway: false, needsTrayConfirmation: false, colourMismatch: false },
    ]
    handlers.queue_start_entry = () => ({ view: ready(), problem: refusals.shift() })
    render(<Queue />)
    fireEvent.click(await screen.findByTestId('queue-start-E1'))
    await screen.findByTestId('tray-picker')
    fireEvent.click(screen.getByTestId('tray-option-3-2'))
    fireEvent.click(screen.getByTestId('tray-picker-start'))
    expect((await screen.findByTestId('tray-picker-problem')).textContent).toContain('Filament 3 was sliced as #EE1111')
    fireEvent.click(screen.getByTestId('tray-picker-use-anyway'))
    await waitFor(() => expect(sent('queue_start_entry')).toHaveLength(2))
    expect(sent('queue_start_entry')[1].args.trays.allowColourMismatch).toBe(true)
    await waitFor(() => expect(screen.getByTestId('tray-picker-problem').textContent).toBe('PrinterPilot cannot start prints on H3C yet.'))
    expect(screen.getByTestId('tray-picker')).toBeTruthy()
  })

  it('a file PrinterPilot did not slice shows the hub’s note and no Start', async () => {
    handlers.queue_view = () => ready()
    handlers.queue_tray_plan = () => ({ ...plan(), rows: [], note: 'PrinterPilot did not slice this file for this printer, so it cannot say which tray each colour should come from.' })
    render(<Queue />)
    fireEvent.click(await screen.findByTestId('queue-start-E1'))
    expect((await screen.findByTestId('tray-picker-note')).textContent).toContain('did not slice this file')
    expect(screen.queryByTestId('tray-picker-start')).toBeNull()
  })

  // MUTATION: show the needs_tray_confirmation refusal on the card instead of opening the picker -> red.
  it('no plan: the start is the plain one; a needs-trays refusal opens the picker instead of a dead end', async () => {
    handlers.queue_view = () => ready()
    let reads = 0
    handlers.queue_tray_plan = () => (reads++ === 0 ? null : plan())
    handlers.queue_start_entry = () => ({
      view: ready(),
      problem: { text: 'Confirm which tray each colour prints from.', stops: [], canSendAnyway: false, needsTrayConfirmation: true, colourMismatch: false },
    })
    render(<Queue />)
    fireEvent.click(await screen.findByTestId('queue-start-E1'))
    await waitFor(() => expect(sent('queue_start_entry')).toHaveLength(1))
    expect(sent('queue_start_entry')[0].args).toEqual({ entryId: 'E1', printerId: 'h3c', sendAnyway: false })
    expect('trays' in sent('queue_start_entry')[0].args).toBe(false)
    await screen.findByTestId('tray-picker')
    expect(screen.queryByTestId('queue-start-problem-E1')).toBeNull()
  })
})

// ------------------------------------------------------------------ the printer page

const tool = (i: number, o: Partial<PrintToolRow> = {}): PrintToolRow => ({
  index: i, label: `PrintTool ${i + 1}`, place: i === 0 ? 'In the head' : 'Docked', temps: '— / —', nozzle: '0.4 mm', colourHex: null,
  purpose: null, reported: true, note: null, ...o,
})

describe('nine tools without cramping', () => {
  // MUTATION: render nothing, or drop the grid class -> red.
  it('the PrintTools card draws nine tiles in a grid, with the purpose tool and a missing reading said plainly', () => {
    const tools = Array.from({ length: 9 }, (_, i) => tool(i))
    tools[7] = tool(7, { purpose: 'TPU 2.85 mm', colourHex: '#FF8800', temps: '25° / 0°' })
    tools[8] = tool(8, { reported: false, place: null, note: 'No reading yet' })
    render(<PrintTools tools={tools} />)
    const card = screen.getByTestId('printtools-card')
    expect(card.querySelector('.printtools-grid')?.children.length).toBe(9)
    expect(screen.getByText('TPU 2.85 mm')).toBeTruthy()
    expect(screen.getByText('No reading yet')).toBeTruthy()
    expect(screen.getByText('In the head')).toBeTruthy()
    expect(screen.getAllByText('— / —').length).toBe(8)
    cleanup()
    const { container } = render(<PrintTools tools={[]} />)
    expect(container.textContent).toBe('')
  })

  const sw = (i: number): MaterialSwatch => ({ colour: '#112233', active: false, text: null, low: null, spoken: `PLA slot ${i}` })

  // MUTATION: always (or never) add the grid class -> red.
  it('the materials strip becomes a grid above six swatches and is unchanged at three', async () => {
    handlers.printer_filament = () => null
    render(<Filament printerId="h3c" stateKey="Idle" materials={Array.from({ length: 9 }, (_, i) => sw(i))} />)
    const strip = await screen.findByTestId('materials-strip')
    expect(strip.className).toBe('materials-strip materials-grid')
    expect(strip.children.length).toBe(9)
    cleanup()
    render(<Filament printerId="u1" stateKey="Idle" materials={[sw(0), sw(1), sw(2)]} />)
    expect((await screen.findByTestId('materials-strip')).className).toBe('materials-strip')
  })
})

// ------------------------------------------------------------------ slicing directly

const row = { path: '/Users/alex/Desktop/owl.3mf', name: 'owl.3mf' } as unknown as FileRow
const sliceSetup = (trayMapped: boolean): SliceSetup => ({
  subtitle: 'Sliced on your Mac',
  printers: [{ id: 'h3c', name: 'H3C', kind: 'Bambu Lab H3C' }],
  printerId: 'h3c',
  blocked: null,
  noProfiles: null,
  presetsProblem: null,
  presets: [
    { id: 'machine', title: 'Printer and nozzle', chosen: 'M', countText: '1 available', options: [{ name: 'M', caution: null, unverified: null }] },
    { id: 'process', title: 'Print profile', chosen: 'P', countText: '1 available', options: [{ name: 'P', caution: null, unverified: null }] },
    { id: 'filament', title: 'Filament', chosen: 'F', countText: '1 available', options: [{ name: 'F', caution: null, unverified: null }] },
  ],
  cannotSlice: null,
  trayMapped,
})
const sliceHandlers = (trayMapped: boolean) => {
  handlers.slicing_setup = () => sliceSetup(trayMapped)
  handlers.slicer_my_presets = () => ({ presets: [], problem: null, noneText: null, words: {} })
  handlers.slice_plate_view = () => null
  handlers.slice_ask_words = () => null
  handlers.slicer_orca_status = () => ({ version: null, preview: null, mixing: null })
  handlers.slicing_start = () => ({ jobId: 'j1', view: { kind: 'running', title: 'Slicing', elapsed: '0s', progress: null, message: null, baselineNote: null, closingNote: '' }, sentPlate: 0 })
}

describe('slicing for a printer that slices per tray', () => {
  // MUTATION: send `trays` on every slice, or never -> red (one of the two tests below).
  it('shows Trays, starts on the first loaded tray, and the slice carries trays: [slot]', async () => {
    sliceHandlers(true)
    handlers.printer_trays = () => ({ trays: [tray(16, { addressable: false }), tray(2, { colourHex: '#FF0000' }), tray(5)], problem: null })
    render(<Slice row={row} />)
    await screen.findByTestId('slice-trays')
    await waitFor(() => expect((screen.getByTestId('slice-tray-0-2') as HTMLButtonElement).getAttribute('aria-pressed')).toBe('true'))
    expect((screen.getByTestId('slice-tray-0-16') as HTMLButtonElement).disabled).toBe(true)
    fireEvent.click(screen.getByTestId('slice-tray-0-5'))
    fireEvent.click(screen.getByTestId('slice-button'))
    await waitFor(() => expect(sent('slicing_start')).toHaveLength(1))
    expect(sent('slicing_start')[0].args.trays).toEqual([5])
  })

  it('every other printer: no Trays, no /trays read, and the slice body has no trays key', async () => {
    sliceHandlers(false)
    render(<Slice row={row} />)
    await screen.findByTestId('slice-setup')
    expect(screen.queryByTestId('slice-trays')).toBeNull()
    fireEvent.click(screen.getByTestId('slice-button'))
    await waitFor(() => expect(sent('slicing_start')).toHaveLength(1))
    expect('trays' in sent('slicing_start')[0].args).toBe(false)
    expect(sent('printer_trays')).toHaveLength(0)
  })

  it('trays that cannot be read keep Slice off with one line saying why', async () => {
    sliceHandlers(true)
    handlers.printer_trays = () => ({ trays: [], problem: 'The hub could not read which trays are loaded on this printer, so it cannot slice for them yet.' })
    render(<Slice row={row} />)
    expect((await screen.findByTestId('slice-trays-problem')).textContent).toContain('could not read')
    expect((screen.getByTestId('slice-button') as HTMLButtonElement).disabled).toBe(true)
    fireEvent.click(screen.getByTestId('slice-button'))
    expect(sent('slicing_start')).toHaveLength(0)
  })

  // B6 (review): two presses in the same moment both read `starting` as false before either re-rendered.
  // MUTATION: delete the `sliceLock` ref in Slice.tsx -> two slices start and this goes red.
  it('two presses of Slice in the same moment start ONE slice', async () => {
    sliceHandlers(false)
    render(<Slice row={row} />)
    await screen.findByTestId('slice-setup')
    const button = screen.getByTestId('slice-button') as HTMLButtonElement
    act(() => {
      button.click()
      button.click()
    })
    await waitFor(() => expect(sent('slicing_start')).toHaveLength(1))
    await new Promise((r) => setTimeout(r, 50))
    expect(sent('slicing_start')).toHaveLength(1)
  })
})

describe('nine nozzle rows', () => {
  const view = (n: number): ControlsView => ({
    printerId: 'h3c', expectState: 'idle', offered: true, note: null, canPause: false, canResume: false, canStop: false,
    canEmergencyStop: true, speed: null, flow: null,
    heaters: [
      ...Array.from({ length: n }, (_, i) => ({ label: `Head ${i + 1}`, heater: 'nozzle', tool: n > 1 ? `tool${i}` : null, current: 25, target: 0, max: 350 })),
      { label: 'Bed', heater: 'bed', tool: null, current: 23, target: 0, max: 110 },
    ],
    fans: [], light: null, zOffset: null, canSkipObjects: false,
    motion: { xySteps: [1, 10, 50], xyDefault: 10, zSteps: [0.1, 1, 10], zDefault: 1 },
    extrude: { retracts: [-1, -5], lengthMin: 1, lengthMax: 50, lengthDefault: 10, speeds: [1, 3, 5, 10], speedDefault: 5 },
    calibrations: [], idleOnlyNote: null,
  } as unknown as ControlsView)

  // MUTATION: always (or never) use the grid -> red.
  it('lay out as a grid above three nozzles and as before at one', async () => {
    handlers.panel_get = () => ({ ok: false, found: false, status: 404, body: null, message: null })
    handlers.printer_controls = () => view(9)
    render(<LiveControls printerId="h3c" />)
    expect((await screen.findByTestId('heaters')).className).toBe('lines heaters-grid')
    expect(screen.getByText('Head 9')).toBeTruthy()
    cleanup()
    handlers.printer_controls = () => view(1)
    render(<LiveControls printerId="u1" />)
    expect((await screen.findByTestId('heaters')).className).toBe('lines')
  })
})

describe('a refused Start on the queue screen (found by the Mac UX sweep, 2026-11-17)', () => {
  // MUTATION: draw only the hub's `ready` list -> red: the refused job is no longer "ready", so its card, the hub's stops
  // and Send anyway vanished the moment the refusal arrived.
  it("keeps the refused job's card with the hub's stops and Send anyway, though the hub no longer offers it as ready", async () => {
    const entry = { id: 'E1', name: 'Owl' } as any
    const stuck: QueueView = { ...ready(), ready: [], entries: [entry] }
    let now: QueueView = { ...ready(), entries: [entry] }
    handlers.queue_view = () => now
    handlers.queue_tray_plan = () => null
    handlers.queue_start_entry = (a: any) =>
      a.sendAnyway
        ? { view: (now = { ...stuck, entries: [] }), problem: null }
        : { view: (now = stuck), problem: { text: 'Not started.', stops: [{ sentence: 'This file was prepared for another printer.', fix: 'Slice it again.' }], canSendAnyway: true, needsTrayConfirmation: false } }
    render(<Queue />)
    fireEvent.click(await screen.findByTestId('queue-start-E1'))
    await screen.findByTestId('queue-stops-E1')
    expect(screen.getByText('This file was prepared for another printer.')).toBeTruthy()
    fireEvent.click(screen.getByTestId('queue-send-anyway-E1'))
    await waitFor(() => expect(sent('queue_start_entry').slice(-1)[0]?.args.sendAnyway).toBe(true))
    await waitFor(() => expect(screen.queryByTestId('queue-ready-E1')).toBeNull())
  })
})
