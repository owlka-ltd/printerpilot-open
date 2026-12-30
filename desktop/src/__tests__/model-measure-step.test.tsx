// MEASURE ON A MODEL and MAKE A STEP FILE PRINTABLE (gap 13e), with a fake hub. Every conversion, number and sentence is Rust's
// (`modelpick.rs`, pinned there and end to end in `modelpick/end_to_end.rs`); these pin what the screen does with them: which
// clicks ask the hub, how many times, and what is drawn from the answer. jsdom has no WebGL, so the 3D stage is a fake that
// reports whatever point the test says was under the click.
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  hit: [] as { point: [number, number, number]; normal: [number, number, number] }[],
  marks: [] as [number, number, number][][],
  made: 0,
  modelSet: 0,
}))
vi.mock('../scene3d', () => ({
  Stage3D: class {
    constructor() {
      h.made++
    }
    setPlate() {}
    setCamera() {}
    setModel() {
      h.modelSet++
    }
    setMarks(p: [number, number, number][]) {
      h.marks.push(p)
    }
    pickAt() {
      return h.hit.shift() ?? null
    }
    resetView() {}
    dispose() {}
  },
}))

type Call = { cmd: string; args: any }
let calls: Call[] = []
let handlers: Record<string, (args: any) => unknown> = {}
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args?: unknown) => {
    calls.push({ cmd, args })
    const fn = handlers[cmd]
    if (!fn) {
      if (cmd === 'picture') return { dataUrl: null, source: null, reason: 'none' }
      throw new Error(`unexpected command ${cmd}`)
    }
    return fn(args)
  },
}))

import Models from '../Models'
import type { MeasureView, MeshDone, ModelChoice, ModelLibrary, PickWords } from '../api'

const words: PickWords = {
  measureHelp: 'Click two points on the model to measure between them.',
  measureFirst: 'Now click the second point.',
  measureStart: 'Click the first point on the model.',
  snapLabel: 'Snap to the nearest corner',
  measuring: 'Measuring…',
  no3d: 'No 3D here.',
  readingModel: 'Your Mac is reading the model…',
  measureButton: 'Measure',
  stepSection: 'STEP files',
  stepWords: 'A STEP file is a CAD drawing, not a printable model. Make printable turns it into an STL saved beside it in your Library; the STEP file is not changed.',
  stepButton: 'Make printable',
  stepWorking: 'Your Mac is turning it into a model you can print.',
}
const cube: ModelChoice = { id: 'm-cube', name: 'Cube', format: 'STL', detail: 'STL file', problem: null, path: '/lib/Cube.stl' }
const step: ModelChoice = { id: 'm-step', name: 'Bracket.step', format: 'STEP', detail: 'STEP file, 3 MB.', problem: null, path: '/lib/Bracket.step' }
const lib = (over: Partial<ModelLibrary> = {}): ModelLibrary => ({ countText: '1 model you can look inside', models: [cube], stepFiles: [step], designs: [], othersNote: null, unreadableNote: null, empty: null, ...over })
const saved: MeshDone = {
  title: 'Saved as a new model', text: 'Saved as “Bracket” in your Library. Your original, “Bracket.step”, is untouched.', hubSummary: 'I turned Bracket into a model you can print.',
  notes: [], meshNote: null, measured: [], saved: { id: 'm-stl', name: 'Bracket', format: 'STL', detail: 'STL file', problem: null, path: '/lib/Bracket.stl' },
}
const holder = [-5, -1.5, 7]
const viewerModel = () => ({
  heading: 'Cube', parts: [], leftOut: null, extent: null, sizeText: null, simplified: null, coloursNeeded: 1, printers: [], colours: { defaults: [] }, problem: null,
  stage: { printerId: null, plate: null, bedNote: null, fitSentence: null, colourSentence: null, placement: { holder, turn: 0 }, camera: { sceneRadius: 50 } },
})
const measured = (over: Partial<MeasureView> = {}): MeasureView => ({ distance: '37.4 mm', axes: 'x +10.0 · y −2.0 · z +30.0 mm', snappedNote: null, ...over })
const count = (cmd: string) => calls.filter((c) => c.cmd === cmd)

