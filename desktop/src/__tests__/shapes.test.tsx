// "Start from a basic shape" on the desktop: the picker (search, categories, pictures), the settings screen (a range per setting,
// a live 3D view, Reset), the sketch pad and Build it. The VIEWS are what `shapes.rs` returns (its decisions are pinned in Rust:
// `shapes/tests.rs` and `shapes/end_to_end.rs`); this pins what the screens SEND and what they do with the answers, and that the
// only call that saves anything is the Build it button.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type {
  ShapeBuilt,
  ShapeEditor,
  ShapeEdit,
  ShapeFrame,
  ShapePicture,
  ShapePreview,
  ShapeRow,
  ShapesBrowse,
  ShapesLoad,
  ShapesPictures,
  ShapesWords,
  ShapeValues,
  SketchAction,
  SketchView,
  ShapePoint,
} from '../api'

type Call = { cmd: string; args: Record<string, unknown> }
const calls: Call[] = []
const sent = (cmd: string) => calls.filter((c) => c.cmd === cmd)

// ------------------------------------------------------------------------------------------ a fake Rust
const frame: ShapeFrame = {
  placement: { holder: [1, 2, 3], turn: 0 },
  camera: { position: [0, 0, 1], target: [0, 0, 0], fov: 40, minDistance: 1, maxDistance: 10, minPolar: 0.1, maxPolar: 1.5, near: 0.1, far: 100, sceneRadius: 50 },
}
const part = { hex: '#D9D9DE', fileColour: null, label: 'Whole model', vertexCount: 3, triangleCount: 1, vertices: 'AAAA', indices: 'AAAA' }

const words: ShapesWords = {
  title: 'Start from a shape',
  back: '‹ Make',
  loading: 'Loading the shape library…',
  tryAgain: 'Try again',
  reset: 'Reset',
  addAnotherShape: 'Add another shape',
  clearSearch: 'Clear search',
  nameLabel: 'Name',
  namePlaceholder: 'What is it?',
  noWebgl: 'This computer could not start 3D drawing.',
  buildingPreview: 'Building a preview…',
  resetView: 'Reset the view',
  views: 'Views',
  showSizeBox: 'Show the size box',
  showWireframe: 'Show the wireframe',
  sketch: {
    draw: 'Draw',
    numbers: 'Numbers',
    cancel: 'Cancel',
    done: 'Done',
    undo: 'Undo',
    redo: 'Redo',
    deletePoint: 'Delete point',
    snapOn: 'Snap on',
    snapOff: 'Snap off',
    startAgain: 'Start again',
    clearAll: 'Clear all',
    fit: 'Fit',
    addAPoint: 'Add a point',
    across: 'across (mm)',
    back: 'back (mm)',
    canvasLabel: 'Drawing area.',
    emptyHint: 'Tap to place the first point',
    grabPx: 22,
    linePx: 14,
    snapMm: 5,
  },
  built: { done: 'Done', lookInModels: 'Look in Models', makeAnother: 'Make another', openSteps: 'Open the steps' },
}

const widthRow = (v: number, isDefault: boolean): ShapeRow => ({
  kind: 'number',
  name: 'width',
  label: 'Width (left to right)',
  help: '',
  value: v,
  valueText: `${v} mm`,
  min: 2,
  max: 300,
  minText: '2 mm',
  maxText: '300 mm',
  step: 1,
  editText: String(v),
  isDefault,
  resetLabel: 'Reset width (left to right) to 40 mm',
})

let widthNow = 40
let note: { name: string; text: string } | null = null
const boxEditor = (): ShapeEditor => ({
  shapeId: 'box',
  title: 'Box',
  blurb: 'A solid block.',
  defaultName: 'Box',
  values: { width: widthNow, depth: 30 },
  groups: [
    { title: 'Size', rows: [widthRow(widthNow, widthNow === 40), { kind: 'toggle', name: 'hollow', label: 'Hollow', help: 'Empty inside.', on: false }] },
    { title: 'Finish', rows: [{ kind: 'choice', name: 'style', label: 'Style', help: '', value: 'flat', segmented: true, choices: [{ value: 'flat', label: 'Flat' }, { value: 'domed', label: 'Domed' }] }] },
  ],
  allDefault: widthNow === 40,
  sketchProblem: null,
  note,
  notSavedNote: 'A preview is only a picture. Nothing is saved until you press Build it.',
})

const tile = (id: string, name: string, sketch = false, category: string | null = null) => ({ id, name, blurb: `${name} blurb`, sketch, category })
const loadReady: ShapesLoad = {
  state: 'ready',
  version: 'v1',
  searchPlaceholder: 'Search 3 shapes',
  chips: [
    { id: null, name: 'All', count: 3 },
    { id: 'basic', name: 'Basic solids', count: 2 },
    { id: 'sketch', name: 'Draw your own', count: 1 },
  ],
  total: 3,
  unreadable: null,
  fromCopy: false,
}
const browseAll: ShapesBrowse = {
  searching: false,
  countText: null,
  noMatch: null,
  sections: [
    { id: 'basic', title: 'Basic solids', subtitle: 'The simple ones', tiles: [tile('box', 'Box'), tile('sphere', 'Sphere')] },
    { id: 'sketch', title: 'Draw your own', subtitle: null, tiles: [tile('draw_outline', 'Draw an outline', true)] },
  ],
}

let backend: {
  load: ShapesLoad | Error
  /** What asking the hub in the background finds. Never resolves by default, like a hub that is not answering. */
  refresh: (args: Record<string, unknown>) => Promise<unknown>
  browse: (q: string, c: string | null) => ShapesBrowse
  pictures: ShapesPictures[]
  preview: (values: ShapeValues) => ShapePreview
  bar: (name: string, refusal: string | null) => { canBuild: boolean; reason: string | null; showReason: boolean; button: string }
  build: () => ShapeBuilt | Error
  sketch: (points: ShapePoint[], action: SketchAction) => SketchView
  drawEditor: () => ShapeEditor
}

const readyPreview = (size = '40 × 30 × 20 mm'): ShapePreview => ({
  state: 'ready',
  key: 'k',
  reframe: true,
  remembered: false,
  model: {
    part,
    frame,
    sizeText: size,
    dims: [{ axis: 'W', text: '40' }, { axis: 'D', text: '30' }, { axis: 'H', text: '20' }],
    volumeText: '24.0 cm³',
    views: [
      { id: 'isometric', title: 'Isometric', camera: { ...frame.camera, position: [7, 6, 10] } },
      { id: 'front', title: 'Front', camera: { ...frame.camera, position: [0, 1, 10] } },
      { id: 'top', title: 'Top', camera: { ...frame.camera, position: [0, 10, 0.1], minPolar: 0.01 } },
      { id: 'right', title: 'Right', camera: { ...frame.camera, position: [10, 1, 0] } },
    ],
    sizeBox: { points: [[-20, 0, -15], [20, 0, -15]], hex: '#FF6BA1' },
    wireHex: '#1A2B45',
  },
})

