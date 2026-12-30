// PAINT ON THE MODEL (slice C3; the phone's `SlicePaintView`). Rust shapes every word, holds every stroke and turns a picked scene
// point into plate millimetres (`slice_paint.rs`, pinned there and end to end in `slice_paint/end_to_end.rs`). These tests pin what
// the screen DRAWS from that and which commands a click or a drag sends, in which order, with which points.
// jsdom has no WebGL, so the 3D stage is a fake that reports whatever point the test says was under the pointer and remembers what
// it was told to paint. THE REAL PICKING AND THE SKIN CAN ONLY BE SEEN IN THE APP.
//
// MUTATION lines are written above the test they cover.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  hits: [] as ({ point: [number, number, number]; normal: [number, number, number] } | null)[],
  painted: [] as unknown[][],
  brushModes: [] as boolean[],
  modelSet: 0,
}))
vi.mock('../scene3d', () => ({
  Stage3D: class {
    setPlate() {}
    setCamera() {}
    setModel() {
      h.modelSet++
    }
    setMarks() {}
    setPaint(d: unknown[]) {
      h.painted.push(d)
    }
    setBrushMode(on: boolean) {
      h.brushModes.push(on)
    }
    pickAt() {
      return h.hits.length ? h.hits.shift()! : null
    }
    resetView() {}
    dispose() {}
  },
}))

// jsdom has no PointerEvent: this one carries what the screen reads.
class FakePointerEvent extends MouseEvent {
  pointerType: string
  pointerId: number
  constructor(type: string, init: any = {}) {
    super(type, { bubbles: true, cancelable: true, ...init })
    this.pointerType = init.pointerType ?? 'mouse'
    this.pointerId = init.pointerId ?? 1
  }
}
;(window as any).PointerEvent = FakePointerEvent

const calls: { cmd: string; args: any }[] = []
let handlers: Record<string, (args: any) => unknown> = {}
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args?: any) => {
    calls.push({ cmd, args })
    const fn = handlers[cmd]
    if (!fn) throw new Error(`unexpected command ${cmd}`)
    return fn(args)
  },
}))

import Slice from '../Slice'
import SliceObjects from '../SliceObjects'
import SlicePaint from '../SlicePaint'
import type { FileRow, PaintRow, PaintView, PlateView, SliceObjectsView, SliceSetup } from '../api'

const lastOf = <T,>(a: T[]): T => a[a.length - 1]
const sent = (cmd: string) => calls.filter((c) => c.cmd === cmd)
const MODEL = '/Users/alex/Desktop/Dragon.stl'
const target = { printerId: 'acme-a1', machine: 'M', process: 'P', filament: 'F' }
const holder = [-5, -1.5, 7]
const viewerModel = () => ({
  heading: 'Dragon', parts: [], leftOut: null, extent: null, sizeText: null, simplified: null, coloursNeeded: 1, printers: [], colours: { defaults: [] }, problem: null,
  stage: { printerId: null, plate: null, bedNote: null, fitSentence: null, colourSentence: null, placement: { holder, turn: 0.5 }, camera: { sceneRadius: 50 } },
})

const row0: PaintRow = { title: 'Paint on the model', subtitle: 'Say where support and the seam go, which filament prints which part, and where the skin is fuzzy, as in OrcaSlicer.', pill: null }
const view = (over: Partial<PaintView> = {}): PaintView => ({
  title: 'Paint',
  kinds: [{ id: 'supports', title: 'Supports' }, { id: 'seam', title: 'Seam' }, { id: 'colour', title: 'Colour' }, { id: 'fuzzy_skin', title: 'Fuzzy skin' }],
  kind: 'supports',
  modes: [{ id: 'enforce', title: 'Support here' }, { id: 'block', title: 'No support' }, { id: 'erase', title: 'Erase' }],
  mode: 'enforce',
  radiusMm: 3,
  radiusMin: 0.5,
  radiusMax: 20,
  brushLabel: 'Brush',
  brushText: '6 mm',
  filaments: [],
  legend: [{ colour: '#29bd54', words: 'Green: support here' }, { colour: '#e63840', words: 'Red: never support here' }],
  note: 'Support painting works with support switched on. If support is off, painting green switches it on for the places you painted only.',
  gesture: 'Drag to paint. Right-drag, or switch on Turn the model, to turn it; scroll to zoom.',
  footnote: 'Nothing is sliced until you tap Slice. The hub paints a copy of your file; your file is not changed.',
  undo: 'Undo',
  clear: 'Clear',
  turnLabel: 'Turn the model instead of painting',
  no3d: 'No 3D here.',
  readingModel: 'Your Mac is reading the model…',
  countText: '0 support strokes',
  canUndo: false,
  canClear: false,
  problem: null,
  dabs: [],
  cutNote: null,
  row: row0,
  ...over,
})

