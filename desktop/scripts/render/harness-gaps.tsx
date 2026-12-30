// A browser harness for LOOKING at the Mac gaps (review section 3) next to the phone: the live layer view following a
// print, copies / fill / size inside the 3D viewer, the "Add this link?" sheet and a printer's files searched and sorted.
// The real components are drawn; Tauri's `invoke` is a fake answering MOCK data. NOTHING HERE TALKS TO A HUB OR A PRINTER.
//
// Scenario from ?s=: layers, copies, link, files.
import React from 'react'
import { createRoot } from 'react-dom/client'
import '../../src/theme.css'
import { ViewerSheet } from '../../src/Viewer'
import { LinkImport } from '../../src/LinkImport'
import { PrinterFiles } from '../../src/StartScreen'

const s = new URLSearchParams(location.search).get('s') ?? 'layers'
const legend = (key: number, title: string, hex: string) => ({ key, title, hex, lengthText: '12.4 m', shareText: '41%', known: true })
const scheme = (id: string, title: string, field: number, rows: ReturnType<typeof legend>[]) => ({ id, title, field, scalar: false, heading: title.toUpperCase() + ' · WHOLE PRINT', footer: '', rows, onlyDrawn: false, gradient: null })
const layersView = {
  heading: 'Corkscrew tree ×6', layerCount: 302,
  layers: Array.from({ length: 302 }, (_, i) => ({ top: String(i + 1), bottom: (0.2 * (i + 1)).toFixed(2), sentence: `Layer ${i + 1} of 302 · Z ${(0.2 * (i + 1)).toFixed(2)} mm` })),
  lineType: [], filament: [],
  schemes: [
    scheme('lineType', 'Line type', 7, [legend(0, 'Outer wall', '#ff7d38'), legend(1, 'Inner wall', '#ffd45c'), legend(2, 'Sparse infill', '#b03a2e')]),
    scheme('filament', 'Filament', 8, [legend(0, 'Filament 1 · Green PLA', '#2f9e5a')]),
  ],
  stride: 9, reading: null, hasNumbers: false, travel: legend(98, 'Travel', '#888'), wipe: legend(99, 'Wipe', '#999'), hasTravel: true,
  plate: { width: 500, depth: 500, source: 'hub', sentence: 'SV08 Max plate 500 × 500 mm', tooBig: false }, bedNote: null,
  camera: { position: [0, 300, 400], target: [0, 20, 0], fov: 40, minDistance: 50, maxDistance: 2000, sceneRadius: 260 }, notes: [], emptyLayer: '',
}
const tools = { slicerLabel: 'Slicer settings', cadLabel: 'Change the model', slicePath: null, sliceName: '', slicerNote: 'This is already sliced.', cadModelId: null, cadLookLabel: '', cadNewLabel: '', cadNote: null }
const egg = 'data:image/svg+xml;base64,' + btoa('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 60"><rect width="80" height="60" fill="#eef1f2"/><ellipse cx="40" cy="32" rx="14" ry="18" fill="#2f9e5a"/></svg>')
const file = (name: string, size: number, at: number, kept = false) => ({
  path: `gcodes/${name}`, name, detail: `${(size / 1e6).toFixed(1)} MB`, modifiedText: new Date(at * 1000).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }),
  sizeBytes: size, modifiedAt: at, layers: kept ? { path: `/hub/kept/${name}`, name } : null,
})
const now = Math.floor(Date.now() / 1000)
let copiesShown = s === 'copies' ? 9 : 1

