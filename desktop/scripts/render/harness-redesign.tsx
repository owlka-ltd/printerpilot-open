// A browser harness for LOOKING at the redesigned Mac screens next to their mockups (mac-06 .. mac-16), never for testing
// them. Tauri's one door, `window.__TAURI_INTERNALS__.invoke`, is replaced by a mock that answers from the MOCK data below
// (the mockups' own made-up data). NOTHING HERE TALKS TO A HUB OR A PRINTER: no request leaves the page.
//
// The sidebar drawn here is a stand-in for the four-place sidebar the Printers branch builds, so the shot has the frame the
// mockups have. Scenario from ?s=; a script then presses what a person would.
import React from 'react'
import { createRoot } from 'react-dom/client'
import '../../src/theme.css'
import '../../src/rd-make.css'
import App from '../../src/App'

const scenario = new URLSearchParams(location.search).get('s') ?? 'make'

// ------------------------------------------------------------------------------------------- pictures (mock renders)
const svg = (body: string, bg = '#eef1f2') =>
  'data:image/svg+xml;base64,' +
  btoa(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 140"><defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#f4f6f7"/><stop offset="1" stop-color="${bg}"/></linearGradient></defs><rect width="200" height="140" fill="url(#g)"/><ellipse cx="100" cy="124" rx="44" ry="6" fill="#d5dadc"/>${body}</svg>`)
const tree = (c = '#2f9e5a') => svg(`<path d="M100 18 L130 70 L115 70 L138 108 L62 108 L85 70 L70 70 Z" fill="${c}"/><rect x="94" y="108" width="12" height="14" fill="#6b4b2a"/>`)
const slipper = (c = '#d63a3a') => svg(`<rect x="82" y="22" width="32" height="12" rx="4" fill="#f4f4f1"/><path d="M86 34 h26 v52 l20 14 a12 12 0 0 1 -8 22 h-30 a10 10 0 0 1 -8 -10 z" fill="${c}"/><path d="M112 20 a8 8 0 1 1 10 6" stroke="${c}" stroke-width="5" fill="none"/>`)
const spinner = (c = '#d63a3a') => svg(`<g fill="${c}"><circle cx="100" cy="46" r="20"/><circle cx="76" cy="90" r="20"/><circle cx="124" cy="90" r="20"/><circle cx="100" cy="74" r="16"/></g><g fill="#fff"><circle cx="100" cy="46" r="9"/><circle cx="76" cy="90" r="9"/><circle cx="124" cy="90" r="9"/></g><circle cx="100" cy="74" r="8" fill="#333"/>`)
const newt = (c = '#3dc8d2') => svg(`<path d="M60 112 C80 80 100 70 110 52 C118 36 136 30 146 40 C134 40 128 54 120 70 C110 92 90 108 60 112 Z" fill="${c}"/><circle cx="84" cy="88" r="6" fill="${c}"/><circle cx="100" cy="98" r="5" fill="${c}"/>`)
const helmet = svg(`<path d="M64 104 a36 40 0 0 1 72 0 z" fill="#8a9095"/><rect x="60" y="100" width="80" height="10" rx="4" fill="#6f757a"/><path d="M64 70 C56 52 58 40 64 30 C64 46 70 58 76 64Z M136 70 C144 52 142 40 136 30 C136 46 130 58 124 64Z" fill="#eeeeea"/>`)
const tray = svg(`<path d="M60 70 L100 50 L140 70 L140 100 L100 120 L60 100Z" fill="#6a2b7a"/><path d="M72 72 L100 58 L128 72 L100 86Z" fill="#3e1747"/>`)
const horns = svg(`<path d="M80 110 C80 70 90 40 104 20 C100 60 100 90 106 110Z" fill="#f2f2ef"/><path d="M104 110 C108 80 118 60 132 50 C124 76 122 96 124 110Z" fill="#7b4fd6"/>`)
const plate = 'data:image/svg+xml;base64,' + btoa(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300"><rect width="400" height="300" fill="#eceff0"/><path d="M40 260 L120 160 L280 160 L360 260Z" fill="#dfe3e5"/>${[0, 1].map((k) => `<g transform="translate(${k * 110},0)"><rect x="128" y="70" width="40" height="12" rx="3" fill="#f4f4f1"/><path d="M132 82 h32 v66 l26 18 a12 12 0 0 1 -8 20 h-42 a10 10 0 0 1 -8 -10 z" fill="#d63a3a"/></g>`).join('')}</svg>`)
const sliced = 'data:image/svg+xml;base64,' + btoa(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300"><rect width="400" height="300" fill="#eceff0"/><path d="M40 270 L120 180 L280 180 L360 270Z" fill="#dfe3e5"/>${[0, 1].map((k) => Array.from({ length: 22 }, (_, i) => `<rect x="${130 + k * 110}" y="${70 + i * 5}" width="${i > 14 ? 60 : 38}" height="3.5" rx="1.5" fill="#d63a3a"/>`).join('')).join('')}</svg>`)
const cam = 'data:image/svg+xml;base64,' + btoa(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 130"><rect width="200" height="130" fill="#1a1f24"/><rect x="0" y="30" width="200" height="6" fill="#3a4148"/><rect x="88" y="22" width="22" height="26" rx="3" fill="#2a3036"/><path d="M98 48 l4 6 l4 -6z" fill="#e0a800"/><path d="M30 120 L60 70 L140 70 L170 120Z" fill="#2b3238"/></svg>`)
const byName = (n: string) =>
  /slipper/i.test(n) ? slipper() : /tree|corkscrew/i.test(n) ? tree() : /spinner|fidget sp/i.test(n) ? spinner() : /newt/i.test(n) ? newt() : /gecko/i.test(n) ? newt('#f28c2e') : /helmet/i.test(n) ? helmet : /tray|poop/i.test(n) ? tray : /horn/i.test(n) ? horns : spinner('#3d9bff')

// ------------------------------------------------------------------------------------------- mock hub answers
const head = (tool: number, name: string, hex: string) => ({ tool, label: `Head ${tool + 1}`, colour: hex, colourName: name, material: 'PLA', text: `Head ${tool + 1} · ${name} PLA` })
const loaded = {
  printerId: 'u1', printerName: 'Snapmaker U1', shortName: 'U1',
  heads: [head(0, 'White', '#F4F4F1'), head(1, 'Red', '#D63A3A'), head(2, 'Green', '#2E9E4E'), head(3, 'Black', '#111111')],
  sentence: 'The U1 reports head 1 White, 2 Red, 3 Green, 4 Black.', fingerprint: 'fp-1', stateWord: 'Ready', canStartNow: true, whyNotNow: null, cameraId: 'u1-cam', online: true,
}
const inspected = {
  colours: [{ number: 1, colour: '#D63A3A', name: 'Red' }, { number: 2, colour: '#F4F4F1', name: 'White' }],
  printers: [
    { printerId: 'u1', name: 'U1', fits: true, note: null, suggested: { '1': 1, '2': 0 }, basisSentence: null, oneColourOffered: false, machine: 'Snapmaker U1 (0.4 nozzle)', process: '0.20 mm Standard' },
    { printerId: 'max', name: 'SV08 Max', fits: true, note: null, suggested: {}, basisSentence: null, oneColourOffered: false, machine: null, process: null },
    { printerId: 'h3c', name: 'H3C', fits: true, note: null, suggested: {}, basisSentence: null, oneColourOffered: false, machine: null, process: null },
  ],
  fitsText: 'All 3 printers', sizeText: '64 × 38 × 112 mm', designer: null,
}
const confirmedState = { step: 'settings', printer_id: 'u1', confirmed: { printer_id: 'u1', colours: 'fp-1', map: { '1': 1, '2': 0 }, at: '2025-02-02T21:40:00' }, map: { '1': 1, '2': 0 }, told: false, copies: 2, fill: false, one_colour: false, settings: {}, preset: null, slice_job: null, sliced_at: null }
const kept = scenario === 'model' ? { state: { ...confirmedState, step: 'model', printer_id: null, confirmed: null, map: {} }, updatedAt: null } : ['settings', 'preview', 'sheet', 'failed'].includes(scenario) ? { state: confirmedState, updatedAt: null } : null
const preview = {
  slicedJob: 'job-sliced', printerId: 'u1', printerName: 'Snapmaker U1',
  figures: [{ value: '3 h 12 m', label: 'print time' }, { value: '96 g', label: 'red' }, { value: '22 g', label: 'white' }, { value: '60°', label: 'bed' }],
  checks: [
    { tone: 'good', text: 'Bed is 60°, above the 50° minimum', sub: null },
    { tone: 'good', text: 'Both colours are loaded on the U1', sub: null },
    { tone: 'good', text: 'The coil gap is 0.4 mm. Good.', sub: 'Under 0.3 mm the coils fuse.' },
  ],
  bedC: 60, plate: 'Textured PEI', timeText: '3 h 12 min', picture: '/v1/queue/candidates/job-sliced/picture', layers: { kind: 'adaptJob', job: 'job-sliced', name: 'Slinky slipper v2' },
}
const highlights = [
  ['curr_bed_type', 'Plate and bed', 'Textured PEI · 60°'], ['layer_height', 'Layer height', '0.20 mm'], ['adaptive_layer_height', 'Variable layer height', 'Off'],
  ['wall_loops', 'Walls', '3'], ['sparse_infill_density', 'Infill', '15% gyroid'], ['enable_support', 'Supports', 'Off · none needed'], ['brim_type', 'Brim', 'Off'],
].map(([key, label, value]) => ({ key, label, value, changed: false, was: null }))
const card = (id: string, name: string, over: any = {}) => ({
  id, name, group: 'ready', state_label: 'Ready', line: '', percent: null, job_title: null, can_start_now: true, why_not_startable: null, nozzle_c: null, bed_c: null, colour: null,
  running: false, print_name: null, layer_text: null, eta_text: null, camera: null, no_camera_text: null, photo_key: null, can_control: false, stopped_with_job: false, ...over,
})
const cards = [
  card('max', 'Sovol SV08 Max', { group: 'onTrack', state_label: 'Printing', running: true, print_name: 'Corkscrew tree ×6', percent: 62, eta_text: '1 h 48 m left · finishes 23:30', photo_key: 'sovol-sv08-max' }),
  card('h3c', 'Bambu H3C', { group: 'needsYou', state_label: 'Paused', running: true, print_name: 'Borealis horns', percent: 41, photo_key: 'bambu-h3c' }),
  card('u1', 'Snapmaker U1', { photo_key: 'snapmaker-u1' }),
]
const entry = (id: string, name: string, target: string | null, over: any = {}) => ({
  id, position: 1, name, target: '', sizeText: '', transfer: null, problem: null, canMoveUp: true, canMoveDown: true, canRemove: true, queueId: `q-${target}`,
  kind: 'file', startable: true, needs: null, libraryId: null, url: null, site: null, plan: null, blockedReason: null, targetPrinterId: target, stuck: null, ...over,
})
const queue = {
  ready: [{ entryId: 'slinky', printerId: 'u1', busy: false, message: '', transfer: null, notes: [], problem: null, caption: null, queueName: null }],
  entries: [
    entry('fidget', 'Fidget spinner ×12', 'max', { plan: { printerName: null, timeText: null, timeBasis: null, gramsText: null, doneText: 'Available after the trees, about 23:30', colours: [], colourNote: null, warnings: [] } }),
    entry('poop', 'Poop tray, left exit', 'h3c', { stuck: { reason: "Can't start: this file's bed is only 35°", fix: 'Prepare it again at 50° or more.', fixButton: { action: 'prepare_again', label: 'Prepare again at 50° or more' } } }),
    entry('slinky', 'Slinky slipper v2 ×2', 'u1'),
  ],
  queues: [
    { id: 'q-max', name: 'SV08', feedsText: '', allPrinters: false, printerIds: ['max'], doneText: null, implicit: true, entryIds: ['fidget'] },
    { id: 'q-h3c', name: 'H3C', feedsText: '', allPrinters: false, printerIds: ['h3c'], doneText: null, implicit: true, entryIds: ['poop'] },
    { id: 'q-u1', name: 'U1', feedsText: '', allPrinters: false, printerIds: ['u1'], doneText: null, implicit: true, entryIds: ['slinky'] },
  ],
  forecastBasis: null, oldHub: null, empty: null, printersNote: null,
}
const historyRow = (key: string, printerId: string, title: string, when: string, printer: string, outcome: string) => ({
  key, printerId, printId: key, title, detail: null, printerName: printer, when, duration: '2 h 14 m', outcome, outcomeTone: 'good', summary: null, thumb: { path: null, kind: '3mf', mayHavePicture: true },
})
const history = {
  rows: [
    historyRow('h-tree', 'max', 'Corkscrew tree ×6', 'Today 21:00', 'SV08 Max', 'Printing now'),
    historyRow('h-newt', 'u1', 'Spring newt ×4', 'Today 16:05', 'U1', 'Finished'),
    historyRow('h-stock', 'u1', 'Slinky slipper v1', 'Yesterday', 'U1', 'Finished'),
    historyRow('h-egg', 'h3c', 'Dragon egg', 'Wed', 'H3C', 'Finished'),
  ],
  countText: '212 prints', problem: null,
}
const detail = {
  title: 'Spring newt ×4', detail: null, headline: 'Finished', headlineTone: 'good', hasLedgerRecord: false, printerName: 'Snapmaker U1', hasPictures: false,
  thumb: { path: null, kind: '3mf', mayHavePicture: true }, ask: null, usable: null, bed: null,
  sections: [{ id: 'what', title: 'What happened', rows: [
    { kind: 'fact', label: 'Time', value: '2 h 14 m (estimate 2 h 09 m)' }, { kind: 'fact', label: 'Pauses', value: 'None' }, { kind: 'fact', label: 'Errors', value: 'None' },
    { kind: 'fact', label: 'Bed at start', value: '60°' }, { kind: 'fact', label: 'Filament', value: 'Teal PLA · 58 g' }, { kind: 'fact', label: 'Sliced with', value: '0.20 mm Standard' },
  ] }],
}
const runout = {
  id: 'h3c|paused_runout|', printerId: 'h3c', printerName: 'Bambu H3C', kind: 'paused_runout', severity: 'paused', title: 'Bambu H3C paused: filament ran out',
  body: 'Tray 2 ran out. The bed is holding at 60°.', at: null, alertId: null, short: 'paused, filament ran out',
  buttons: [{ action: 'load_filament', label: 'Load filament', style: 'primary', confirm: null, args: null }, { action: 'resume', label: 'Resume', style: 'normal', confirm: null, args: null }, { action: 'stop', label: 'Stop', style: 'danger', confirm: 'Stop and lose 2 h of printing?', args: null }],
}
const overview = {
  at: new Date().toISOString(), skewMs: 0, thresholds: { amberS: 10, staleS: 30, lostS: 120 },
  verdict: { tone: 'needs', headline: '1 needs you: Bambu H3C paused, filament ran out', detail: 'The other 2 are fine', firstPrinter: 'h3c' },
  printers: [
    { id: 'max', name: 'Sovol SV08 Max', group: 'on_track', heardAt: new Date().toISOString(), stale: false, rank: 2, short: 'printing', cards: [] },
    { id: 'h3c', name: 'Bambu H3C', group: 'needs_you', heardAt: new Date().toISOString(), stale: false, rank: 1, short: 'paused, filament ran out', cards: [runout] },
    { id: 'u1', name: 'Snapmaker U1', group: 'ready', heardAt: new Date().toISOString(), stale: false, rank: 3, short: 'ready', cards: [] },
  ],
  cards: [runout],
}
const words = { title: 'Chat', empty: 'Ask about a print.', placeholder: 'Ask or tell it anything', send: 'Send', attach: 'Attach a file', removeAttachment: 'Remove', newConversation: 'New conversation', delete: 'Delete', deleteTitle: 'Delete this conversation?', deleteMessage: '', cancel: 'Cancel', attachmentPromise: 'Your photo or file stays on this Mac.', notNow: 'Not now' }
const say = (id: string, kind: string, text: string) => ({ id, kind, text, attached: null, tone: kind === 'assistant' ? 'answer' : null, steps: [], proposal: null, source: null, jobId: null, options: [], answerable: false, image: null, retryText: null })
const st = (key: string, label: string, state: string, note: string | null) => ({ key, label, state, note })
const chat = {
  tabs: [{ threadId: 't1', label: 'Tonight’s prints', selected: true }, { threadId: 't2', label: 'Dragon colours', selected: false }],
  selected: 't1',
  items: [
    say('a', 'customer', 'Slow the SV08 to 80% for the top of the trees'),
    say('b', 'assistant', 'Done. The SV08 Max is at 80% speed from layer 187. Finish moves from 23:30 to about 23:52.'),
    say('c', 'customer', 'How come speed changes don’t work on the A1? We need a fix'),
    say('d', 'assistant', 'The A1 only takes four fixed speed levels, and the app sends it a percentage, which it ignores. Fixing that means changing the app itself, so I’ve sent it to Owlka.'),
  ],
  note: null, statusLine: 'Replied 6 m ago', unavailable: null, draft: '', words, subject: null, running: false,
  owlkaJobs: [{
    id: 'task-1', title: 'Make speed changes work on the A1',
    stages: [st('sent', 'Sent', 'done', '13:22'), st('picked_up', 'Picked up', 'done', '13:23'), st('working', 'Working', 'done', '13:24'), st('waiting_for_you', 'Waiting for you', 'current', '6 min so far'), st('done', 'Done', 'todo', null)],
    line: 'The fix is built and reviewed. It needs your tap to release build 58 to your phone.', lead: 'Waiting for you in Owlka.', tone: 'waiting', canResend: false, taskId: 'task-1',
  }],
  jobsWaiting: '1 request waiting for you',
}
const siteCard = (site: string, id: string, title: string, rating: number, prints: number | null, fits: string[]) => ({
  site, id, title, url: '', image: byName(title), designer: { name: 'x' }, likes: null, downloads: null, prints, rating, multicolour: null, paid: false, fits, badges: [],
})
const all = ['max', 'u1', 'h3c']
const library = ['Corkscrew tree', 'Slinky slipper v2', 'Xmas spinner', 'Spring newt', 'Dragon egg', 'Saxon helmet'].map((n, i) => ({ id: `m${i}`, name: `${n}.3mf`, format: '3MF', detail: '', problem: null, path: `/lib/${n}.3mf` }))

let runStage = scenario === 'failed' ? 'failed' : 'done'
;(window as any).__TAURI_INTERNALS__ = {
  transformCallback: () => 0,
  invoke: async (cmd: string, args: any) => {
    switch (cmd) {
      case 'pair': return { paired: true, viaRelay: false, needsACode: false, problem: null }
      case 'outside_take': return []
      case 'alerts_tick': return { unread: 1 }
      case 'queue_next_up': return []
      case 'printers_overview': return overview
      case 'model_page_get': return kept
      case 'model_page_put': return true
      case 'model_page_inspect': return inspected
      case 'model_page_loaded': return loaded
      case 'printers': return cards
      case 'printers_screen': return { cards, needsYou: [{ printerId: 'h3c', printerName: 'Bambu H3C', kind: 'paused', message: 'filament ran out', progressNote: null, expectState: 'paused', actions: [] }] }
      case 'make_fits': return { headline: '', printers: [{ printerId: 'u1', name: 'U1', fits: 6, reason: null, bed: null, copies: [], keptClear: [], estimateLine: null, long: null, canPrepare: true }], objectsPerCopy: 1, estimateNote: null, problem: null }
      case 'slicing_setup':
        return {
          presets: [
            { id: 'machine', chosen: 'Snapmaker U1 (0.4 nozzle)', options: [{ name: 'Snapmaker U1 (0.4 nozzle)' }] },
            { id: 'process', chosen: '0.20 mm Standard', options: ['0.20 mm Standard', '0.16 mm Optimal', '0.28 mm Draft'].map((name) => ({ name })) },
            { id: 'filament', chosen: 'Snapmaker PLA', options: ['Snapmaker PLA', 'Snapmaker PETG', 'Generic PLA Silk'].map((name) => ({ name })) },
          ],
        }
      case 'slicer_settings_view':
        return { title: 'Settings', summary: '', banners: [], changedCount: 0, changedText: '', filtering: !!args.query.text, matchText: null, highlights, sections: [], empty: null, truncated: null, edits: args.edits, dropped: null }
      case 'model_page_slice':
        return runStage === 'failed'
          ? { run: 1, stage: 'failed', line: null, elapsed: '4 s', failure: 'The slicer would not accept Walls: 3 together with Spiral vase: On. Change one of them and slice again.', failedSetting: { key: 'wall_loops', search: 'wall loops' }, preview: null }
          : { run: 1, stage: 'done', line: null, elapsed: '41 s', failure: null, failedSetting: null, preview }
      case 'thumbnail': return byName(args.path)
      case 'picture':
        return { dataUrl: args.address.includes('candidates') ? sliced : args.address.includes('h-newt') ? newt() : args.address.includes('h-tree') ? tree() : args.address.includes('queued') || args.address.includes('/queue/') ? byName(args.address.includes('poop') ? 'tray' : args.address.includes('fidget') ? 'spinner' : args.address.includes('slinky') ? 'slipper' : 'x') : plate, source: 'embedded', reason: null }
      case 'printer_snapshot': return cam
      case 'modelwork_library': return { countText: '', models: library, stepFiles: [], designs: [], othersNote: null, unreadableNote: null, empty: null }
      case 'sites_call':
        if (args.path.includes('makerworld')) return { status: 200, body: { items: [siteCard('makerworld', '1', 'Snowflake fidget spinner', 4.8, 12000, all), siteCard('makerworld', '3', 'Print-in-place slipper', 4.6, null, all), siteCard('makerworld', '5', 'Articulated gecko', 4.9, 80000, all)] } }
        return { status: 200, body: { items: [siteCard('printables', '2', 'Spiral fidget tree', 4.7, null, all), siteCard('printables', '4', 'Robot’s helper helmet', 4.4, null, ['max']), siteCard('printables', '6', 'Fidget tray', 4.2, null, all)] } }
      case 'queue_view': return queue
      case 'history': return history
      case 'job_detail': return detail
      case 'model_for_print': return { kind: 'one', model: { ...library[3], path: '/lib/Spring newt.3mf' }, scale: null }
      case 'chat_open':
      case 'chat_reload': return chat
      default:
        return null
    }
  },
}
if (scenario === 'make') localStorage.setItem('pp.make.search', 'christmas fidget')

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
)
document.body.style.margin = '0'

const until = async (sel: string, tries = 160) => {
  for (let i = 0; i < tries; i++) {
    const el = document.querySelector(sel) as HTMLElement | null
    if (el && !(el as HTMLButtonElement).disabled) return el
    await new Promise((r) => setTimeout(r, 50))
  }
  throw new Error(`never saw ${sel}`)
}
;(async () => {
  const tab = scenario === 'jobs' ? 'jobs' : scenario === 'chat' ? 'chat' : 'make'
  ;(await until(`[data-testid="nav-${tab}"]`)).click()
  if (tab === 'make' && scenario !== 'make') (await until('[data-testid="make-mine-m1"]')).click()
  if (scenario === 'preview' || scenario === 'sheet' || scenario === 'failed') {
    ;(await until('[data-testid="mp-button"]')).click()
    if (scenario === 'sheet') {
      await new Promise((r) => setTimeout(r, 300))
      ;(await until('[data-testid="mp-button"]')).click()
      await until('[data-testid="print-tick"] input')
      ;(document.querySelector('[data-testid="print-tick"] input') as HTMLInputElement).click()
    }
  }
  if (scenario === 'jobs') {
    ;(await until('[data-testid="jobs-history-h-newt"]')).click()
  }
})()
