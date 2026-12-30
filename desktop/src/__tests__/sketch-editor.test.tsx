// The constrained sketch editor and the variables card, as the customer meets them. Rust (`cad/sketch_edit.rs`,
// `cad/variables.rs`) is replaced by a fake that records every command: what these pin is what the WINDOW sends, when, and how
// often. What Rust decides is pinned in `cad/sketch_tests.rs` and `cad/end_to_end.rs`.
import { act as rtlAct, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { CadWorkbench, SketchEditAction, SketchEditorView } from '../api'

type Call = { cmd: string; args: Record<string, unknown> }
const calls: Call[] = []
const sent = (cmd: string) => calls.filter((c) => c.cmd === cmd)
const acts = () => sent('cad_sketch_act').map((c) => c.args.action as SketchEditAction)

const sketchView = (over: Partial<SketchEditorView> = {}): SketchEditorView => ({
  title: 'Outline, seen from above',
  side: false,
  axes: 'across is left to right',
  tool: 'select',
  tools: [
    { tool: 'select', label: 'Select', key: 'V' },
    { tool: 'line', label: 'Line', key: 'L' },
    { tool: 'arc', label: 'Arc', key: 'A' },
    { tool: 'circle', label: 'Circle', key: 'C' },
  ],
  toolHint: 'Click to select.',
  points: [
    { id: 'p1', at: [0, 0], selected: false, free: false, fixed: true, openEnd: false, inChain: false },
    { id: 'p2', at: [40, 0], selected: false, free: true, fixed: false, openEnd: false, inChain: false },
  ],
  entities: [{ id: 'l1', kind: 'line', path: [[0, 0], [40, 0]], selected: false, free: true }],
  dimensions: [
    { rule: 'd1', level: 0, kind: 'distance', from: [0, 0], to: [40, 0], at: [20, 0], normal: [0, 1], text: '40 mm', editText: '40', linked: null, selected: false, conflict: false, title: 'd1, which makes l1 40 mm long' },
    { rule: 'd2', kind: 'distance', from: [0, 0], to: [40, 0], at: [20, 0], normal: [0, 1], text: '12 mm', editText: '12', linked: null, selected: false, conflict: true, title: 'd2' },
  ],
  glyphs: [{ rule: 'k1', kind: 'horizontal', symbol: 'H', title: 'k1, which keeps l1 level', at: [20, 0], stack: 0, selected: false, conflict: false }],
  palette: [],
  paletteHint: 'Select points, lines, arcs or circles to see the rules that fit them.',
  selectionText: null,
  badge: { state: 'unknown', label: 'Not checked yet.', words: '' },
  note: null,
  openNote: null,
  canUndo: false,
  canRedo: false,
  canDelete: false,
  canStartAgain: false,
  snap: true,
  probe: null,
  chain: [],
  dragging: false,
  generation: 0,
  bounds: [0, 0, 40, 0],
  countsText: '2 of 64 points',
  variables: ['width'],
  ...over,
})

let sk: SketchEditorView
let wb: CadWorkbench

const workbench = (): CadWorkbench => ({
  title: 'Bracket',
  designId: 'br-1',
  head: 'r1',
  isNew: false,
  name: 'Bracket',
  steps: [{ id: 'extrude', number: 1, title: 'A flat outline stood up', facts: '', cuts: false, canUp: false, canDown: false }],
  stepCountText: '1 of 60',
  emptyText: null,
  canAdd: true,
  ops: [],
  opsTitle: '0 kinds of step',
  selected: 'extrude',
  editor: {
    id: 'extrude',
    title: 'A flat outline stood up',
    what: 'A sketch stood up',
    cuts: false,
    rows: [
      { kind: 'sketch', name: 'sketch', label: 'Outline, seen from above', summary: '6 lines, 1 circle · 15 rules', drawing: [[[0, 0], [40, 0]]], axes: 'across is left to right', side: false, editLabel: 'Edit the sketch', value: {}, spec: {} },
      { kind: 'number', name: 'height', label: 'Height', help: '', value: 12, valueText: '12 mm', min: 0.4, max: 600, minText: '0.4 mm', maxText: '600 mm', step: 0.1, editText: '12', isDefault: false, resetLabel: 'Reset' },
    ],
    shape: null,
    shapeGroups: [],
    shapeId: null,
    axes: null,
    note: null,
    links: [
      { row: 'height', scope: 'field', key: 'extrude.height', formula: 'tall' },
    ],
  },
  save: { canSave: false, reason: null, showReason: false, button: 'Save' },
  dirty: false,
  busy: false,
  generation: 1,
  canPreview: true,
  notSavedNote: 'Nothing is saved until you press Save.',
  note: null,
  problem: null,
  saved: null,
  actions: null,
  versions: [],
  versionsProblem: null,
  variables: {
    title: 'Variables',
    intro: 'Named numbers that other numbers follow.',
    rows: [{ name: 'tall', text: '12', isFormula: false, valueText: '= 12', problem: null, usesText: 'Used by 1 number', uses: 1 }],
    canAdd: true,
    addLabel: 'Add a variable',
    addNote: null,
    names: ['tall'],
    help: 'Numbers, other variables',
  },
})

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: Record<string, unknown> = {}) => {
    calls.push({ cmd, args })
    switch (cmd) {
      case 'cad_sketch_open':
        return sk
      case 'cad_sketch_solve':
        sk = { ...sk, badge: { state: 'exact', label: 'Fully defined', words: 'Every point is held in place: this sketch is completely defined.' } }
        return sk
      case 'cad_sketch_act': {
        const a = args.action as SketchEditAction
        if (a.op === 'tool') sk = { ...sk, tool: a.tool }
        if (a.op === 'dragBegin') sk = { ...sk, dragging: true }
        if (a.op === 'dragTo') sk = { ...sk, generation: sk.generation + 1 }
        if (a.op === 'dragEnd') sk = { ...sk, dragging: false }
        if (a.op === 'selectRule') sk = { ...sk, dimensions: sk.dimensions.map((d) => ({ ...d, selected: d.rule === a.id })) }
        if (a.op === 'addRule' || a.op === 'setValue' || a.op === 'place' || a.op === 'delete' || a.op === 'link') sk = { ...sk, generation: sk.generation + 1 }
        return sk
      }
      case 'cad_sketch_close':
        return { ...wb, dirty: true, note: args.keep ? 'kept' : null }
      case 'cad_words':
        return { backToDesigns: '‹ Designs', loading: 'Opening…', done: 'Done', tryAgain: 'Try again', nameLabel: 'Name', stepsHeading: 'Steps', addStep: 'Add a step', moveUp: 'Up', moveDown: 'Down', duplicate: 'Dup', delete: 'Del', notSaved: '' }
      case 'shapes_words':
        return { sketch: {}, built: {} }
      case 'cad_open':
      case 'cad_edit':
        return wb
      case 'cad_model':
      case 'cad_preview':
        return { state: 'failed', message: 'no picture in tests' }
      case 'cad_logo_colours':
        return null
      case 'printers':
        return []
      default:
        throw new Error(`unexpected command ${cmd}`)
    }
  },
}))
vi.mock('../scene3d', () => ({
  Stage3D: class {
    setPlate() {}
    setCamera() {}
    setModel() {}
    setView() {}
    setSizeBox() {}
    setWireframe() {}
    snapshot() {
      return ''
    }
    resetView() {}
    dispose() {}
  },
}))