;(window as any).__TAURI_INTERNALS__ = {
  transformCallback: () => 0,
  invoke: async (cmd: string, args: any) => {
    switch (cmd) {
      case 'viewer_open':
        return s === 'layers'
          ? { heading: 'Corkscrew tree ×6', model: null, layers: { path: args.source.path, job: null, name: args.source.name }, first: 'layers', printerId: 'sv08', tools, nothing: null, noWebgl: 'No 3D here.', note: '' }
          : { heading: args.source.name, model: { path: args.source.path, adaptJob: null, name: args.source.name }, layers: null, first: 'model', printerId: args.printerId ?? 'u1', tools: { ...tools, slicePath: args.source.path, sliceName: args.source.name }, nothing: null, noWebgl: 'No 3D here.', note: '' }
      case 'viewer_layers':
        return layersView
      case 'viewer_layer_window':
        return { stride: 9, reading: null, segments: '', segmentCount: 0, layerStarts: [], next: null, loaded: 302, loadingText: '', stillLoading: '', notes: [], problem: null }
      case 'viewer_rail':
        return { low: args.low, layer: args.layer, single: args.single, sentence: `Layer ${args.layer} of 302 · Z ${(0.2 * args.layer).toFixed(2)} mm · 0.20 mm thick`, band: null, time: 'About 1 h 48 m of printing left above this layer', clipLow: null, onlyLabel: 'This layer only', lowLabel: '', highLabel: '' }
      case 'viewer_live_layer':
        return { layer: 187, sentence: 'Printing layer 187 of 302.', note: 'This follows the layer the printer reports, not where the nozzle is inside it.' }
      case 'viewer_model':
        return {
          heading: 'Egg fidget', parts: [], leftOut: null, extent: { width: 34, depth: 34, height: 46, minX: 0, minY: 0, minZ: 0 }, sizeText: '34 × 34 × 46 mm', simplified: null, coloursNeeded: 1,
          printers: [{ id: 'u1', name: 'Snapmaker U1', note: null }, { id: 'sv08', name: 'SV08 Max', note: null }],
          colours: { printerId: 'u1', printerName: 'Snapmaker U1', basis: 'noPrinter', defaults: [], note: null, loaded: [], library: [], palette: [] },
          problem: null,
          stage: { printerId: 'u1', plate: { width: 270, depth: 270, source: 'hub', sentence: 'Snapmaker U1 plate 270 × 270 mm', tooBig: false }, bedNote: null, fitSentence: 'Fits 36 on the U1.', colourSentence: null, placement: { holder: [0, 0, 0], turn: 0 }, camera: { position: [0, 200, 300], target: [0, 0, 0], fov: 40, minDistance: 20, maxDistance: 2000, sceneRadius: 150 } },
        }
      case 'viewer_copies':
        copiesShown = args.fill ? 36 : args.count
        return args.count > 36
          ? { path: null, placed: 1, label: '1 copy', note: null, problem: 'Only 36 fit on the Snapmaker U1’s plate.', offer: 36, unavailable: false }
          : { path: `/hub/plates/egg x${copiesShown}.3mf`, placed: copiesShown, label: `${copiesShown} copies`, note: `${copiesShown} copies laid out on the Snapmaker U1, 8 mm apart.`, problem: null, offer: null, unavailable: false }
      case 'link_review':
        return {
          url: args.url.trim(), site: 'MakerWorld',
          known: ['A link to a page on MakerWorld. No model file has been downloaded.', 'Adding it saves a bookmark: the address, title, author, licence. Not a copy of the page.'],
          unknown: ['Which file you will download from it, and which printer that file was prepared for.', 'The licence, so check the page before you sell prints of it.'],
          addButton: 'Add to Library', notNowButton: 'Not now',
        }
      case 'printer_files':
        return {
          canStart: true, canDelete: true, note: null,
          rows: [
            file('Corkscrew_tree_x6_SV08Max.gcode', 14_200_000, now - 3600, true),
            file('Spinner_red_x12.gcode', 9_100_000, now - 86400),
            file('Tree_topper_star.gcode', 2_300_000, now - 3 * 86400, true),
            file('Benchy.gcode', 4_800_000, now - 9 * 86400),
            file('Air_vent_clip.gcode', 1_100_000, now - 20 * 86400),
            file('Corkscrew_tree_single.gcode', 2_500_000, now - 2 * 86400, true),
          ],
        }
      case 'printer_recent_jobs':
        return { heading: 'Recent prints', rows: [], canReprint: false, reprintButton: '' }
      case 'picture':
      case 'printer_file_picture':
        return { dataUrl: egg, source: 'model', reason: null }
      default:
        return null
    }
  },
}

function Shell({ children }: { children: React.ReactNode }) {
  return <div style={{ padding: 28, background: 'var(--bg, #f3f7f4)', minHeight: '100vh', boxSizing: 'border-box' }}>{children}</div>
}
const root = createRoot(document.getElementById('root')!)
if (s === 'layers') root.render(<ViewerSheet source={{ kind: 'path', path: '/hub/kept/corkscrew.gcode', name: 'Corkscrew tree ×6' }} printerId="sv08" live={{ printerId: 'sv08', file: 'Corkscrew_tree_x6_SV08Max.gcode' }} firstScheme="filament" onClose={() => {}} />)
if (s === 'copies') root.render(<ViewerSheet source={{ kind: 'path', path: '/m/egg.3mf', name: 'Egg fidget' }} onClose={() => {}} />)
if (s === 'link') root.render(<Shell><LinkImport url="https://makerworld.com/en/models/1781234-corkscrew-tree" onClose={() => {}} onArrived={() => {}} /></Shell>)
if (s === 'files') root.render(<Shell><div style={{ maxWidth: 820 }}><PrinterFiles printerId="sv08" onStart={() => {}} /></div></Shell>)

const until = async (sel: string) => {
  for (let i = 0; i < 100; i++) {
    const el = document.querySelector(sel) as HTMLElement | null
    if (el) return el
    await new Promise((r) => setTimeout(r, 50))
  }
  throw new Error(`never saw ${sel}`)
}
if (s === 'copies') {
  // As a person would: eight presses of + (one ask), then the plate comes back.
  const more = await until('[aria-label="One copy more"]')
  for (let i = 0; i < 8; i++) more.click()
}
if (s === 'files') {
  const input = (await until('[data-testid="printer-files-search"]')) as HTMLInputElement
  const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
  set.call(input, 'tree')
  input.dispatchEvent(new Event('input', { bubbles: true }))
}
