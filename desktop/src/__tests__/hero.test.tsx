// The Printers screen's hero layout, pinned. There is no layout engine in jsdom, so "left / under / right" is pinned two ways:
// the DOM order and class structure of the card, and the grid rules in theme.css that give those classes their sides.
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: unknown }[] = []
let handlers: Record<string, (args: any) => unknown> = {}
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args?: unknown) => {
    calls.push({ cmd, args })
    // The Printers screen reads cards and Needs-you rows in one call; these tests only supply the cards.
    if (cmd === 'printers_screen' && handlers.printers && !handlers.printers_screen) return { cards: await handlers.printers(args), needsYou: [] }
    const h = handlers[cmd]
    if (!h) {
      if (cmd === 'picture') return { dataUrl: null, source: null, reason: 'none' }
      if (cmd === 'printer_snapshot') return 'data:image/jpeg;base64,AAAA'
      if (cmd === 'job_picture') return 'data:image/jpeg;base64,BBBB'
      throw new Error(`unexpected command ${cmd}`)
    }
    return h(args)
  },
}))

import App from '../App'
import Printers from '../Printers'
import Models from '../Models'
import { issuesLabel } from '../Hero'
import type { CameraFlag, CameraPlayback, ModelChoice, PrinterCard } from '../api'

const camera = { printerId: 'sv08', printerName: 'SV08 Max', cameraId: 'cam1', name: 'Chamber', note: null, offline: false, stateWord: 'Printing', extra: false, choices: [] }
const running = (over: Partial<PrinterCard> = {}): PrinterCard => ({
  id: 'sv08', name: 'SV08 Max', group: 'onTrack', state_label: 'Printing', line: 'Layer 46 of 109', percent: 42,
  job_title: 'Dragon_Wing.gcode', can_start_now: false, why_not_startable: null, nozzle_c: 215, bed_c: 60, colour: null,
  running: true, print_name: 'Dragon_Wing', layer_text: 'Layer 46 of 109', eta_text: '1h 12m left', camera,
  no_camera_text: null, photo_key: 'sovol-sv08-max', can_control: true, stopped_with_job: false, ...over,
})
const idle = (over: Partial<PrinterCard> = {}): PrinterCard =>
  running({ id: 'u1', name: 'Snapmaker U1', group: 'ready', state_label: 'Ready', line: 'Ready', percent: null, job_title: null,
    running: false, print_name: null, layer_text: null, eta_text: null, camera: null, photo_key: 'snapmaker-u1', can_control: false, ...over })

const flag = (kind: CameraFlag['kind'], text: string, tick: number | null = 0.3): CameraFlag => ({
  kind, kindLabel: kind === 'state' ? 'Note' : 'Pause', layerText: 'Layer 3', timeText: 'Mon 14:03:22', text, atMs: 1, index: 5, tick, isProblem: kind !== 'state',
})
const timeline = (flags: CameraFlag[], over: Partial<CameraPlayback> = {}): CameraPlayback => ({
  phase: 'ready', title: null, sentence: null, canRetry: false, recordings: [{ jobId: 'run1', title: 'Dragon_Wing', outcomeWord: 'Recording', running: true }],
  selectedJob: 'run1', running: true,
  frames: Array.from({ length: 240 }, (_, i) => ({ at: `t${i}`, atMs: i, timeText: `Mon 14:${i}`, layer: i, stateWord: null })),
  selectedIndex: 239, flags, firstProblem: flags.findIndex((f) => f.kind !== 'state'), layerRange: [0, 239], layerAxis: [], window: { fromMs: 0, toMs: null },
  hasEarlier: false, hasLater: false, spanText: '', note: null, noFrameText: 'no frame', noLiveText: 'no live', ...over,
})
const noRecording = (): CameraPlayback => timeline([], { phase: 'empty', selectedJob: null, frames: [], flags: [], firstProblem: null })

const model: ModelChoice = { id: 'm1', name: 'Dragon_Wing.3mf', format: '3MF', detail: '', problem: null, path: '/lib/Dragon_Wing.3mf' }