import { SketchEditor } from '../SketchPad'
import { WorkbenchDoor } from '../Workbench'

beforeEach(() => {
  calls.length = 0
  sk = sketchView()
  wb = workbench()
})
afterEach(() => cleanup())

const openEditor = async (onDone = vi.fn(), onCancel = vi.fn()) => {
  render(<SketchEditor step="extrude" field="sketch" onDone={onDone} onCancel={onCancel} />)
  await screen.findByTestId('sketch-editor-canvas')
  return { onDone, onCancel }
}

describe('the sketch editor', () => {
  // MUTATION: drop the first solve after opening -> red.
  it('opens on the step’s sketch and asks the hub once how defined it is, showing its words', async () => {
    await openEditor()
    expect(sent('cad_sketch_open')[0].args).toEqual({ step: 'extrude', field: 'sketch' })
    await waitFor(() => expect(screen.getByTestId('sketch-dof').textContent).toBe('Fully defined'))
    expect(sent('cad_sketch_solve')).toHaveLength(1)
    expect(screen.getByTestId('sketch-dof-words').textContent).toContain('completely defined')
    expect(screen.getByTestId('sketch-dim-label-d1').querySelector('text')!.textContent).toBe('40 mm')
    expect(screen.getByTestId('sketch-dim-d2').getAttribute('class')).toContain('conflict')
    expect(screen.getByTestId('sketch-pt-p2').querySelector('circle')!.getAttribute('class')).toContain('free')
  })

  it('tools change by button and by key, and Escape finishes', async () => {
    await openEditor()
    fireEvent.click(screen.getByTestId('sketch-tool-line'))
    await waitFor(() => expect(acts()).toContainEqual({ op: 'tool', tool: 'line' }))
    fireEvent.keyDown(window, { key: 'c' })
    await waitFor(() => expect(acts()).toContainEqual({ op: 'tool', tool: 'circle' }))
    fireEvent.keyDown(window, { key: 'Escape' })
    await waitFor(() => expect(acts()).toContainEqual({ op: 'finish' }))
  })

  // MUTATION: offer a hard-coded rule list, or drop the palette's onClick -> red.
  it('the palette is what Rust says fits the selection, and a rule is ONE action then ONE solve once it settles', async () => {
    sk = sketchView({ palette: [{ rule: 'distance', title: 'Distance', symbol: '↦', what: 'Sets the straight distance', measures: true, reading: '40 mm' }], paletteHint: null })
    await openEditor()
    await waitFor(() => expect(sent('cad_sketch_solve')).toHaveLength(1))
    expect(screen.queryByTestId('sketch-rule-parallel')).toBeNull()
    expect(screen.getByTestId('sketch-rule-distance').textContent).toContain('40 mm')
    fireEvent.click(screen.getByTestId('sketch-rule-distance'))
    await waitFor(() => expect(acts()).toContainEqual({ op: 'addRule', rule: 'distance' }))
    await waitFor(() => expect(sent('cad_sketch_solve')).toHaveLength(2))
  })

  // MUTATION: solve on every dragTo (or schedule while dragging) -> red: the hub is asked once, after the pointer is up.
  it('a drag moves the point locally and the hub is asked only after the pointer comes up', async () => {
    await openEditor()
    await waitFor(() => expect(sent('cad_sketch_solve')).toHaveLength(1))
    const c = screen.getByTestId('sketch-editor-canvas')
    fireEvent.pointerDown(c, { button: 0, clientX: 450, clientY: 300, pointerId: 1 })
    for (const x of [460, 470, 480, 490]) fireEvent.pointerMove(c, { clientX: x, clientY: 300, pointerId: 1 })
    await waitFor(() => expect(acts().filter((a) => a.op === 'dragTo').length).toBeGreaterThan(2))
    expect(acts().find((a) => a.op === 'dragBegin')).toBeTruthy()
    await new Promise((r) => setTimeout(r, 400))
    expect(sent('cad_sketch_solve')).toHaveLength(1)
    fireEvent.pointerUp(c, { clientX: 490, clientY: 300, pointerId: 1 })
    await waitFor(() => expect(acts()).toContainEqual({ op: 'dragEnd' }))
    await waitFor(() => expect(sent('cad_sketch_solve')).toHaveLength(2))
    await new Promise((r) => setTimeout(r, 400))
    expect(sent('cad_sketch_solve')).toHaveLength(2)
  })

  it('a click with a drawing tool places, with the pointer in millimetres and a grab radius', async () => {
    sk = sketchView({ tool: 'line' })
    await openEditor()
    const c = screen.getByTestId('sketch-editor-canvas')
    fireEvent.pointerDown(c, { button: 0, clientX: 100, clientY: 100, pointerId: 1 })
    fireEvent.pointerUp(c, { clientX: 100, clientY: 100, pointerId: 1 })
    await waitFor(() => expect(acts().some((a) => a.op === 'place')).toBe(true))
    const p = acts().find((a) => a.op === 'place') as Extract<SketchEditAction, { op: 'place' }>
    expect(p.radius).toBeGreaterThan(0)
    expect(Number.isFinite(p.x) && Number.isFinite(p.y)).toBe(true)
  })

  // MUTATION: drop the label's edit box, or send the text anywhere but setValue -> red.
  it('a measurement is edited on its label: a number, or a variable’s name, sent as typed', async () => {
    await openEditor()
    fireEvent.click(screen.getByTestId('sketch-dim-label-d1'))
    await waitFor(() => expect(acts()).toContainEqual({ op: 'selectRule', id: 'd1', add: false }))
    await waitFor(() => expect(screen.getByTestId('sketch-measure')).toBeTruthy())
    fireEvent.click(screen.getByTestId('sketch-dim-label-d1'))
    const input = (await screen.findByTestId('sketch-dim-input-d1')) as HTMLInputElement
    expect(input.value).toBe('40')
    fireEvent.change(input, { target: { value: 'width' } })
    fireEvent.keyDown(input, { key: 'Enter' })
    await waitFor(() => expect(acts()).toContainEqual({ op: 'setValue', rule: 'd1', text: 'width' }))
    // and the variable picker beside the selected measurement links it
    fireEvent.change(screen.getByTestId('sketch-measure-link'), { target: { value: 'width' } })
    await waitFor(() => expect(acts()).toContainEqual({ op: 'link', rule: 'd1', formula: 'width' }))
  })

  it('a side sketch draws the line it spins round, with the hub’s words', async () => {
    sk = sketchView({ side: true, axes: 'across is outward from the middle line' })
    await openEditor()
    expect(screen.getByTestId('sketch-spin-axis')).toBeTruthy()
    expect(screen.getByText('across is outward from the middle line')).toBeTruthy()
  })

  // MUTATION: drop the shape note from the side panel -> red.
  it('a sweep path says in the hub’s words what it must be, and shows no outline warning Rust did not give', async () => {
    sk = sketchView({ draws: 'path', shapeNote: 'one open line of lines and arcs joined end to end, with two free ends and no circles', openNote: null })
    await openEditor()
    expect(screen.getByTestId('sketch-shape-note').textContent).toContain('one open line')
    expect(screen.queryByTestId('sketch-open-note')).toBeNull()
  })

  it('Done and Cancel say which', async () => {
    const { onDone, onCancel } = await openEditor()
    fireEvent.click(screen.getByTestId('sketch-editor-done'))
    expect(onDone).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByTestId('sketch-editor-cancel'))
    expect(onCancel).toHaveBeenCalledTimes(1)
  })
})