const built: ShapeBuilt = {
  title: 'Built',
  design: 'box-1',
  revision: 'r1',
  name: 'Box',
  sizeText: '40 × 30 × 20 mm',
  volumeText: '24.0 cm³ of plastic',
  summary: 'I could not check everything: I do not know this printer’s bed size.',
  checksTitle: 'Checks',
  checks: [
    { check: 'solid', state: 'pass', sentence: 'The shape is a sound solid.' },
    { check: 'bed', state: 'unknown', sentence: 'I do not know this printer’s bed size.' },
  ],
  savedWhere: 'It is saved in your Library as a design.',
}

const sketchView = (pts: ShapePoint[], over: Partial<SketchView> = {}): SketchView => ({
  points: pts,
  mode: 'closed',
  closed: true,
  curve: null,
  problem: pts.length < 3 ? { message: pts.length === 0 ? 'Tap to place the first point.' : `Add ${3 - pts.length} more points (it needs at least 3).`, segments: [] } : null,
  sizeText: pts.length >= 3 ? '30 × 30 mm   ·   3 points' : null,
  countText: `${pts.length} of 64 points`,
  canAdd: pts.length < 64,
  canRemove: pts.length > 3,
  canFinish: pts.length >= 3,
  index: null,
  note: null,
  profileNote: null,
  ...over,
})

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: Record<string, unknown> = {}) => {
    calls.push({ cmd, args })
    switch (cmd) {
      case 'shapes_words':
        return words
      case 'shapes_load':
        if (backend.load instanceof Error) throw backend.load.message
        return backend.load
      case 'shapes_refresh':
        return backend.refresh(args)
      case 'shapes_browse':
        return backend.browse(args.query as string, args.category as string | null)
      case 'shapes_pictures':
        return backend.pictures.shift() ?? { pictures: [], failed: [], pendingText: null, next: { then: 'stop' } }
      case 'shapes_open':
        widthNow = 40
        note = null
        return args.shapeId === 'draw_outline' ? backend.drawEditor() : boxEditor()
      case 'shapes_edit': {
        const e = args.edit as ShapeEdit
        if (e.op === 'number') widthNow = e.value
        if (e.op === 'typed') {
          const n = Number(e.text)
          if (Number.isNaN(n)) note = { name: e.name, text: 'That is not a number.' }
          else {
            widthNow = Math.min(300, n)
            note = n > 300 ? { name: e.name, text: 'Limited to 300 mm: the range is 2 to 300 mm.' } : null
          }
        }
        if (e.op === 'reset') widthNow = 40
        if (e.op === 'resetAll') widthNow = 40
        if (e.op === 'points') {
          const v = backend.drawEditor()
          const row = v.groups[0].rows[0]
          if (row.kind === 'drawing') row.points = e.points
          return v
        }
        return boxEditor()
      }
      case 'shapes_preview':
        return backend.preview(args.values as ShapeValues)
      case 'shapes_sketch':
        return backend.sketch(args.points as ShapePoint[], args.action as SketchAction)
      case 'shapes_build_bar':
        return backend.bar(args.name as string, args.refusal as string | null)
      case 'shapes_build': {
        const b = backend.build()
        if (b instanceof Error) throw b.message
        return b
      }
      default:
        throw new Error(`unexpected command ${cmd}`)
    }
  },
}))

// The app's own WebGL stage, replaced by one that records what it is told to draw. jsdom has no WebGL.
const stageLog: { method: string; args: unknown[] }[] = []
vi.mock('../scene3d', () => ({
  Stage3D: class {
    setPlate(...args: unknown[]) {
      stageLog.push({ method: 'setPlate', args })
    }
    setCamera(...args: unknown[]) {
      stageLog.push({ method: 'setCamera', args })
    }
    setModel(...args: unknown[]) {
      stageLog.push({ method: 'setModel', args })
    }
    setView(...args: unknown[]) {
      stageLog.push({ method: 'setView', args })
    }
    setSizeBox(...args: unknown[]) {
      stageLog.push({ method: 'setSizeBox', args })
    }
    setWireframe(...args: unknown[]) {
      stageLog.push({ method: 'setWireframe', args })
    }
    snapshot() {
      return 'data:image/png;base64,SNAP'
    }
    resetView() {}
    dispose() {}
  },
}))

import Shapes from '../Shapes'
import { pictureCache } from '../shapeThumbs'

const go = vi.fn()
const back = vi.fn()
const openDesign = vi.fn()
const seed = vi.fn()

beforeEach(() => {
  calls.length = 0
  stageLog.length = 0
  widthNow = 40
  note = null
  go.mockClear()
  back.mockClear()
  pictureCache.clear()
  backend = {
    load: loadReady,
    refresh: () => new Promise(() => {}),
    browse: () => browseAll,
    pictures: [],
    preview: () => readyPreview(),
    bar: (name, refusal) => ({ canBuild: !!name.trim() && !refusal, reason: refusal ?? (name.trim() ? null : 'Give it a name.'), showReason: !!refusal, button: 'Build it' }),
    build: () => built,
    sketch: (pts) => sketchView(pts),
    drawEditor: () => ({
      shapeId: 'draw_outline',
      title: 'Draw an outline',
      blurb: 'Draw the outline.',
      defaultName: 'Draw an outline',
      values: { outline: [[0, 0], [30, 0], [30, 30]], height: 5 },
      groups: [
        {
          title: 'Drawing',
          rows: [{ kind: 'drawing', name: 'outline', label: 'Outline', help: 'Tap to add a corner.', summary: '3 points · 30 × 30 mm', points: [[0, 0], [30, 0], [30, 30]], curve: null, closed: true, editLabel: 'Edit the drawing', lineWidth: null }],
        },
      ],
      allDefault: true,
      sketchProblem: null,
      note: null,
      notSavedNote: 'A preview is only a picture.',
    }),
  }
})
afterEach(() => cleanup())

const open = async (id = 'box') => {
  render(<Shapes onBack={back} onGo={go} onOpenDesign={openDesign} onSeed={seed} />)
  fireEvent.click(await screen.findByTestId(`shape-tile-${id}`))
  await screen.findByTestId('shape-editor')
}

/** Build it is lit once Rust has said so; clicking before that is clicking a disabled button. */
const lit = async () => {
  await waitFor(() => expect((screen.getByTestId('build-it') as HTMLButtonElement).disabled).toBe(false))
  return screen.getByTestId('build-it')
}

