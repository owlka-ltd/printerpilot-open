// "How many fit on each printer": the line, the panel, "Prepare N", and the long-plate offer on a sliced plate.
// The hub's words and every number are decided in Rust (make/fits.rs, with its own tests); these pin what the screen does
// with them. Every test names the one-line break that turns it red.
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

type Call = { cmd: string; args: Record<string, unknown> }
let calls: Call[] = []
let handler: (cmd: string, args: Record<string, unknown>) => unknown = () => null
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: Record<string, unknown> = {}) => {
    calls.push({ cmd, args })
    return handler(cmd, args)
  },
}))

import type { Fits, MakeFlow, MakePlan } from '../api'
import { FitsLine, forgetFits } from '../Fits'
import { Plan } from '../Make'

const square = (x: number, y: number, s = 10): [number, number][] => [[x, y], [x + s, y], [x + s, y + s], [x, y + s]]

const fits = (over: Partial<Fits> = {}): Fits => ({
  headline: 'Fits 3 on the SV08 Max · 9 on the Snapmaker U1',
  objectsPerCopy: 1,
  estimateNote: 'The time and weight come with Prepare, which slices the plate when you ask.',
  problem: null,
  printers: [
    {
      printerId: 'max',
      name: 'SV08 Max',
      fits: 3,
      reason: null,
      bed: { polygon: square(0, 0, 300), width: 300, depth: 300, keptClear: [{ what: 'the priming line', polygon: [[0, 0], [300, 0], [300, 5], [0, 5]] }] },
      // Deliberately NOT in position order: the numbers follow the hub's order, not the page's.
      copies: [{ number: 1, polygon: square(200, 200) }, { number: 2, polygon: square(20, 100) }, { number: 3, polygon: square(120, 50) }],
      keptClear: ['the priming line'],
      estimateLine: 'About 52 h · 730 g — From your 3-copy print on the SV08 Max.',
      long: { why: 'A full plate is about 52 hours.', suggest: 2 },
      canPrepare: true,
    },
    {
      printerId: 'u1',
      name: 'Snapmaker U1',
      fits: 9,
      reason: null,
      bed: { polygon: square(0, 0, 270), width: 270, depth: 270, keptClear: [] },
      copies: [],
      keptClear: [],
      estimateLine: null,
      long: null,
      canPrepare: true,
    },
  ],
  ...over,
})

beforeEach(() => {
  calls = []
  forgetFits()
  handler = (cmd) => (cmd === 'make_fits' ? fits() : null)
})
afterEach(cleanup)

const asked = () => calls.filter((c) => c.cmd === 'make_fits')

describe('the line', () => {
  // MUTATION: render anything but `fits.headline` (e.g. rebuild it from the rows) -> red.
  it('shows the hub headline verbatim, with a spinner until it arrives', async () => {
    let release: (f: Fits) => void = () => {}
    handler = (cmd) => (cmd === 'make_fits' ? new Promise<Fits>((r) => (release = r)) : null)
    render(<FitsLine path="/m/Egg.3mf" name="Egg.3mf" onFlow={() => {}} />)
    expect(screen.getByTestId('fits-waiting')).toBeTruthy()
    await waitFor(() => expect(asked().length).toBe(1))
    await act(async () => release(fits()))
    expect((await screen.findByTestId('fits-line')).textContent).toBe('Fits 3 on the SV08 Max · 9 on the Snapmaker U1')
    expect(screen.queryByTestId('fits-waiting')).toBeNull()
  })

  // MUTATION: drop the `answers` cache in askFits -> the second render asks again, red.
  it('asks once per file, however many times it is shown', async () => {
    const a = render(<FitsLine path="/m/Egg.3mf" name="Egg.3mf" onFlow={() => {}} />)
    await screen.findByTestId('fits-line')
    a.unmount()
    render(<FitsLine path="/m/Egg.3mf" name="Egg.3mf" onFlow={() => {}} />)
    await screen.findByTestId('fits-line')
    expect(asked().length).toBe(1)
  })

  // MUTATION: render the line when the answer is null -> red.
  it('shows nothing on an older hub', async () => {
    handler = () => null
    const { container } = render(<FitsLine path="/m/Old.3mf" name="Old.3mf" onFlow={() => {}} />)
    await waitFor(() => expect(asked().length).toBe(1))
    await waitFor(() => expect(screen.queryByTestId('fits-waiting')).toBeNull())
    expect(container.textContent).toBe('')
  })

  // MUTATION: remove the extension test -> a G-code row is asked about, red.
  it('does not ask about a file that is not a model', async () => {
    const { container } = render(<FitsLine path="/m/part.gcode" name="part.gcode" onFlow={() => {}} />)
    expect(asked().length).toBe(0)
    expect(container.textContent).toBe('')
  })

  // MUTATION: cache the rejected promise (delete the `answers.delete` on failure) -> the second look never asks, red.
  it('a failed ask shows nothing and is asked again next time', async () => {
    handler = () => {
      throw new Error('network')
    }
    const a = render(<FitsLine path="/m/Net.3mf" name="Net.3mf" onFlow={() => {}} />)
    await waitFor(() => expect(asked().length).toBe(1))
    await waitFor(() => expect(a.container.textContent).toBe(''))
    a.unmount()
    handler = (cmd) => (cmd === 'make_fits' ? fits() : null)
    render(<FitsLine path="/m/Net.3mf" name="Net.3mf" onFlow={() => {}} />)
    await screen.findByTestId('fits-line')
    expect(asked().length).toBe(2)
  })

  it("says the hub's own words when it cannot lay this file out", async () => {
    handler = () => fits({ headline: '', printers: [], problem: 'That file has several plates. Split it first.' })
    render(<FitsLine path="/m/Many.3mf" name="Many.3mf" onFlow={() => {}} />)
    expect((await screen.findByTestId('fits-problem')).textContent).toBe('That file has several plates. Split it first.')
  })
})

