// The design workbench, as the customer meets it: the list of designs, one opened with its steps and 3D view, editing the steps with
// the live picture, saving ONE version per press, going back to an older version, a print time, saving a file and slicing.
//
// The Rust side (cad.rs) is replaced by a fake that records every command; what these tests pin is what the WINDOW sends, when, and
// how often. What Rust decides is pinned in cad/tests.rs and cad/end_to_end.rs.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { CadDesigns, CadEdit, CadWorkbench, ShapesWords } from '../api'

type Call = { cmd: string; args: Record<string, unknown> }
const calls: Call[] = []
const sent = (cmd: string) => calls.filter((c) => c.cmd === cmd)

const cadWords = {
  designsTitle: 'Designs',
  backToMake: '‹ Make',
  backToDesigns: '‹ Designs',
  loading: 'Opening your design…',
  tryAgain: 'Try again',
  newDesign: 'Design by steps',
  nameLabel: 'Name',
  namePlaceholder: 'Name your design',
  stepsHeading: 'Steps',
  addStep: 'Add a step',
  whichShape: 'Which shape?',
  edit: 'Edit',
  duplicate: 'Duplicate',
  delete: 'Delete step',
  moveUp: 'Move up',
  moveDown: 'Move down',
  done: 'Done',
  changeShape: 'Change',
  cutBadge: 'CUT',
  versionsHeading: 'Versions',
  goBackTo: 'Go back to this version',
  goBackSure: 'Go back and replace my changes',
  keepWorking: 'Keep working',
  shown: 'shown',
  printTime: 'Print time',
  sliceIt: 'Slice it',
  saveAFile: 'Save a file',
  checksHeading: 'Checks',
  lastSaved: 'Last saved',
  close: 'Close',
  throwAwayTitle: 'Throw these steps away?',
  throwAwayText: 'Some of your steps have not been saved, and closing now loses them.',
  throwAway: 'Throw them away',
  choosePicture: 'Choose a picture',
  changePicture: 'Choose a different picture',
  pictureChosen: 'A picture is chosen.',
  noWebgl: 'This computer could not start 3D drawing.',
  buildingPreview: 'Building a preview…',
  resetView: 'Reset the view',
  views: 'Views',
  showSizeBox: 'Show the size box',
  showWireframe: 'Show the wireframe',
  openSteps: 'Open the steps',
}
const shapesWords = { title: 'Start from a shape', back: '‹ Make', loading: 'Loading the shape library…', tryAgain: 'Try again', reset: 'Reset', addAnotherShape: 'Add another shape', clearSearch: 'Clear search', nameLabel: 'Name', namePlaceholder: 'What is it?', noWebgl: 'x', buildingPreview: 'x', resetView: 'x', sketch: {}, built: {} } as unknown as ShapesWords

const frame = {
  placement: { holder: [0, 0, 0], turn: 0 },
  camera: { position: [0, 0, 1], target: [0, 0, 0], fov: 40, minDistance: 1, maxDistance: 10, minPolar: 0.1, maxPolar: 1.5, near: 0.1, far: 100, sceneRadius: 50 },
}
const model = (size: string) => ({
  part: { hex: '#D9D9DE', fileColour: null, label: 'Whole model', vertexCount: 3, triangleCount: 1, vertices: 'AAAA', indices: 'AAAA' },
  frame,
  sizeText: size,
  dims: [{ axis: 'W', text: '60' }, { axis: 'D', text: '40' }, { axis: 'H', text: '15' }],
  volumeText: '23.4 cm³',
  views: [],
  sizeBox: { points: [], hex: '#FF6BA1' },
  wireHex: '#1A2B45',
})

