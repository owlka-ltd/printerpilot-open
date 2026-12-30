// A browser harness for LOOKING at the real Files and Slice screens, never for testing them.
//
// Tauri's webview gives the app one door to the world, `window.__TAURI_INTERNALS__.invoke`. This replaces that
// door with a mock whose every answer is the JSON the real Rust code produced for the hub's own fixture
// (`cargo test dump_the_slice_screens -- --ignored`, written to screens.json). So what is on screen is the real
// React components drawing the real Rust output; only the transport is faked.
//
// Scenario comes from ?s=. After the page mounts, a script clicks what a person would: the file row, then Slice,
// then (for some scenarios) Add to queue. Nothing is slicing: there is no hub.
import React from 'react'
import { createRoot } from 'react-dom/client'
import '../../src/theme.css'
import App from '../../src/Files'

type Screens = Record<string, any>
const scenario = new URLSearchParams(location.search).get('s') ?? 'setup'

const screens: Screens = await (await fetch('./screens.json')).json()

const view: Record<string, string | null> = {
  setup: null,
  'setup-06': null,
  'setup-wrong-nozzle': null,
  'no-profiles': null,
  running: 'running',
  'running-pct': 'running_pct',
  done: 'done',
  'done-plates': 'done_two_plates',
  'done-queued': 'done',
  failed: 'failed',
  'failed-long': 'failed_long',
}

;(window as any).__TAURI_INTERNALS__ = {
  transformCallback: () => 0,
  invoke: async (cmd: string, args: any) => {
    switch (cmd) {
      case 'files':
        return screens.files
      case 'printers':
        return []
      case 'thumbnail':
        return null
      case 'slicing_setup': {
        if (scenario === 'no-profiles' && args.printerId === 'mystery') return screens.setup_mystery
        if (scenario === 'setup-wrong-nozzle' && args.picks?.process) return screens.setup_acme_wrong_nozzle
        if (args.picks?.machine?.includes('0.6')) return screens.setup_acme_06
        return screens.setup_acme
      }
      case 'slicing_start':
        return { jobId: 'job', view: screens[view[scenario]!] }
      case 'slicing_job':
        return screens[view[scenario]!]
      case 'slicing_add_to_queue':
        return screens.queued
      default:
        throw `the render harness has no answer for ${cmd}`
    }
  },
}

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <div className="main">
      <App />
    </div>
  </React.StrictMode>,
)

const until = async (sel: string, tries = 80) => {
  for (let i = 0; i < tries; i++) {
    const el = document.querySelector(sel) as HTMLElement | null
    if (el) return el
    await new Promise((r) => setTimeout(r, 50))
  }
  throw new Error(`never saw ${sel}`)
}
const pick = async (testid: string, value: string) => {
  const el = (await until(`[data-testid="${testid}"]`)) as HTMLSelectElement
  const set = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')!.set!
  set.call(el, value)
  el.dispatchEvent(new Event('change', { bubbles: true }))
}

;(async () => {
  ;(await until('.file-row')).click()
  await until('[data-testid="slice-setup"]')
  if (scenario === 'setup-06') await pick('slice-preset-machine', 'Acme A1 (0.6 nozzle)')
  if (scenario === 'setup-wrong-nozzle') {
    await pick('slice-preset-machine', 'Acme A1 (0.6 nozzle)')
    await new Promise((r) => setTimeout(r, 200))
    await pick('slice-preset-process', '0.20mm Standard @Acme A1 (0.4 nozzle)')
  }
  if (scenario === 'no-profiles') (await until('[data-testid="slice-printer-mystery"]')).click()
  if (view[scenario]) {
    ;(await until('[data-testid="slice-button"]')).click()
    if (scenario === 'done-queued') (await until('[data-testid="slice-add-to-queue"]')).click()
    if (scenario === 'done-queued') await until('[data-testid="slice-queued"]')
    if (scenario.startsWith('failed')) ((await until('[data-testid="slice-failed-raw"]')) as HTMLDetailsElement).open = true
  }
  document.title = 'ready'
})()