function mount(cards: PrinterCard[], tl: CameraPlayback, match: unknown = { kind: 'unsure', sentence: 'x' }) {
  handlers = { printers: () => cards, hero_timeline: () => tl, model_for_print: () => match }
  const onOpenModel = vi.fn()
  const onOpenLibrary = vi.fn()
  render(<Printers onOpenModel={onOpenModel} onOpenLibrary={onOpenLibrary} />)
  return { onOpenModel, onOpenLibrary }
}

beforeEach(() => {
  calls.length = 0
})
afterEach(cleanup)

describe('layout: hero on the left, render under it, camera on the right', () => {
  it('puts the printer photo first and the model render under it in the left column, the camera in the right one', async () => {
    mount([running()], timeline([]))
    const card = await screen.findByTestId('hero-card')
    const left = within(card).getByTestId('hero-left')
    const right = within(card).getByTestId('hero-right')
    const photo = within(left).getByTestId('hero-photo')
    const render_ = within(left).getByTestId('hero-render')
    const cam = within(right).getByTestId('hero-camera')
    expect(photo.compareDocumentPosition(render_) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(left.compareDocumentPosition(right) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(left.contains(cam)).toBe(false)
    expect(right.contains(render_)).toBe(false)
    expect(left.parentElement).toBe(right.parentElement)
    expect(left.parentElement?.className).toContain('hero-body')
  })

  it('gives .hero-body two columns, the left one 180 to 220 px, and the render a square box', () => {
    const css = readFileSync(resolve(process.cwd(), 'src/theme.css'), 'utf8')
    const body = css.match(/\.hero-body\s*\{([^}]*)\}/)![1]
    const cols = body.match(/grid-template-columns:\s*(\d+)px\s+minmax/)
    expect(cols).not.toBeNull()
    expect(Number(cols![1])).toBeGreaterThanOrEqual(180)
    expect(Number(cols![1])).toBeLessThanOrEqual(220)
    expect(css.match(/\.hero-render\s*\{([^}]*)\}/)![1]).toMatch(/aspect-ratio:\s*1\b/)
  })

  it('shows the header as the name and a compact state chip', async () => {
    mount([running()], timeline([]))
    const card = await screen.findByTestId('hero-card')
    expect(within(card).getByText('SV08 Max')).toBeTruthy()
    expect(within(within(card).getByTestId('state-chip')).getByText('Printing')).toBeTruthy()
  })

  it('draws the render with the large picture, via the existing printerJob address', async () => {
    mount([running()], timeline([]))
    await screen.findByTestId('hero-card')
    await waitFor(() => expect(calls.some((c) => c.cmd === 'picture')).toBe(true))
    expect(calls.find((c) => c.cmd === 'picture')!.args).toEqual({ address: '/v1/printers/sv08/job/picture', large: true })
  })
})

describe('idle printers and printers with no camera', () => {
  it('an idle printer shows its photo and its state word and no camera box', async () => {
    mount([idle()], noRecording())
    const card = await screen.findByTestId('plain-card')
    expect(within(card).getByTestId('hero-photo')).toBeTruthy()
    expect(within(card).getByTestId('state-chip').textContent).toBe('Ready')
    expect(within(card).queryByTestId('hero-camera')).toBeNull()
    expect(calls.some((c) => c.cmd === 'hero_timeline' || c.cmd === 'printer_snapshot')).toBe(false)
  })

  it('a running print with no camera says one muted sentence and draws no empty box', async () => {
    mount([running({ camera: null, no_camera_text: 'No camera on this printer, so there is no live picture or recording.' })], noRecording())
    const card = await screen.findByTestId('hero-card')
    expect(within(card).getByTestId('no-camera').textContent).toBe('No camera on this printer, so there is no live picture or recording.')
    expect(within(card).queryByTestId('hero-camera')).toBeNull()
    expect(card.querySelector('.rewind-frame')).toBeNull()
    expect(calls.some((c) => c.cmd === 'hero_timeline')).toBe(false)
  })
})