// ------------------------------------------------------------------------------------------ the picker
describe('the shape picker', () => {
  // MUTATION: in Shapes.tsx send `api.shapesBrowse('', category)` instead of the typed text -> red.
  it('opens the library, shows every category and tile, and sends exactly what is typed to Rust to search', async () => {
    render(<Shapes onBack={back} onGo={go} onOpenDesign={openDesign} onSeed={seed} />)
    await screen.findByTestId('shape-tile-box')
    expect(sent('shapes_load')[0].args).toEqual({ haveVersion: null, have: [] })
    expect(screen.getByTestId('shape-section-basic')).toBeTruthy()
    expect(screen.getByText('Basic solids', { selector: 'h3' })).toBeTruthy()
    expect(screen.getByText('The simple ones')).toBeTruthy()
    expect(screen.getByTestId('shape-category-sketch').textContent).toContain('Draw your own')
    expect(within(screen.getByTestId('shape-tile-draw_outline')).getByTitle('Starts from a drawing')).toBeTruthy()

    backend.browse = (q) =>
      q === 'gear'
        ? { searching: true, countText: '1 shape', noMatch: null, sections: [{ id: 'matches', title: '', subtitle: null, tiles: [tile('spur_gear', 'Spur gear', false, 'Mechanical parts')] }] }
        : browseAll
    fireEvent.change(screen.getByTestId('shape-search'), { target: { value: 'gear' } })
    await screen.findByTestId('shape-tile-spur_gear')
    expect(screen.getByTestId('shape-count').textContent).toBe('1 shape')
    expect(screen.getByText('Mechanical parts')).toBeTruthy()
    expect(screen.queryByTestId('shape-tile-box')).toBeNull()
    expect(sent('shapes_browse').slice(-1)[0].args).toEqual({ query: 'gear', category: null })

    fireEvent.click(screen.getByTestId('shape-search-clear'))
    await screen.findByTestId('shape-tile-box')
    expect(sent('shapes_browse').slice(-1)[0].args).toEqual({ query: '', category: null })
  })

  // MUTATION: pass `null` as the category in the browse call -> red.
  // MUTATION: the Sketch door (Make tab) showing the shapes that do not start from a drawing -> red.
  it('the Sketch door shows only the shapes that start from a drawing', async () => {
    render(<Shapes sketchOnly onBack={back} onGo={go} onOpenDesign={openDesign} onSeed={seed} />)
    await screen.findByTestId('shape-tile-draw_outline')
    expect(screen.queryByTestId('shape-tile-box')).toBeNull()
    expect(screen.queryByTestId('shape-section-basic')).toBeNull()
    expect(screen.getByTestId('shape-sketch-only')).toBeTruthy()
  })

  it('a category chip sends its id', async () => {
    render(<Shapes onBack={back} onGo={go} onOpenDesign={openDesign} onSeed={seed} />)
    await screen.findByTestId('shape-tile-box')
    fireEvent.click(screen.getByTestId('shape-category-basic'))
    await waitFor(() => expect(sent('shapes_browse').slice(-1)[0].args).toEqual({ query: '', category: 'basic' }))
    expect(screen.getByTestId('shape-category-basic').getAttribute('aria-pressed')).toBe('true')
  })

  it('says so, and offers to clear, when nothing matches', async () => {
    backend.browse = (q) => (q ? { searching: true, countText: null, sections: [], noMatch: { title: 'No shape matches “flux”.', hint: 'Try a simpler word.', clearLabel: 'Clear search' } } : browseAll)
    render(<Shapes onBack={back} onGo={go} onOpenDesign={openDesign} onSeed={seed} />)
    await screen.findByTestId('shape-tile-box')
    fireEvent.change(screen.getByTestId('shape-search'), { target: { value: 'flux' } })
    const none = await screen.findByTestId('shapes-no-match')
    expect(none.textContent).toContain('No shape matches “flux”.')
    fireEvent.click(within(none).getByRole('button', { name: 'Clear search' }))
    await screen.findByTestId('shape-tile-box')
  })

  // MUTATION: drop the `drawPicture(p)` call in `fill` -> no tile ever gets its picture, red.
  it('draws each picture with the app stage, asks again while Rust says to, and stops when it says stop', async () => {
    const pic = (id: string): ShapePicture => ({ id, part, frame })
    backend.pictures = [
      { pictures: [pic('box')], failed: [], pendingText: 'Drawing pictures of the shapes. 2 to go.', next: { then: 'again', waitMs: 0 } },
      { pictures: [pic('sphere'), pic('draw_outline')], failed: [], pendingText: null, next: { then: 'stop' } },
    ]
    render(<Shapes onBack={back} onGo={go} onOpenDesign={openDesign} onSeed={seed} />)
    await waitFor(() => expect(within(screen.getByTestId('shape-tile-box')).getByRole('presentation', { hidden: true })).toBeTruthy())
    await waitFor(() => expect(sent('shapes_pictures')).toHaveLength(2))
    await waitFor(() => expect(screen.getByTestId('shape-tile-draw_outline').querySelector('img')?.getAttribute('src')).toBe('data:image/png;base64,SNAP'))
    expect(sent('shapes_pictures')).toHaveLength(2)
    // the stage was told to draw the model Rust framed
    const drawn = stageLog.filter((l) => l.method === 'setModel')
    expect(drawn).toHaveLength(3)
    expect(drawn[0].args).toEqual([[part], [1, 2, 3], 0])
    expect(screen.queryByTestId('shape-pictures-pending')).toBeNull()
  })

  it('a second opening tells Rust which pictures it already holds, so none are fetched again', async () => {
    backend.pictures = [{ pictures: [{ id: 'box', part, frame }], failed: [], pendingText: null, next: { then: 'stop' } }]
    const first = render(<Shapes onBack={back} onGo={go} onOpenDesign={openDesign} onSeed={seed} />)
    await waitFor(() => expect(screen.getByTestId('shape-tile-box').querySelector('img')).toBeTruthy())
    first.unmount()
    render(<Shapes onBack={back} onGo={go} onOpenDesign={openDesign} onSeed={seed} />)
    await screen.findByTestId('shape-tile-box')
    expect(sent('shapes_load').slice(-1)[0].args).toEqual({ haveVersion: 'v1', have: ['box'] })
    expect(screen.getByTestId('shape-tile-box').querySelector('img')).toBeTruthy()
  })

  // MUTATION: in Shapes.tsx wait for `api.shapesRefresh` before `setLoad(l)`, or call it for a library that did not come from the copy -> red.
  it('opens from the copy kept on this computer at once, while the hub has not answered, and asks the hub afterwards', async () => {
    backend.load = { ...loadReady, fromCopy: true }
    render(<Shapes onBack={back} onGo={go} onOpenDesign={openDesign} onSeed={seed} />)
    await screen.findByTestId('shape-tile-box') // the refresh below never answers
    await waitFor(() => expect(sent('shapes_refresh')).toHaveLength(1))
    expect(sent('shapes_refresh')[0].args).toEqual({ haveVersion: 'v1', have: [] })
    expect(screen.queryByTestId('shapes-failed')).toBeNull()
    expect(screen.queryByTestId('shapes-loading')).toBeNull()
  })

  it('a library that came from the hub is not asked for again', async () => {
    render(<Shapes onBack={back} onGo={go} onOpenDesign={openDesign} onSeed={seed} />)
    await screen.findByTestId('shape-tile-box')
    await new Promise((r) => setTimeout(r, 20))
    expect(sent('shapes_refresh')).toHaveLength(0)
  })

  // MUTATION: ignore `changed` in the refresh answer (never setLoad(r.load) / never bump `refreshed`) -> red.
  it('a refresh that finds a different library replaces what is on screen, then draws the pictures for the new one', async () => {
    backend.load = { ...loadReady, fromCopy: true }
    const newer: ShapesLoad = { ...loadReady, version: 'v2', fromCopy: false, searchPlaceholder: 'Search 4 shapes', total: 4 }
    backend.refresh = async () => ({ changed: true, load: newer })
    backend.pictures = [{ pictures: [{ id: 'box', part, frame }], failed: [], pendingText: null, next: { then: 'stop' } }]
    render(<Shapes onBack={back} onGo={go} onOpenDesign={openDesign} onSeed={seed} />)
    await waitFor(() => expect((screen.getByTestId('shape-search') as HTMLInputElement).placeholder).toBe('Search 4 shapes'))
    expect(pictureCache.version()).toBe('v2')
    await waitFor(() => expect(screen.getByTestId('shape-tile-box').querySelector('img')).toBeTruthy())
  })

  // MUTATION: drop `refreshed` from the browse effect's dependencies -> red (same version, different shapes, and the tiles stay stale).
  it('a refresh that changes the shapes under the same version asks for the tiles again', async () => {
    backend.load = { ...loadReady, fromCopy: true }
    let fresh = false
    backend.browse = () => (fresh ? { ...browseAll, sections: [{ id: 'basic', title: 'Basic solids', subtitle: null, tiles: [tile('cone', 'Cone')] }] } : browseAll)
    backend.refresh = async () => {
      await new Promise((r) => setTimeout(r, 40)) // the copy has been shown, and browsed, before the hub answers
      fresh = true
      return { changed: true, load: { ...loadReady, fromCopy: false } }
    }
    render(<Shapes onBack={back} onGo={go} onOpenDesign={openDesign} onSeed={seed} />)
    await screen.findByTestId('shape-tile-box')
    await screen.findByTestId('shape-tile-cone')
    expect(screen.queryByTestId('shape-tile-box')).toBeNull()
  })

  // MUTATION: drop the `setCategory` reset after a refresh -> red (the picker would browse a category that is gone, and show nothing).
  it('a refresh that removes the chosen category puts the picker back on All', async () => {
    backend.load = { ...loadReady, fromCopy: true }
    let gone = false
    backend.browse = (_q, c) => (gone && c === 'sketch' ? { ...browseAll, sections: [] } : browseAll)
    backend.refresh = async () => {
      await new Promise((r) => setTimeout(r, 40))
      gone = true
      return { changed: true, load: { ...loadReady, version: 'v2', fromCopy: false, chips: loadReady.state === 'ready' ? loadReady.chips.filter((k) => k.id !== 'sketch') : [] } }
    }
    render(<Shapes onBack={back} onGo={go} onOpenDesign={openDesign} onSeed={seed} />)
    fireEvent.click(await screen.findByTestId('shape-category-sketch'))
    await waitFor(() => expect(screen.getByTestId('shape-category-sketch').getAttribute('aria-pressed')).toBe('true'))
    await waitFor(() => expect(screen.queryByTestId('shape-category-sketch')).toBeNull())
    expect(screen.getByTestId('shape-category-all').getAttribute('aria-pressed')).toBe('true')
    await waitFor(() => expect(sent('shapes_browse').slice(-1)[0].args).toEqual({ query: '', category: null }))
    expect(screen.getByTestId('shape-tile-box')).toBeTruthy()
  })

  // MUTATION: let a refresh that throws stop the pictures (drop the `.catch(() => null)`) -> red.
  it('a hub that does not answer the refresh leaves the copy on screen and still draws its pictures', async () => {
    backend.load = { ...loadReady, fromCopy: true }
    backend.refresh = async () => {
      throw 'The hub is not running'
    }
    backend.pictures = [{ pictures: [{ id: 'box', part, frame }], failed: [], pendingText: null, next: { then: 'stop' } }]
    render(<Shapes onBack={back} onGo={go} onOpenDesign={openDesign} onSeed={seed} />)
    await waitFor(() => expect(screen.getByTestId('shape-tile-box').querySelector('img')).toBeTruthy())
    expect(screen.queryByTestId('shapes-failed')).toBeNull()
    expect((screen.getByTestId('shape-search') as HTMLInputElement).placeholder).toBe('Search 3 shapes')
  })

  it('a hub that is too old says to update it, and a failure offers Try again', async () => {
    backend.load = { state: 'outOfDate', title: 'Your Mac needs updating', message: 'Update PrinterPilot on your Mac, then come back.' }
    const r = render(<Shapes onBack={back} onGo={go} onOpenDesign={openDesign} onSeed={seed} />)
    expect((await screen.findByTestId('shapes-out-of-date')).textContent).toContain('Update PrinterPilot on your Mac')
    r.unmount()
    backend.load = { state: 'failed', title: "Can't load the shapes", message: 'PrinterPilot’s hub is not running.' }
    render(<Shapes onBack={back} onGo={go} onOpenDesign={openDesign} onSeed={seed} />)
    const failed = await screen.findByTestId('shapes-failed')
    expect(failed.textContent).toContain('hub is not running')
    backend.load = loadReady
    fireEvent.click(within(failed).getByRole('button', { name: 'Try again' }))
    await screen.findByTestId('shape-tile-box')
    expect(sent('shapes_load')).toHaveLength(3) // the out-of-date opening, the failed one, and the retry
  })
})

