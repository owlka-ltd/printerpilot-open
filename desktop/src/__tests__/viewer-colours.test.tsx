// The viewer's "Colours" button and "Customize colours" panel, with a fake hub. The default (what each colour starts as) is
// decided in Rust (viewer/tests.rs `handy_colours`); these pin what the screen does with it.
// jsdom has no WebGL, so the canvas says so in words and the side panel is what is under test: nothing here is drawn.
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

import type { ViewerColourPlan } from '../api'
import { ViewerSheet } from '../Viewer'

const palette = ['#FFFFFF', '#E53935'].map((hex, i) => ({ hex, name: ['White', 'Red'][i] }))
const plan = (over: Partial<ViewerColourPlan> = {}): ViewerColourPlan => ({
  printerId: 'u1',
  printerName: 'U1',
  defaults: ['#D81B1B', '#1E4FD8'],
  loaded: [{ hex: '#D81B1B', name: 'Red PLA' }, { hex: '#1E4FD8', name: 'Blue PLA' }],
  library: [{ hex: '#222222', name: 'Black (SV08)' }],
  palette,
  ...over,
})
const part = (hex: string) => ({ hex, fileColour: hex, label: hex, vertexCount: 0, triangleCount: 0, vertices: '', indices: '' })

function fakeHub(first: ViewerColourPlan, other?: ViewerColourPlan) {
  handler = (cmd) => {
    if (cmd === 'viewer_open')
      return {
        heading: 'Cube',
        first: 'model',
        model: { path: '/a.3mf', adaptJob: null, name: 'a' },
        layers: null,
        printerId: 'u1',
        noWebgl: 'No 3D here.',
        nothing: null,
        tools: { slicerLabel: 'Slicer settings', cadLabel: 'CAD options', slicePath: null, sliceName: '', slicerNote: '', cadModelId: null, cadLookLabel: '', cadNote: null, cadNewLabel: '' },
      }
    if (cmd === 'viewer_model')
      return {
        heading: 'Cube',
        parts: [part('#FF0000'), part('#0000FF')],
        leftOut: null,
        extent: null,
        sizeText: null,
        simplified: null,
        coloursNeeded: 2,
        printers: [{ id: 'u1', name: 'U1', note: null }, { id: 'sv08', name: 'SV08', note: null }],
        colours: first,
        problem: null,
        stage: { printerId: 'u1', plate: null, bedNote: null, fitSentence: null, colourSentence: null, placement: { holder: [0, 0, 0], turn: 0 }, camera: {} },
      }
    if (cmd === 'viewer_colours') return other ?? first
    if (cmd === 'viewer_stage') return { printerId: 'sv08', plate: null, bedNote: null, fitSentence: null, colourSentence: null, placement: { holder: [0, 0, 0], turn: 0 }, camera: {} }
    return null
  }
}

const chosen = (i: number) => screen.getByTestId(`viewer-colour-chosen-${i}`).getAttribute('data-hex')
async function open() {
  render(<ViewerSheet source={{} as never} printerId="u1" onClose={() => {}} />)
  fireEvent.click(await screen.findByTestId('viewer-colours'))
}

// Node 26's own half-built `localStorage` shadows jsdom's here, so the screen is given a plain in-memory one.
beforeEach(() => {
  calls = []
  const data = new Map<string, string>()
  vi.stubGlobal('localStorage', { getItem: (k: string) => data.get(k) ?? null, setItem: (k: string, v: string) => void data.set(k, v), removeItem: (k: string) => void data.delete(k), clear: () => data.clear() })
})
afterEach(cleanup)