const step = (id: string, title: string, n: number, extra: object = {}) => ({ id, number: n, title, facts: '', cuts: false, canUp: n > 1, canDown: true, ...extra })
const base = (): CadWorkbench => ({
  title: 'Pen tray',
  designId: 'pen-1',
  head: 'r3',
  isNew: false,
  name: 'Pen tray',
  steps: [step('base', 'A box', 1, { facts: 'size 60 × 40 × 10 mm' }), step('hole', 'A cylinder', 2, { cuts: true, facts: 'width 8 mm' }), step('shape', 'Box', 3, { canDown: false })],
  stepCountText: '3 of 60',
  emptyText: null,
  canAdd: true,
  ops: [
    { id: 'box', title: 'A box', fields: 'size, position', needsShape: false },
    { id: 'shape', title: 'A ready-made shape', fields: 'kind of shape', needsShape: true },
  ],
  opsTitle: '2 kinds of step',
  selected: null,
  editor: null,
  save: { canSave: false, reason: 'Nothing has changed since the last save.', showReason: true, button: 'Save' },
  dirty: false,
  busy: false,
  generation: 1,
  canPreview: true,
  notSavedNote: 'The picture follows your changes. Nothing is saved until you press Save.',
  note: null,
  problem: null,
  saved: { name: 'Pen tray', sizeText: '60 × 40 × 15 mm', volumeText: '23.4 cm³ of plastic', summary: 'I could not check everything.', checks: [{ check: 'solid', state: 'pass', sentence: 'The shape is a sound solid.' }] },
  actions: { formats: [{ format: 'stl', label: 'STL' }, { format: '3mf', label: '3MF' }], usesSavedNote: null },
  versions: [
    { id: 'r1', title: 'Version 1', shown: false, sizeText: '60 × 40 × 10 mm', intent: 'Built step by step.', problem: null, canRevert: true, revertWarning: null },
    { id: 'r3', title: 'Version 3', shown: true, sizeText: '60 × 40 × 15 mm', intent: 'Added shape.', problem: null, canRevert: false, revertWarning: null },
  ],
  versionsProblem: null,
})

let view: CadWorkbench
let designs: CadDesigns
let saveGate: Promise<void> | null
let jobPolls: number
let sliceFails: string | null
let openFails: string | null
let saveRefusal: string | null

const reply = (): CadWorkbench => ({ ...view, steps: view.steps.map((s) => ({ ...s })) })

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: Record<string, unknown> = {}) => {
    calls.push({ cmd, args })
    switch (cmd) {
      case 'cad_words':
        return cadWords
      case 'shapes_words':
        return shapesWords
      case 'cad_designs':
        return designs
      case 'cad_open':
        if (openFails) throw openFails
        return reply()
      case 'cad_new':
        return reply()
      case 'cad_view':
        return reply()
      case 'cad_edit': {
        const e = args.edit as CadEdit
        view = { ...view, dirty: true, generation: view.generation + 1, save: { canSave: true, reason: null, showReason: false, button: 'Save' } }
        if (e.op === 'moveDown' || e.op === 'moveUp') {
          const s = [...view.steps]
          const i = s.findIndex((x) => x.id === e.step)
          const j = e.op === 'moveDown' ? i + 1 : i - 1
          ;[s[i], s[j]] = [s[j], s[i]]
          view = { ...view, steps: s.map((x, k) => ({ ...x, number: k + 1 })) }
        }
        if (e.op === 'delete') view = { ...view, steps: view.steps.filter((x) => x.id !== e.step) }
        if (e.op === 'addStep') view = { ...view, steps: [...view.steps, step(e.opId === 'shape' ? 'shape_2' : 'box', e.opId === 'shape' ? 'Sphere' : 'A box', view.steps.length + 1)] }
        if (e.op === 'name') view = { ...view, name: e.text }
        return reply()
      }
      case 'cad_preview':
        return { state: 'ready', key: `k${view.generation}`, model: model('60 × 40 × 12 mm'), reframe: true, remembered: false }
      case 'cad_model':
        return { state: 'ready', key: 'saved', model: model('60 × 40 × 15 mm'), reframe: true, remembered: false }
      case 'cad_save': {
        if (saveGate) await saveGate
        if (saveRefusal) return { ...reply(), problem: saveRefusal }
        view = { ...view, head: 'r4', dirty: false, note: 'Saved as a new version of this design.', save: { canSave: false, reason: 'Nothing has changed since the last save.', showReason: true, button: 'Save' } }
        return reply()
      }
      case 'cad_revert':
        view = { ...view, head: 'r5', dirty: false, note: 'Went back.' }
        return reply()
      case 'cad_print_time':
        if (args.job === null) return { state: 'working', job: 'j1', text: 'The slicer on your Mac is measuring it…', waitMs: 1 }
        jobPolls += 1
        return jobPolls < 2 ? { state: 'working', job: 'j1', text: 'The slicer on your Mac is measuring it…', waitMs: 1 } : { state: 'done', sentence: 'The slicer says it will take 1 h 12 min.' }
      case 'cad_export':
        return { text: `Saved Pen tray.${args.format} in your Downloads folder.`, path: '/x' }
      case 'cad_slice':
        if (sliceFails) throw sliceFails
        return { path: '/lib/Pen tray.stl', name: 'Pen tray.stl' }
      case 'cad_design_picture':
        return { id: args.designId, part: model('x').part, frame }
      case 'shapes_load':
        return { state: 'ready', version: 'v1', searchPlaceholder: 'Search shapes', chips: [{ id: null, name: 'All', count: 1 }], total: 1, unreadable: null }
      case 'shapes_browse':
        return { searching: false, countText: null, noMatch: null, sections: [{ id: 'basic', title: 'Basic solids', subtitle: null, tiles: [{ id: 'sphere', name: 'Sphere', blurb: 'A ball', sketch: false, category: null }] }] }
      case 'shapes_pictures':
        return { pictures: [], failed: [], pendingText: null, next: { then: 'stop' } }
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
      return 'data:image/png;base64,SNAP'
    }
    resetView() {}
    dispose() {}
  },
}))
vi.mock('../Slice', () => ({ default: ({ row }: { row: { path: string; name: string } }) => <div data-testid="slice-screen">{row.path}</div> }))

