// The Mainsail-grade bed screen on the desktop (slice 12d, the phone's #259): the flat map (a cell per point, back of the bed on top,
// click a cell to read its height), the measured points, tilt, and the compare. Every number and sentence is Rust's (`bed_mesh.rs`
// pins those); this pins what the screen does with them. The mocked `invoke` is the only door, and it records every call.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { BedMeshData, BedMeshDisplay } from '../api'

type Call = { cmd: string; args: Record<string, unknown> }
const calls: Call[] = []
let answers: Record<string, unknown | ((a: Record<string, unknown>) => unknown)> = {}

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: Record<string, unknown>) => {
    calls.push({ cmd, args })
    if (!(cmd in answers)) throw new Error(`unexpected command ${cmd}`)
    const a = answers[cmd]
    return typeof a === 'function' ? (a as (x: Record<string, unknown>) => unknown)(args) : a
  },
}))

import { BedCard } from '../PrintDetails'
import { MeshDialog } from '../PrinterPanels'
import { meshDotDiameter, meshMapPixels, meshRgb, meshScene, meshStats } from '../panels'

// 2 rows x 3 columns, front row first (row 0 is the FRONT of the bed): the back row is high (red), the front row low (blue).
const GRID = [[-0.2, -0.2, -0.2], [0.2, 0.2, 0.2]]
const data: BedMeshData = { mesh: GRID, min: [0, 0], max: [200, 100], probed: [[-0.2, 0.2], [-0.2, 0.2]], profile: 'adaptive' }

const display = (over: Partial<BedMeshDisplay> = {}): BedMeshDisplay => ({
  mesh: { mesh: GRID, min: [0, 0], max: [200, 100] },
  points: [{ x: 0, y: 100, z: 0.2, mx: 1 / 6, my: 0.25 }],
  lowest: -0.2,
  highest: 0.2,
  range: 0.4,
  verdict: 'Range 0.400 mm: very uneven; worth levelling the bed before a big print.',
  notes: [],
  isDifference: false,
  statRows: [{ label: 'Lowest', value: '-0.200 mm' }, { label: 'Highest', value: '+0.200 mm' }],
  pointsLine: 'Over 6 points (3 × 2).',
  scaleLabels: ['-0.200', '-0.100', '+0.000', '+0.100', '+0.200'],
  scaleNote: 'Millimetres from flat. Blue is below flat, red is above, pale is flat.',
  summary: '0.400 mm between the lowest and highest point, across 3 × 2 measurements.',
  hasProbed: true,
  sourceNote: "Smoothed: the printer's surface between the 4 points it measured (3 × 2).",
  measuredSurface: false,
  profile: 'adaptive',
  exaggeration: 100,
  mapTop: 'Back of the bed',
  mapBottom: 'Front of the bed',
  mapLeft: 'X 0 mm',
  mapRight: 'X 200 mm',
  mapHint: 'Click the map for the height at any point.',
  mapLabel: 'A flat map of the bed seen from above.',
  ...over,
})

// A recording canvas: what the map paints, and what the 3D view paints.
let pixels: Uint8ClampedArray | null
let pixelSize: [number, number] | null
let arcs: number // dots and rings on the flat map's overlay
let rings: number // the ring round the picked cell (radius 16)
let surfaceArcs: number // dots on the 3D view

beforeEach(() => {
  calls.length = 0
  pixels = null
  pixelSize = null
  arcs = 0
  surfaceArcs = 0
  rings = 0
  answers = {
    bed_mesh_display: display(),
    bed_mesh_height_words: 'heights drawn 100× real',
    bed_mesh_pick: { row: 1, col: 0, x: 0, y: 100, z: 0.2, mx: 1 / 6, my: 0.25, readout: 'X 0.0 mm, Y 100.0 mm: +0.200 mm (smoothed)' },
  }
  HTMLCanvasElement.prototype.getContext = (function (this: HTMLCanvasElement) {
    const onSurface = this.dataset.testid === 'bed-surface'
    return {
    clearRect: () => {},
    beginPath: () => {},
    moveTo: () => {},
    lineTo: () => {},
    closePath: () => {},
    fill: () => {},
    stroke: () => {},
    arc: (_x: number, _y: number, r: number) => void (onSurface ? surfaceArcs++ : (arcs++, r === 16 && rings++)),
    createImageData: (w: number, h: number) => ({ data: new Uint8ClampedArray(w * h * 4), width: w, height: h }),
    putImageData: (img: { data: Uint8ClampedArray; width: number; height: number }) => {
      pixels = img.data
      pixelSize = [img.width, img.height]
    },
    }
  }) as never
})
afterEach(() => cleanup())