describe('the panel', () => {
  async function open() {
    const onFlow = vi.fn()
    render(<FitsLine path="/m/Egg.3mf" name="Egg.3mf" onFlow={onFlow} />)
    fireEvent.click(await screen.findByTestId('fits-line'))
    await screen.findByTestId('fits-panel')
    return onFlow
  }

  // MUTATION: number copies by sorted position instead of the hub's `number` -> the polygons under 1/2/3 move, red.
  it('numbers each copy 1..N in layout order, front of the bed at the bottom', async () => {
    await open()
    const plate = screen.getByTestId('fits-plate-max')
    const texts = [...plate.querySelectorAll('[data-testid^="fits-copy-max-"] text')].map((t) => t.textContent)
    expect(texts).toEqual(['1', '2', '3'])
    // Copy 1 is the top-right one in printer space (y=200..210). The picture flips y: a larger y is nearer the TOP.
    const poly = (n: number) => plate.querySelector(`[data-testid="fits-copy-max-${n}"] polygon`)?.getAttribute('points')
    expect(poly(1)).toBe('200.00,100.00 210.00,100.00 210.00,90.00 200.00,90.00')
    expect(poly(2)).toBe('20.00,200.00 30.00,200.00 30.00,190.00 20.00,190.00')
    // The priming line (y = 0..5, the FRONT) is drawn at the bottom of the 300 high picture.
    expect(plate.querySelector('[data-testid="fits-keepout-max-0"] polygon')?.getAttribute('points')).toBe('0.00,300.00 300.00,300.00 300.00,295.00 0.00,295.00')
  })

  // MUTATION: leave the keep-out caption out -> red.
  it("captions the shaded keep-out area with the hub's words", async () => {
    await open()
    expect(screen.getByTestId('fits-keepout-max-0').textContent).toBe('the priming line')
  })

  // MUTATION: swap the estimate and the note branches -> red.
  it("shows the estimate when there is one, else the hub's note", async () => {
    await open()
    expect(screen.getByTestId('fits-estimate-max').textContent).toBe('About 52 h · 730 g — From your 3-copy print on the SV08 Max.')
    expect(screen.queryByTestId('fits-estimate-note-max')).toBeNull()
    expect(screen.getByTestId('fits-estimate-note-u1').textContent).toMatch(/come with Prepare/)
    expect(screen.queryByTestId('fits-estimate-u1')).toBeNull()
  })

  // MUTATION: drop the `p.long &&` row, or the Use button's setCount -> red.
  it('warns about a long plate and "Use 2" sets the count', async () => {
    await open()
    expect(screen.getByTestId('fits-long-max').textContent).toContain('A full plate is about 52 hours.')
    expect(screen.queryByTestId('fits-long-u1')).toBeNull()
    const input = screen.getByTestId('fits-input-max') as HTMLInputElement
    expect(input.value).toBe('3')
    fireEvent.click(screen.getByTestId('fits-use-max'))
    expect(input.value).toBe('2')
    expect(screen.getByTestId('fits-prepare-max').textContent).toBe('Prepare 2 for the SV08 Max')
  })

  // MUTATION: send `p.fits` instead of the chosen count, or the wrong printer id -> red.
  it('"Prepare N" sends the chosen count and printer, and hands the opened flow back', async () => {
    const flow = { session: 7, name: 'Egg x2', path: '/m/Egg-x2.3mf', phase: 'offer' } as unknown as MakeFlow
    handler = (cmd) => (cmd === 'make_fits' ? fits() : cmd === 'make_fits_prepare' ? flow : null)
    const onFlow = await open()
    fireEvent.change(screen.getByTestId('fits-input-u1'), { target: { value: '4' } })
    fireEvent.click(screen.getByTestId('fits-prepare-u1'))
    await waitFor(() => expect(onFlow).toHaveBeenCalledWith(flow))
    const sent = calls.find((c) => c.cmd === 'make_fits_prepare')
    expect(sent?.args).toEqual({ path: '/m/Egg.3mf', name: 'Egg.3mf', printer: 'u1', count: 4, scale: null })
  })

  // MUTATION: remove the `Math.min(p.fits, ...)` clamp -> 50 is sent, red.
  it('the count cannot go above what fits or below one', async () => {
    await open()
    const input = screen.getByTestId('fits-input-u1') as HTMLInputElement
    fireEvent.change(input, { target: { value: '50' } })
    expect(input.value).toBe('9')
    fireEvent.change(input, { target: { value: '0' } })
    expect(input.value).toBe('1')
  })

  it('a printer whose bed is not known says so and offers no Prepare', async () => {
    handler = () =>
      fits({
        printers: [
          {
            printerId: 'a1',
            name: 'Bambu A1',
            fits: 0,
            reason: "I do not know how big the Bambu A1's bed is, so I cannot say how many fit.",
            bed: null,
            copies: [],
            keptClear: [],
            estimateLine: null,
            long: null,
            canPrepare: false,
          },
        ],
      })
    render(<FitsLine path="/m/Egg.3mf" name="Egg.3mf" onFlow={() => {}} />)
    fireEvent.click(await screen.findByTestId('fits-line'))
    expect((await screen.findByTestId('fits-printer-a1')).textContent).toContain('I do not know how big the Bambu A1')
    expect(screen.queryByTestId('fits-prepare-a1')).toBeNull()
    expect(screen.queryByTestId('fits-plate-a1')).toBeNull()
  })
})