beforeEach(() => {
  calls = []
  h.hit = []
  h.marks = []
  h.made = 0
  h.modelSet = 0
  handlers = { modelpick_words: () => words, modelwork_library: () => lib(), lists_view: () => ({ lists: [] }), viewer_model: viewerModel }
})
afterEach(cleanup)

const hostOf = (c: HTMLElement) => c.querySelector('.viewer-host') as HTMLElement
/** One click on the model at the point the fake stage will report. */
function clickAt(c: HTMLElement, p: [number, number, number]) {
  h.hit.push({ point: p, normal: [0, 1, 0] })
  fireEvent.mouseDown(hostOf(c), { clientX: 10, clientY: 10 })
  fireEvent.click(hostOf(c), { clientX: 10, clientY: 10 })
}
async function openMeasure() {
  const r = render(<Models initialModel={cube} />)
  fireEvent.click(await screen.findByTestId('model-measure-open'))
  await screen.findByTestId('measure-panel')
  await waitFor(() => expect(h.modelSet).toBeGreaterThan(0))
  return r.container
}

describe('Make printable (a STEP file in the Library)', () => {
  // MUTATION: drop the stepFiles list from Models.tsx -> no row, fails. Offer the button on a model row too -> the count below fails.
  it('offers it on a STEP file, says what it does in the words Rust gave, and on nothing else', async () => {
    render(<Models />)
    expect(await screen.findByTestId('step-m-step')).toBeTruthy()
    expect(screen.getByText(words.stepWords)).toBeTruthy()
    expect(screen.getAllByRole('button', { name: 'Make printable' })).toHaveLength(1)
    expect(count('modelwork_from_step')).toHaveLength(0) // seeing the row asks nothing
    expect(count('modelwork_inspect')).toHaveLength(0)
  })

  // MUTATION: a Library of only a STEP file hides the screen (revert the `|| lib.stepFiles.length > 0`) -> fails.
  it('shows a Library that holds only a STEP file', async () => {
    handlers.modelwork_library = () => lib({ models: [], stepFiles: [step], countText: 'No models to look inside' })
    render(<Models />)
    expect(await screen.findByTestId('step-make-m-step')).toBeTruthy()
  })

  // MUTATION: remove the `importingNow` guard -> two requests, fails. Send the model name as `modelId` -> the args check fails.
  it('sends exactly one request however fast it is clicked, then shows the new model and keeps the STEP file listed', async () => {
    let release: (v: unknown) => void = () => {}
    handlers.modelwork_from_step = () => new Promise((r) => (release = r))
    render(<Models />)
    const button = await screen.findByTestId('step-make-m-step')
    fireEvent.click(button)
    fireEvent.click(button)
    fireEvent.click(button)
    expect(await screen.findByTestId('step-working')).toBeTruthy()
    expect(count('modelwork_from_step')).toHaveLength(1)
    // the Library as the hub holds it once the STL is saved: the new model beside the STEP file
    handlers.modelwork_library = () => lib({ models: [cube, saved.saved], countText: '2 models you can look inside' })
    await act(async () => release(saved))
    expect((await screen.findByTestId('mesh-done')).textContent).toContain('Saved as “Bracket” in your Library. Your original, “Bracket.step”, is untouched.')
    expect(count('modelwork_from_step')).toHaveLength(1)
    expect(count('modelwork_from_step')[0].args).toEqual({ modelId: 'm-step', modelName: 'Bracket.step' })
    // the new model is the one on screen, and the STEP file is still there, still offered
    await waitFor(() => expect(screen.getByTestId('model-m-stl').getAttribute('aria-pressed')).toBe('true'))
    expect(screen.getByTestId('step-m-step')).toBeTruthy()
    expect(screen.getByTestId('step-make-m-step')).toBeTruthy()
    // nothing but the conversion was written: no edit, no cut, no fuse, nothing for a printer
    const writes = calls.map((c) => c.cmd).filter((c) => /edit|make|fuse|start|queue|printer/.test(c) && c !== 'modelwork_from_step')
    expect(writes).toEqual([])
    expect(count('modelwork_inspect')).toHaveLength(0) // showing it is not reading it
  })

  // MUTATION: put back `if (ask.current === mine)` before setImporting(null) in makePrintable's finally -> the spinner stays
  // and every button stays disabled, fails.
  it('clears its spinner when the call ends even if another model was opened meanwhile (a click on a print render)', async () => {
    let release: (v: unknown) => void = () => {}
    handlers.modelwork_from_step = () => new Promise((r) => (release = r))
    handlers.modelwork_inspect = () => Promise.reject('The hub could not read it.') // the opened model's own read ends at once
    const r = render(<Models />)
    fireEvent.click(await screen.findByTestId('step-make-m-step'))
    expect(await screen.findByTestId('step-working')).toBeTruthy()
    // A click on a running print's render elsewhere opens a model here while the conversion is still running.
    r.rerender(<Models openRequested={cube} onOpenConsumed={() => {}} />)
    await waitFor(() => expect(count('modelwork_inspect')).toHaveLength(1))
    await act(async () => release(saved))
    await waitFor(() => expect(screen.queryByTestId('step-working')).toBeNull())
    expect((screen.getByTestId('step-make-m-step') as HTMLButtonElement).disabled).toBe(false)
  })

  // The same rule for the other one-at-a-time calls. MUTATION: put back `ask.current === mine &&` before setChecking(false)
  // in checkLoose's finally -> the check button stays disabled for good, fails.
  it('a loose-parts check also clears its busy flag when another model was opened meanwhile', async () => {
    const inspection = { title: 'Cube', subtitle: null, frameNote: '', tiles: [], colours: [], parts: [], warnings: [], notes: [], slicerNote: null, edit: null, cannotEdit: null }
    handlers.modelwork_inspect = () => inspection
    let release: (v: unknown) => void = () => {}
    handlers.fuse_inspect = () => new Promise((r) => (release = r))
    const r = render(<Models />)
    fireEvent.click(await screen.findByTestId('model-m-cube'))
    fireEvent.click(await screen.findByTestId('fuse-check-button'))
    await waitFor(() => expect(count('fuse_inspect')).toHaveLength(1))
    r.rerender(<Models openRequested={cube} onOpenConsumed={() => {}} />)
    await waitFor(() => expect(count('modelwork_inspect')).toHaveLength(2))
    await act(async () => release({ needed: false }))
    await waitFor(() => expect((screen.getByTestId('fuse-check-button') as HTMLButtonElement).disabled).toBe(false))
  })

  // MUTATION: swallow the error in makePrintable's catch -> nothing is shown, fails.
  it("shows the hub's refusal whole, saves nothing, and lets him try again", async () => {
    handlers.modelwork_from_step = () => {
      throw 'Making a STEP file printable needs a part of the design engine that is not set up on your Mac. There is nothing to do in the app.'
    }
    render(<Models />)
    fireEvent.click(await screen.findByTestId('step-make-m-step'))
    expect((await screen.findByTestId('step-error')).textContent).toContain('not set up on your Mac. There is nothing to do in the app.')
    expect(screen.queryByTestId('mesh-done')).toBeNull()
    expect((screen.getByTestId('step-make-m-step') as HTMLButtonElement).disabled).toBe(false)
    expect(count('modelwork_from_step')).toHaveLength(1)
  })
})

