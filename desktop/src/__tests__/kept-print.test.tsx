// A print's render ALWAYS opens something useful. With no Library model it opens the print's own kept G-code in Make, and "Find
// the original" offers candidates; picking one links it and opens that model with "Printed at N%".
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
let handlers: Record<string, (args: any) => unknown> = {}
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args?: any) => {
    calls.push({ cmd, args })
    // The Printers screen reads cards and Needs-you rows in one call; these tests only supply the cards.
    if (cmd === 'printers_screen' && handlers.printers && !handlers.printers_screen) return { cards: await handlers.printers(args), needsYou: [] }
    const h = handlers[cmd]
    if (!h) {
      if (cmd === 'picture') return { dataUrl: null, source: null, reason: 'none' }
      if (cmd === 'thumbnail') return null
      if (cmd === 'printer_snapshot') return 'data:image/jpeg;base64,AAAA'
      if (cmd === 'job_picture') return 'data:image/jpeg;base64,BBBB'
      throw new Error(`unexpected command ${cmd}`)
    }
    return h(args)
  },
}))

import App from '../App'
import { printedAt, type ModelChoice, type PrinterCard } from '../api'

const camera = { printerId: 'sv08', printerName: 'SV08 Max', cameraId: 'cam1', name: 'Chamber', note: null, offline: false, stateWord: 'Printing', extra: false, choices: [] }
const running = (): PrinterCard => ({
  id: 'sv08', name: 'SV08 Max', group: 'onTrack', state_label: 'Printing', line: 'Layer 46 of 109', percent: 42,
  job_title: 'Dragon_Wing.gcode', can_start_now: false, why_not_startable: null, nozzle_c: 215, bed_c: 60, colour: null,
  running: true, print_name: 'Dragon_Wing', layer_text: 'Layer 46 of 109', eta_text: '1h 12m left', camera,
  no_camera_text: null, photo_key: 'sovol-sv08-max', can_control: true, stopped_with_job: false,
})
const model: ModelChoice = { id: 'm9', name: 'Dragon_Wing_full.3mf', format: '3MF', detail: '', problem: null, path: '/lib/Dragon_Wing_full.3mf' }
const inspection = { title: 'Dragon', subtitle: null, frameNote: '', tiles: [], slicerNote: null, warnings: [], notes: [], colours: [], parts: [], edit: null }
const keptFile = { kind: 'keptFile', path: '/hub/store/Dragon_Wing.gcode', name: 'Dragon_Wing.gcode', sourceSentence: 'No model is linked.' }
const found = {
  query: 'dragon wing',
  local: [
    { path: '/dl/Dragon_Wing_full.3mf', name: 'Dragon_Wing_full.3mf', where: 'Downloads', size: 2048000, libraryId: 'm9', score: 7, scale: 0.6, why: 'Same shape: this model at 60% is the size of what the print made.' },
    { path: '/dl/Other.3mf', name: 'Other.3mf', where: 'Desktop', size: 1000, libraryId: null, score: 2, scale: null, why: 'Shares the word dragon.' },
  ],
  online: [{ site: 'MakerWorld', title: 'Dragon Wing', url: 'https://makerworld.com/en/models/1', designer: 'Ann', pictureUrl: '/v1/print-files/online-picture/abc' }],
  onlineNote: null, shapeNote: null, printedSizeMm: null, searched: [],
}

function app(extra: Record<string, (a: any) => unknown> = {}) {
  handlers = {
    pair: () => ({ paired: true, viaRelay: false, needsACode: false, problem: null }),
    alerts_unread: () => 0,
    printers: () => [running()],
    hero_timeline: () => ({ phase: 'empty', title: null, sentence: null, canRetry: false, recordings: [], selectedJob: null, running: true, frames: [], selectedIndex: 0, flags: [], firstProblem: -1, layerRange: [0, 0], layerAxis: [], window: { fromMs: 0, toMs: null }, hasEarlier: false, hasLater: false, spanText: '', note: null, noFrameText: '', noLiveText: '' }),
    model_for_print: () => keptFile,
    gcode_settings: () => ({ rows: [['layer_height', '0.2'], ['wall_loops', '3']], count: 2 }),
    modelwork_library: () => ({ countText: '1 model', models: [model], stepFiles: [], designs: [], othersNote: null, unreadableNote: null, empty: null }),
    modelwork_inspect: () => inspection,
    ...extra,
  }
  render(<App />)
}