describe('a plate that came out too long', () => {
  const plan = (longPlate: MakePlan['longPlate']): MakePlan => ({
    title: 'Ready for your U1',
    prepared: false,
    notSlicedYet: null,
    picture: { path: '/m/Egg.3mf', address: null, caption: 'The plate' },
    metrics: [],
    changeCount: null,
    bigChanges: [],
    warnings: [],
    sections: [],
    slicing: null,
    sliceProblem: null,
    canSlice: false,
    copies: null,
    longPlate,
    queue: null,
    viewModel: null,
    viewLayers: null,
    printerId: 'u1',
  })
  const draw = (p: MakePlan, onUseCopies = vi.fn()) => {
    render(<Plan p={p} busy={false} onSlice={() => {}} onCopies={() => {}} onUseCopies={onUseCopies} onQueue={() => {}} onGo={() => {}} />)
    return onUseCopies
  }

  // MUTATION: pass `p.longPlate.offer + 1`, or never call onUseCopies -> red.
  it('says how long it is and "Use M copies" asks for exactly M', () => {
    const use = draw(plan({ sentence: 'This plate is about 52 h / 730 g.', offer: 4, offerLabel: 'Use 4 copies' }))
    expect(screen.getByTestId('make-long-plate').textContent).toContain('This plate is about 52 h / 730 g.')
    fireEvent.click(screen.getByTestId('make-use-copies'))
    expect(use).toHaveBeenCalledWith(4)
    expect(screen.getByTestId('make-use-copies').textContent).toBe('Use 4 copies')
  })

  it('no button when not even one copy is under the limit, and no notice when the plate is fine', () => {
    draw(plan({ sentence: 'This plate is about 60 h.', offer: null, offerLabel: null }))
    expect(screen.getByTestId('make-long-plate')).toBeTruthy()
    expect(screen.queryByTestId('make-use-copies')).toBeNull()
    cleanup()
    draw(plan(null))
    expect(screen.queryByTestId('make-long-plate')).toBeNull()
  })
})

describe('counts only (no onFlow)', () => {
  // MUTATION: in Fits.tsx drop the `&& onPrepare` from the canPrepare test -> a Prepare button appears, red.
  it('shows each printer count and the plate but offers no Prepare when there is nowhere to open it', async () => {
    render(<FitsLine path="/m/Egg.3mf" name="Egg.3mf" />)
    fireEvent.click(await screen.findByTestId('fits-line'))
    await screen.findByTestId('fits-panel')
    expect(screen.getByTestId('fits-count-max').textContent).toBe('Fits 3')
    expect(screen.getByTestId('fits-count-u1').textContent).toBe('Fits 9')
    expect(screen.queryByTestId('fits-prepare-max')).toBeNull()
    expect(screen.queryByTestId('fits-input-max')).toBeNull()
    expect(calls.some((c) => c.cmd === 'make_fits_prepare')).toBe(false)
  })

  it('with an onFlow the Prepare button is still there (every existing caller)', async () => {
    render(<FitsLine path="/m/Egg.3mf" name="Egg.3mf" onFlow={() => {}} />)
    fireEvent.click(await screen.findByTestId('fits-line'))
    expect(await screen.findByTestId('fits-prepare-max')).toBeTruthy()
  })
})