describe('Measure', () => {
  // MUTATION: ask the hub from the first click -> the "nothing yet" assertion fails.
  it('opens on a click, reads nothing from the hub, and asks only after the second point', async () => {
    const c = await openMeasure()
    expect(count('viewer_model')[0].args).toEqual({ target: { path: '/lib/Cube.stl', adaptJob: null, name: 'Cube' }, printerId: null, remembered: null })
    expect(count('modelwork_measure')).toHaveLength(0)
    expect(screen.getByTestId('measure-note').textContent).toBe(words.measureStart)
    clickAt(c, [1, 2, 3])
    expect((await screen.findByTestId('measure-note')).textContent).toBe(words.measureFirst)
    expect(count('modelwork_measure')).toHaveLength(0)
  })

  // MUTATION: send `holder` as [0,0,0] or the points swapped -> the args check fails. Show `axes` before `distance` -> the text checks fail.
  it("sends the two scene points with the placement the picture was drawn with, and shows the hub's measurement", async () => {
    handlers.modelwork_measure = () => measured()
    const c = await openMeasure()
    clickAt(c, [1, 2, 3])
    await screen.findByText(words.measureFirst)
    clickAt(c, [4, 5, 6])
    expect((await screen.findByTestId('measure-distance')).textContent).toBe('37.4 mm')
    expect(screen.getByTestId('measure-axes').textContent).toBe('x +10.0 · y −2.0 · z +30.0 mm')
    expect(screen.queryByTestId('measure-snapped')).toBeNull()
    expect(count('modelwork_measure')).toHaveLength(1)
    expect(count('modelwork_measure')[0].args).toEqual({ modelId: 'm-cube', sceneA: [1, 2, 3], sceneB: [4, 5, 6], holder, turn: 0, snap: false })
    // both points are marked on the model
    expect(h.marks[h.marks.length - 1]).toEqual([[1, 2, 3], [4, 5, 6]])
  })

  // MUTATION: drop the `busy` ref guard in measure/picked -> a third request, fails.
  it('is one question however many times the second point is clicked', async () => {
    let release: (v: unknown) => void = () => {}
    handlers.modelwork_measure = () => new Promise((r) => (release = r))
    const c = await openMeasure()
    clickAt(c, [1, 2, 3])
    await screen.findByText(words.measureFirst)
    clickAt(c, [4, 5, 6])
    clickAt(c, [7, 8, 9])
    clickAt(c, [7, 8, 9])
    expect(await screen.findByTestId('measure-asking')).toBeTruthy()
    expect(count('modelwork_measure')).toHaveLength(1)
    await act(async () => release(measured()))
    await screen.findByTestId('measure-result')
    expect(count('modelwork_measure')).toHaveLength(1)
  })

  // MUTATION: ignore the snap switch (never call measure from toggleSnap) -> the second request never comes, fails.
  it('asks again for the same two points when snapping is switched, and says the points moved', async () => {
    handlers.modelwork_measure = (a) => (a.snap ? measured({ distance: '40.0 mm', snappedNote: 'Both points moved to the nearest corner.' }) : measured())
    const c = await openMeasure()
    clickAt(c, [1, 2, 3])
    await screen.findByText(words.measureFirst)
    clickAt(c, [4, 5, 6])
    await screen.findByTestId('measure-result')
    fireEvent.click(screen.getByTestId('measure-snap'))
    await waitFor(() => expect(screen.getByTestId('measure-distance').textContent).toBe('40.0 mm'))
    expect(screen.getByTestId('measure-snapped').textContent).toBe('Both points moved to the nearest corner.')
    const asked = count('modelwork_measure')
    expect(asked).toHaveLength(2)
    expect(asked[1].args).toEqual({ modelId: 'm-cube', sceneA: [1, 2, 3], sceneB: [4, 5, 6], holder, turn: 0, snap: true })
  })

  // MUTATION: treat a drag as a click (remove the DRAG_PX test) -> a point is placed by turning the model, fails.
  it('does not take turning the model for a pick', async () => {
    const c = await openMeasure()
    h.hit.push({ point: [1, 2, 3], normal: [0, 1, 0] })
    fireEvent.mouseDown(hostOf(c), { clientX: 10, clientY: 10 })
    fireEvent.click(hostOf(c), { clientX: 90, clientY: 60 })
    expect(screen.getByTestId('measure-note').textContent).toBe(words.measureStart)
    h.hit.length = 0
    // and a click on nothing places nothing
    fireEvent.mouseDown(hostOf(c), { clientX: 10, clientY: 10 })
    fireEvent.click(hostOf(c), { clientX: 10, clientY: 10 })
    expect(screen.getByTestId('measure-note').textContent).toBe(words.measureStart)
  })

  // MUTATION: a third click keeps the old first point -> the next question uses [1,2,3], fails.
  it('starts a new pair on the next click after an answer', async () => {
    handlers.modelwork_measure = () => measured()
    const c = await openMeasure()
    clickAt(c, [1, 2, 3])
    await screen.findByText(words.measureFirst)
    clickAt(c, [4, 5, 6])
    await screen.findByTestId('measure-result')
    clickAt(c, [7, 8, 9])
    await waitFor(() => expect(screen.queryByTestId('measure-result')).toBeNull())
    expect(screen.getByTestId('measure-note').textContent).toBe(words.measureFirst)
    clickAt(c, [0, 0, 1])
    await screen.findByTestId('measure-result')
    expect(count('modelwork_measure')[1].args).toMatchObject({ sceneA: [7, 8, 9], sceneB: [0, 0, 1] })
  })

  // MUTATION: hide `error` behind a stale `result` (do not clear the result when asking) -> the error is not shown, fails.
  it("shows the hub's refusal whole and no old answer beside it", async () => {
    let n = 0
    handlers.modelwork_measure = () => {
      if (n++ === 0) return measured()
      throw 'I cannot find that model in your Library. Choose one from the list.'
    }
    const c = await openMeasure()
    clickAt(c, [1, 2, 3])
    await screen.findByText(words.measureFirst)
    clickAt(c, [4, 5, 6])
    await screen.findByTestId('measure-result')
    fireEvent.click(screen.getByTestId('measure-snap'))
    expect((await screen.findByTestId('measure-error')).textContent).toBe('I cannot find that model in your Library. Choose one from the list.')
    expect(screen.queryByTestId('measure-result')).toBeNull()
  })

  it('says why in words when the model cannot be drawn, and offers nothing to click', async () => {
    handlers.viewer_model = () => ({ ...viewerModel(), problem: 'The hub could not read this model.' })
    render(<Models initialModel={cube} />)
    fireEvent.click(await screen.findByTestId('model-measure-open'))
    expect((await screen.findByTestId('measure-problem')).textContent).toBe('The hub could not read this model.')
    expect(screen.queryByTestId('measure-snap')).toBeNull()
  })

  // MUTATION: key the open panel on nothing (a plain boolean) -> the panel follows him to the next model, fails.
  it('closes when another model is chosen, so a pair of points never carries over to it', async () => {
    const ring: ModelChoice = { id: 'm-ring', name: 'Ring', format: 'STL', detail: 'STL file', problem: null, path: '/lib/Ring.stl' }
    handlers.modelwork_library = () => lib({ models: [cube, ring] })
    handlers.modelwork_inspect = () => {
      throw 'The hub could not read this model.'
    }
    render(<Models initialModel={cube} />)
    fireEvent.click(await screen.findByTestId('model-measure-open'))
    await screen.findByTestId('measure-panel')
    fireEvent.click(await screen.findByTestId('model-m-ring'))
    await screen.findByTestId('model-inspect-error')
    expect(screen.queryByTestId('measure-panel')).toBeNull()
    expect(screen.getByTestId('model-measure-open').getAttribute('aria-pressed')).toBe('false')
  })
})
