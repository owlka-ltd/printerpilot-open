// The layer preview's colour picker, legend, two-handled rail and big-file progress: what the SCREEN does with what Rust decided.
// The schemes, ranges, bands, legend words and the handles' rules are Rust's (`viewer/schemes/tests.rs`); jsdom has no WebGL, so
// nothing is drawn and the side panel and the rail component are what is under test.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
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

import type { ViewerLayers, ViewerRail, ViewerScheme } from '../api'
import { ViewerSheet } from '../Viewer'
import { LayerRail } from '../LayerRail'
import { colourMap, Legend, schemeById, SchemePicker, visibleRows } from '../LayerColours'

const row = (key: number, title: string, hex: string) => ({ key, title, hex, lengthText: '', shareText: '', known: true })
const bands = Array.from({ length: 12 }, (_, i) => row(211 - i, `${185 - i * 15} to ${200 - i * 15} mm/s`, `#00${(i * 20).toString(16).padStart(2, '0')}00`))
const lineType: ViewerScheme = {
  id: 'lineType', title: 'Line type', field: 7, scalar: false, heading: 'LINE TYPE · WHOLE PRINT', footer: 'Tap a line type to see only that.',
  rows: [{ key: 5, title: 'Outer wall', hex: '#FF7D38', lengthText: '1.73 m', shareText: '14.3%', known: true }], onlyDrawn: false, gradient: null,
}
const speed: ViewerScheme = {
  id: 'speed', title: 'Speed', field: 9, scalar: true, heading: 'SPEED · MM/S', footer: 'The scale runs from the lowest to the highest speed in the whole print.',
  rows: bands, onlyDrawn: true,
  gradient: { stops: ['#0B2C7A', '#941616'], low: '20 mm/s', high: '200 mm/s', barLabel: 'From 20 mm/s in dark blue to 200 mm/s in red', noValue: row(1001, 'Not given in the file', '#7A8794') },
}
const filament: ViewerScheme = { ...lineType, id: 'filament', title: 'Filament', field: 8 }
const fan: ViewerScheme = { ...speed, id: 'fan', title: 'Fan', field: 10 }

beforeEach(() => {
  calls = []
  handler = () => null
})
afterEach(cleanup)

// ================================================================================ the picker and the legend

describe('Colour by', () => {
  // MUTATION: list every scheme whatever Rust sent (hard-code the nine) -> the old-hub case below is red.
  it('lists exactly the schemes Rust offered, and an old hub with one scheme gets no picker at all', () => {
    const pick = vi.fn()
    const { rerender } = render(<SchemePicker schemes={[lineType, filament, speed, fan]} value="lineType" onPick={pick} />)
    const select = screen.getByTestId('viewer-scheme-picker') as HTMLSelectElement
    expect([...select.options].map((o) => o.text)).toEqual(['Line type', 'Filament', 'Speed', 'Fan'])
    fireEvent.change(select, { target: { value: 'speed' } })
    expect(pick).toHaveBeenCalledWith('speed')
    rerender(<SchemePicker schemes={[lineType]} value="lineType" onPick={pick} />)
    expect(screen.queryByTestId('viewer-scheme-picker')).toBeNull()
  })
  it('an older hub (Line type and Filament) keeps today\'s two buttons', () => {
    const pick = vi.fn()
    render(<SchemePicker schemes={[lineType, filament]} value="lineType" onPick={pick} />)
    fireEvent.click(screen.getByRole('button', { name: 'Filament' }))
    expect(pick).toHaveBeenCalledWith('filament')
    expect(screen.getByRole('button', { name: 'Line type' }).getAttribute('aria-pressed')).toBe('true')
  })
  it('falls back to the first scheme when the chosen one is not on offer', () => {
    expect(schemeById([lineType, speed], 'fan')?.id).toBe('lineType')
    expect(schemeById([lineType, speed], 'speed')?.id).toBe('speed')
  })
})