const WRITES = ['slicing_start', 'slicing_start_changed', 'slice_ask', 'slice_ask_apply']

beforeEach(() => {
  calls.length = 0
  h.hits = []
  h.painted = []
  h.brushModes = []
  h.modelSet = 0
  handlers = { viewer_model: viewerModel, slice_paint_open: () => view(), slice_paint_touch: () => view(), slice_paint_brush: () => view() }
})
afterEach(() => {
  for (const c of WRITES) expect(sent(c), `${c} must never run from the Paint screen`).toEqual([])
  cleanup()
})

const hostOf = (c: HTMLElement) => c.querySelector('.viewer-host') as HTMLElement
let rerenderPaint: (t: typeof target) => void = () => undefined
async function openPaint(onRow: (r: PaintRow) => void = () => undefined) {
  const r = render(<SlicePaint modelPath={MODEL} plate={null} target={target} onRow={onRow} onClose={() => undefined} />)
  await screen.findByTestId('sp-controls')
  await waitFor(() => expect(h.modelSet).toBeGreaterThan(0))
  rerenderPaint = (t) => r.rerender(<SlicePaint modelPath={MODEL} plate={null} target={t} onRow={(x) => onRow(x)} onClose={() => undefined} />)
  return r.container
}
const pt = (x: number, y: number, z: number): { point: [number, number, number]; normal: [number, number, number] } => ({ point: [x, y, z], normal: [0, 1, 0] })