const openMap = async (props: Partial<Parameters<typeof MeshDialog>[0]> = {}) => {
  render(<MeshDialog data={data} onClose={() => {}} {...props} />)
  fireEvent.click(await screen.findByTestId('bed-view-map'))
  return screen.getByTestId('bed-map')
}
const asked = (cmd: string) => calls.filter((c) => c.cmd === cmd)
const lastAsked = (cmd: string) => { const l = asked(cmd); return l[l.length - 1] }

describe('the map is a cell per point, back of the bed on top', () => {
  // MUTATION: drop the `h - 1 - r` flip in `meshMapPixels` -> red (the front row would be painted on top).
  it('paints the back (high, red) row first and the front (low, blue) row last', () => {
    const px = meshMapPixels(GRID, -0.2, 0.2)
    expect(px.length).toBe(3 * 2 * 4)
    const top = [px[0], px[1], px[2]]
    const bottom = [px[12], px[13], px[14]]
    expect(top[0]).toBe(255) // red end: full red
    expect(top[2]).toBeLessThan(120)
    expect(bottom[2]).toBe(255) // blue end: full blue
    expect(bottom[0]).toBeLessThan(120)
    expect(px[3]).toBe(255) // opaque
  })

  // MUTATION: use a different scale from the surface (e.g. centre on the data, not zero) -> red.
  it('uses the surface colours exactly: pale at zero, centred on zero, not on the data', () => {
    expect(meshRgb(0, -0.1, 0.4)).toEqual([255, 255, 255])
    expect(meshRgb(0.4, -0.1, 0.4)).toEqual([255, 64, 38])
    expect(meshRgb(-0.1, -0.1, 0.4)[2]).toBe(255)
    // an all-high bed is never painted blue
    expect(meshRgb(0.1, 0.1, 0.4)[2]).toBeLessThan(255)
  })

  it('sizes a dot to a quarter of the spacing, never under 1.5 or over 5', () => {
    expect(meshDotDiameter(340, 340, 1147)).toBeCloseTo(Math.sqrt((340 * 340) / 1147) * 0.28, 6)
    expect(meshDotDiameter(340, 340, 1_000_000)).toBe(1.5)
    expect(meshDotDiameter(340, 340, 4)).toBe(5)
    expect(meshDotDiameter(340, 340, 0)).toBe(0)
  })

  // MUTATION: render the map from `data` instead of the shown surface, or skip putImageData -> red.
  it('draws the SHOWN surface, one pixel per point, when Flat map is chosen', async () => {
    await openMap()
    await waitFor(() => expect(pixels).not.toBeNull())
    expect(pixelSize).toEqual([3, 2])
    expect(pixels![0]).toBe(255)
    expect(pixels![2]).toBeLessThan(120)
    expect(screen.getByText('Back of the bed')).toBeTruthy()
    expect(screen.getByText('Front of the bed')).toBeTruthy()
    expect(screen.getByText('X 200 mm')).toBeTruthy()
    expect(screen.getByTestId('bed-map-readout').textContent).toBe('Click the map for the height at any point.')
  })
})