import { Designs, LibraryDesigns, WorkbenchDoor } from '../Workbench'

beforeEach(() => {
  calls.length = 0
  view = base()
  designs = {
    state: 'ready',
    rows: [
      { id: 'pen-1', head: 'r3', name: 'Pen tray', versionsText: '3 versions', problem: null },
      { id: 'broken', head: null, name: 'broken', versionsText: '0 versions', problem: "This design's files could not be read." },
    ],
    empty: null,
  }
  saveGate = null
  jobPolls = 0
  sliceFails = null
  openFails = null
  saveRefusal = null
})
afterEach(() => cleanup())

const WRITES = ['cad_save', 'cad_revert']
const openDesign = async () => {
  render(<WorkbenchDoor onBack={() => undefined} />)
  fireEvent.click(await screen.findByTestId('cad-design-pen-1'))
  await screen.findByTestId('cad-workbench')
}

// ------------------------------------------------------------------------------------------ part 1: list, open, read-only steps and 3D
describe('your designs', () => {
  it('lists each design with its versions, shows a design that cannot be read as one, and opens the one chosen', async () => {
    render(<Designs words={cadWords} onOpen={vi.fn()} onNew={vi.fn()} onBack={vi.fn()} />)
    expect((await screen.findByTestId('cad-design-pen-1')).textContent).toContain('3 versions')
    const broken = screen.getByTestId('cad-design-broken') as HTMLButtonElement
    expect(broken.disabled).toBe(true)
    expect(broken.textContent).toContain('could not be read')
  })

  // MUTATION: drop the onClick of the design row in Workbench.tsx -> red.
  it('opens the chosen design by id and nothing is written by looking', async () => {
    await openDesign()
    expect(sent('cad_open')[0].args).toEqual({ designId: 'pen-1' })
    for (const w of WRITES) expect(sent(w)).toHaveLength(0)
    expect(sent('cad_edit')).toHaveLength(0)
  })

  it('says an old hub needs updating, and an empty list in words', async () => {
    designs = { state: 'outOfDate', title: 'Your Mac needs updating', message: 'Update PrinterPilot on your Mac.' }
    render(<Designs words={cadWords} onOpen={vi.fn()} onNew={vi.fn()} onBack={vi.fn()} />)
    expect((await screen.findByTestId('cad-out-of-date')).textContent).toContain('needs updating')
    cleanup()
    designs = { state: 'ready', rows: [], empty: { title: 'No designs yet', message: 'Start from a shape.' } }
    render(<Designs words={cadWords} onOpen={vi.fn()} onNew={vi.fn()} onBack={vi.fn()} />)
    expect((await screen.findByTestId('cad-no-designs')).textContent).toContain('No designs yet')
  })

  it('draws a picture beside each design from its own model', async () => {
    render(<Designs words={cadWords} onOpen={vi.fn()} onNew={vi.fn()} onBack={vi.fn()} />)
    expect((await screen.findAllByTestId('file-picture')).length).toBeGreaterThan(0)
    expect(sent('cad_design_picture')[0].args).toEqual({ designId: 'pen-1', revision: 'r3' })
  })
})

