// A browser harness for LOOKING at the real Queue screen, never for testing it (the twin of harness.tsx).
//
// Tauri's one door, `window.__TAURI_INTERNALS__.invoke`, is replaced by a mock whose every answer is the JSON the
// real Rust code produced (`cargo test dump_the_queue_screens -- --ignored`, written to queue-screens.json). So what
// is on screen is the real React component drawing the real Rust output; only the transport is faked.
//
// NOTHING HERE TALKS TO A HUB OR A PRINTER. The mock answers `queue_start_entry` from a file; no request leaves the page.
// Scenario comes from ?s=. A script presses what a person would: Start, then (after a stop) Send anyway.
import React from 'react'
import { createRoot } from 'react-dom/client'
import '../../src/theme.css'
import Queue from '../../src/Queue'

const scenario = new URLSearchParams(location.search).get('s') ?? 'ready'
const screens: Record<string, any> = await (await fetch('./queue-screens.json')).json()

// Which view the screen opens on.
const opening: Record<string, string> = {
  ready: 'ready',
  stop: 'ready',
  anyway: 'ready',
  'no-room': 'ready',
  sending: 'sending',
}

const calls: any[] = []
;(window as any).__calls = calls
;(window as any).__TAURI_INTERNALS__ = {
  transformCallback: () => 0,
  invoke: async (cmd: string, args: any) => {
    switch (cmd) {
      case 'queue_view':
        return screens[opening[scenario]]
      case 'queue_start_entry':
        calls.push({ cmd, args })
        if (scenario === 'stop' || (scenario === 'anyway' && !args.sendAnyway)) return screens.outcome_stop
        if (scenario === 'no-room') return screens.outcome_no_room
        return screens.outcome_sending
      default:
        throw `the render harness has no answer for ${cmd}`
    }
  },
}

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <div className="main">
      <Queue />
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

;(async () => {
  const id = screens.entry_id
  if (scenario === 'stop' || scenario === 'anyway' || scenario === 'no-room') {
    ;(await until(`[data-testid="queue-start-${id}"]`)).click()
    if (scenario === 'stop' || scenario === 'anyway') await until(`[data-testid="queue-send-anyway-${id}"]`)
    if (scenario === 'no-room') await until(`[data-testid="queue-start-problem-${id}"]`)
  }
  if (scenario === 'anyway') {
    ;(await until(`[data-testid="queue-send-anyway-${id}"]`)).click()
    await until(`[data-testid="queue-start-${id}"]`)
  }
  if (scenario === 'ready') await until(`[data-testid="queue-start-${id}"]`)
  if (scenario === 'sending') await until(`[data-testid="queue-ready-${id}"]`)
  await new Promise((r) => setTimeout(r, 300))
  document.title = 'ready ' + JSON.stringify(calls.map((c) => ({ id: c.args.entryId, printer: c.args.printerId, anyway: c.args.sendAnyway })))
})()
