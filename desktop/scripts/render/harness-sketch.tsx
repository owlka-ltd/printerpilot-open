// A browser harness for LOOKING at the real sketch editor and the real workbench (variables card, link chips, sketch row),
// never for testing them. Tauri's one door, `window.__TAURI_INTERNALS__.invoke`, is replaced by a mock whose answers are views
// the real Rust produced: `?s=<name>` loads `<name>.json` from the folder render-sketch.sh copies in (made by driving the Rust
// commands against a hub). NOTHING HERE TALKS TO A HUB OR A PRINTER: an action the views do not answer throws.
import React from 'react'
import { createRoot } from 'react-dom/client'
import '../../src/theme.css'
import { SketchEditor } from '../../src/SketchPad'
import { WorkbenchDoor } from '../../src/Workbench'

const scenario = new URLSearchParams(location.search).get('s') ?? '04-fully-defined'
const load = async (n: string) => (await fetch(`./${n}.json`)).json()
const view = await load(scenario)
const words = await load('words')
const shapesWords = await load('shapes-words')
const isEditor = 'badge' in view

;(window as any).__TAURI_INTERNALS__ = {
  transformCallback: () => 0,
  invoke: async (cmd: string) => {
    switch (cmd) {
      case 'cad_sketch_open':
      case 'cad_sketch_solve':
      case 'cad_sketch_act':
        return view
      case 'cad_words':
        return words
      case 'shapes_words':
        return shapesWords
      case 'cad_open':
        return { ...view, selected: 'extrude' }
      case 'cad_model':
      case 'cad_preview':
        return { state: 'failed', message: 'The 3D view is not drawn in this render check.' }
      case 'cad_logo_colours':
        return null
      case 'printers':
        return []
      default:
        throw `the render harness has no answer for ${cmd}`
    }
  },
}

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    {isEditor ? (
      <SketchEditor step="extrude" field="sketch" onDone={() => {}} onCancel={() => {}} />
    ) : (
      <div className="main">
        <WorkbenchDoor open={{ kind: 'open', id: view.designId ?? 'x' }} onBack={() => {}} />
      </div>
    )}
  </React.StrictMode>,
)