describe('click a cell to read its height', () => {
  // MUTATION: send the click in pixels rather than 0-1 fractions, or skip the pick call -> red.
  it('sends where in the map was clicked, as fractions from the top-left, and shows the words Rust sends back', async () => {
    const map = await openMap()
    map.getBoundingClientRect = () => ({ left: 100, top: 50, width: 400, height: 200, right: 500, bottom: 250, x: 100, y: 50, toJSON: () => ({}) }) as DOMRect
    fireEvent.click(map, { clientX: 150, clientY: 100 })
    await waitFor(() => expect(screen.getByTestId('bed-map-readout').textContent).toBe('X 0.0 mm, Y 100.0 mm: +0.200 mm (smoothed)'))
    const pick = asked('bed_mesh_pick')[0].args
    expect(pick.nx).toBeCloseTo(0.125, 9)
    expect(pick.ny).toBeCloseTo(0.25, 9)
    expect(pick.measured).toBe(false)
    expect(pick.difference).toBe(false)
    expect(pick.mesh).toEqual({ mesh: GRID, min: [0, 0], max: [200, 100] })
  })

  it('draws the dots of the measured points and a ring on the picked cell', async () => {
    const map = await openMap()
    await waitFor(() => expect(arcs).toBeGreaterThan(0)) // the one measured point
    map.getBoundingClientRect = () => ({ left: 0, top: 0, width: 100, height: 50, right: 100, bottom: 50, x: 0, y: 0, toJSON: () => ({}) }) as DOMRect
    fireEvent.click(map, { clientX: 10, clientY: 10 })
    expect(rings).toBe(0)
    await waitFor(() => expect(rings).toBeGreaterThan(0))
  })

  it('a click with no size to measure sends nothing', async () => {
    const map = await openMap()
    fireEvent.click(map, { clientX: 10, clientY: 10 }) // jsdom: a 0 x 0 box
    expect(asked('bed_mesh_pick')).toHaveLength(0)
  })
})

describe('the same map works on the recorded bed in print details', () => {
  // MUTATION: pass only `view.mesh` (the bare grid) to the dialog, dropping meshData -> red (no extent, no probed points).
  it('opens from "Turn it over" with the whole recorded mesh and reads a height', async () => {
    answers['job_bed'] = {
      title: 'The bed it printed on',
      state: 'captured',
      words: null,
      mesh: GRID,
      meshData: data,
      profile: 'adaptive',
      whenNote: 'This is the bed as it was when the print began.',
    }
    render(<BedCard printerId="sv08" printId="p1" hint={{ title: 'The bed it printed on', state: 'captured', words: null }} />)
    await screen.findByTestId('mesh-preview')
    fireEvent.click(screen.getByRole('button', { name: 'Turn it over' }))
    expect(asked('bed_mesh_display')[0].args.mesh).toEqual(data)
    fireEvent.click(await screen.findByTestId('bed-view-map'))
    const map = screen.getByTestId('bed-map')
    map.getBoundingClientRect = () => ({ left: 0, top: 0, width: 300, height: 150, right: 300, bottom: 150, x: 0, y: 0, toJSON: () => ({}) }) as DOMRect
    fireEvent.click(map, { clientX: 20, clientY: 20 })
    await waitFor(() => expect(screen.getByTestId('bed-map-readout').textContent).toContain('+0.200 mm'))
    // The recorded bed can be compared with the printer's other prints too.
    expect(screen.getByTestId('bed-compare')).toBeTruthy()
  })
})

