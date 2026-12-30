// A browser harness for LOOKING at the real Queue tab (one section per queue) and the real Lists screen, never for testing
// them. Tauri's one door, `window.__TAURI_INTERNALS__.invoke`, is replaced by a mock whose answers are the JSON the real
// Rust code produced (`cargo test dump_the_named_screens -- --ignored`, written to named-screens.json).
//
// NOTHING HERE TALKS TO A HUB OR A PRINTER, and nothing is started: the mock has no answer for `queue_start_entry`, so
// pressing Start in this page would throw. Scenario comes from ?s= : queue, manage, old, lists.
import React from 'react'
import { createRoot } from 'react-dom/client'
import '../../src/theme.css'
import Queue from '../../src/Queue'
import Lists from '../../src/Lists'
import Printers from '../../src/Printers'
import { AddTo } from '../../src/AddTo'

const scenario = new URLSearchParams(location.search).get('s') ?? 'queue'
const screens: Record<string, any> = await (await fetch('./named-screens.json')).json()

// A flat coloured square stands in for the hub's render, so the rows look like they will with a picture.
const square = (seed: string) => {
  const hue = [...seed].reduce((a, c) => a + c.charCodeAt(0) * 7, 0) % 360
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="96" height="96"><rect width="96" height="96" rx="10" fill="hsl(${hue},45%,70%)"/><circle cx="48" cy="48" r="22" fill="hsl(${hue},45%,45%)"/></svg>`
  return 'data:image/svg+xml;base64,' + btoa(svg)
}

const calls: any[] = []
;(window as any).__calls = calls
;(window as any).__TAURI_INTERNALS__ = {
  transformCallback: () => 0,
  invoke: async (cmd: string, args: any) => {
    calls.push({ cmd, args })
    switch (cmd) {
      case 'queue_view':
        return scenario === 'old' ? screens.old : screens.queue
      case 'printers': {
        const base = { group: 'ready', state_label: 'Ready', line: 'Ready', percent: null, job_title: null, can_start_now: true, why_not_startable: null, nozzle_c: 25, bed_c: 24, colour: null, running: false, print_name: null, layer_text: null, eta_text: null, camera: null, no_camera_text: null, photo_key: 'x', can_control: false }
        return [
          { ...base, id: 'sv08', name: 'SV08 Max' },
          { ...base, id: 'u1', name: 'Snapmaker U1' },
        ]
      }
      case 'queue_next_up':
        return screens.next_up
      case 'queue_choices':
        return screens.queue.queues.filter((q: any) => q.id !== '').map((q: any) => ({ id: q.id, name: q.name, feedsText: q.feedsText }))
      case 'lists_view':
        return screens.lists
      case 'picture':
        return { dataUrl: square(args.address), source: 'model', reason: null }
      default:
        throw `the render harness has no answer for ${cmd}`
    }
  },
}

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <div className="main">
      {scenario === 'lists' ? <Lists /> : scenario === 'printers' ? <Printers onOpenModel={() => {}} onOpenLibrary={() => {}} /> : scenario === 'addto' ? (
        <div className="card" style={{ padding: 16, width: 420 }}>
          <div className="pp-body-medium">Desk Vase</div>
          <AddTo testId="demo" queue={{ libraryId: 'lib-vase' }} list={{ libraryId: 'lib-vase' }} />
        </div>
      ) : <Queue />}
    </div>
  </React.StrictMode>,
)

if (scenario === 'addto') {
  const until2 = async (sel: string) => {
    for (let i = 0; i < 80; i++) {
      const el = document.querySelector(sel) as HTMLElement | null
      if (el) return el
      await new Promise((r) => setTimeout(r, 50))
    }
    throw new Error('never saw ' + sel)
  }
  ;(await until2('[data-testid="demo-queue"]')).click()
}

if (scenario === 'manage') {
  const until = async (sel: string) => {
    for (let i = 0; i < 80; i++) {
      const el = document.querySelector(sel) as HTMLElement | null
      if (el) return el
      await new Promise((r) => setTimeout(r, 50))
    }
    throw new Error(`never saw ${sel}`)
  }
  ;(await until('[data-testid="queue-manage-toggle"]')).click()
}