describe('an opened design', () => {
  it('shows the steps in order with their numbers, facts and a CUT badge, and the 3D view of the SAVED version', async () => {
    await openDesign()
    expect(screen.getByTestId('cad-title').textContent).toBe('Pen tray')
    expect(screen.getByTestId('cad-step-base').textContent).toContain('size 60 × 40 × 10 mm')
    expect(screen.getByTestId('cad-cut-hole').textContent).toBe('CUT')
    expect(screen.queryByTestId('cad-cut-base')).toBeNull()
    expect(screen.getByTestId('cad-step-count').textContent).toBe('3 of 60')
    await screen.findByTestId('shape-size')
    expect(screen.getByTestId('shape-size').textContent).toContain('60')
    // MUTATION: ask for a preview (cad_preview) while nothing has changed -> red: the saved model is what a clean design shows.
    expect(sent('cad_model').length).toBeGreaterThan(0)
    expect(sent('cad_preview')).toHaveLength(0)
    expect(screen.getByTestId('cad-saved-summary').textContent).toContain('I could not check everything')
    expect(screen.getByTestId('cad-check-solid').getAttribute('data-state')).toBe('pass')
  })

  it('says in words when the design cannot be opened, and tries again on the button', async () => {
    openFails = 'The hub did not answer.'
    render(<WorkbenchDoor open={{ kind: 'open', id: 'pen-1' }} onBack={() => undefined} />)
    expect((await screen.findByTestId('cad-trouble')).textContent).toContain('The hub did not answer.')
    openFails = null
    fireEvent.click(screen.getByText('Try again'))
    await screen.findByTestId('cad-workbench')
    expect(sent('cad_open')).toHaveLength(2)
  })
})

