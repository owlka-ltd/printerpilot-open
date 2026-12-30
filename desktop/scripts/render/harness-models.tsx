// A browser harness for LOOKING at the real Models screen, never for testing it (the twin of harness.tsx and harness-queue.tsx).
//
// Tauri's one door, `window.__TAURI_INTERNALS__.invoke`, is replaced by a mock whose every answer is the JSON the real Rust
// code produced for the hub's own fixture (`cargo test dump_the_model_screens -- --ignored`, written to model-screens.json).
// So what is on screen is the real React component drawing the real Rust output; only the transport is faked.
//
// NOTHING HERE TALKS TO A HUB OR A PRINTER. The mock answers from a file; no request leaves the page. What the form sent
// is recorded in the page title (and printed by render-models.sh), so the page's presses can be read back.
// Scenario comes from ?s=. A script presses what a person would: a model, then (for some) fills the form and presses Make.
import React from 'react'
import { createRoot } from 'react-dom/client'
import '../../src/theme.css'
import Models from '../../src/Models'

const scenario = new URLSearchParams(location.search).get('s') ?? 'list'
const screens: Record<string, any> = await (await fetch('./model-screens.json')).json()

// Which model the page presses, and what the screen is shown for it.
const model: Record<string, string> = {
  ginger: 'ginger',
  form: 'ginger',
  done: 'ginger',
  'edit-refused': 'ginger',
  'edit-typo': 'ginger',
  kitty: 'kitty',
  stl: 'stl',
  open: 'open',
  'bad-part': 'ginger',
  'inspect-refused': 'ginger',
  looking: 'ginger',
}

const calls: any[] = []
;(window as any).__calls = calls
;(window as any).__TAURI_INTERNALS__ = {
  transformCallback: () => 0,
  invoke: async (cmd: string, args: any) => {
    switch (cmd) {
      case 'modelwork_library':
        if (scenario === 'library-error') throw screens.errors.library
        return scenario === 'done' ? screens.library_after : screens.library
      case 'modelwork_inspect':
        if (scenario === 'inspect-refused') throw screens.errors.inspect_timeout
        if (scenario === 'looking') return new Promise(() => {})
        if (scenario === 'bad-part') return screens.inspect.bad_part
        return screens.inspect[model[scenario]]
      case 'modelwork_edit':
        calls.push(args.steps)
        document.title = JSON.stringify(args.steps)
        if (scenario === 'edit-refused') throw screens.errors.edit_band
        return screens.done
      default:
        throw `the render harness has no answer for ${cmd}`
    }
  },
}

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <div className="main">
      <Models />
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
const typeInto = async (testid: string, text: string) => {
  const el = (await until(`[data-testid="${testid}"]`)) as HTMLInputElement
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(el, text)
  el.dispatchEvent(new Event('input', { bubbles: true }))
}
const pick = async (testid: string, value: string) => {
  const el = (await until(`[data-testid="${testid}"]`)) as HTMLSelectElement
  Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')!.set!.call(el, value)
  el.dispatchEvent(new Event('change', { bubbles: true }))
}
const settle = () => new Promise((r) => setTimeout(r, 150))

;(async () => {
  if (scenario === 'list' || scenario === 'library-error') {
    await until(scenario === 'list' ? '[data-testid="model-list"]' : '[data-testid="model-library-error"]')
    document.title = 'ready'
    return
  }
  const id = screens.ids[model[scenario]]
  ;(await until(`[data-testid="model-${id}"]`)).click()
  if (scenario === 'looking') {
    await until('[data-testid="model-looking"]')
  } else if (scenario === 'inspect-refused') {
    await until('[data-testid="model-inspect-error"]')
  } else {
    await until('[data-testid="model-inspection"]')
  }
  if (['form', 'done', 'edit-refused', 'edit-typo'].includes(scenario)) {
    await until('[data-testid="model-edit-form"]')
    await typeInto('model-step-1-amount', scenario === 'edit-typo' ? 'eighteen' : '18')
    await pick('model-step-1-op', 'scale')
    // the second change: cut a hex hole
    ;(Array.from(document.querySelectorAll('button')).find((b) => b.textContent === 'Add a change') as HTMLElement).click()
    await until('[data-testid="model-step-2"]')
    await pick('model-step-2-op', 'hole')
    await pick('model-step-2-axis', 'y')
    await settle()
    await typeInto('model-step-2-across', '128')
    await typeInto('model-step-2-up', '9')
    await typeInto('model-step-2-size', '7.8')
    await typeInto('model-step-2-distance', '133.8709')
    const reach = document.querySelectorAll('[data-testid="model-step-2"] select')[4] as HTMLSelectElement
    Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')!.set!.call(reach, 'end')
    reach.dispatchEvent(new Event('change', { bubbles: true }))
    await settle()
  }
  if (['done', 'edit-refused', 'edit-typo'].includes(scenario)) {
    if (scenario === 'edit-typo') {
      // Rust refuses a typo; the harness shows the sentence Rust wrote for it.
      ;(window as any).__TAURI_INTERNALS__.invoke = async (cmd: string) => {
        if (cmd === 'modelwork_edit') throw screens.errors.typo
        return screens.library
      }
    }
    ;(await until('[data-testid="model-edit-button"]')).click()
    await until(scenario === 'done' ? '[data-testid="model-edit-done"]' : '[data-testid="model-edit-error"]')
  }
  document.title = document.title === 'PrinterPilot models screen render check' ? 'ready' : document.title
})()
