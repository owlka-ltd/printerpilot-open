// The viewer for a print with several objects on its plate. jsdom has no WebGL, so what is under test is the side panel and
// what the screen asks the hub; the drawing itself is pinned by copies3d.test.ts and plate-layout.test.ts.
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

type Call = { cmd: string; args: Record<string, unknown> }
let calls: Call[] = []
let plate: unknown = null
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: Record<string, unknown> = {}) => {
    calls.push({ cmd, args })
    if (cmd === 'viewer_open')
      return {
        heading: 'Dragon', first: 'model', model: { path: '/m/d.3mf', adaptJob: null, name: 'd' }, layers: null, printerId: 'u1', noWebgl: 'No 3D here.', nothing: null,
        tools: { slicerLabel: 'S', cadLabel: 'C', slicePath: null, sliceName: '', slicerNote: '', cadModelId: null, cadLookLabel: '', cadNote: null, cadNewLabel: '' },
      }
    if (cmd === 'viewer_model')
      return {
        heading: 'Dragon', parts: [], leftOut: null, extent: { width: 30, depth: 40, height: 20, minX: 0, minY: 0, minZ: 0 }, sizeText: null, simplified: null, coloursNeeded: 1,
        printers: [{ id: 'u1', name: 'U1', note: null }],
        colours: { printerId: 'u1', printerName: 'U1', basis: 'noPrinter', defaults: [], note: null, loaded: [], library: [], palette: [] },
        problem: null,
        stage: {
          printerId: 'u1', plate: { width: 270, depth: 270, source: 'hub', sentence: 'U1 plate 270 x 270 mm', tooBig: false }, bedNote: null,
          fitSentence: 'Fits 36 on the U1.', colourSentence: null, placement: { holder: [0, 0, 0], turn: 0 }, camera: {},
        },
      }
    if (cmd === 'plate_layout') return plate
    return null
  },
}))

import { ViewerSheet } from '../Viewer'

const copy = (n: number, skipped = false) => ({ name: `c${n}`, x: 20 * n, y: 30, rotation_deg: 0, scale: 0.6, skipped })
const source = { kind: 'path' as const, path: '/m/d.3mf', name: 'd', plate: { printerId: 'u1', file: 'Dragon.gcode', startedAt: '2026-10-22T10:00:00Z' } }

beforeEach(() => {
  calls = []
})
afterEach(cleanup)

describe('a print with several copies', () => {
  // MUTATION: in Viewer.tsx drop the `copies &&` caption block, or stop sending the plate ref -> red.
  it('asks the hub where the copies are, says how many (and how many are skipped), and drops the does-it-fit verdict', async () => {
    plate = { available: true, scale: 0.6, instances: [copy(1), copy(2), copy(3, true), copy(4, true)] }
    render(<ViewerSheet source={source} printerId="u1" onClose={() => {}} />)
    expect((await screen.findByTestId('viewer-copies')).textContent).toBe('4 copies on the plate, each where it prints. 2 skipped, shown in grey.')
    expect(screen.queryByTestId('viewer-fit')).toBeNull()
    expect(calls.find((c) => c.cmd === 'plate_layout')!.args).toEqual({ printerId: 'u1', file: 'Dragon.gcode', startedAt: '2026-10-22T10:00:00Z' })
  })
  it('says no second sentence when nothing is skipped', async () => {
    plate = { available: true, instances: [copy(1), copy(2)] }
    render(<ViewerSheet source={source} printerId="u1" onClose={() => {}} />)
    expect((await screen.findByTestId('viewer-copies')).textContent).toBe('2 copies on the plate, each where it prints.')
  })
})

describe('the viewer as it always was', () => {
  // MUTATION: change `instances.length >= 2` in drawsCopies to `>= 1` -> the single-copy case goes red.
  it.each([
    ['a hub with no such route (null)', null],
    ['available: false', { available: false, why: 'no gcode' }],
    ['a single object', { available: true, instances: [copy(1)] }],
  ])('%s keeps the fit verdict and shows no copies sentence', async (_n, answer) => {
    plate = answer
    render(<ViewerSheet source={source} printerId="u1" onClose={() => {}} />)
    expect((await screen.findByTestId('viewer-fit')).textContent).toBe('Fits 36 on the U1.')
    await waitFor(() => expect(calls.some((c) => c.cmd === 'plate_layout')).toBe(true))
    expect(screen.queryByTestId('viewer-copies')).toBeNull()
  })
  it('a source with no plate never asks the hub for a layout', async () => {
    plate = { available: true, instances: [copy(1), copy(2)] }
    render(<ViewerSheet source={{ kind: 'path', path: '/m/d.3mf', name: 'd' }} printerId="u1" onClose={() => {}} />)
    await screen.findByTestId('viewer-fit')
    expect(calls.some((c) => c.cmd === 'plate_layout')).toBe(false)
  })
})