// ------------------------------------------------------------------------------------------ part 2: editing, the live picture, saving, versions
describe('editing the steps', () => {
  // MUTATION: send a different step id or op from the arrow buttons in Workbench.tsx -> red.
  it('each button sends the one change it names, for the step it sits on, and nothing is saved', async () => {
    await openDesign()
    fireEvent.click(screen.getByTestId('cad-down-base'))
    await waitFor(() => expect(sent('cad_edit')).toHaveLength(1))
    expect(sent('cad_edit')[0].args.edit).toEqual({ op: 'moveDown', step: 'base' })
    fireEvent.click(screen.getByTestId('cad-up-shape'))
    fireEvent.click(screen.getByTestId('cad-dup-hole'))
    fireEvent.click(screen.getByTestId('cad-del-hole'))
    await waitFor(() => expect(sent('cad_edit')).toHaveLength(4))
    expect(sent('cad_edit').slice(1).map((c) => c.args.edit)).toEqual([
      { op: 'moveUp', step: 'shape' },
      { op: 'duplicate', step: 'hole' },
      { op: 'delete', step: 'hole' },
    ])
    for (const w of WRITES) expect(sent(w)).toHaveLength(0)
  })

  it('the first step has no Move up and the last no Move down', async () => {
    await openDesign()
    expect((screen.getByTestId('cad-up-base') as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByTestId('cad-down-shape') as HTMLButtonElement).disabled).toBe(true)
  })

  it('adds a plain step in one click and a ready-made shape through the picker, with the shape chosen', async () => {
    await openDesign()
    fireEvent.click(screen.getByTestId('cad-add-step'))
    fireEvent.click(await screen.findByTestId('cad-add-box'))
    await waitFor(() => expect(sent('cad_edit')).toHaveLength(1))
    expect(sent('cad_edit')[0].args.edit).toEqual({ op: 'addStep', opId: 'box', shapeId: null })
    fireEvent.click(screen.getByTestId('cad-add-step'))
    fireEvent.click(await screen.findByTestId('cad-add-shape'))
    fireEvent.click(await screen.findByTestId('shape-tile-sphere'))
    await waitFor(() => expect(sent('cad_edit')).toHaveLength(2))
    expect(sent('cad_edit')[1].args.edit).toEqual({ op: 'addStep', opId: 'shape', shapeId: 'sphere' })
  })

  // MUTATION: ask for the live picture on every keystroke (drop the settle timer) or while clean -> red.
  it('once the steps differ from the saved version the picture follows them, a read, and a burst of changes asks once', async () => {
    await openDesign()
    await screen.findByTestId('shape-size')
    expect(sent('cad_preview')).toHaveLength(0)
    fireEvent.click(screen.getByTestId('cad-down-base'))
    fireEvent.click(screen.getByTestId('cad-down-base'))
    fireEvent.click(screen.getByTestId('cad-down-base'))
    await waitFor(() => expect(sent('cad_preview').length).toBeGreaterThan(0), { timeout: 4000 })
    await new Promise((r) => setTimeout(r, 400))
    expect(sent('cad_preview')).toHaveLength(1)
    for (const w of WRITES) expect(sent(w)).toHaveLength(0)
  })

  it('leaving with unsaved changes asks first; leaving a clean design does not', async () => {
    const back = vi.fn()
    render(<WorkbenchDoor open={{ kind: 'open', id: 'pen-1' }} onBack={back} />)
    await screen.findByTestId('cad-workbench')
    fireEvent.click(screen.getByTestId('cad-leave'))
    expect(back).toHaveBeenCalledTimes(0) // the Workbench's back goes to the list, not out
    await screen.findByTestId('cad-designs')
    cleanup()
    render(<WorkbenchDoor open={{ kind: 'open', id: 'pen-1' }} onBack={back} />)
    await screen.findByTestId('cad-workbench')
    fireEvent.click(screen.getByTestId('cad-down-base'))
    await waitFor(() => expect(sent('cad_edit').length).toBeGreaterThan(0))
    await waitFor(() => expect(screen.getByTestId('cad-save')).toBeTruthy())
    fireEvent.click(screen.getByTestId('cad-leave'))
    expect(screen.getByTestId('cad-leave-confirm').textContent).toContain('Throw these steps away?')
    expect(screen.queryByTestId('cad-designs')).toBeNull()
    fireEvent.click(screen.getByTestId('cad-throw-away'))
    await screen.findByTestId('cad-designs')
  })
})