describe('Customize colours', () => {
  it('starts each colour as the plan says, and offers loaded, library and palette', async () => {
    fakeHub(plan())
    await open()
    expect(chosen(0)).toBe('#D81B1B')
    expect(chosen(1)).toBe('#1E4FD8')
    expect(screen.getByTestId('viewer-colour-loaded')).toBeTruthy()
    expect(screen.getByTestId('viewer-colour-library')).toBeTruthy()
    expect(screen.getByTestId('viewer-colour-palette').children.length).toBe(2)
    expect(screen.getByText('LOADED IN U1')).toBeTruthy()
  })

  // MUTATION: make Reset set the edit to the file colours instead of {} -> the row shows #FF0000, red.
  it('Reset goes back to the printers default, and Confirm then forgets', async () => {
    fakeHub(plan())
    await open()
    fireEvent.click(screen.getByTestId('viewer-colour-row-1'))
    fireEvent.click(screen.getByLabelText('Red #E53935'))
    expect(chosen(1)).toBe('#E53935')
    expect(chosen(0)).toBe('#D81B1B')
    fireEvent.click(screen.getByTestId('viewer-colour-confirm'))
    expect(localStorage.getItem('viewer.colours.v1')).toContain('#E53935')
    fireEvent.click(screen.getByTestId('viewer-colours'))
    fireEvent.click(screen.getByTestId('viewer-colour-reset'))
    expect(chosen(1)).toBe('#1E4FD8')
    fireEvent.click(screen.getByTestId('viewer-colour-confirm'))
    expect(localStorage.getItem('viewer.colours.v1')).toBe('{}')
  })

  // MUTATION: drop the `load` effect in ModelPane -> the reopened viewer shows the default again, red.
  it('a confirmed choice is remembered for the file and printer when the viewer is opened again', async () => {
    fakeHub(plan())
    await open()
    fireEvent.click(screen.getByTestId('viewer-colour-row-0'))
    fireEvent.click(screen.getByLabelText('White #FFFFFF'))
    fireEvent.click(screen.getByTestId('viewer-colour-confirm'))
    cleanup()
    await open()
    await waitFor(() => expect(chosen(0)).toBe('#FFFFFF'))
    expect(chosen(1)).toBe('#1E4FD8')
  })

  it('closing without Confirm puts back what was confirmed and remembers nothing', async () => {
    fakeHub(plan())
    await open()
    fireEvent.click(screen.getByLabelText('White #FFFFFF'))
    expect(chosen(0)).toBe('#FFFFFF')
    fireEvent.click(screen.getByTestId('viewer-colour-close'))
    fireEvent.click(screen.getByTestId('viewer-colours'))
    expect(chosen(0)).toBe('#D81B1B')
    expect(localStorage.getItem('viewer.colours.v1')).toBeNull()
  })

  it('keeps the files own colours on a several-slot printer, and Reset returns to them', async () => {
    const own = ['#FF69B4', '#1E6FD9']
    fakeHub(plan({ defaults: own, loaded: [{ hex: '#DE4343', name: 'Red PLA' }, { hex: '#4A0E14', name: 'Dark PLA' }] }))
    await open()
    expect([chosen(0), chosen(1)]).toEqual(own)
    fireEvent.click(screen.getByLabelText('Red PLA #DE4343'))
    expect(chosen(0)).toBe('#DE4343')
    fireEvent.click(screen.getByTestId('viewer-colour-reset'))
    expect([chosen(0), chosen(1)]).toEqual(own)
  })

  it('another printer brings its own default and its own memory', async () => {
    fakeHub(plan(), plan({ printerId: 'sv08', printerName: 'SV08', defaults: ['#3A7D44', '#3A7D44'], loaded: [{ hex: '#3A7D44', name: 'Green' }] }))
    await open()
    fireEvent.click(screen.getByLabelText('White #FFFFFF'))
    fireEvent.click(screen.getByTestId('viewer-colour-confirm'))
    fireEvent.change(screen.getByTestId('viewer-printer'), { target: { value: 'sv08' } })
    await waitFor(() => expect(calls.some((c) => c.cmd === 'viewer_colours' && c.args.printerId === 'sv08')).toBe(true))
    fireEvent.click(screen.getByTestId('viewer-colours'))
    await waitFor(() => expect(chosen(0)).toBe('#3A7D44'))
  })
})