describe('timeline replaces the progress bar when a recording exists', () => {
  it('draws a draggable timeline with the flags as ticks, asks the hub for the timeline of this printer only', async () => {
    mount([running()], timeline([flag('pause', 'Paused for a filament change.'), flag('state', 'Resumed.', 0.4)]))
    const card = await screen.findByTestId('hero-card')
    const slider = (await within(card).findByTestId('hero-timeline')) as HTMLInputElement
    expect(slider.type).toBe('range')
    expect(card.querySelectorAll('.ticks .tick').length).toBe(2)
    expect(within(card).queryByTestId('plain-bar')).toBeNull()
    expect(calls.find((c) => c.cmd === 'hero_timeline')!.args).toEqual({ printerId: 'sv08' })
  })

  it('keeps the plain bar when there is no recording', async () => {
    mount([running()], noRecording())
    const card = await screen.findByTestId('hero-card')
    await waitFor(() => expect(calls.some((c) => c.cmd === 'hero_timeline')).toBe(true))
    expect(within(card).getByTestId('plain-bar')).toBeTruthy()
    expect(within(card).queryByTestId('hero-timeline')).toBeNull()
  })

  it('shows the recorded picture while dragging and returns to the live one on release', async () => {
    mount([running()], timeline([]))
    const card = await screen.findByTestId('hero-card')
    const slider = await within(card).findByTestId('hero-timeline')
    await waitFor(() => expect(within(card).getByAltText('Latest camera picture')).toBeTruthy())
    fireEvent.change(slider, { target: { value: '10' } })
    await waitFor(() => expect(within(card).getByAltText('Recorded picture from t10')).toBeTruthy())
    expect(calls.find((c) => c.cmd === 'job_picture')!.args).toMatchObject({ jobId: 'run1', at: 't10', thumb: true })
    fireEvent.pointerUp(slider)
    await waitFor(() => expect(within(card).getByAltText('Latest camera picture')).toBeTruthy())
    expect((slider as HTMLInputElement).value).toBe('239')
  })
})

describe('Issues', () => {
  const flags = [flag('pause', 'Paused for a filament change.'), flag('error', 'Nozzle clog suspected.', 0.6), flag('state', 'Resumed.', 0.7)]

  it('keeps flag rows off the card, shows the count on a button, and lists them in a separate sheet', async () => {
    mount([running()], timeline(flags))
    const card = await screen.findByTestId('hero-card')
    const button = await within(card).findByTestId('issues-button')
    expect(button.textContent).toBe('Issues (2)')
    expect(screen.queryByText('Nozzle clog suspected.')).toBeNull()
    expect(card.querySelectorAll('[data-testid="issue-row"], .camera-flag').length).toBe(0)
    fireEvent.click(button)
    const sheet = await screen.findByTestId('issues-sheet')
    expect(within(sheet).getByText('Nozzle clog suspected.')).toBeTruthy()
    expect(within(sheet).getAllByTestId('issue-row').length).toBe(3)
    fireEvent.click(within(sheet).getByTestId('close-issues'))
    expect(screen.queryByTestId('issues-sheet')).toBeNull()
  })

  it('counts only flags that are not plain state changes, and says notes when there are no issues', () => {
    expect(issuesLabel(flags)).toBe('Issues (2)')
    expect(issuesLabel([flag('state', 'a'), flag('state', 'b')])).toBe('No issues · 2 notes')
    expect(issuesLabel([flag('state', 'a')])).toBe('No issues · 1 note')
    expect(issuesLabel([])).toBe('No issues')
  })
})

describe('the model render opens Make', () => {
  it('with exactly one matching Library model, opens that model', async () => {
    const { onOpenModel } = mount([running()], timeline([]), { kind: 'one', model })
    fireEvent.click(await screen.findByTestId('hero-render'))
    await waitFor(() => expect(onOpenModel).toHaveBeenCalledWith(model, null))
    expect(calls.find((c) => c.cmd === 'model_for_print')!.args).toEqual({ printerId: 'sv08', file: 'Dragon_Wing.gcode' })
  })

  it('with none, says why in words, opens nothing, and offers to open Make anyway', async () => {
    const sentence = 'No model in your Library has the same name as this print\'s file (Dragon_Wing.gcode), so I cannot tell which one it was made from.'
    const { onOpenModel, onOpenLibrary } = mount([running()], timeline([]), { kind: 'unsure', sentence })
    fireEvent.click(await screen.findByTestId('hero-render'))
    const note = await screen.findByTestId('render-unsure')
    expect(note.textContent).toContain(sentence)
    expect(onOpenModel).not.toHaveBeenCalled()
    fireEvent.click(within(note).getByTestId('open-make-anyway'))
    expect(onOpenLibrary).toHaveBeenCalledTimes(1)
  })
})

