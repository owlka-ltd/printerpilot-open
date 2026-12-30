// COPIES, FILL THE PLATE AND SIZE INSIDE THE 3D VIEWER (review gap 7; the phone's `Viewer/CopiesModel.swift`). Pins: the
// control asks the hub for THIS model on THIS printer's plate (a run of "+" is one question), the viewer then shows the
// plate the hub wrote, Fill asks for as many as fit, a size change rides on the same ask, "too many" keeps the plate and
// offers the number that fits, nothing slices, and a print's own plate (a picture of what printed) offers no control.
// MUTATIONS at the bottom.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

type Call = { cmd: string; args: Record<string, any> }
let calls: Call[] = []
let copiesAnswer: (args: any) => unknown = () => null
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: Record<string, any> = {}) => {
    calls.push({ cmd, args })
    if (cmd === 'viewer_open')
      return {
        heading: args.source.name, first: 'model', model: { path: args.source.path, adaptJob: null, name: args.source.name }, layers: null, printerId: args.printerId,
        noWebgl: 'No 3D here.', nothing: null, note: '',
        tools: { slicerLabel: 'Slicer settings', cadLabel: 'Design', slicePath: args.source.path, sliceName: args.source.name, slicerNote: '', cadModelId: null, cadLookLabel: '', cadNote: null, cadNewLabel: '' },
      }
    if (cmd === 'viewer_model')
      return {
        heading: 'Egg', parts: [], leftOut: null, extent: { width: 30, depth: 40, height: 20, minX: 0, minY: 0, minZ: 0 }, sizeText: null, simplified: null, coloursNeeded: 1,
        printers: [{ id: 'u1', name: 'U1', note: null }],
        colours: { printerId: 'u1', printerName: 'U1', basis: 'noPrinter', defaults: [], note: null, loaded: [], library: [], palette: [] },
        problem: null,
        stage: { printerId: 'u1', plate: { width: 270, depth: 270, source: 'hub', sentence: 'U1 plate 270 x 270 mm', tooBig: false }, bedNote: null, fitSentence: 'Fits 36 on the U1.', colourSentence: null, placement: { holder: [0, 0, 0], turn: 0 }, camera: {} },
      }
    if (cmd === 'viewer_copies') return copiesAnswer(args)
    return null
  },
}))

import { ViewerSheet } from '../Viewer'

const made = (n: number) => ({ path: `/hub/plates/egg x${n}.3mf`, placed: n, label: `${n} copies`, note: `${n} copies laid out on the U1.`, problem: null, offer: null, unavailable: false })
const asks = () => calls.filter((c) => c.cmd === 'viewer_copies').map((c) => c.args)
const opens = () => calls.filter((c) => c.cmd === 'viewer_open').map((c) => c.args.source.path)

beforeEach(() => {
  calls = []
  copiesAnswer = (a) => (a.fill ? made(36) : made(a.count))
})
afterEach(cleanup)

