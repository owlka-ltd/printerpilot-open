// LIVE LAYERS and LAYERS OF A PRINT (review gap 4). Pins: the printer page's row opens the G-code the hub KEEPS of the
// print (not the model), following the printer at the layer printing now and in the filament colour; the row waits while
// the hub is still getting the G-code and is absent when it keeps none; a job and a printer file offer "Layers" the same
// way. MUTATIONS at the bottom.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
let printFiles: unknown = null
let liveLayer = { layer: 187, sentence: 'Printing layer 187 of 302.', note: 'This follows the layer the printer reports, not where the nozzle is inside it.' }
const rail = (low: number, layer: number, single: boolean) => ({
  low, layer, single, sentence: `Layer ${layer} of 302`, band: null, time: null, clipLow: null, onlyLabel: 'This layer only',
  lowLabel: `Lowest layer shown: ${low}`, highLabel: `Highest layer shown: ${layer}`,
})
const legend = (key: number, title: string) => ({ key, title, hex: '#2f9e5a', lengthText: '', shareText: '', known: true })
const scheme = (id: string, title: string, field: number) => ({ id, title, field, scalar: false, heading: title.toUpperCase(), footer: '', rows: [legend(0, title)], onlyDrawn: false, gradient: null })
const layersView = {
  heading: 'Corkscrew tree ×6', layerCount: 302, layers: Array.from({ length: 302 }, (_, i) => ({ top: String(i + 1), bottom: '', sentence: `Layer ${i + 1} of 302` })),
  lineType: [legend(0, 'Outer wall')], filament: [legend(0, 'Filament 1')], schemes: [scheme('lineType', 'Line type', 6), scheme('filament', 'Filament', 7)], stride: 9,
  reading: null, hasNumbers: false, travel: legend(98, 'Travel'), wipe: legend(99, 'Wipe'), hasTravel: false, plate: null, bedNote: null,
  camera: { position: [0, 0, 1], target: [0, 0, 0], fov: 40, minDistance: 1, maxDistance: 9, sceneRadius: 1 }, notes: [], emptyLayer: '',
}
const tools = { slicerLabel: 'Slicer settings', cadLabel: 'Design', slicePath: null, sliceName: '', slicerNote: 'n', cadModelId: null, cadLookLabel: '', cadNewLabel: '', cadNote: null }

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args?: any) => {
    calls.push({ cmd, args })
    switch (cmd) {
      case 'print_files_read':
        return printFiles
      case 'viewer_open':
        return { heading: args.source.name, model: null, layers: { path: args.source.path, job: null, name: args.source.name }, first: 'layers', printerId: args.printerId, tools, nothing: null, noWebgl: 'No 3D here.', note: '' }
      case 'viewer_layers':
        return layersView
      case 'viewer_rail':
        return rail(args.low, args.layer, args.single)
      case 'viewer_live_layer':
        return liveLayer
      case 'picture':
        return { dataUrl: null, source: null, reason: 'none' }
      case 'printer_files':
        return {
          canStart: true, canQueue: true, canDelete: false, note: null,
          rows: [
            { path: 'tree.gcode', name: 'tree.gcode', detail: '3 MB', modifiedText: '', sizeBytes: 3, modifiedAt: 1, layers: { path: '/hub/kept/tree.gcode', name: 'tree.gcode' } },
            { path: 'cube.gcode', name: 'cube.gcode', detail: '1 MB', modifiedText: '', sizeBytes: 1, modifiedAt: 2, layers: null },
          ],
        }
      case 'printer_recent_jobs':
        return { heading: 'Recent prints', rows: [], canReprint: false, reprintButton: '' }
      default:
        return null
    }
  },
}))

import { keptLayers, liveLayersLine } from '../liveLayers'
import { ViewerSheet } from '../Viewer'
import { PrintLayersButton } from '../LayersButton'
import { PrinterFiles } from '../StartScreen'

beforeEach(() => {
  calls.length = 0
  printFiles = { gcode: { state: 'kept', path: '/hub/kept/corkscrew.gcode', name: 'Corkscrew tree x6.gcode' } }
})
afterEach(cleanup)

describe('what the hub keeps of a print', () => {
  it('reads the kept G-code, a G-code still coming, and none', () => {
    expect(keptLayers({ gcode: { state: 'kept', path: '/k/a.gcode', name: 'A.gcode' } })).toEqual({ state: 'kept', path: '/k/a.gcode', name: 'A.gcode' })
    expect(keptLayers({ gcode: { state: 'fetching', sentence: 'Copying it from the printer: 40%' } })).toEqual({ state: 'coming', sentence: 'Copying it from the printer: 40%' })
    expect(keptLayers({ gcode: { state: 'gone' } })).toEqual({ state: 'none' })
    expect(keptLayers(null)).toEqual({ state: 'none' })
  })
  it('says where the print is in the phone’s words', () => {
    expect(liveLayersLine({ state: 'kept', path: 'p', name: 'n' }, 'Layer 187 of 302')).toBe('Layer 187 of 302 · the nozzle is where it is now')
    expect(liveLayersLine({ state: 'coming', sentence: null }, null)).toBe('Getting the layers from the printer…')
  })
})

