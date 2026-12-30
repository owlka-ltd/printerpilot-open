// A browser harness for LOOKING at the Mac Filament card with the "How full is this reel?" line, never for testing it. The real
// component draws what the real Rust `filament::view` produced (`cargo test dump_the_fullness_screens -- --ignored`). Tauri's
// `invoke` is a mock: tapping an answer swaps in the "after" view, as the hub's counted reel would. NOTHING HERE TALKS TO A
// HUB OR A PRINTER. Scenario from ?s= : asking (the line), after (answered), refused (the hub's sentence under the line).
import React from 'react'
import { createRoot } from 'react-dom/client'
import '../../src/theme.css'
import Filament from '../../src/Filament'

const s = new URLSearchParams(location.search).get('s') ?? 'asking'
const screens: Record<string, any> = await (await fetch('./fullness-screens.json')).json()
let answered = s === 'after'
;(window as any).__TAURI_INTERNALS__ = {
  transformCallback: () => 0,
  invoke: async (cmd: string) => {
    if (cmd === 'printer_filament') return answered ? screens.after : screens.asking
    if (cmd === 'filament_fullness') {
      if (s === 'refused') throw 'Slot 4 already has a reel. Weigh that reel instead.'
      answered = true
      return undefined
    }
    throw new Error(`no answer for ${cmd}`)
  },
}
createRoot(document.getElementById('root')!).render(
  <div style={{ maxWidth: 560 }}>
    <Filament printerId="u1" printerName="Snapmaker U1" stateKey="Idle" />
  </div>,
)
// The refused scenario taps the first choice so the hub's sentence shows under the line.
if (s === 'refused') setTimeout(() => (document.querySelector('[data-testid^="fullness-3-"]') as HTMLElement | null)?.click(), 600)