describe('Save', () => {
  const dirtyOpen = async () => {
    await openDesign()
    fireEvent.click(screen.getByTestId('cad-down-base'))
    await waitFor(() => expect((screen.getByTestId('cad-save') as HTMLButtonElement).disabled).toBe(false))
  }

  it('is off, with the hub-free reason in words, until something changes', async () => {
    await openDesign()
    const b = screen.getByTestId('cad-save') as HTMLButtonElement
    expect(b.disabled).toBe(true)
    expect(screen.getByTestId('cad-save-blocked').textContent).toBe('Nothing has changed since the last save.')
    expect(sent('cad_save')).toHaveLength(0)
  })

  // MUTATION: drop BOTH guards in Workbench.tsx (the savingNow ref and `|| saving` on the button) -> two saves, red.
  it('a fast double click saves once, and the screen then shows the new version', async () => {
    await dirtyOpen()
    let release: () => void = () => undefined
    saveGate = new Promise<void>((r) => (release = r))
    const b = screen.getByTestId('cad-save')
    fireEvent.click(b)
    fireEvent.click(b)
    fireEvent.click(b)
    await waitFor(() => expect(sent('cad_save').length).toBeGreaterThan(0))
    await new Promise((r) => setTimeout(r, 50))
    expect(sent('cad_save')).toHaveLength(1)
    expect((screen.getByTestId('cad-save') as HTMLButtonElement).disabled).toBe(true)
    release()
    await waitFor(() => expect(screen.getByTestId('cad-note').textContent).toBe('Saved as a new version of this design.'))
    expect(sent('cad_save')).toHaveLength(1)
  })

  it('a refused save is the hub’s sentence, the steps are still there, and Save can be pressed again', async () => {
    await dirtyOpen()
    saveRefusal = 'Step base: the size must be between 0.4 and 600 mm. Nothing was saved.'
    fireEvent.click(screen.getByTestId('cad-save'))
    expect((await screen.findByTestId('cad-problem')).textContent).toContain('Nothing was saved.')
    expect(screen.getByTestId('cad-step-base')).toBeTruthy()
    await waitFor(() => expect((screen.getByTestId('cad-save') as HTMLButtonElement).disabled).toBe(false))
    saveRefusal = null
    fireEvent.click(screen.getByTestId('cad-save'))
    await waitFor(() => expect(sent('cad_save')).toHaveLength(2))
  })
})

describe('while a save is on its way', () => {
  // MUTATION: drop `locked` from the name box, the step buttons and the fieldset in Workbench.tsx -> red.
  it('every control that changes the steps is off, so nothing can be typed into a field that is about to be replaced', async () => {
    await openDesign()
    fireEvent.click(screen.getByTestId('cad-down-base'))
    await waitFor(() => expect((screen.getByTestId('cad-save') as HTMLButtonElement).disabled).toBe(false))
    const before = sent('cad_edit').length
    let release: () => void = () => undefined
    saveGate = new Promise<void>((r) => (release = r))
    fireEvent.click(screen.getByTestId('cad-save'))
    await waitFor(() => expect((screen.getByTestId('cad-name') as HTMLInputElement).disabled).toBe(true))
    expect((screen.getByTestId('cad-edit-region') as HTMLFieldSetElement).disabled).toBe(true)
    for (const id of ['cad-up-hole', 'cad-down-base', 'cad-dup-base', 'cad-del-base', 'cad-add-step'])
      expect((screen.getByTestId(id) as HTMLButtonElement).disabled, id).toBe(true)
    fireEvent.click(screen.getByTestId('cad-del-base'))
    expect(sent('cad_edit')).toHaveLength(before)
    release()
    await waitFor(() => expect((screen.getByTestId('cad-name') as HTMLInputElement).disabled).toBe(false))
    expect((screen.getByTestId('cad-edit-region') as HTMLFieldSetElement).disabled).toBe(false)
  })

  it('also when Rust says so: a view that is busy has its steps locked', async () => {
    view = { ...base(), busy: true }
    await openDesign()
    expect((screen.getByTestId('cad-name') as HTMLInputElement).disabled).toBe(true)
    expect((screen.getByTestId('cad-del-base') as HTMLButtonElement).disabled).toBe(true)
  })
})

describe('versions', () => {
  // MUTATION: send the shown version, or the first in the list, instead of the one on the button -> red.
  it('go back sends the version on the button that was pressed, once', async () => {
    await openDesign()
    expect(screen.queryByTestId('cad-revert-r3')).toBeNull() // the version shown is not offered
    fireEvent.click(screen.getByTestId('cad-revert-r1'))
    await waitFor(() => expect(sent('cad_revert')).toHaveLength(1))
    expect(sent('cad_revert')[0].args.to).toBe('r1')
    await waitFor(() => expect(screen.getByTestId('cad-note').textContent).toBe('Went back.'))
    expect(sent('cad_save')).toHaveLength(0)
  })

  // MUTATION: ignore revertWarning and send straight away -> red.
  it('with unsaved changes it warns first, and sends nothing until the customer agrees', async () => {
    view = { ...base(), dirty: true, versions: base().versions.map((v) => (v.canRevert ? { ...v, revertWarning: 'You have changed the steps since the last save. Going back replaces your changes.' } : v)) }
    await openDesign()
    fireEvent.click(screen.getByTestId('cad-revert-r1'))
    expect(screen.getByTestId('cad-revert-warning').textContent).toContain('replaces your changes')
    expect(sent('cad_revert')).toHaveLength(0)
    fireEvent.click(screen.getByText('Keep working'))
    expect(screen.queryByTestId('cad-revert-warning')).toBeNull()
    expect(sent('cad_revert')).toHaveLength(0)
    fireEvent.click(screen.getByTestId('cad-revert-r1'))
    fireEvent.click(screen.getByTestId('cad-revert-sure-r1'))
    await waitFor(() => expect(sent('cad_revert')).toHaveLength(1))
    expect(sent('cad_revert')[0].args.to).toBe('r1')
  })
})