describe('copies inside the viewer', () => {
  it('Fill the plate straight after a minus wins: the waiting minus is not sent after it', async () => {
    // Mac UX sweep: "+", "-", then "Fill the plate" inside the debounce. The "-" ask fired AFTER the fill and the filled plate
    // went back to one copy. MUTANT: drop `clearTimeout(timer.current)` at the top of `send` in CopiesBar.
    render(<ViewerSheet source={{ kind: 'path', path: '/m/egg.3mf', name: 'Egg' }} onClose={() => {}} />)
    await screen.findByTestId('viewer-copies-bar')
    fireEvent.click(await screen.findByLabelText('One copy more'))
    fireEvent.click(screen.getByLabelText('One copy fewer'))
    fireEvent.click(screen.getByTestId('viewer-fill'))
    await waitFor(() => expect(screen.getByTestId('viewer-copies-count').textContent).toBe('36 copies'))
    await new Promise((r) => setTimeout(r, 1200))
    expect(asks()).toEqual([{ path: '/m/egg.3mf', printerId: 'u1', count: 1, fill: true, scale: 1 }])
    expect(screen.getByTestId('viewer-copies-count').textContent).toBe('36 copies')
  })

  it('Fill the plate pressed while a plate is still laying out is taken, and the older answer does not undo it', async () => {
    // Mac UX sweep: the press came while the one-copy ask after "-" was out; the button was disabled, so the browser
    // dropped it and the plate was never filled. MUTANT: `disabled={busy}` back on the Fill button.
    let answerOne = (_: unknown) => {}
    copiesAnswer = (a) => (a.fill ? made(36) : new Promise((r) => (answerOne = r)))
    render(<ViewerSheet source={{ kind: 'path', path: '/m/egg.3mf', name: 'Egg' }} onClose={() => {}} />)
    fireEvent.click(await screen.findByLabelText('One copy more'))
    await screen.findByText(/Laying out the plate/)
    fireEvent.click(screen.getByTestId('viewer-fill'))
    await waitFor(() => expect(screen.getByTestId('viewer-copies-count').textContent).toBe('36 copies'))
    answerOne(made(2))
    await new Promise((r) => setTimeout(r, 50))
    expect(screen.getByTestId('viewer-copies-count').textContent).toBe('36 copies')
    expect(asks().map((a) => a.fill)).toEqual([false, true])
  })

  it('three presses of + are one ask for this model on this printer, and the viewer then shows the plate the hub wrote', async () => {
    render(<ViewerSheet source={{ kind: 'path', path: '/m/egg.3mf', name: 'Egg' }} onClose={() => {}} />)
    await screen.findByTestId('viewer-copies-bar')
    fireEvent.click(await screen.findByLabelText('One copy more'))
    fireEvent.click(screen.getByLabelText('One copy more'))
    fireEvent.click(screen.getByLabelText('One copy more'))
    expect(screen.getByTestId('viewer-copies-count').textContent).toBe('4 copies')
    await waitFor(() => expect(asks()).toEqual([{ path: '/m/egg.3mf', printerId: 'u1', count: 4, fill: false, scale: 1 }]))
    await waitFor(() => expect(opens()).toContain('/hub/plates/egg x4.3mf'))
    expect(await screen.findByText('Egg ×4')).toBeTruthy()
    expect((await screen.findByTestId('viewer-copies-note')).textContent).toBe('4 copies laid out on the U1.')
    // Nothing sliced, nothing printed.
    expect(calls.some((c) => /slic|start|queue/.test(c.cmd) && c.cmd !== 'viewer_open')).toBe(false)
  })

  it('Fill the plate asks for as many as fit, and the next ask still starts from the model, not the plate', async () => {
    render(<ViewerSheet source={{ kind: 'path', path: '/m/egg.3mf', name: 'Egg' }} onClose={() => {}} />)
    fireEvent.click(await screen.findByTestId('viewer-fill'))
    await waitFor(() => expect(opens()).toContain('/hub/plates/egg x36.3mf'))
    expect(asks()[0]).toEqual({ path: '/m/egg.3mf', printerId: 'u1', count: 1, fill: true, scale: 1 })
    fireEvent.click(await screen.findByLabelText('One copy fewer'))
    await waitFor(() => expect(asks()).toHaveLength(2))
    expect(asks()[1]).toMatchObject({ path: '/m/egg.3mf', count: 35, fill: false })
  })

  it('a bigger size rides on the same ask, and its millimetres are said', async () => {
    render(<ViewerSheet source={{ kind: 'path', path: '/m/egg.3mf', name: 'Egg' }} onClose={() => {}} />)
    fireEvent.click(await screen.findByLabelText('Bigger'))
    expect(screen.getByTestId('viewer-size').textContent).toBe('110%')
    expect(screen.getByText('33 × 44 × 22 mm')).toBeTruthy()
    await waitFor(() => expect(asks()).toHaveLength(1))
    expect(asks()[0]).toMatchObject({ count: 1, scale: 1.1 })
  })

  it('too many keeps the plate on screen and offers the number that fits', async () => {
    copiesAnswer = (a) =>
      a.count > 6
        ? { path: null, placed: 1, label: '1 copy', note: null, problem: 'Only 6 fit on the U1’s plate.', offer: 6, unavailable: false }
        : made(a.count)
    render(<ViewerSheet source={{ kind: 'path', path: '/m/egg.3mf', name: 'Egg' }} onClose={() => {}} />)
    const more = await screen.findByLabelText('One copy more')
    for (let i = 0; i < 9; i++) fireEvent.click(more)
    expect((await screen.findByTestId('viewer-copies-problem')).textContent).toContain('Only 6 fit on the U1’s plate.')
    expect(opens().every((p) => p === '/m/egg.3mf')).toBe(true)
    fireEvent.click(screen.getByTestId('viewer-copies-offer'))
    await waitFor(() => expect(opens()).toContain('/hub/plates/egg x6.3mf'))
  })

  it('an older hub hides the control; a print’s own plate and a G-code offer none', async () => {
    copiesAnswer = () => ({ path: null, placed: 1, label: '1 copy', note: null, problem: null, offer: null, unavailable: true })
    const { unmount } = render(<ViewerSheet source={{ kind: 'path', path: '/m/egg.3mf', name: 'Egg' }} onClose={() => {}} />)
    fireEvent.click(await screen.findByTestId('viewer-fill'))
    await waitFor(() => expect(screen.queryByTestId('viewer-copies-bar')).toBeNull())
    unmount()
    render(<ViewerSheet source={{ kind: 'path', path: '/m/egg.3mf', name: 'Egg', plate: { printerId: 'u1', file: 'Egg.gcode' } }} onClose={() => {}} />)
    await screen.findByTestId('viewer-fit')
    expect(screen.queryByTestId('viewer-copies-bar')).toBeNull()
  })
})

// MUTATIONS (each run red, then restored): the CopiesBar asking from the plate it got back (`path={shown.path}`); the
// debounce dropped (three asks for three presses); `onPlate` not called (the viewer keeps the model); `copiesPath` ignoring
// `source.plate` (a print's plate gets a copies control).