// ------------------------------------------------------------------------------------------ the settings screen
describe('the settings screen', () => {
  it('opens at the defaults with every setting’s label, unit and range, and a live 3D view of the model Rust framed', async () => {
    await open()
    expect(sent('shapes_open')[0].args).toEqual({ shapeId: 'box' })
    expect(screen.getByRole('heading', { name: 'Box' })).toBeTruthy()
    expect(screen.getByTestId('value-width').textContent).toBe('40 mm')
    const slider = screen.getByTestId('slider-width') as HTMLInputElement
    expect([slider.min, slider.max, slider.step, slider.value]).toEqual(['2', '300', '1', '40'])
    expect(within(screen.getByTestId('param-width')).getByText('2 mm')).toBeTruthy()
    expect(within(screen.getByTestId('param-width')).getByText('300 mm')).toBeTruthy()
    expect((screen.getByTestId('design-name') as HTMLInputElement).value).toBe('Box')
    expect(screen.getByTestId('shape-not-saved').textContent).toContain('Nothing is saved until you press Build it')
    // the preview was asked for with the settings as Rust gave them, and drawn exactly as framed
    await waitFor(() => expect(sent('shapes_preview')).toHaveLength(1))
    expect(sent('shapes_preview')[0].args).toEqual({ shapeId: 'box', values: { width: 40, depth: 30 }, previousRadius: null })
    await waitFor(() => expect(stageLog.some((l) => l.method === 'setModel' && JSON.stringify(l.args) === JSON.stringify([[part], [1, 2, 3], 0]))).toBe(true))
    expect(stageLog.some((l) => l.method === 'setCamera' && (l.args[0] as typeof frame.camera).sceneRadius === 50)).toBe(true)
    expect(screen.getByTestId('shape-size').textContent).toContain('24.0 cm³')
    expect((screen.getByTestId('build-it') as HTMLButtonElement).disabled).toBe(false)
  })

  // MUTATION: send `value: Number(e.target.value) * 2`, or skip `onEdit` in the slider's onChange -> red.
  it('a slider move sends the number to Rust and the preview follows once it settles', async () => {
    await open()
    await waitFor(() => expect(sent('shapes_preview')).toHaveLength(1))
    fireEvent.change(screen.getByTestId('slider-width'), { target: { value: '55' } })
    await waitFor(() => expect(sent('shapes_edit')).toHaveLength(1))
    expect(sent('shapes_edit')[0].args).toEqual({ shapeId: 'box', values: { width: 40, depth: 30 }, edit: { op: 'number', name: 'width', value: 55 } })
    await waitFor(() => expect(screen.getByTestId('value-width').textContent).toBe('55 mm'))
    await waitFor(() => expect(sent('shapes_preview')).toHaveLength(2), { timeout: 3000 })
    expect(sent('shapes_preview')[1].args.values).toEqual({ width: 55, depth: 30 })
    // the second preview is told how big the camera was framed for, so Rust can decide whether to reframe
    expect(sent('shapes_preview')[1].args.previousRadius).toBe(50)
    expect(sent('shapes_build')).toHaveLength(0)
  })

  // MUTATION: commit on every keystroke, or drop `commit` from onBlur -> red.
  it('a typed number is sent as the text typed, and Rust’s sentence for a number it had to move is shown', async () => {
    await open()
    fireEvent.click(screen.getByTestId('value-width'))
    const field = screen.getByTestId('field-width') as HTMLInputElement
    expect(field.value).toBe('40')
    fireEvent.change(field, { target: { value: '5000' } })
    expect(sent('shapes_edit')).toHaveLength(0)
    fireEvent.keyDown(field, { key: 'Enter' })
    await waitFor(() => expect(sent('shapes_edit')).toHaveLength(1))
    expect(sent('shapes_edit')[0].args.edit).toEqual({ op: 'typed', name: 'width', text: '5000' })
    expect((await screen.findByTestId('note-width')).textContent).toBe('Limited to 300 mm: the range is 2 to 300 mm.')
    expect(screen.getByTestId('value-width').textContent).toBe('300 mm')
  })

  // MUTATION: make the per-setting Reset send `resetAll`, or never render it for a changed setting -> red.
  it('Reset puts one setting back, and Reset at the top puts them all back, and is off when nothing was changed', async () => {
    await open()
    expect((screen.getByTestId('shape-reset-all') as HTMLButtonElement).disabled).toBe(true)
    expect(screen.queryByTestId('reset-width')).toBeNull()
    fireEvent.change(screen.getByTestId('slider-width'), { target: { value: '80' } })
    const reset = await screen.findByTestId('reset-width')
    expect(reset.getAttribute('aria-label')).toBe('Reset width (left to right) to 40 mm')
    expect((screen.getByTestId('shape-reset-all') as HTMLButtonElement).disabled).toBe(false)
    fireEvent.click(reset)
    await waitFor(() => expect(sent('shapes_edit').slice(-1)[0].args.edit).toEqual({ op: 'reset', name: 'width' }))
    await waitFor(() => expect(screen.getByTestId('value-width').textContent).toBe('40 mm'))
    fireEvent.change(screen.getByTestId('slider-width'), { target: { value: '90' } })
    await waitFor(() => expect(screen.getByTestId('value-width').textContent).toBe('90 mm'))
    fireEvent.click(screen.getByTestId('shape-reset-all'))
    await waitFor(() => expect(sent('shapes_edit').slice(-1)[0].args.edit).toEqual({ op: 'resetAll' }))
    await waitFor(() => expect(screen.getByTestId('value-width').textContent).toBe('40 mm'))
  })

  it('a switch and a choice each send their own change', async () => {
    await open()
    fireEvent.click(screen.getByTestId('toggle-hollow'))
    await waitFor(() => expect(sent('shapes_edit').slice(-1)[0].args.edit).toEqual({ op: 'flag', name: 'hollow', on: true }))
    fireEvent.click(screen.getByTestId('choice-style-domed'))
    await waitFor(() => expect(sent('shapes_edit').slice(-1)[0].args.edit).toEqual({ op: 'choice', name: 'style', value: 'domed' }))
    expect(screen.getByTestId('choice-style-flat').getAttribute('aria-pressed')).toBe('true')
  })

  // MUTATION: clear the model when the state is 'refused' (setPreview({model:null,...})) -> red.
  it('a refused setting puts the hub’s sentence on top of the last good model and turns Build it off', async () => {
    await open()
    await screen.findByTestId('shape-size')
    backend.preview = () => ({ state: 'refused', message: 'The step ‘body’: a 20 mm hole leaves no wall.' })
    fireEvent.change(screen.getByTestId('slider-width'), { target: { value: '250' } })
    const banner = await screen.findByTestId('preview-refused', undefined, { timeout: 3000 })
    expect(banner.textContent).toBe('The step ‘body’: a 20 mm hole leaves no wall.')
    expect(screen.getByTestId('shape-size').textContent).toContain('24.0 cm³') // the last good model is still there
    await waitFor(() => expect((screen.getByTestId('build-it') as HTMLButtonElement).disabled).toBe(true))
    expect(sent('shapes_build_bar').slice(-1)[0].args.refusal).toBe('The step ‘body’: a 20 mm hole leaves no wall.')
    expect((await screen.findByTestId('build-blocked-reason')).textContent).toContain('a 20 mm hole leaves no wall')
    // a good setting clears it
    backend.preview = () => readyPreview()
    fireEvent.change(screen.getByTestId('slider-width'), { target: { value: '60' } })
    await waitFor(() => expect(screen.queryByTestId('preview-refused')).toBeNull(), { timeout: 3000 })
    await waitFor(() => expect((screen.getByTestId('build-it') as HTMLButtonElement).disabled).toBe(false))
  })

  // MUTATION: send the wrong view's camera, or call `setCamera` (which moves "home") instead of `setView` -> red.
  it('the Views menu lists the phone’s four views and moves the camera to the one chosen, leaving Reset’s home alone', async () => {
    await open()
    await waitFor(() => expect(screen.getByTestId('shape-views')).toBeTruthy())
    expect(screen.getByTestId('shape-views').getAttribute('aria-label')).toBe('Views')
    expect(screen.queryByTestId('shape-views-menu')).toBeNull()
    fireEvent.click(screen.getByTestId('shape-views'))
    const menu = screen.getByTestId('shape-views-menu')
    expect(within(menu).getAllByRole('menuitemradio').map((b) => b.textContent?.replace('✓ ', ''))).toEqual(['Isometric', 'Front', 'Top', 'Right'])
    expect(screen.getByTestId('shape-view-isometric').getAttribute('aria-checked')).toBe('true')
    const before = stageLog.filter((l) => l.method === 'setCamera').length
    fireEvent.click(screen.getByTestId('shape-view-top'))
    const views = stageLog.filter((l) => l.method === 'setView')
    expect(views).toHaveLength(1)
    expect((views[0].args[0] as typeof frame.camera).position).toEqual([0, 10, 0.1])
    expect((views[0].args[0] as typeof frame.camera).minPolar).toBe(0.01)
    expect(stageLog.filter((l) => l.method === 'setCamera')).toHaveLength(before)
    expect(screen.queryByTestId('shape-views-menu')).toBeNull()
    fireEvent.click(screen.getByTestId('shape-views'))
    expect(screen.getByTestId('shape-view-top').getAttribute('aria-checked')).toBe('true')
    expect(screen.getByTestId('shape-view-top').textContent).toBe('✓ Top')
    // Reset the view goes home and the menu's tick goes back to Isometric
    fireEvent.click(screen.getByTestId('shape-view-reset'))
    expect(stageLog.filter((l) => l.method === 'setCamera').length).toBe(before + 1)
    expect(screen.getByTestId('shape-view-isometric').getAttribute('aria-checked')).toBe('true')
  })

  // MUTATION: draw the box regardless of the switch, or send Rust's points through a different field -> red.
  it('the size box button shows Rust’s box round the model and takes it away again', async () => {
    await open()
    const btn = await screen.findByTestId('shape-size-box')
    expect(btn.getAttribute('aria-label')).toBe('Show the size box')
    expect(btn.getAttribute('aria-pressed')).toBe('false')
    const boxes = () => stageLog.filter((l) => l.method === 'setSizeBox').map((l) => l.args[0])
    await waitFor(() => expect(boxes().length).toBeGreaterThan(0))
    expect(boxes().every((b) => b === null)).toBe(true)
    fireEvent.click(btn)
    expect(btn.getAttribute('aria-pressed')).toBe('true')
    expect(boxes().slice(-1)[0]).toEqual({ points: [[-20, 0, -15], [20, 0, -15]], hex: '#FF6BA1' })
    fireEvent.click(btn)
    expect(boxes().slice(-1)[0]).toBeNull()
  })

  // MUTATION: pass the model's `part` hex, or never send null when switched off -> red.
  it('the wireframe button draws the model as lines in Rust’s colour and fills it again, and a new preview keeps it', async () => {
    await open()
    const btn = await screen.findByTestId('shape-wireframe')
    expect(btn.getAttribute('aria-label')).toBe('Show the wireframe')
    const wires = () => stageLog.filter((l) => l.method === 'setWireframe').map((l) => l.args[0])
    await waitFor(() => expect(wires().length).toBeGreaterThan(0))
    expect(wires().every((w) => w === null)).toBe(true)
    fireEvent.click(btn)
    expect(btn.getAttribute('aria-pressed')).toBe('true')
    expect(wires().slice(-1)[0]).toBe('#1A2B45')
    // a setting moves, a new model arrives: it is still drawn as a wireframe
    fireEvent.change(screen.getByTestId('slider-width'), { target: { value: '70' } })
    await waitFor(() => expect(sent('shapes_preview')).toHaveLength(2), { timeout: 3000 })
    await waitFor(() => expect(wires().length).toBeGreaterThan(2))
    expect(wires().slice(-1)[0]).toBe('#1A2B45')
    fireEvent.click(btn)
    expect(wires().slice(-1)[0]).toBeNull()
  })

  it('with no 3D on this computer it says so in words, and the settings still work', async () => {
    // the mocked stage works; make this one fail to start
    const mod = await import('../scene3d')
    const Real = mod.Stage3D
    ;(mod as { Stage3D: unknown }).Stage3D = class {
      constructor() {
        throw new Error('no WebGL')
      }
    }
    try {
      await open()
      expect((await screen.findByTestId('viewer-no-webgl')).textContent).toBe(words.noWebgl)
      fireEvent.change(screen.getByTestId('slider-width'), { target: { value: '70' } })
      await waitFor(() => expect(screen.getByTestId('value-width').textContent).toBe('70 mm'))
    } finally {
      ;(mod as { Stage3D: unknown }).Stage3D = Real
    }
  })
})

