// A browser harness for LOOKING at the Mac Printers screens drawing real Rust output (robustness, workstream E), never for
// testing them. `?s=` names a scenario whose JSON was made by `truth::tests::dump_render_fixtures` from hub-shaped payloads in
// `render-tmp/` (not committed: real printer names). Tauri's one door is replaced by a fake; NOTHING HERE TALKS TO A HUB OR A
// PRINTER: a printer command is recorded in the page title and never answered. `?page=<printer id>` opens that printer's page.
// The clock is frozen at the payload's own time so nothing reads stale.
import React from 'react'
import { createRoot } from 'react-dom/client'
import '../../src/theme.css'
import App from '../../src/App'

const q = new URLSearchParams(location.search)
const s = q.get('s') ?? 'contract'
const screen = await (await fetch(`/render-tmp/out/${s}.screen.json`)).json()
const NOW: number = screen.nowMs
Date.now = () => NOW
const calls: string[] = []
;(window as any).__TAURI_INTERNALS__ = {
  transformCallback: () => 0,
  invoke: async (cmd: string, args: any) => {
    switch (cmd) {
      case 'pair':
        return { paired: true, base: '', problem: null, needsACode: false, viaRelay: false }
      case 'alerts_tick':
        return { unread: 0, shown: 0 }
      case 'alerts_unread':
        return 0
      case 'printers_overview':
        return screen.overview
      case 'printers_screen':
        return { cards: screen.cards, needsYou: [], order: screen.order }
      case 'printers':
        return screen.cards
      case 'queue_next_up':
        return []
      case 'printer_detail': {
        const c = screen.cards.find((x: any) => x.id === args.printerId)
        return { id: args.printerId, name: c?.name ?? '', colour: null, stateLabel: c?.state_label ?? '', line: c?.line ?? '', percent: c?.percent ?? 0, jobTitle: c?.job_title ?? null, facts: [], temps: [], tempsNote: null, alerts: [], charts: [], chartsNote: null, camera: null, abilities: null, materials: screen.materials?.[args.printerId] ?? [], printTools: [] }
      }
      case 'printer_controls':
        return { printerId: args.printerId, expectState: 'printing', offered: true, note: null, canPause: true, canResume: false, canStop: true, canEmergencyStop: true, speed: null, flow: null, heaters: [], fans: [], light: null, zOffset: null, canSkipObjects: true, motion: null, extrude: null, calibrations: [], idleOnlyNote: null }
      case 'printer_send':
      case 'needs_you_send':
      case 'plate_cleared':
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
const page = q.get('page')
if (page) {
  ;(await until(`[data-testid="lead-${page}"] .rd-cardlink, [data-testid="printing-${page}"] .rd-cardlink, [data-testid="ready-${page}"] .rd-cardlink`)).click()
  await until('[data-testid="printer-page"]')
}
// `?dismiss=1`: close the failure alert a "check needed" card opens by itself, to see the screen under it.
if (q.get('dismiss')) {
  await new Promise((r) => setTimeout(r, 500))
  ;(document.querySelector('[role="dialog"] [aria-label="Close"], .rd-dialog .rd-x') as HTMLElement | null)?.click()
}
if (q.get('jump')) {
  await new Promise((r) => setTimeout(r, 400))
  ;(await until(`[data-testid="jump-${q.get('jump')}"]`)).click()
}