// ------------------------------------------------------------------------------------------ part 3: print time, a file, slicing
describe('what to do with the saved version', () => {
  it('print time asks once, follows the job and shows the slicer’s own sentence', async () => {
    await openDesign()
    const b = screen.getByTestId('cad-print-time')
    fireEvent.click(b)
    fireEvent.click(b)
    await waitFor(() => expect(screen.getByTestId('cad-print-time-result').textContent).toBe('The slicer says it will take 1 h 12 min.'))
    expect(sent('cad_print_time').filter((c) => c.args.job === null)).toHaveLength(1)
    expect(sent('cad_print_time').filter((c) => c.args.job === 'j1').length).toBeGreaterThanOrEqual(2)
  })

  it('Save a file offers the formats the hub gave, asks for the one pressed, and says where it went', async () => {
    await openDesign()
    fireEvent.click(screen.getByTestId('cad-save-3mf'))
    expect((await screen.findByTestId('cad-file-saved')).textContent).toBe('Saved Pen tray.3mf in your Downloads folder.')
    expect(sent('cad_export').map((c) => c.args)).toEqual([{ format: '3mf' }])
  })

  // MUTATION: render the Slice screen without waiting for cad_slice -> red; double clicks upload twice -> red.
  it('Slice it hands the design to the existing Slice screen once, however many times it is pressed', async () => {
    await openDesign()
    const b = screen.getByTestId('cad-slice')
    fireEvent.click(b)
    fireEvent.click(b)
    expect((await screen.findByTestId('slice-screen')).textContent).toBe('/lib/Pen tray.stl')
    expect(sent('cad_slice')).toHaveLength(1)
  })

  it('a hand-off the hub cannot do is its sentence, and no Slice screen opens', async () => {
    sliceFails = 'Adding a file from this computer needs a direct connection to your hub.'
    await openDesign()
    fireEvent.click(screen.getByTestId('cad-slice'))
    expect((await screen.findByTestId('cad-action-problem')).textContent).toContain('direct connection')
    expect(screen.queryByTestId('slice-screen')).toBeNull()
  })

  it('says when the buttons act on the saved version rather than the changes', async () => {
    view = { ...base(), dirty: true, actions: { formats: [{ format: 'stl', label: 'STL' }], usesSavedNote: 'These use the saved version. Save first to include your changes.' } }
    await openDesign()
    expect(screen.getByTestId('cad-uses-saved').textContent).toContain('saved version')
  })
})

// ------------------------------------------------------------------------------------------ the ways in
describe('the ways in', () => {
  it('a design chosen in the Library opens in the workbench by its own id, with its picture', async () => {
    const onOpen = vi.fn()
    render(<LibraryDesigns designs={[{ id: 'pen-1', name: 'Pen tray', detail: 'Your design, 3 versions.', openLabel: 'Open the steps' }]} onOpen={onOpen} />)
    fireEvent.click(await screen.findByTestId('model-design-pen-1'))
    expect(onOpen).toHaveBeenCalledWith('pen-1')
    await screen.findByTestId('file-picture')
    expect(sent('cad_design_picture')[0].args).toEqual({ designId: 'pen-1', revision: '' })
  })
})