describe('the hub is still getting the print file', () => {
  // MUTATION: in Hero.clickRender treat kind 'fetching' like 'unsure' (setUnsure) -> render-fetching never appears, red.
  it('shows the hub sentence with a spinner, never "no model", and opens nothing while it is coming', async () => {
    const { onOpenModel } = mount([running()], timeline([]), { kind: 'fetching', sentence: 'Getting this print from the printer.' })
    fireEvent.click(await screen.findByTestId('hero-render'))
    const note = await screen.findByTestId('render-fetching')
    expect(note.textContent).toContain('Getting this print from the printer.')
    expect(note.querySelector('.spinner')).toBeTruthy()
    expect(screen.queryByTestId('render-unsure')).toBeNull()
    expect(onOpenModel).not.toHaveBeenCalled()
  })

  // MUTATION: remove the retry (the `continue` / wait loop) in Hero.clickRender -> model is never opened, red.
  it('asks again after the retry delay and opens the model once the hub has it', async () => {
    let n = 0
    const { onOpenModel } = mount([running()], timeline([]))
    handlers.model_for_print = () => (++n < 2 ? { kind: 'fetching', sentence: 'Getting it.' } : { kind: 'one', model })
    fireEvent.click(await screen.findByTestId('hero-render'))
    await screen.findByTestId('render-fetching')
    await waitFor(() => expect(onOpenModel).toHaveBeenCalledWith(model, null), { timeout: 8000 })
    expect(n).toBe(2)
    expect(screen.queryByTestId('render-fetching')).toBeNull()
  }, 12000)
})