beforeEach(() => {
  calls.length = 0
})
afterEach(cleanup)

describe('a print with no Library model', () => {
  // MUTATION: in Hero.clickRender drop the `keptFile` branch -> falls to the else (render-unsure text), red.
  it('opens its kept G-code view on a render click, never the dead end', async () => {
    app()
    fireEvent.click(await screen.findByTestId('hero-render'))
    const view = await screen.findByTestId('kept-print-view')
    expect(within(view).getByTestId('kept-name').textContent).toBe('Dragon_Wing.gcode')
    expect(within(view).getByTestId('kept-original-missing').textContent).toBe('Original model not found yet')
    expect(within(view).getByTestId('find-original')).toBeTruthy()
    expect(within(view).getByTestId('kept-see-layers').textContent).toBe('See the layers')
    expect(screen.queryByTestId('render-unsure')).toBeNull()
    expect(screen.queryByTestId('open-make-anyway')).toBeNull()
    expect(document.body.textContent).not.toContain('No model in your Library')
    // the settings it was sliced with, read-only, from the kept file's path
    await waitFor(() => expect(screen.getAllByTestId('kept-setting').length).toBe(2))
    expect(calls.find((c) => c.cmd === 'gcode_settings')!.args).toEqual({ path: '/hub/store/Dragon_Wing.gcode' })
    // and nothing is searched until he asks
    expect(calls.some((c) => c.cmd === 'find_original')).toBe(false)
  })

  // MUTATION: in Hero.clickRender make 'keptFile' not `continue` the wait loop for a still-coming print -> never opens, red.
  it('while the hub is still getting the file it says so, then opens the kept file when it is there', async () => {
    let n = 0
    app({ model_for_print: () => (++n < 2 ? { kind: 'fetching', sentence: 'Getting it from the printer.' } : keptFile) })
    fireEvent.click(await screen.findByTestId('hero-render'))
    expect((await screen.findByTestId('render-fetching')).textContent).toContain('Getting it from the printer.')
    expect(screen.queryByTestId('kept-print-view')).toBeNull()
    expect(await screen.findByTestId('kept-print-view', undefined, { timeout: 8000 })).toBeTruthy()
    expect(screen.queryByTestId('render-fetching')).toBeNull()
  }, 12000)

  it('says so quietly when the file carries no settings, and still opens', async () => {
    app({ gcode_settings: () => { throw 'This file carries no slicer settings.' } })
    fireEvent.click(await screen.findByTestId('hero-render'))
    expect((await screen.findByTestId('kept-settings-note')).textContent).toContain('no slicer settings')
    expect(screen.getByTestId('kept-print-view')).toBeTruthy()
  })
})