describe('the Paint screen', () => {
  // MUTATION: ask the hub again on every render, or slice from here.
  it('opens with ONE read, naming the model, the slice\'s presets and where the 3D view put the model, and draws Rust\'s words', async () => {
    await openPaint()
    // The slice screen builds a fresh `target` and `onRow` on every render; that must not read the hub again.
    for (let i = 0; i < 3; i++) {
      rerenderPaint({ ...target })
    }
    await waitFor(() => expect(h.modelSet).toBeGreaterThan(0))
    expect(sent('slice_paint_open')).toHaveLength(1)
    expect(sent('slice_paint_open')[0].args).toEqual({
      printerId: 'acme-a1', machine: 'M', process: 'P', filament: 'F', modelPath: MODEL, plate: null, place: { holder, turn: 0.5 },
    })
    expect(sent('viewer_model')).toHaveLength(1)
    expect(sent('viewer_model')[0].args.target).toEqual({ path: MODEL, adaptJob: null, name: 'Dragon.stl' })
    expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(
      expect.arrayContaining(['Supports', 'Seam', 'Colour', 'Fuzzy skin', 'Support here', 'No support', 'Erase', 'Undo', 'Clear']),
    )
    expect(screen.getByTestId('sp-note').textContent).toMatch(/^Support painting works with support switched on\./)
    expect(screen.getByTestId('sp-gesture').textContent).toBe(view().gesture)
    expect(screen.getByTestId('sp-footnote').textContent).toBe(view().footnote)
    expect(screen.getByTestId('sp-legend').textContent).toContain('Green: support here')
    expect(screen.getByTestId('sp-brush-text').textContent).toBe('6 mm')
    expect(screen.getByTestId('sp-count').textContent).toBe('0 support strokes')
    expect((screen.getByTestId('sp-undo') as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByTestId('sp-clear') as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByTestId('sp-kind-supports').getAttribute('aria-pressed')).toBe('true')
    expect(sent('slice_paint_touch')).toEqual([])
  })

  // MUTATION: send the click to the hub itself, or name the wrong field in the change.
  it('sends the brush choices as Rust\'s own ids, and shows what it answers', async () => {
    handlers.slice_paint_brush = (a) =>
      view(
        a.change.kind === 'colour'
          ? {
              kind: 'colour',
              modes: [{ id: 'enforce', title: 'Paint' }, { id: 'erase', title: 'Erase' }],
              filaments: [
                { number: 1, label: '1 white', words: 'Filament 1: white', colour: '#ffffff', chosen: true },
                { number: 2, label: '2 blue', words: 'Filament 2: blue', colour: '#1e88e5', chosen: false },
              ],
            }
          : { radiusMm: a.change.radiusMm ?? 3, brushText: `${(a.change.radiusMm ?? 3) * 2} mm` },
      )
    await openPaint()
    fireEvent.click(screen.getByTestId('sp-kind-colour'))
    await screen.findByTestId('sp-filaments')
    expect(sent('slice_paint_brush')[0].args).toEqual({ change: { kind: 'colour' }, place: { holder, turn: 0.5 } })
    expect(screen.getByTestId('sp-filament-2').getAttribute('aria-label')).toBe('Filament 2: blue')
    fireEvent.click(screen.getByTestId('sp-filament-2'))
    await waitFor(() => expect(sent('slice_paint_brush')).toHaveLength(2))
    expect(sent('slice_paint_brush')[1].args.change).toEqual({ filament: 2 })
    fireEvent.click(screen.getByTestId('sp-mode-erase'))
    await waitFor(() => expect(sent('slice_paint_brush')).toHaveLength(3))
    expect(sent('slice_paint_brush')[2].args.change).toEqual({ mode: 'erase' })
    fireEvent.change(screen.getByTestId('sp-brush-size'), { target: { value: '7.5' } })
    await waitFor(() => expect(sent('slice_paint_brush')).toHaveLength(4))
    expect(sent('slice_paint_brush')[3].args.change).toEqual({ radiusMm: 7.5 })
    await waitFor(() => expect(screen.getByTestId('sp-brush-text').textContent).toBe('15 mm'))
  })

  // MUTATION: send the points at the wrong phase, send them out of order, or send a point when nothing was under the pointer.
  it('a drag over the model sends began, then the moves, then ended, with the scene points the 3D view found, in order', async () => {
    const c = await openPaint()
    h.hits.push(pt(1, 2, 3), pt(2, 2, 3), null, pt(3, 2, 3))
    fireEvent.pointerDown(hostOf(c), { button: 0, clientX: 10, clientY: 10 })
    fireEvent.pointerMove(hostOf(c), { clientX: 12, clientY: 10 })
    fireEvent.pointerMove(hostOf(c), { clientX: 14, clientY: 10 }) // off the model: nothing is sent for it
    fireEvent.pointerMove(hostOf(c), { clientX: 16, clientY: 10 })
    fireEvent.pointerUp(window)
    await waitFor(() => expect(sent('slice_paint_touch').some((t) => t.args.phase === 'ended')).toBe(true))
    const t = sent('slice_paint_touch').map((x) => x.args)
    expect(t[0]).toEqual({ phase: 'began', points: [[1, 2, 3]], place: { holder, turn: 0.5 } })
    expect(t[t.length - 1]).toEqual({ phase: 'ended', points: [], place: { holder, turn: 0.5 } })
    const moved = t.filter((x) => x.phase === 'moved').flatMap((x) => x.points)
    expect(moved).toEqual([[2, 2, 3], [3, 2, 3]])
    expect(t.map((x) => x.phase)[0]).toBe('began')
    // Moving with no button down paints nothing.
    h.hits.push(pt(9, 9, 9))
    const n = sent('slice_paint_touch').length
    fireEvent.pointerMove(hostOf(c), { clientX: 1, clientY: 1 })
    expect(sent('slice_paint_touch')).toHaveLength(n)
  })

  // MUTATION: paint on any button, or when the pointer is not over the model.
  it('only the left button over the model paints: the right button turns the model, and a press off the model starts nothing', async () => {
    const c = await openPaint()
    h.hits.push(pt(1, 1, 1))
    fireEvent.pointerDown(hostOf(c), { button: 2, clientX: 10, clientY: 10 })
    fireEvent.pointerUp(window)
    expect(sent('slice_paint_touch')).toEqual([])
    h.hits.length = 0
    fireEvent.pointerDown(hostOf(c), { button: 0, clientX: 10, clientY: 10 }) // nothing under the pointer
    fireEvent.pointerUp(window)
    expect(sent('slice_paint_touch')).toEqual([])
  })

  // MUTATION: paint only for the mouse (ignore pointerType), or let a second finger keep painting.
  it('one finger paints, a pen paints like the left button, and a second finger ends the stroke instead of painting', async () => {
    const c = await openPaint()
    const phases = () => sent('slice_paint_touch').map((t) => t.args.phase)
    h.hits.push(pt(1, 1, 1), pt(2, 1, 1))
    fireEvent.pointerDown(hostOf(c), { pointerType: 'touch', pointerId: 7, button: 0, clientX: 10, clientY: 10 })
    fireEvent.pointerMove(hostOf(c), { pointerType: 'touch', pointerId: 7, clientX: 12, clientY: 10 })
    fireEvent.pointerUp(window, { pointerType: 'touch', pointerId: 7 })
    await waitFor(() => expect(phases()).toEqual(['began', 'moved', 'ended']))
    expect(sent('slice_paint_touch')[0].args.points).toEqual([[1, 1, 1]])
    // A pen.
    h.hits.push(pt(3, 1, 1))
    fireEvent.pointerDown(hostOf(c), { pointerType: 'pen', pointerId: 8, button: 0, clientX: 10, clientY: 10 })
    fireEvent.pointerUp(window, { pointerType: 'pen', pointerId: 8 })
    await waitFor(() => expect(phases()).toHaveLength(5))
    expect(phases().slice(3)).toEqual(['began', 'ended'])
    // Two fingers: the first paints, the second ends that stroke and starts none; moves of either then paint nothing.
    h.hits.push(pt(4, 1, 1), pt(9, 9, 9), pt(9, 9, 9))
    fireEvent.pointerDown(hostOf(c), { pointerType: 'touch', pointerId: 1, button: 0, clientX: 10, clientY: 10 })
    fireEvent.pointerDown(hostOf(c), { pointerType: 'touch', pointerId: 2, button: 0, clientX: 50, clientY: 50 })
    fireEvent.pointerMove(hostOf(c), { pointerType: 'touch', pointerId: 1, clientX: 12, clientY: 10 })
    fireEvent.pointerMove(hostOf(c), { pointerType: 'touch', pointerId: 2, clientX: 52, clientY: 50 })
    fireEvent.pointerUp(window, { pointerType: 'touch', pointerId: 1 })
    fireEvent.pointerUp(window, { pointerType: 'touch', pointerId: 2 })
    await waitFor(() => expect(phases()).toHaveLength(7))
    expect(phases().slice(5)).toEqual(['began', 'ended'])
    expect(JSON.stringify(sent('slice_paint_touch').map((t) => t.args.points))).not.toContain('9,9,9')
  })

  // MUTATION: leave the left button painting while the switch is on, or never tell the 3D view which it is.
  it('the Turn switch gives the left button back to turning the model', async () => {
    const c = await openPaint()
    await waitFor(() => expect(h.brushModes).toEqual([true]))
    fireEvent.click(screen.getByTestId('sp-turn'))
    await waitFor(() => expect(lastOf(h.brushModes)).toBe(false))
    h.hits.push(pt(1, 1, 1))
    fireEvent.pointerDown(hostOf(c), { button: 0, clientX: 10, clientY: 10 })
    fireEvent.pointerUp(window)
    expect(sent('slice_paint_touch')).toEqual([])
    fireEvent.click(screen.getByTestId('sp-turn'))
    await waitFor(() => expect(lastOf(h.brushModes)).toBe(true))
  })

  // MUTATION: draw the paint from the screen's own state, or leave Undo and Clear enabled when there is nothing.
  it('paints the skin Rust describes, tells the slice screen\'s pill, and Undo and Clear follow Rust', async () => {
    const dabs: PaintView['dabs'] = [[1, 2, 3, 3, 0x29bd54, 1]]
    handlers.slice_paint_touch = () => view({ dabs, canUndo: true, canClear: true, countText: '1 support stroke', row: { ...row0, subtitle: 'Painted: 1 support stroke', pill: 'Painted' } })
    handlers.slice_paint_undo = () => view()
    handlers.slice_paint_clear = () => view()
    const rows: PaintRow[] = []
    const c = await openPaint((r) => rows.push(r))
    h.hits.push(pt(1, 2, 3))
    fireEvent.pointerDown(hostOf(c), { button: 0, clientX: 10, clientY: 10 })
    fireEvent.pointerUp(window)
    await waitFor(() => expect(screen.getByTestId('sp-count').textContent).toBe('1 support stroke'))
    expect(lastOf(h.painted)).toEqual(dabs)
    expect(lastOf(rows)?.pill).toBe('Painted')
    expect((screen.getByTestId('sp-undo') as HTMLButtonElement).disabled).toBe(false)
    fireEvent.click(screen.getByTestId('sp-undo'))
    await waitFor(() => expect(sent('slice_paint_undo')).toHaveLength(1))
    expect(sent('slice_paint_undo')[0].args).toEqual({ place: { holder, turn: 0.5 } })
    await waitFor(() => expect(screen.getByTestId('sp-count').textContent).toBe('0 support strokes'))
    expect(lastOf(h.painted)).toEqual([])
    handlers.slice_paint_touch = () => view({ canUndo: true, canClear: true })
    h.hits.push(pt(1, 2, 3))
    fireEvent.pointerDown(hostOf(c), { button: 0, clientX: 10, clientY: 10 })
    fireEvent.pointerUp(window)
    await waitFor(() => expect((screen.getByTestId('sp-clear') as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(screen.getByTestId('sp-clear'))
    await waitFor(() => expect(sent('slice_paint_clear')).toHaveLength(1))
  })

  // MUTATION: swallow the hub's refusal, or write a sentence of our own.
  it('says in words why it cannot open, and a hub that cannot paint offers no controls', async () => {
    handlers.slice_paint_open = () => {
      throw 'This hub did not say that it can paint, so painting is not offered. Update the PrinterPilot hub on your Mac.'
    }
    render(<SlicePaint modelPath={MODEL} plate={null} target={target} onRow={() => undefined} onClose={() => undefined} />)
    const p = await screen.findByTestId('sp-problem')
    expect(p.textContent).toMatch(/^This hub did not say that it can paint/)
    expect(screen.queryByTestId('sp-controls')).toBeNull()
  })

  it('shows a model the hub could not read in Rust\'s words and paints nothing', async () => {
    handlers.viewer_model = () => ({ ...viewerModel(), problem: 'The hub could not read this model.' })
    render(<SlicePaint modelPath={MODEL} plate={null} target={target} onRow={() => undefined} onClose={() => undefined} />)
    expect((await screen.findByTestId('sp-problem')).textContent).toBe('The hub could not read this model.')
    expect(sent('slice_paint_open')).toEqual([])
  })

  it('shows the painting being too big, and the cut picture, in the words Rust gave', async () => {
    handlers.slice_paint_open = () => view({ problem: 'The painting has more than 20,000 points, which is more than one slice can take. Paint with a bigger brush, or in fewer strokes.', cutNote: 'The picture shows the newest paint only. All of it is still sent.' })
    await openPaint()
    expect(screen.getByTestId('sp-note-problem').textContent).toMatch(/^The painting has more than 20,000 points/)
    expect(screen.getByTestId('sp-cut').textContent).toMatch(/still sent\.$/)
  })
})

describe('the Objects screen entry', () => {
  const list = (paint: PaintRow | null): SliceObjectsView => ({
    title: 'Objects', objects: [], empty: 'The hub found no objects in this file.', footnote: 'x',
    row: { title: 'Objects', subtitle: 's', pill: null }, paint,
  })

  // MUTATION: show the entry on a hub that did not say it can paint, or drop the pill.
  it('is offered only when Rust sends it, and opens the Paint screen', async () => {
    handlers.slice_objects_open = () => list(null)
    const open = vi.fn()
    const r = render(<SliceObjects modelPath={MODEL} plate={null} target={target} onRow={() => undefined} onPaint={open} onClose={() => undefined} />)
    await screen.findByTestId('so-empty')
    expect(screen.queryByTestId('so-paint')).toBeNull()
    r.unmount()
    handlers.slice_objects_open = () => list({ ...row0, subtitle: 'Painted: 2 seam strokes', pill: 'Painted' })
    render(<SliceObjects modelPath={MODEL} plate={null} target={target} onRow={() => undefined} onPaint={open} onClose={() => undefined} />)
    const b = await screen.findByTestId('so-paint')
    expect(b.textContent).toContain('Paint on the model')
    expect(screen.getByTestId('so-paint-subtitle').textContent).toBe('Painted: 2 seam strokes')
    expect(b.textContent).toContain('Painted')
    fireEvent.click(b)
    expect(open).toHaveBeenCalledTimes(1)
  })
})

describe('on the slice screen', () => {
  const setup: SliceSetup = {
    subtitle: 'Sliced on your Mac with OrcaSlicer',
    printers: [{ id: 'acme-a1', name: 'Acme A1', kind: 'Acme A1' }],
    printerId: 'acme-a1', blocked: null, noProfiles: null, presetsProblem: null,
    presets: [
      { id: 'machine', title: 'Printer and nozzle', chosen: 'M', countText: '1 available', options: [{ name: 'M', caution: null, unverified: null }] },
      { id: 'process', title: 'Print profile', chosen: 'P', countText: '1 available', options: [{ name: 'P', caution: null, unverified: null }] },
      { id: 'filament', title: 'Filament', chosen: 'F', countText: '1 available', options: [{ name: 'F', caution: null, unverified: null }] },
    ],
    cannotSlice: null,
  } as SliceSetup
  const file = { path: MODEL, name: 'Dragon.stl' } as unknown as FileRow
  const input = { options: { plate: 0, arrange: true, orient: false, rotateZ: 0, rotateX: 0, rotateY: 0, scalePercent: 100, copies: 1 }, knownCount: null }

  beforeEach(() => {
    Object.assign(handlers, {
      slicing_setup: () => setup,
      slicer_my_presets: () => ({ presets: [], problem: null, noneText: '' }),
      slice_plate_view: () => ({ title: 'Plate', summary: 'As in the file', hintClosed: '', hintOpen: '', picker: null, toggles: [], steppers: [], copiesNote: null, reset: null, input }) as unknown as PlateView,
      slice_ask_words: () => {
        throw 'no'
      },
      slice_objects_row: () => ({ title: 'Objects', subtitle: 'x', pill: null }),
      slice_objects_open: () => ({
        title: 'Objects', objects: [], empty: 'none', footnote: 'x', row: { title: 'Objects', subtitle: 'x', pill: null }, paint: row0,
      }),
      slice_paint_row: () => ({ ...row0, pill: 'Painted' }),
    })
  })

  // MUTATION: never ask Rust for the pill, or show it from the screen's own state.
  it('shows the Painted pill Rust gave, asked of Rust for this file', async () => {
    render(<Slice row={file} />)
    expect((await screen.findByTestId('slice-paint-pill')).textContent).toBe('Painted')
    expect(sent('slice_paint_row')[0].args.modelPath).toBe(MODEL)
  })

  // MUTATION: open Paint without the Objects screen, or lose the way back.
  it('goes Objects, then Paint, then Done back to the Objects screen, with no slice on the way', async () => {
    render(<Slice row={file} />)
    fireEvent.click(await screen.findByTestId('slice-objects-row'))
    fireEvent.click(await screen.findByTestId('so-paint'))
    await screen.findByTestId('slice-paint')
    await screen.findByTestId('sp-controls')
    expect(sent('slice_paint_open')[0].args).toMatchObject({ printerId: 'acme-a1', machine: 'M', process: 'P', filament: 'F', modelPath: MODEL })
    fireEvent.click(screen.getByTestId('sp-done'))
    await screen.findByTestId('so-paint')
  })
})