describe('the numbers and the choices', () => {
  it('shows the verdict, the five numbers and the sentences exactly as Rust wrote them', async () => {
    render(<MeshDialog data={data} onClose={() => {}} />)
    expect((await screen.findByTestId('bed-verdict')).textContent).toBe('Range 0.400 mm: very uneven; worth levelling the bed before a big print.')
    expect(screen.getByText('-0.200 mm')).toBeTruthy()
    expect(screen.getByText('Over 6 points (3 × 2).')).toBeTruthy()
    expect(screen.getByTestId('bed-summary').textContent).toContain('across 3 × 2 measurements')
    expect(screen.getByTestId('bed-scale').textContent).toContain('+0.100')
    await waitFor(() => expect(screen.getByTestId('bed-height-words').textContent).toBe('heights drawn 100× real'))
    expect(screen.getByTestId('bed-source-note').textContent).toContain('Smoothed:')
  })

  // MUTATION: wire Probed only to the wrong word, or forget to re-ask Rust when it changes -> red.
  it('asks Rust again for the probed-only surface, with tilt removed, and each time says what it chose', async () => {
    render(<MeshDialog data={data} onClose={() => {}} />)
    await screen.findByTestId('bed-verdict')
    expect(asked('bed_mesh_display')[0].args).toMatchObject({ source: 'smoothed', removeTilt: false, earlier: null, earlierName: null })
    fireEvent.click(screen.getByTestId('bed-source-probed'))
    await waitFor(() => expect(lastAsked('bed_mesh_display').args.source).toBe('probed'))
    fireEvent.click(screen.getByTestId('bed-remove-tilt'))
    await waitFor(() => expect(lastAsked('bed_mesh_display').args).toMatchObject({ source: 'probed', removeTilt: true }))
  })

  // MUTATION: offer the surface choice when the printer sent no measured points -> red.
  it('offers the surface choice and the points toggle only when the printer sent measured points', async () => {
    answers['bed_mesh_display'] = display({ hasProbed: false, sourceNote: null, points: [] })
    render(<MeshDialog data={{ mesh: GRID, min: [0, 0], max: [200, 100] }} onClose={() => {}} />)
    await screen.findByTestId('bed-verdict')
    expect(screen.queryByTestId('bed-source-probed')).toBeNull()
    expect(screen.queryByTestId('bed-show-points')).toBeNull()
    expect(screen.getByTestId('bed-remove-tilt')).toBeTruthy()
  })

  // MUTATION: ignore the checkbox (draw the dots whatever it says) -> red.
  it('hides the measured dots when told to, on the map and on the 3D view', async () => {
    render(<MeshDialog data={data} onClose={() => {}} />)
    await waitFor(() => expect(surfaceArcs).toBeGreaterThan(0))
    fireEvent.click(screen.getByTestId('bed-show-points'))
    surfaceArcs = 0
    fireEvent.click(screen.getByTestId('bed-view-map'))
    await waitFor(() => expect(pixels).not.toBeNull())
    expect(arcs).toBe(0)
    fireEvent.click(screen.getByTestId('bed-view-3d'))
    await screen.findByTestId('bed-surface')
    expect(surfaceArcs).toBe(0)
  })

  it('says so, in words, when there is nothing to draw', async () => {
    answers['bed_mesh_display'] = null
    render(<MeshDialog data={data} onClose={() => {}} />)
    expect((await screen.findByTestId('bed-none')).textContent).toBe('There is no bed mesh to show.')
  })
})

describe('compare with an earlier print', () => {
  const list = { items: [{ attemptId: 'a2', title: '21 Oct 23:22 · Saxon_Helmet' }, { attemptId: 'a1', title: '14 Oct 10:00 · a' }], problem: null }
  const earlierMesh: BedMeshData = { mesh: [[0, 0, 0], [0, 0, 0]], min: [0, 0], max: [200, 100] }

  // MUTATION: ask the hub for the list on opening instead of on Compare, or never pass the chosen mesh to `bed_mesh_display` -> red.
  it('asks the hub only when Compare is used, then shows the change since the chosen print and can stop', async () => {
    answers['bed_mesh_earlier'] = list
    answers['bed_mesh_compare'] = { earlier: earlierMesh, problem: null, note: null }
    render(<MeshDialog data={data} printerId="sv08" onClose={() => {}} />)
    await screen.findByTestId('bed-verdict')
    expect(asked('bed_mesh_earlier')).toHaveLength(0)

    fireEvent.click(screen.getByTestId('bed-compare'))
    expect(asked('bed_mesh_earlier')[0].args).toEqual({ printerId: 'sv08' })
    const menu = await screen.findByTestId('bed-compare-list')
    expect(menu.textContent).toContain('21 Oct 23:22 · Saxon_Helmet')

    answers['bed_mesh_display'] = display({ isDifference: true, points: [], verdict: 'Largest change 0.050 mm: a noticeable change; worth measuring again before a big print.' })
    fireEvent.click(screen.getByText('21 Oct 23:22 · Saxon_Helmet'))
    await waitFor(() => expect(screen.getByTestId('bed-compare').textContent).toBe('Comparing with 21 Oct 23:22 · Saxon_Helmet'))
    expect(asked('bed_mesh_compare')[0].args).toEqual({ mesh: data, source: 'smoothed', removeTilt: false, attemptId: 'a2' })
    await waitFor(() => expect(lastAsked('bed_mesh_display').args).toMatchObject({ earlier: earlierMesh, earlierName: 'the start of the print on 21 Oct 23:22 · Saxon_Helmet' }))
    await waitFor(() => expect(screen.getByTestId('bed-verdict').textContent).toContain('Largest change 0.050 mm'))
    // the toggle for measured points is off while comparing
    expect(screen.getByTestId('bed-show-points')).toHaveProperty('disabled', true)

    answers['bed_mesh_display'] = display()
    fireEvent.click(screen.getByTestId('bed-compare-stop'))
    await waitFor(() => expect(lastAsked('bed_mesh_display').args).toMatchObject({ earlier: null, earlierName: null }))
    expect(screen.getByTestId('bed-compare').textContent).toBe("Compare with an earlier print's bed")
  })

  it('says why there is nothing to compare with, using the hub-side words', async () => {
    answers['bed_mesh_earlier'] = { items: [], problem: 'No earlier meshes are recorded for this printer to compare with.' }
    render(<MeshDialog data={data} printerId="sv08" onClose={() => {}} />)
    await screen.findByTestId('bed-verdict')
    fireEvent.click(screen.getByTestId('bed-compare'))
    expect((await screen.findByTestId('bed-compare-problem')).textContent).toBe('No earlier meshes are recorded for this printer to compare with.')
    expect(screen.queryByTestId('bed-compare-list')).toBeNull()
  })

  it('shows the problem and does not start comparing when the chosen print cannot be used', async () => {
    answers['bed_mesh_earlier'] = list
    answers['bed_mesh_compare'] = { earlier: null, problem: "That print's mesh covers a different part of the bed from today's, so there is nothing to compare.", note: null }
    render(<MeshDialog data={data} printerId="sv08" onClose={() => {}} />)
    await screen.findByTestId('bed-verdict')
    fireEvent.click(screen.getByTestId('bed-compare'))
    fireEvent.click(await screen.findByText('14 Oct 10:00 · a'))
    expect((await screen.findByTestId('bed-compare-problem')).textContent).toContain('covers a different part of the bed')
    expect(screen.getByTestId('bed-compare').textContent).toBe("Compare with an earlier print's bed")
    expect(screen.queryByTestId('bed-compare-stop')).toBeNull()
  })

  it('offers no compare where there is no printer to ask about', async () => {
    render(<MeshDialog data={data} onClose={() => {}} />)
    await screen.findByTestId('bed-verdict')
    expect(screen.queryByTestId('bed-compare')).toBeNull()
  })
})