describe('the layer view follows the printer', () => {
  it('opens on the layer printing now, in the filament colour, and says so', async () => {
    render(<ViewerSheet source={{ kind: 'path', path: '/hub/kept/corkscrew.gcode', name: 'Corkscrew' }} printerId="sv08" live={{ printerId: 'sv08', file: 'Corkscrew tree x6.gcode' }} firstScheme="filament" onClose={() => {}} />)
    expect((await screen.findByTestId('layers-live-sentence')).textContent).toBe('Printing layer 187 of 302.')
    const asked = calls.find((c) => c.cmd === 'viewer_live_layer')!.args
    expect(asked).toEqual({ printerId: 'sv08', file: 'Corkscrew tree x6.gcode', count: 302 })
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'viewer_rail').pop()!.args).toMatchObject({ low: 1, layer: 187, single: false }))
    const picker = within(screen.getByTestId('viewer-scheme-picker'))
    expect(picker.getByRole('button', { name: 'Filament' }).getAttribute('aria-pressed')).toBe('true')
    // Line type is still one press away, inside Layers.
    expect(picker.getByRole('button', { name: 'Line type' }).getAttribute('aria-pressed')).toBe('false')
  })

  it('moving a layer by hand stops following; "Follow the print" brings it back', async () => {
    render(<ViewerSheet source={{ kind: 'path', path: '/hub/kept/corkscrew.gcode', name: 'Corkscrew' }} printerId="sv08" live={{ printerId: 'sv08', file: 'Corkscrew tree x6.gcode' }} firstScheme="filament" onClose={() => {}} />)
    await screen.findByTestId('layers-live-sentence')
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'viewer_rail').pop()!.args.layer).toBe(187))
    fireEvent.click(screen.getByLabelText('One layer down'))
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'viewer_rail').pop()!.args.layer).toBe(186))
    fireEvent.click(await screen.findByTestId('layers-follow'))
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'viewer_rail').pop()!.args.layer).toBe(187))
    expect(screen.queryByTestId('layers-follow')).toBeNull()
  })

  it('an ordinary preview has no live card and opens in line type, as before', async () => {
    render(<ViewerSheet source={{ kind: 'path', path: '/x/a.gcode', name: 'A' }} onClose={() => {}} />)
    const picker = within(await screen.findByTestId('viewer-scheme-picker'))
    expect(picker.getByRole('button', { name: 'Line type' }).getAttribute('aria-pressed')).toBe('true')
    expect(screen.queryByTestId('layers-live')).toBeNull()
    expect(calls.some((c) => c.cmd === 'viewer_live_layer')).toBe(false)
  })

  it('a printer that is not printing the file says so and is not followed', async () => {
    liveLayer = { layer: null as unknown as number, sentence: null as unknown as string, note: 'The printer is not printing this file now, so this is the whole print.' }
    render(<ViewerSheet source={{ kind: 'path', path: '/hub/kept/corkscrew.gcode', name: 'Corkscrew' }} printerId="sv08" live={{ printerId: 'sv08', file: 'Corkscrew tree x6.gcode' }} onClose={() => {}} />)
    await waitFor(() => expect(screen.getByTestId('layers-live').textContent).toContain('not printing this file now'))
    expect(screen.getByTestId('layers-live').textContent).toContain('NOT PRINTING')
    expect(screen.queryByTestId('layers-follow')).toBeNull()
    liveLayer = { layer: 187, sentence: 'Printing layer 187 of 302.', note: '' }
  })
})

describe('Layers on a job and on a printer’s file', () => {
  it('a job offers Layers when the hub keeps its G-code, opening the kept file', async () => {
    render(<PrintLayersButton printerId="sv08" file="Corkscrew tree x6.gcode" startedAt="2025-01-19T18:14:00+00:00" running={false} />)
    fireEvent.click(await screen.findByTestId('print-layers'))
    expect(calls.find((c) => c.cmd === 'print_files_read')!.args).toEqual({ printerId: 'sv08', file: 'Corkscrew tree x6.gcode', startedAt: '2025-01-19T18:14:00+00:00' })
    await waitFor(() => expect(calls.find((c) => c.cmd === 'viewer_open')?.args.source).toEqual({ kind: 'path', path: '/hub/kept/corkscrew.gcode', name: 'Corkscrew tree x6.gcode' }))
    // An ended print is not followed.
    await screen.findByTestId('viewer-scheme-picker')
    expect(screen.queryByTestId('layers-live')).toBeNull()
  })

  it('a job whose G-code is still coming says so; one the hub keeps none of offers nothing', async () => {
    printFiles = { gcode: { state: 'fetching', sentence: 'Copying the file from the printer…' } }
    const { unmount } = render(<PrintLayersButton printerId="sv08" file="a.gcode" startedAt={null} running={false} />)
    expect((await screen.findByTestId('print-layers-coming')).textContent).toContain('Copying the file from the printer…')
    unmount()
    printFiles = { gcode: { state: 'gone' } }
    render(<PrintLayersButton printerId="sv08" file="a.gcode" startedAt={null} running={false} />)
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'print_files_read').length).toBe(2))
    expect(screen.queryByTestId('print-layers')).toBeNull()
    expect(screen.queryByTestId('print-layers-coming')).toBeNull()
  })

  it('a printer file the hub keeps offers Layers; one it does not, offers none', async () => {
    render(<PrinterFiles printerId="sv08" onStart={() => {}} />)
    fireEvent.click(await screen.findByTestId('printer-file-layers-tree.gcode'))
    expect(screen.queryByTestId('printer-file-layers-cube.gcode')).toBeNull()
    await waitFor(() => expect(calls.find((c) => c.cmd === 'viewer_open')?.args.source.path).toBe('/hub/kept/tree.gcode'))
  })
})

// MUTATIONS (each run red, then restored):
//  * PrinterPage / LayersButton opening `resolveModel` (the model) instead of the kept G-code: "opening the kept file" fails.
//  * LayersPane ignoring `live` (no viewer_live_layer poll): "opens on the layer printing now" fails.
//  * `useState(firstScheme ?? 'lineType')` -> `useState('lineType')`: the Filament assertion fails.
//  * the follow effect ignoring `follow`: "moving a layer by hand stops following" fails.
void act