describe('the legend', () => {
  // MUTATION: draw every band row regardless of `drawn` (drop the filter in visibleRows) -> red.
  it('a number scheme lists only the steps that have something drawn, highest first, with the scale and Rust\'s words', () => {
    const drawn = new Set([211, 205, 200])
    render(<Legend scheme={speed} drawn={drawn} only={null} onOnly={() => {}} extra={[]} />)
    expect(screen.getByTestId('viewer-legend-heading').textContent).toBe('SPEED · MM/S')
    expect(screen.getByTestId('viewer-scale').getAttribute('aria-label')).toBe('From 20 mm/s in dark blue to 200 mm/s in red')
    expect(screen.getByTestId('viewer-scale-low').textContent).toBe('20 mm/s')
    expect(screen.getByTestId('viewer-scale-high').textContent).toBe('200 mm/s')
    const shown = [211, 205, 200].map((k) => screen.getByTestId(`viewer-legend-${k}`).textContent)
    expect(shown[0]).toContain('185 to 200 mm/s')
    expect(screen.queryByTestId('viewer-legend-210')).toBeNull()
    expect(screen.queryByTestId('viewer-legend-1001')).toBeNull()
    expect(screen.getByTestId('viewer-legend-footer').textContent).toContain('The scale runs from the lowest to the highest speed')
    expect(visibleRows(speed, drawn).map((r) => r.key)).toEqual([211, 205, 200])
  })
  it('"Not given in the file" is a row only when some runs had no number', () => {
    render(<Legend scheme={speed} drawn={new Set([200, 1001])} only={null} onOnly={() => {}} extra={[]} />)
    expect(screen.getByTestId('viewer-legend-1001').textContent).toContain('Not given in the file')
  })
  it('line type lists every row with its length and share, and a tap shows that group alone and a second tap shows all', () => {
    const only = vi.fn()
    const { rerender } = render(<Legend scheme={lineType} drawn={new Set()} only={null} onOnly={only} extra={[]} />)
    fireEvent.click(screen.getByTestId('viewer-legend-5'))
    expect(only).toHaveBeenLastCalledWith(5)
    expect(screen.getByTestId('viewer-legend-5').textContent).toContain('1.73 m · 14.3%')
    rerender(<Legend scheme={lineType} drawn={new Set()} only={5} onOnly={only} extra={[]} />)
    expect(screen.getByTestId('viewer-legend-5').getAttribute('aria-pressed')).toBe('true')
    fireEvent.click(screen.getByTestId('viewer-legend-5'))
    expect(only).toHaveBeenLastCalledWith(null)
  })
  it('travel and wipe rows are added when shown', () => {
    render(<Legend scheme={speed} drawn={new Set()} only={null} onOnly={() => {}} extra={[row(-1, 'Travel', '#7FB6E8'), row(-2, 'Wipe', '#E6C84A')]} />)
    expect(screen.getByTestId('viewer-legend--1').textContent).toContain('Travel')
    expect(screen.getByTestId('viewer-legend--2')).toBeTruthy()
  })
  // MUTATION: leave out the "not given" row or travel from colourMap -> that group is drawn in the fallback grey.
  it('every key a mesh can carry has a colour: the steps, "not given", travel and wipe', () => {
    const m = colourMap(speed, row(-1, 'Travel', '#7FB6E8'), row(-2, 'Wipe', '#E6C84A'))
    expect(m.size).toBe(12 + 3)
    expect(m.get(1001)).toBe('#7A8794')
    expect(m.get(-1)).toBe('#7FB6E8')
    expect(m.get(211)).toBe(bands[0].hex)
  })
})

// ================================================================================ the rail

const railProps = { count: 120, low: 1, layer: 120, single: false, top: '120', bottom: '24.00', lowLabel: 'Lowest layer shown: 1', highLabel: 'Highest layer shown: 120' }

