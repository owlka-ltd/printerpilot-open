// A browser harness for LOOKING at the redesigned Mac screens (mockups mac-01, 02, 04, 05, 13, 19), never for testing
// them. The real App is drawn; Tauri's one door, `window.__TAURI_INTERNALS__.invoke`, is replaced by a fake answering
// from home/__tests__/homeFixtures.ts. NOTHING HERE TALKS TO A HUB OR A PRINTER: a printer command is recorded in the
// page title and never answered, so a press stays "Sending…".
//
// Scenario from ?s=: home, stale, alert, bell, page, page-filament, unlock, bed-off, fine.
import React from 'react'
import { createRoot } from 'react-dom/client'
import '../../src/theme.css'
import App from '../../src/App'
import { alertsScreen, controlsView, detail, overview, panelPrinter, printerCards } from '../../src/home/__tests__/homeFixtures'

const s = new URLSearchParams(location.search).get('s') ?? 'home'
const now = Date.now()
const svStaleS = s === 'stale' ? 48 : 3
const check = s === 'alert' || s === 'fine'

const svg = async (name: string) => {
  const text = await (await fetch(`./fixtures/${name}.svg`)).text()
  return `data:image/svg+xml;base64,${btoa(unescape(encodeURIComponent(text)))}`
}
const pics: Record<string, string> = {
  'cam-h3c': await svg('cam0'),
  'cam-sv08': await svg(check ? 'alert0' : 'cam1'),
  'cam-u1': await svg('cam0'),
  'render-h3c': await svg('render0'),
  'render-sv08': await svg('render1'),
  frame: await svg('alert0'),
}

const frames = Array.from({ length: 60 }, (_, i) => {
  const at = now - (60 - i) * 60_000
  const d = new Date(at)
  return { at: new Date(at).toISOString(), atMs: at, timeText: `${d.getHours()}:${String(d.getMinutes()).padStart(2, '0')}`, layer: 130 + i, stateWord: 'printing' }
})
const timeline = {
  phase: 'ready', title: null, sentence: null, canRetry: false, recordings: [], selectedJob: 'job-sv08', running: true, frames,
  selectedIndex: 59,
  flags: [
    { kind: 'state', kindLabel: 'Note', layerText: null, timeText: '18:40', text: 'Started', atMs: now, index: 10, tick: 0.18, isProblem: false },
    { kind: 'other', kindLabel: 'Slowed', layerText: null, timeText: '20:02', text: 'slowed for a thin wall', atMs: now, index: 26, tick: 0.44, isProblem: false },
    ...(s === 'page-issues' || s === 'page-camera'
      ? [{ kind: 'ai', kindLabel: 'Camera', layerText: 'Layer 171', timeText: '21:10', text: 'The camera saw stringing between the trees', atMs: now - 20 * 60_000, index: 40, tick: 0.67, isProblem: true }]
      : []),
  ],
  firstProblem: s === 'page-issues' || s === 'page-camera' ? 2 : null, layerRange: null, layerAxis: [], window: null, hasEarlier: false, hasLater: false, spanText: '', note: null,
  noFrameText: 'No picture', noLiveText: 'No live picture',
}