describe('the camera is reached from the card', () => {
  it('clicking the camera opens the full camera view, and Close returns to the list', async () => {
    handlers = { cameras_view: () => ({ tiles: [], empty: null }) }
    mount([running()], timeline([flag('pause', 'Paused for a filament change.')]))
    handlers.camera_playback = () => timeline([flag('pause', 'Paused for a filament change.')])
    fireEvent.click(await screen.findByTestId('hero-camera'))
    expect(await screen.findByTestId('close-camera')).toBeTruthy()
    expect(await screen.findByTestId('first-problem')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Jump to layer' })).toBeTruthy()
    fireEvent.click(screen.getByTestId('close-camera'))
    expect(await screen.findByTestId('hero-card')).toBeTruthy()
  })
})

const inspection = { title: 'Dragon_Wing', subtitle: null, frameNote: '', tiles: [], slicerNote: null, warnings: [], notes: [], colours: [], parts: [], edit: null }

describe('navigation', () => {
  const app = (extra: Record<string, (a: any) => unknown> = {}) => {
    handlers = {
      pair: () => ({ paired: true, viaRelay: false, needsACode: false, problem: null }),
      alerts_unread: () => 0,
      printers: () => [running()],
      hero_timeline: () => noRecording(),
      model_for_print: () => ({ kind: 'one', model }),
      modelwork_library: () => ({ countText: '1 model', models: [model], stepFiles: [], designs: [], othersNote: null, unreadableNote: null, empty: null }),
      ...extra,
    }
    render(<App />)
  }

  it('has no Cameras entry in the sidebar', async () => {
    app()
    await screen.findByTestId('printers-home')
    const nav = document.querySelector('nav.rd-side') as HTMLElement
    const labels = Array.from(nav.querySelectorAll('button.rd-nav')).map((b) => b.textContent?.trim())
    expect(labels).toContain('Printers')
    expect(labels).not.toContain('Cameras')
    // Models lives inside Make now (the redesign): "All your models" under Make's search reaches it.
    fireEvent.click(screen.getByTestId('nav-make'))
    expect(await screen.findByTestId('make-all-models')).toBeTruthy()
  })

  it('clicking the render of a print with one matching model OPENS it, with the same call a list click makes, exactly once', async () => {
    app({ modelwork_inspect: () => inspection })
    fireEvent.click(await screen.findByTestId('hero-render'))
    expect(await screen.findByRole('heading', { name: 'Models' })).toBeTruthy()
    expect((await screen.findByTestId('model-m1')).getAttribute('aria-pressed')).toBe('true')
    expect(await screen.findByTestId('model-inspection')).toBeTruthy()
    const reads = calls.filter((c) => c.cmd === 'modelwork_inspect')
    expect(reads.length).toBe(1)
    expect(reads[0].args).toEqual({ modelId: 'm1', modelName: 'Dragon_Wing.3mf' })
    // the same call, byte for byte, as clicking that model in the list
    cleanup()
    calls.length = 0
    render(<Models />)
    fireEvent.click(await screen.findByTestId('model-m1'))
    await screen.findByTestId('model-inspection')
    expect(calls.filter((c) => c.cmd === 'modelwork_inspect')).toEqual(reads)
  })

  it('shows "Opening <model>…" with a spinner while the hub is slow, and the rest of the screen stays usable', async () => {
    let release: (v: unknown) => void = () => {}
    app({ modelwork_inspect: () => new Promise((r) => (release = r)) })
    fireEvent.click(await screen.findByTestId('hero-render'))
    const looking = await screen.findByTestId('model-looking')
    expect(looking.textContent).toContain('Opening Dragon_Wing.3mf…')
    expect(looking.querySelector('.spinner')).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'Models' })).toBeTruthy()
    release(inspection)
    await screen.findByTestId('model-inspection')
    expect(screen.queryByTestId('model-looking')).toBeNull()
  })

  it('says why in words when the hub cannot read the model', async () => {
    app({ modelwork_inspect: () => { throw 'The hub could not read this model.' } })
    fireEvent.click(await screen.findByTestId('hero-render'))
    expect((await screen.findByTestId('model-inspect-error')).textContent).toContain('The hub could not read this model.')
  })

  it('plain navigation to Models makes no model read, and coming back to it after the open does not read again', async () => {
    app({ modelwork_inspect: () => inspection })
    fireEvent.click(await screen.findByTestId('nav-make'))
    fireEvent.click(await screen.findByTestId('make-all-models'))
    await screen.findByTestId('model-m1')
    expect(calls.some((c) => c.cmd === 'modelwork_inspect')).toBe(false)
    fireEvent.click(screen.getByTestId('nav-printers'))
    fireEvent.click(await screen.findByTestId('hero-render'))
    await screen.findByTestId('model-inspection')
    expect(calls.filter((c) => c.cmd === 'modelwork_inspect').length).toBe(1)
    fireEvent.click(screen.getByTestId('nav-printers'))
    await screen.findByTestId('printers-home')
    fireEvent.click(screen.getByTestId('nav-make'))
    fireEvent.click(await screen.findByTestId('make-all-models'))
    await screen.findByTestId('model-m1')
    expect(calls.filter((c) => c.cmd === 'modelwork_inspect').length).toBe(1)
  })

  it('"Open Make anyway" lands on the Models screen with nothing picked', async () => {
    app({ model_for_print: () => ({ kind: 'unsure', sentence: 'No model matches.' }) })
    fireEvent.click(await screen.findByTestId('hero-render'))
    fireEvent.click(await screen.findByTestId('open-make-anyway'))
    expect(await screen.findByRole('heading', { name: 'Models' })).toBeTruthy()
    expect((await screen.findByTestId('model-m1')).getAttribute('aria-pressed')).toBe('false')
  })
})

describe('the Controls button (a prominent way into the printer page)', () => {
  it('sits under Issues in the right column and opens that printer page', async () => {
    mount([running()], timeline([]))
    const card = await screen.findByTestId('hero-card')
    const controls = await within(card).findByTestId('controls-button')
    const issues = within(card).getByTestId('issues-button')
    expect(issues.compareDocumentPosition(controls) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(within(card).getByTestId('hero-right').contains(controls)).toBe(true)
    fireEvent.click(controls)
    await waitFor(() => expect(calls.some((c) => c.cmd === 'printer_detail' && (c.args as { printerId: string }).printerId === 'sv08')).toBe(true))
  })

  it('is absent when the printer cannot be controlled (watch-only or offline)', async () => {
    mount([running({ can_control: false })], timeline([]))
    const card = await screen.findByTestId('hero-card')
    await within(card).findByTestId('issues-button')
    expect(within(card).queryByTestId('controls-button')).toBeNull()
  })
})