describe('the two-handled rail', () => {
  // MUTATION: render one slider (delete the low one) -> red: a range cannot be chosen.
  it('has two handles, labelled by Rust, and says the layer and its height', () => {
    render(<LayerRail {...railProps} onChange={() => {}} />)
    const low = screen.getByLabelText('Lowest layer shown: 1') as HTMLInputElement
    const high = screen.getByLabelText('Highest layer shown: 120') as HTMLInputElement
    expect([low.value, high.value]).toEqual(['1', '120'])
    expect([high.max, low.max]).toEqual(['120', '120'])
    expect(screen.getByTestId('viewer-rail-top').textContent).toBe('120')
    expect(screen.getByText('24.00')).toBeTruthy()
  })
  // MUTATION: make the high handle call onChange(value, value) (drag the low one with it) -> red.
  it('moving one handle reports both handles, and the other stays where it was', () => {
    const change = vi.fn()
    render(<LayerRail {...railProps} low={10} layer={50} onChange={change} />)
    fireEvent.change(screen.getByTestId('viewer-layer-slider'), { target: { value: '60' } })
    expect(change).toHaveBeenLastCalledWith(10, 60)
    fireEvent.change(screen.getByTestId('viewer-layer-low'), { target: { value: '20' } })
    expect(change).toHaveBeenLastCalledWith(20, 50)
  })
  it('with "This layer only" the lower handle is switched off', () => {
    render(<LayerRail {...railProps} low={50} layer={50} single onChange={() => {}} />)
    expect((screen.getByTestId('viewer-layer-low') as HTMLInputElement).disabled).toBe(true)
    expect((screen.getByTestId('viewer-layer-slider') as HTMLInputElement).disabled).toBe(false)
  })
})

// ================================================================================ the whole pane, with a fake hub

const rail = (over: Partial<ViewerRail> = {}): ViewerRail => ({
  low: 1, layer: 4, single: false, sentence: 'Layer 4 of 4 · Z 0.85 mm · 0.20 mm thick', band: null, time: 'This layer takes about 8 s. The whole print takes about 2 h 45 min.',
  clipLow: null, onlyLabel: 'This layer only', lowLabel: 'Lowest layer shown: 1', highLabel: 'Highest layer shown: 4', ...over,
})
const layersView = (over: Partial<ViewerLayers> = {}): ViewerLayers => ({
  heading: 'Cube', layerCount: 4, layers: [1, 2, 3, 4].map((n) => ({ top: String(n), bottom: (n * 0.2).toFixed(2), sentence: `Layer ${n} of 4` })),
  lineType: [], filament: [], schemes: [lineType, filament, speed, fan], stride: 13, reading: null, hasNumbers: true,
  travel: row(-1, 'Travel', '#7FB6E8'), wipe: row(-2, 'Wipe', '#E6C84A'), hasTravel: true, plate: null, bedNote: null, camera: {} as never, notes: [], emptyLayer: '', ...over,
})
const open = {
  heading: 'Cube', first: 'layers', model: null, layers: { path: '/a.gcode', job: null, name: 'a' }, printerId: null, noWebgl: 'No 3D here.', nothing: null,
  tools: { slicerLabel: 'Slicer settings', cadLabel: 'CAD options', slicePath: null, sliceName: '', slicerNote: '', cadModelId: null, cadLookLabel: '', cadNote: null, cadNewLabel: '' },
}