describe('the 3D view', () => {
  // MUTATION: ignore `heightScale` in `meshScene`, or draw the points off the surface -> red.
  it('scales the height with the slider and puts the measured points on the surface', () => {
    const mesh = [[0, 0, 0], [0.1, 0.1, 0.1], [0.2, 0.2, 0.2]]
    const stats = meshStats(mesh)!
    const view = { yaw: -0.6, pitch: 0.8 }
    const plain = meshScene(mesh, stats, view, 1000, 600)
    const doubled = meshScene(mesh, stats, view, 1000, 600, 0.06, 70, { heightScale: 2 })
    const span = (qs: { corners: [number, number][] }[]) => {
      const ys = qs.flatMap((q) => q.corners.map((c) => c[1]))
      return Math.max(...ys) - Math.min(...ys)
    }
    expect(span(plain.quads)).not.toBeCloseTo(span(doubled.quads), 3)
    expect(plain.dots).toHaveLength(0)

    // A measured point at a bed corner, at the surface's own height there, lands on that corner of the surface.
    const withDot = meshScene(mesh, stats, view, 1000, 600, 0.06, 70, {
      points: [{ x: 0, y: 0, z: 0 }],
      extent: { min: [0, 0], max: [200, 100] },
    })
    expect(withDot.dots).toHaveLength(1)
    const corner = withDot.quads.flatMap((q) => q.corners).filter(([x, y]) => Math.abs(x - withDot.dots[0].x) < 0.5 && Math.abs(y - withDot.dots[0].y) < 0.5)
    expect(corner.length).toBeGreaterThan(0)
    // The dot never changes how the surface is fitted to the box.
    expect(withDot.quads.map((q) => q.corners)).toEqual(plain.quads.map((q) => q.corners))
  })

  it('draws the surface with its measured points by default', async () => {
    render(<MeshDialog data={data} onClose={() => {}} />)
    await screen.findByTestId('bed-surface')
    await waitFor(() => expect(surfaceArcs).toBeGreaterThan(0))
  })
})