const openBench = async () => {
  render(<WorkbenchDoor open={{ kind: 'open', id: 'br-1' }} onBack={() => undefined} />)
  await screen.findByTestId('cad-workbench')
}

describe('a sketch step in the workbench', () => {
  // MUTATION: render the sketch field as "needs a newer PrinterPilot", or close without keeping -> red.
  it('shows the sketch, opens the editor on it, and Done keeps it in the step (an edit, not a save)', async () => {
    await openBench()
    expect(screen.getByTestId('sketch-summary').textContent).toBe('6 lines, 1 circle · 15 rules')
    fireEvent.click(screen.getByTestId('sketch-edit-sketch'))
    await screen.findByTestId('sketch-editor-canvas')
    fireEvent.click(screen.getByTestId('sketch-editor-done'))
    await waitFor(() => expect(sent('cad_sketch_close')).toHaveLength(1))
    expect(sent('cad_sketch_close')[0].args).toEqual({ keep: true, selected: 'extrude' })
    await waitFor(() => expect(screen.queryByTestId('sketch-editor')).toBeNull())
    expect(sent('cad_save')).toHaveLength(0)
  })
})

describe('variables', () => {
  // MUTATION: drop the card, or send the edit on every keystroke -> red.
  it('lists each variable with what the hub worked it out to, and an edit is ONE change when the box is left', async () => {
    await openBench()
    expect(screen.getByTestId('cad-var-value-tall').textContent).toBe('= 12')
    const box = screen.getByTestId('cad-var-text-tall') as HTMLInputElement
    fireEvent.change(box, { target: { value: '1' } })
    fireEvent.change(box, { target: { value: '15' } })
    expect(sent('cad_edit')).toHaveLength(0)
    fireEvent.blur(box)
    await waitFor(() => expect(sent('cad_edit')).toHaveLength(1))
    expect(sent('cad_edit')[0].args.edit).toEqual({ op: 'variable', name: 'tall', text: '15' })
  })

  it('adds a variable by name and number or formula, and removes one', async () => {
    await openBench()
    fireEvent.change(screen.getByTestId('cad-var-new-name'), { target: { value: 'wall' } })
    fireEvent.change(screen.getByTestId('cad-var-new-text'), { target: { value: 'tall / 6' } })
    fireEvent.click(screen.getByTestId('cad-var-add-button'))
    await waitFor(() => expect(sent('cad_edit').map((c) => c.args.edit)).toContainEqual({ op: 'addVariable', name: 'wall', text: 'tall / 6' }))
    fireEvent.click(screen.getByTestId('cad-var-remove-tall'))
    await waitFor(() => expect(sent('cad_edit').map((c) => c.args.edit)).toContainEqual({ op: 'removeVariable', name: 'tall' }))
  })

  // MUTATION: drop the chip from number rows, or send the wrong key -> red.
  it('a number that follows a variable shows its chip, and unlinking it is one link edit', async () => {
    await openBench()
    const chip = screen.getByTestId('link-chip-extrude.height')
    expect(chip.textContent).toBe('= tall')
    fireEvent.click(chip)
    fireEvent.click(screen.getByTestId('link-unlink-extrude.height'))
    await waitFor(() => expect(sent('cad_edit').map((c) => c.args.edit)).toContainEqual({ op: 'link', key: 'extrude.height', formula: null }))
  })

  it('a hub without variables shows no card and no chips', async () => {
    wb = { ...workbench(), variables: null, editor: { ...workbench().editor!, links: [] } }
    await openBench()
    expect(screen.queryByTestId('cad-variables')).toBeNull()
    expect(screen.queryByTestId('link-chip-extrude.height')).toBeNull()
    void rtlAct
  })
})