describe('the layer preview screen', () => {
  // MUTATION: treat `reading` as a failure (show it in the error box) or stop asking again -> red.
  it('a big file shows how far the hub has got, asks again after Rust\'s wait, and opens when it is ready', async () => {
    let asked = 0
    // Each later answer waits until this test has checked the one before it: at a 30 ms retry a busy machine drew past a state unseen.
    const go: Array<() => void> = []
    const held = [1, 2].map(() => new Promise<void>((resolve) => { go.push(resolve) }))
    handler = async (cmd) => {
      if (cmd === 'viewer_open') return open
      if (cmd === 'viewer_layers') {
        asked += 1
        if (asked > 1) await held[asked - 2]
        if (asked === 1) return layersView({ layerCount: 0, schemes: [], reading: { text: 'Reading the file: 20%', progress: 0.2, reason: 'The hub is still reading this G-code.', retryMs: 30 } })
        if (asked === 2) return layersView({ layerCount: 0, schemes: [], reading: { text: 'Reading the file: 60%', progress: 0.6, reason: null, retryMs: 30 } })
        return layersView()
      }
      if (cmd === 'viewer_rail') return rail()
      return null
    }
    render(<ViewerSheet source={{} as never} printerId={null} onClose={() => {}} />)
    await screen.findByText(/Reading the file: 20%/)
    expect((screen.getByTestId('viewer-reading-bar') as HTMLProgressElement).value).toBe(0.2)
    expect(screen.getByTestId('viewer-reading-reason').textContent).toBe('The hub is still reading this G-code.')
    go[0]()
    await screen.findByText(/Reading the file: 60%/)
    expect((screen.getByTestId('viewer-reading-bar') as HTMLProgressElement).value).toBe(0.6)
    go[1]()
    await screen.findByTestId('viewer-legend')
    expect(asked).toBe(3)
    expect(screen.queryByTestId('viewer-reading-bar')).toBeNull()
  })

  it('shows what Rust offered, and choosing a scheme changes the legend, not the hub', async () => {
    handler = (cmd) => (cmd === 'viewer_open' ? open : cmd === 'viewer_layers' ? layersView() : cmd === 'viewer_rail' ? rail() : null)
    render(<ViewerSheet source={{} as never} printerId={null} onClose={() => {}} />)
    const select = (await screen.findByTestId('viewer-scheme-picker')) as HTMLSelectElement
    expect([...select.options].map((o) => o.text)).toEqual(['Line type', 'Filament', 'Speed', 'Fan'])
    expect(screen.getByTestId('viewer-legend-heading').textContent).toBe('LINE TYPE · WHOLE PRINT')
    const before = calls.filter((c) => c.cmd.startsWith('viewer_layer')).length
    fireEvent.change(select, { target: { value: 'speed' } })
    expect(screen.getByTestId('viewer-legend-heading').textContent).toBe('SPEED · MM/S')
    expect(screen.getByTestId('viewer-scale-high').textContent).toBe('200 mm/s')
    expect(calls.filter((c) => c.cmd.startsWith('viewer_layer')).length).toBe(before)
  })

  // MUTATION: apply the typed handle without Rust's answer (delete setLow(r.low) in moveRail) -> the bottom handle crosses the top.
  it('the rail\'s words, time and band come from Rust, and the handles take what Rust sends back', async () => {
    handler = (cmd, args) => {
      if (cmd === 'viewer_open') return open
      if (cmd === 'viewer_layers') return layersView()
      if (cmd === 'viewer_rail') {
        const a = args as { low: number; layer: number; single: boolean }
        // Rust's rule: the bottom handle never passes the top one, and "this layer only" ties them.
        const low = a.single ? a.layer : Math.min(a.low, a.layer)
        return rail({ low, layer: a.layer, single: a.single, band: low > 1 && low < a.layer ? `Showing layers ${low} to ${a.layer}.` : null, clipLow: low > 1 ? 0.451 : null })
      }
      return null
    }
    render(<ViewerSheet source={{} as never} printerId={null} onClose={() => {}} />)
    await screen.findByTestId('viewer-legend')
    await waitFor(() => expect(screen.getByTestId('viewer-layer-time').textContent).toContain('The whole print takes about 2 h 45 min.'))
    expect(calls.some((c) => c.cmd === 'viewer_rail')).toBe(true)
    // "This layer only" asks Rust, with both handles, and the screen shows the sentence it gets back.
    fireEvent.click(screen.getByTestId('viewer-layer-only'))
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'viewer_rail').pop()?.args).toMatchObject({ single: true }))
    // Stepping a layer down moves the top handle by one and Rust is asked.
    fireEvent.click(screen.getByLabelText('One layer down'))
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'viewer_rail').pop()?.args).toMatchObject({ layer: 3 }))
    fireEvent.click(screen.getByTestId('viewer-layer-only'))
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'viewer_rail').pop()?.args).toMatchObject({ single: false, layer: 3 }))
  })

  it('the old hub\'s layer preview is the old one: two schemes, no scale, no extra words', async () => {
    handler = (cmd) =>
      cmd === 'viewer_open' ? open : cmd === 'viewer_layers' ? layersView({ schemes: [lineType, filament], stride: 9, hasNumbers: false }) : cmd === 'viewer_rail' ? rail({ time: null }) : null
    render(<ViewerSheet source={{} as never} printerId={null} onClose={() => {}} />)
    await screen.findByTestId('viewer-legend')
    expect(screen.getByTestId('viewer-scheme-picker').tagName).toBe('DIV')
    expect(screen.queryByTestId('viewer-scale')).toBeNull()
    await waitFor(() => expect(calls.some((c) => c.cmd === 'viewer_rail')).toBe(true))
    expect(screen.queryByTestId('viewer-layer-time')).toBeNull()
  })
})