// ------------------------------------------------------------------------------------------ saving
describe('Build it', () => {
  // MUTATION: call `api.shapesBuild` from the settings effect or from onChange -> red (it would be sent before the click).
  it('looking and changing save nothing; the Build it button sends the name and settings once and shows the result', async () => {
    await open()
    fireEvent.change(screen.getByTestId('slider-width'), { target: { value: '55' } })
    await waitFor(() => expect(screen.getByTestId('value-width').textContent).toBe('55 mm'))
    await waitFor(() => expect(sent('shapes_preview').length).toBeGreaterThanOrEqual(2), { timeout: 3000 })
    expect(sent('shapes_build')).toHaveLength(0)

    fireEvent.change(screen.getByTestId('design-name'), { target: { value: 'My box' } })
    await waitFor(() => expect(sent('shapes_build_bar').slice(-1)[0].args.name).toBe('My box'))
    fireEvent.click(await lit())
    await screen.findByTestId('shape-built')
    expect(sent('shapes_build')).toHaveLength(1)
    expect(sent('shapes_build')[0].args).toEqual({ shapeId: 'box', values: { width: 55, depth: 30 }, name: 'My box' })
    expect(screen.getByText('40 × 30 × 20 mm')).toBeTruthy()
    expect(screen.getByText('24.0 cm³ of plastic')).toBeTruthy()
    expect(screen.getByTestId('design-summary').textContent).toContain('I could not check everything')
    expect(screen.getByTestId('check-solid').getAttribute('data-state')).toBe('pass')
    expect(screen.getByTestId('check-bed').getAttribute('data-state')).toBe('unknown')
    expect(screen.getByTestId('saved-where').textContent).toContain('saved in your Library')
  })

  // MUTATION: drop BOTH guards in Shapes.tsx (the buildingNow ref and `|| building` on the button) -> two designs, red.
  it('a fast double click on Build it makes one design, not two', async () => {
    await open()
    const b = await lit()
    fireEvent.click(b)
    fireEvent.click(b)
    await waitFor(() => expect(sent('shapes_build').length).toBeGreaterThan(0))
    await new Promise((r) => setTimeout(r, 50))
    expect(sent('shapes_build')).toHaveLength(1)
  })

  // MUTATION: delete the built-open-steps button's onClick in Shapes.tsx -> red. The built design opens in the workbench.
  it('Open the steps hands the design that was built to the workbench', async () => {
    await open()
    fireEvent.click(await lit())
    await screen.findByTestId('shape-built')
    fireEvent.click(screen.getByTestId('built-open-steps'))
    expect(openDesign).toHaveBeenCalledWith('box-1')
    expect(screen.getByTestId('saved-where').textContent).not.toContain('coming')
  })

  // MUTATION: make the button call onSeed with the shape's defaults instead of the settings on screen -> red.
  it('Add another shape hands the shape AS SET UP (its settings and name) to the workbench and saves nothing', async () => {
    await open()
    fireEvent.change(screen.getByTestId('slider-width'), { target: { value: '55' } })
    await waitFor(() => expect(screen.getByTestId('value-width').textContent).toBe('55 mm'))
    fireEvent.click(screen.getByTestId('shape-add-another'))
    expect(seed).toHaveBeenCalledWith('box', { width: 55, depth: 30 }, 'Box')
    expect(sent('shapes_build')).toHaveLength(0)
  })

  it('Look in Models opens the existing Models screen; Make another returns to the shapes; Done returns to Make', async () => {
    await open()
    fireEvent.click(await lit())
    await screen.findByTestId('shape-built')
    fireEvent.click(screen.getByTestId('built-look-in-models'))
    expect(go).toHaveBeenCalledWith('models')
    fireEvent.click(screen.getByTestId('built-done'))
    expect(back).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByTestId('built-another'))
    await screen.findByTestId('shape-picker')
  })

  it('a hub that refuses the build leaves the settings open with its words on them, and saves nothing more', async () => {
    backend.build = () => new Error('The step ‘body’: the number of teeth must be between 8 and 80, not 3. Change the setting named above.')
    await open()
    fireEvent.click(await lit())
    const problem = await screen.findByTestId('build-problem')
    expect(problem.textContent).toContain('the number of teeth must be between 8 and 80')
    expect(screen.getByTestId('shape-editor')).toBeTruthy()
    expect(screen.queryByTestId('shape-built')).toBeNull()
    expect((screen.getByTestId('build-it') as HTMLButtonElement).disabled).toBe(false)
  })

  it('Build it is off, with the reason, until the name is given', async () => {
    backend.bar = (name) => ({ canBuild: !!name.trim(), reason: name.trim() ? null : 'Give it a name.', showReason: false, button: 'Build it' })
    await open()
    fireEvent.change(screen.getByTestId('design-name'), { target: { value: '   ' } })
    await waitFor(() => expect((screen.getByTestId('build-it') as HTMLButtonElement).disabled).toBe(true))
    fireEvent.click(screen.getByTestId('build-it'))
    expect(sent('shapes_build')).toHaveLength(0)
  })
})