const calls: string[] = []
;(window as any).__TAURI_INTERNALS__ = {
  transformCallback: () => 0,
  invoke: async (cmd: string, args: any) => {
    switch (cmd) {
      case 'pair':
        return { paired: true, base: '', problem: null, needsACode: false, viaRelay: false }
      case 'alerts_tick':
        return { unread: 1, shown: 0 }
      case 'alerts_unread':
        return 0
      case 'alerts_view':
        return alertsScreen()
      case 'alerts_mark_read':
        return null
      case 'printers_overview':
        return overview(now, { svStaleS, check })
      case 'printers_screen':
        return { cards: printerCards(now, { svStaleS }), needsYou: [] }
      case 'printers':
        return printerCards(now, { svStaleS })
      case 'queue_next_up':
        return [{ printerId: 'sv08', name: 'Fidget spinner ×12' }]
      case 'printer_snapshot':
        return pics[args.cameraId] ?? null
      case 'camera_live_open': {
        // The live stream, faked: one frame down the channel, as Rust would send it (`live_camera.rs`).
        const src = pics[args.cameraId] ?? null
        if (src) setTimeout(() => args.onEvent.onmessage({ kind: 'frame', src, at: Date.now(), badge: 'Live' }), 30)
        return 1
      }
      case 'camera_live_close':
        return true
      case 'print_files_read':
        return { gcode: { state: 'kept', path: '/hub/kept/corkscrew.gcode', name: 'Corkscrew tree x6.gcode' } }
      case 'camera_playback':
        return { ...timeline, recordings: [{ jobId: 'job-sv08', title: 'Corkscrew tree ×6', outcomeWord: 'Printing', running: true }], firstProblem: 2 }
      case 'job_picture':
        return pics.frame
      case 'picture':
        return { dataUrl: String(args.address).includes('h3c') ? pics['render-h3c'] : pics['render-sv08'], source: 'model', reason: null }
      case 'hero_timeline':
        return args.printerId === 'sv08' ? timeline : { ...timeline, phase: 'empty', frames: [] }
      case 'printer_objects':
        return { aspect: 1, note: null, objects: Array.from({ length: 6 }, (_, i) => ({ name: `tree_${i}`, label: `Tree ${i + 1}`, number: i + 1, points: '', cx: 0, cy: 0, skipped: false, current: false })) }
      case 'printer_detail':
        return detail()
      case 'panel_printer':
        return { ...panelPrinter(), watchOnly: s === 'page-watch' }
      case 'printer_controls':
        return controlsView(args.printerId === 'u1' ? 'idle' : 'printing')
      case 'printer_filament':
        return { rows: [{ slotLabel: '1', reel: { name: 'White PLA', headline: '81% left', uncertain: false, tone: 'normal', aside: null, confidenceText: '' }, offer: null, spoken: '', sheet: {} }, { slotLabel: '2', reel: { name: 'Green PLA', headline: '46% left', uncertain: false, tone: 'normal', aside: null, confidenceText: '' }, offer: null, spoken: '', sheet: {} }, { slotLabel: '3', reel: { name: 'Red PLA', headline: '12% left', uncertain: false, tone: 'warning', aside: null, confidenceText: '' }, offer: null, spoken: '', sheet: {} }] }
      case 'panel_get':
        if (args.route === 'catalog') return { ok: true, found: true, status: 200, body: { commands: [{ name: 'UNLOAD_FILAMENT' }], count: 1, z_offset_save: null }, message: null }
        return { ok: false, found: false, status: 404, body: null, message: null }
      case 'printer_send':
      case 'needs_you_send':
      case 'printer_command':
      case 'panel_command':
      case 'alert_clear_one':
        calls.push(`${cmd} ${JSON.stringify(args)}`)
        document.title = calls.join(' | ')
        return new Promise(() => {})
      default:
        return null
    }
  },
}

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
)

const until = async (sel: string, tries = 100) => {
  for (let i = 0; i < tries; i++) {
    const el = document.querySelector(sel) as HTMLElement | null
    if (el) return el
    await new Promise((r) => setTimeout(r, 50))
  }
  throw new Error(`never saw ${sel}`)
}
const click = async (sel: string) => (await until(sel)).click()
const byText = async (text: string) => {
  for (let i = 0; i < 100; i++) {
    const el = [...document.querySelectorAll('button')].find((b) => b.textContent?.trim() === text)
    if (el) return el as HTMLElement
    await new Promise((r) => setTimeout(r, 50))
  }
  throw new Error(`never saw a button "${text}"`)
}

if (s === 'stale') {
  ;(await until('[data-testid="printing-sv08"]')).querySelector('button.rd-btn')?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
}
if (s === 'bell') await click('[data-testid="bell"]')
if (s.startsWith('page') || s === 'unlock' || s === 'bed-off') {
  ;(await until('[data-testid="printing-sv08"] .rd-cardlink')).click()
  await until('[data-testid="printer-page"]')
}
if (s === 'page-issues') {
  await click('[data-testid="open-issues"]')
}
if (s === 'page-camera') {
  await click('[data-testid="open-issues"]')
  await click('[data-testid="issues-first-problem"]')
}
if (s === 'page-live') {
  await new Promise((r) => setTimeout(r, 300))
  await click('[data-testid="rd-camera"]')
  await until('[data-testid="live-camera"] img')
  ;(await until('[aria-label="Zoom in"]')).click()
  await new Promise((r) => setTimeout(r, 50))
  ;(await until('[aria-label="Zoom in"]')).click()
}
if (s === 'page-watch') {
  await new Promise((r) => setTimeout(r, 300))
  await click('[data-testid="jump-control"]')
}
if (s === 'page-filament') {
  await new Promise((r) => setTimeout(r, 300))
  await click('[data-testid="jump-filament"]')
}
if (s === 'unlock') {
  await click('[data-testid="jump-control"]')
  await click('[data-testid="unlock-one"]')
  await click('[data-testid="unlock-raise"]')
}
if (s === 'bed-off') {
  await click('[data-testid="jump-control"]')
  await click('[data-testid="bed-change"]')
  await click('[data-testid="bed-off"]')
}
if (s === 'fine') {
  ;(await byText('It’s fine')).click()
  await new Promise((r) => setTimeout(r, 200))
  await click('[data-testid="bell"]')
}