describe('Find the original', () => {
  const open = async (extra: Record<string, (a: any) => unknown> = {}) => {
    app({ find_original: () => found, ...extra })
    fireEvent.click(await screen.findByTestId('hero-render'))
    fireEvent.click(await screen.findByTestId('find-original'))
  }

  // MUTATION: render only found.local[0] / skip the .map -> the count is 1, red. Also: drop the spinner text -> red.
  it('shows the searching words, then local candidates with why, and online results', async () => {
    let release: (v: unknown) => void = () => {}
    await open({ find_original: () => new Promise((r) => (release = r)) })
    expect((await screen.findByTestId('find-original-searching')).textContent).toContain('Looking on your Mac and on MakerWorld and Printables…')
    expect(calls.find((c) => c.cmd === 'find_original')!.args).toEqual({ printerId: 'sv08', file: 'Dragon_Wing.gcode' })
    release(found)
    const rows = await screen.findAllByTestId('original-candidate')
    expect(rows.length).toBe(2)
    expect(within(rows[0]).getByText('Dragon_Wing_full.3mf')).toBeTruthy()
    expect(within(rows[0]).getByTestId('original-why').textContent).toContain('60%')
    expect(screen.queryByTestId('find-original-searching')).toBeNull()
    expect(screen.getAllByTestId('online-result').length).toBe(1)
    // RENDER FIRST, online too (MUTATION: keep the globe and drop the hub picture -> red): the site's cover comes through the hub.
    expect(within(screen.getAllByTestId('online-result')[0]).getByTestId('online-picture')).toBeTruthy()
    await waitFor(() => expect(calls.some((c) => c.cmd === 'picture' && c.args.address === '/v1/print-files/online-picture/abc')).toBe(true))
  })

  // MUTATION: omit `scale` from linkOriginal's invoke args (api.ts) -> args mismatch, red.
  // MUTATION: drop `m.scale ?? c.scale` in pick (KeptPrint.tsx) AND the hub's scale -> "Printed at 60%" never shows, red.
  it('a pick links WITH the scale and opens the model labelled "Printed at 60%"', async () => {
    await open({ link_original: () => ({ kind: 'one', model, scale: 0.6 }) })
    const rows = await screen.findAllByTestId('original-candidate')
    fireEvent.click(within(rows[0]).getByTestId('original-pick'))
    const label = await screen.findByTestId('printed-at')
    expect(label.textContent).toBe('Printed at 60%')
    expect(calls.find((c) => c.cmd === 'link_original')!.args).toEqual({
      printerId: 'sv08', file: 'Dragon_Wing.gcode', path: '/dl/Dragon_Wing_full.3mf', libraryId: 'm9', scale: 0.6,
    })
    expect(screen.queryByTestId('kept-print-view')).toBeNull()
    expect(await screen.findByTestId('model-inspection')).toBeTruthy()
    expect(screen.getByTestId('model-heading').textContent).toContain('Dragon_Wing_full.3mf')
  })

  // MUTATION: link on render / auto-pick the first candidate -> link_original is called without a click, red.
  it('never links by itself', async () => {
    await open()
    await screen.findAllByTestId('original-candidate')
    expect(calls.some((c) => c.cmd === 'link_original')).toBe(false)
  })

  it('opens an online result in the system browser', async () => {
    await open({ open_in_browser: () => null })
    fireEvent.click(await screen.findByTestId('online-open'))
    await waitFor(() => expect(calls.find((c) => c.cmd === 'open_in_browser')!.args).toEqual({ url: 'https://makerworld.com/en/models/1' }))
  })

  it('says what went wrong in the hub\'s words and offers to try again', async () => {
    await open({ find_original: () => { throw 'The hub could not look just now.' } })
    expect((await screen.findByTestId('find-original-error')).textContent).toContain('The hub could not look just now.')
  })
})

describe('a linked source shows how big it was printed', () => {
  // MUTATION: make printedAt return the label for 1.0 or round(scale) -> the 1.0 / 0.6 cases go red.
  it('says "Printed at N%" only when the scale is a real change', () => {
    expect(printedAt(0.6)).toBe('Printed at 60%')
    expect(printedAt(0.333)).toBe('Printed at 33%')
    expect(printedAt(1)).toBeNull()
    expect(printedAt(null)).toBeNull()
    expect(printedAt(0)).toBeNull()
  })

  it('a hub-linked model opens with the label from the first click', async () => {
    app({ model_for_print: () => ({ kind: 'one', model, scale: 0.6 }) })
    fireEvent.click(await screen.findByTestId('hero-render'))
    expect((await screen.findByTestId('printed-at')).textContent).toBe('Printed at 60%')
  })
})