// ------------------------------------------------------------------------------------------ the sketch pad
describe('the sketch pad', () => {
  let pts: ShapePoint[]
  beforeEach(() => {
    pts = [[0, 0], [30, 0], [30, 30]]
    // A fake pad: it applies the action to the points it was sent and reports the result, as Rust does.
    backend.sketch = (given, a) => {
      pts = given.map((p) => [...p] as ShapePoint)
      let index: number | null = null
      switch (a.op) {
        case 'hit':
          index = pts.findIndex((p) => Math.hypot(p[0] - a.x, p[1] - a.y) <= a.radius)
          if (index < 0) index = null
          break
        case 'add':
          pts.push([Math.round(a.x), Math.round(a.y)])
          index = pts.length - 1
          break
        case 'move':
          pts[a.index] = [Math.round(a.x), Math.round(a.y)]
          index = a.index
          break
        case 'remove':
          pts.splice(a.index, 1)
          break
        case 'clear':
          pts = []
          break
        case 'replace':
          pts = a.points
          break
        case 'coordinate':
          pts[a.index] = a.axis === 'across' ? [Number(a.text), pts[a.index][1]] : [pts[a.index][0], Number(a.text)]
          break
        case 'addNext':
          pts.push([pts[pts.length - 1][0] + 10, pts[pts.length - 1][1]])
          break
      }
      return sketchView(pts, { index })
    }
  })

  const draw = async () => {
    await open('draw_outline')
    fireEvent.click(screen.getByTestId('edit-drawing'))
    await screen.findByTestId('sketch-canvas')
    await screen.findByTestId('sketch-count')
  }
  const pad = () => screen.getByTestId('sketch-canvas')
  /** viewBox is 640 x 480 with the middle at 320,240 and 3 px to the millimetre (160 mm span, 480 px). */
  const px = (mm: ShapePoint): [number, number] => [320 + mm[0] * 3, 240 - mm[1] * 3]
  const tap = async (mm: ShapePoint) => {
    const [x, y] = px(mm)
    await act(async () => {
      fireEvent.pointerDown(pad(), { clientX: x, clientY: y, pointerId: 1 })
    })
    await act(async () => {
      fireEvent.pointerUp(pad(), { clientX: x, clientY: y, pointerId: 1 })
    })
  }

  it('opens on the drawing’s points with Rust’s count, size and Done lit', async () => {
    await draw()
    expect(screen.getByTestId('sketch-count').textContent).toBe('3 of 64 points')
    expect(screen.getByTestId('sketch-size').textContent).toBe('30 × 30 mm   ·   3 points')
    expect((screen.getByTestId('sketch-done') as HTMLButtonElement).disabled).toBe(false)
    expect(screen.getByTestId('sketch-point-3')).toBeTruthy()
    expect(sent('shapes_sketch')[0].args).toMatchObject({ shapeId: 'draw_outline', param: 'outline', points: [[0, 0], [30, 0], [30, 30]], snap: 5, action: { op: 'view' } })
  })

  // MUTATION: skip the `hit` call (always add) -> tapping an existing point adds a 4th, red.
  it('a tap on empty glass asks Rust to add a point there, snapped by Rust; a tap on a point selects it and adds nothing', async () => {
    await draw()
    await tap([-20, 20])
    await waitFor(() => expect(screen.getByTestId('sketch-count').textContent).toBe('4 of 64 points'))
    const adds = sent('shapes_sketch').filter((c) => (c.args.action as SketchAction).op === 'add')
    expect(adds).toHaveLength(1)
    const a = adds[0].args.action as { x: number; y: number; tolerance: number }
    expect([Math.round(a.x), Math.round(a.y)]).toEqual([-20, 20])
    expect(a.tolerance).toBeGreaterThan(0)

    await tap([30, 0]) // point 2
    await waitFor(() => expect(sent('shapes_sketch').filter((c) => (c.args.action as SketchAction).op === 'hit')).toHaveLength(2))
    expect(sent('shapes_sketch').filter((c) => (c.args.action as SketchAction).op === 'add')).toHaveLength(1)
  })

  it('dragging a point moves it through Rust, and the whole gesture is one undo', async () => {
    await draw()
    const [x0, y0] = px([30, 0])
    await act(async () => {
      fireEvent.pointerDown(pad(), { clientX: x0, clientY: y0, pointerId: 1 })
    })
    await waitFor(() => expect(sent('shapes_sketch').some((c) => (c.args.action as SketchAction).op === 'hit')).toBe(true))
    await act(async () => {
      fireEvent.pointerMove(pad(), { clientX: x0 + 30, clientY: y0 - 30, pointerId: 1 })
    })
    await waitFor(() => expect(sent('shapes_sketch').some((c) => (c.args.action as SketchAction).op === 'move')).toBe(true))
    const mv = sent('shapes_sketch').find((c) => (c.args.action as SketchAction).op === 'move')!.args.action as { index: number; x: number; y: number }
    expect(mv.index).toBe(1)
    expect([Math.round(mv.x), Math.round(mv.y)]).toEqual([40, 10])
    await act(async () => {
      fireEvent.pointerUp(pad(), { clientX: x0 + 30, clientY: y0 - 30, pointerId: 1 })
    })
    expect(sent('shapes_sketch').filter((c) => (c.args.action as SketchAction).op === 'add')).toHaveLength(0)
    fireEvent.click(screen.getByTestId('sketch-tool-Undo'))
    await waitFor(() => expect(sent('shapes_sketch').slice(-1)[0].args.action).toEqual({ op: 'replace', points: [[0, 0], [30, 0], [30, 30]] }))
  })

  it('Delete point removes the selected one; with four points it is allowed and with three Rust says no', async () => {
    await draw()
    await tap([-20, 20])
    await waitFor(() => expect(screen.getByTestId('sketch-count').textContent).toBe('4 of 64 points'))
    const del = screen.getByTestId('sketch-tool-Delete point') as HTMLButtonElement
    expect(del.disabled).toBe(false)
    fireEvent.click(del)
    await waitFor(() => expect(sent('shapes_sketch').slice(-1)[0].args.action).toEqual({ op: 'remove', index: 3 }))
    await waitFor(() => expect(screen.getByTestId('sketch-count').textContent).toBe('3 of 64 points'))
    expect((screen.getByTestId('sketch-tool-Delete point') as HTMLButtonElement).disabled).toBe(true)
  })

  it('a problem Rust reports is shown in its words, the two crossing lines are drawn in red, and Done is off', async () => {
    await draw()
    backend.sketch = (given) =>
      sketchView(given, {
        canFinish: false,
        problem: { message: 'The line from point 1 to 2 crosses the line from point 3 to 1. Move a point so the outline does not cross itself.', segments: [0, 2] },
        sizeText: null,
      })
    await tap([-20, 20])
    const p = await screen.findByTestId('sketch-problem')
    expect(p.textContent).toContain('crosses the line from point 3 to 1')
    expect(screen.getAllByTestId('sketch-bad-line')).toHaveLength(2)
    expect((screen.getByTestId('sketch-done') as HTMLButtonElement).disabled).toBe(true)
  })

  // MUTATION: call onDone with the points the pad STARTED with -> red.
  it('Done hands Rust’s points back to the settings; Cancel changes nothing', async () => {
    await draw()
    await tap([-20, 20])
    await waitFor(() => expect(screen.getByTestId('sketch-count').textContent).toBe('4 of 64 points'))
    fireEvent.click(screen.getByTestId('sketch-done'))
    await waitFor(() => expect(sent('shapes_edit').slice(-1)[0].args.edit).toMatchObject({ op: 'points', name: 'outline' }))
    const e = sent('shapes_edit').slice(-1)[0].args.edit as { points: ShapePoint[] }
    expect(e.points).toHaveLength(4)
    expect(e.points.slice(0, 3)).toEqual([[0, 0], [30, 0], [30, 30]])
    await waitFor(() => expect(screen.queryByTestId('sketch-pad')).toBeNull())

    fireEvent.click(screen.getByTestId('edit-drawing'))
    await screen.findByTestId('sketch-pad')
    const before = sent('shapes_edit').length
    fireEvent.click(screen.getByTestId('sketch-cancel'))
    await waitFor(() => expect(screen.queryByTestId('sketch-pad')).toBeNull())
    expect(sent('shapes_edit')).toHaveLength(before)
  })

  it('the Numbers view sends a typed coordinate as the text typed, and can add and delete a point', async () => {
    await draw()
    fireEvent.click(screen.getByTestId('sketch-mode-numbers'))
    const field = (await screen.findByTestId('sketch-across-2')) as HTMLInputElement
    expect(field.defaultValue).toBe('30')
    fireEvent.change(field, { target: { value: '33,3' } })
    fireEvent.blur(field)
    await waitFor(() => expect(sent('shapes_sketch').slice(-1)[0].args.action).toEqual({ op: 'coordinate', index: 1, axis: 'across', text: '33,3' }))
    fireEvent.click(screen.getByTestId('sketch-add-next'))
    await waitFor(() => expect(sent('shapes_sketch').slice(-1)[0].args.action).toEqual({ op: 'addNext' }))
    await waitFor(() => expect(screen.getByTestId('sketch-count').textContent).toBe('4 of 64 points'))
    fireEvent.click(screen.getByTestId('sketch-delete-4'))
    await waitFor(() => expect(sent('shapes_sketch').slice(-1)[0].args.action).toEqual({ op: 'remove', index: 3 }))
  })

  it('Clear all and Start again go through Rust, and Start again hands back the points the pad opened with', async () => {
    await draw()
    fireEvent.click(screen.getByTestId('sketch-tool-Clear all'))
    await waitFor(() => expect(screen.getByTestId('sketch-count').textContent).toBe('0 of 64 points'))
    expect(screen.getByTestId('sketch-problem').textContent).toBe('Tap to place the first point.')
    fireEvent.click(screen.getByTestId('sketch-tool-Start again'))
    await waitFor(() => expect(sent('shapes_sketch').slice(-1)[0].args.action).toEqual({ op: 'replace', points: [[0, 0], [30, 0], [30, 30]] }))
  })
})
