// OBJECTS on the slice screen (slice 15c; the phone's `SliceObjectsView`): one object's own settings and height ranges.
// Rust shapes every word and holds every change (`slice_objects.rs`); these tests pin what the screen DRAWS from that and which
// commands a click sends. The rule that matters most is negative: opening, looking, choosing, adding a range and undoing never
// start a slice, and the Slice button's own request carries no object data (Rust reads what it holds).
//
// MUTATION lines are written above the test they cover.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
let handlers: Record<string, (args: any) => unknown> = {}
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args?: any) => {
    calls.push({ cmd, args })
    const h = handlers[cmd]
    if (!h) throw new Error(`unexpected command ${cmd}`)
    return h(args)
  },
}))

import Slice from '../Slice'
import SliceObjects from '../SliceObjects'
import type {
  FileRow,
  PlateInput,
  PlateView,
  SettingRow,
  SliceJob,
  SliceObjectChanged,
  SliceObjectsRow,
  SliceObjectsView,
  SliceObjectView,
  SliceSetup,
  SlicerSettingsView,
} from '../api'

const sent = (cmd: string) => calls.filter((c) => c.cmd === cmd)
const last = <T,>(a: T[]): T => a[a.length - 1]
/** Set by the one test that taps the Slice button itself. */
let slicing = false
/** Commands that slice or ask the assistant. Nothing on the Objects screen calls any of them. */
const STARTS = ['slicing_start', 'slicing_start_changed', 'slice_ask', 'slice_ask_apply']

const target = { printerId: 'acme-a1', machine: 'M', process: 'P', filament: 'F' }
const MODEL = '/Users/alex/Desktop/Two parts.3mf'

const row0: SliceObjectsRow = { title: 'Objects', subtitle: 'Give one object its own settings, or settings for a range of heights, as in OrcaSlicer.', pill: null }
const row1: SliceObjectsRow = { ...row0, subtitle: '2 objects. Give one its own settings, or settings for a range of heights.', pill: '1 changed' }

const listView: SliceObjectsView = {
  title: 'Objects',
  objects: [
    { id: 2, name: 'a.stl', summary: '1 own setting', parts: null, changed: false },
    { id: 4, name: 'b.stl', summary: '2 own settings · 1 height range', parts: '2 parts', changed: false },
  ],
  empty: null,
  footnote: 'Changes here are for the one object only. The hub writes them into a copy of the file it slices; your file is not changed.',
  row: { ...row0, subtitle: '2 objects. Give one its own settings, or settings for a range of heights.' },
  paint: null,
}

const objectView: SliceObjectView = {
  name: 'b.stl',
  title: 'b.stl',
  note: 'For b.stl only',
  ownHeader: 'Its own settings',
  ownNone: "None yet. This object uses the print's settings.",
  ownFooter: 'Only settings OrcaSlicer lets one object have are offered.',
  own: [{ key: 'wall_loops', title: 'Wall count', valueText: '3' }],
  addOwn: 'Add a setting for this object',
  pickerTitle: 'A setting for b.stl',
  ranges: {
    header: 'Height ranges',
    none: 'None. Add one to use different settings between two heights.',
    footer: "Between the two heights, this object prints with the range's settings.",
    add: 'Add a height range',
    lines: [{ index: 0, title: '5 to 9 mm', summary: '2 settings' }],
  },
  undo: 'Undo my changes to this object',
}

const rangeView: SliceObjectView = {
  ...objectView,
  title: '5 to 9 mm',
  note: 'From 5 to 9 mm on b.stl only',
  ownHeader: '5 to 9 mm',
  ownNone: 'No settings yet. Add one, like Sparse infill density at 100%.',
  ownFooter: null,
  own: [],
  addOwn: 'Add a setting for this range',
  pickerTitle: 'A setting for 5 to 9 mm',
  ranges: null,
  undo: null,
}

const settingRow = (key: string, title: string, over: Partial<SettingRow> = {}): SettingRow => ({
  key,
  title,
  valueText: '2',
  changed: false,
  was: null,
  level: null,
  viewOnly: null,
  presetText: 'Preset value: 2',
  warning: null,
  control: { kind: 'number', values: ['2'], choices: [], unit: null, rangeNote: null, nullableNote: null, noValueNote: null, multiNote: null, hint: null, multiline: false },
  ...over,
})

const pickerView = (rows: SettingRow[]): SlicerSettingsView => ({
  title: 'All settings',
  summary: '',
  banners: [],
  changedCount: 0,
  changedText: '',
  filtering: true,
  matchText: `${rows.length} of 311 settings`,
  highlights: [],
  sections: [{ id: 'strength', title: 'Strength', count: rows.length, changed: 0, open: true, groups: [{ id: '', title: '', rows }] }],
  empty: null,
  truncated: null,
  edits: {},
  dropped: null,
})

const ok = (r: SliceObjectsRow = row1): SliceObjectChanged => ({ problem: null, row: r })

beforeEach(() => {
  calls.length = 0
  slicing = false
  handlers = {
    slice_objects_open: () => listView,
    slice_object_view: (a) => (a.range === null ? objectView : rangeView),
    slice_object_settings_view: () => pickerView([settingRow('wall_loops', 'Wall count'), settingRow('sparse_infill_density', 'Sparse infill density')]),
    slice_object_set: () => ok(),
    slice_object_clear: () => ok(row0),
    slice_object_add_range: () => ok(),
    slice_object_remove_range: () => ok(row0),
    slice_object_reset: () => ok(row0),
  }
})
afterEach(() => {
  if (!slicing) for (const c of STARTS) expect(sent(c), `${c} must never run from the Objects screen`).toEqual([])
  cleanup()
})

const renderObjects = (onRow: (r: SliceObjectsRow) => void = () => undefined, plate: PlateInput | null = null) => {
  render(<SliceObjects modelPath={MODEL} plate={plate} target={target} onRow={onRow} onPaint={() => undefined} onClose={() => undefined} />)
}

describe('the Objects screen', () => {
  // MUTATION: call a write command from the list, or draw the list before Rust answers.
  it('opens with one read of the hub, lists the objects in Rust\'s words, and tells the slice screen\'s row', async () => {
    const rows: SliceObjectsRow[] = []
    renderObjects((r) => rows.push(r))
    expect(screen.getByTestId('so-loading').textContent).toMatch(/Reading the objects in this file/)
    await screen.findByTestId('so-object-4')
    expect(sent('slice_objects_open')).toHaveLength(1)
    expect(sent('slice_objects_open')[0].args).toEqual({ modelPath: MODEL, plate: null })
    expect(screen.getByTestId('so-object-2').textContent).toContain('1 own setting')
    expect(screen.getByTestId('so-object-4').textContent).toContain('2 own settings · 1 height range')
    expect(screen.getByTestId('so-object-4').textContent).toContain('2 parts')
    expect(screen.getByTestId('so-footnote').textContent).toMatch(/your file is not changed/)
    expect(rows[0].subtitle).toMatch(/^2 objects\./)
    expect(calls.map((c) => c.cmd)).toEqual(['slice_objects_open'])
  })

  it('names the plate being sliced when asking the hub', async () => {
    const plate: PlateInput = { options: { plate: 2, arrange: true, orient: false, rotateZ: 0, rotateX: 0, rotateY: 0, scalePercent: 100, copies: 1 }, knownCount: 3 }
    renderObjects(undefined, plate)
    await screen.findByTestId('so-object-4')
    expect(sent('slice_objects_open')[0].args.plate).toEqual(plate)
  })

  it('says it could not list the objects, in the hub\'s words, and Try again asks once more', async () => {
    let n = 0
    handlers.slice_objects_open = () => {
      if (n++ === 0) throw 'Your Mac\'s hub is too old to give one object its own settings. Update the PrinterPilot hub on your Mac.'
      return listView
    }
    renderObjects()
    await screen.findByTestId('so-error')
    expect(screen.getByRole('alert').textContent).toMatch(/hub is too old/)
    expect(screen.getByText("Couldn't list the objects")).toBeTruthy()
    fireEvent.click(screen.getByTestId('so-retry'))
    await screen.findByTestId('so-object-4')
    expect(sent('slice_objects_open')).toHaveLength(2)
  })

  it('says so when the file has no objects', async () => {
    handlers.slice_objects_open = () => ({ ...listView, objects: [], empty: 'The hub found no objects in this file.' })
    renderObjects()
    expect((await screen.findByTestId('so-empty')).textContent).toBe('The hub found no objects in this file.')
  })
})

describe('one object', () => {
  const openB = async () => {
    renderObjects()
    fireEvent.click(await screen.findByTestId('so-object-4'))
    await screen.findByTestId('so-object')
  }

  // MUTATION: send the setting from the screen instead of Rust's `slice_object_set`, or send the wrong object / range.
  it('adds a setting for the object through the picker: one set, naming the object, the key and the typed value', async () => {
    const rows: SliceObjectsRow[] = []
    renderObjects((r) => rows.push(r))
    fireEvent.click(await screen.findByTestId('so-object-4'))
    expect((await screen.findByTestId('so-title')).textContent).toBe('b.stl')
    expect(screen.getByTestId('so-own-wall_loops').textContent).toContain('Wall count')
    fireEvent.click(screen.getByTestId('so-add-setting'))
    await screen.findByTestId('so-picker')
    expect(screen.getByText('A setting for b.stl')).toBeTruthy()
    expect(last(sent('slice_object_settings_view')).args).toEqual({ ...target, objectId: 4, range: null, text: '' })
    fireEvent.click(screen.getByTestId('ss-open-wall_loops'))
    fireEvent.change(screen.getByTestId('ss-control-wall_loops-0'), { target: { value: '5' } })
    await waitFor(() => expect(sent('slice_object_set')).toHaveLength(1))
    expect(sent('slice_object_set')[0].args).toEqual({ ...target, objectId: 4, range: null, key: 'wall_loops', values: ['5'] })
    await waitFor(() => expect(last(rows)).toEqual(row1))
  })

  it('searches the picker through Rust, with the typed words', async () => {
    await openB()
    fireEvent.click(screen.getByTestId('so-add-setting'))
    await screen.findByTestId('so-picker')
    fireEvent.change(screen.getByTestId('so-search'), { target: { value: 'infill' } })
    await waitFor(() => expect(last(sent('slice_object_settings_view')).args.text).toBe('infill'))
  })

  // MUTATION: ignore `problem` from `slice_object_set` (show nothing), or keep the value as if taken.
  it('shows why a value was not taken, at the setting', async () => {
    handlers.slice_object_set = () => ({ problem: '150 is outside the slicer\'s own limits for sparse_infill_density (0 to 100).', row: row0 })
    await openB()
    fireEvent.click(screen.getByTestId('so-add-setting'))
    await screen.findByTestId('so-picker')
    fireEvent.click(screen.getByTestId('ss-open-sparse_infill_density'))
    fireEvent.change(screen.getByTestId('ss-control-sparse_infill_density-0'), { target: { value: '150' } })
    expect((await screen.findByTestId('ss-problem-sparse_infill_density')).textContent).toMatch(/outside the slicer's own limits/)
  })

  it('takes a setting off the object (Remove, or the editor\'s own button), each through Rust', async () => {
    await openB()
    fireEvent.click(screen.getByTestId('so-own-clear-wall_loops'))
    await waitFor(() => expect(sent('slice_object_clear')).toHaveLength(1))
    expect(sent('slice_object_clear')[0].args).toEqual({ objectId: 4, range: null, key: 'wall_loops' })
    // The editor's button is worded for an object.
    fireEvent.click(screen.getByTestId('so-own-open-wall_loops'))
    await screen.findByTestId('so-picker')
    expect(screen.getByTestId('so-search')).toHaveProperty('value', 'wall_loops')
  })

  it('undoes everything on the object only when Rust offers it', async () => {
    await openB()
    fireEvent.click(screen.getByTestId('so-reset'))
    await waitFor(() => expect(sent('slice_object_reset')).toHaveLength(1))
    expect(sent('slice_object_reset')[0].args).toEqual({ objectId: 4 })
    cleanup()
    calls.length = 0
    handlers.slice_object_view = () => ({ ...objectView, undo: null })
    await openB()
    expect(screen.queryByTestId('so-reset')).toBeNull()
  })
})

describe('height ranges', () => {
  const openB = async () => {
    renderObjects()
    fireEvent.click(await screen.findByTestId('so-object-4'))
    await screen.findByTestId('so-object')
  }

  // MUTATION: parse the numbers in the screen (so a comma is lost), or add the range without asking Rust.
  it('adds a range from the two typed heights, as typed, and closes the form when Rust takes it', async () => {
    await openB()
    expect(screen.getByTestId('so-range-0').textContent).toContain('5 to 9 mm')
    fireEvent.click(screen.getByTestId('so-add-range'))
    fireEvent.change(screen.getByTestId('so-range-from'), { target: { value: '12,5' } })
    fireEvent.change(screen.getByTestId('so-range-to'), { target: { value: '20' } })
    fireEvent.click(screen.getByTestId('so-range-add'))
    await waitFor(() => expect(sent('slice_object_add_range')).toHaveLength(1))
    expect(sent('slice_object_add_range')[0].args).toEqual({ objectId: 4, from: '12,5', to: '20' })
    await waitFor(() => expect(screen.queryByTestId('so-range-from')).toBeNull())
  })

  // MUTATION: swallow the refusal, or close the form on a refusal.
  it('keeps the form open and says why when a range is refused', async () => {
    handlers.slice_object_add_range = () => ({ problem: 'It overlaps another range on this object. Ranges cannot overlap.', row: row0 })
    await openB()
    fireEvent.click(screen.getByTestId('so-add-range'))
    fireEvent.change(screen.getByTestId('so-range-from'), { target: { value: '8' } })
    fireEvent.change(screen.getByTestId('so-range-to'), { target: { value: '12' } })
    fireEvent.click(screen.getByTestId('so-range-add'))
    expect((await screen.findByTestId('so-problem')).textContent).toBe('It overlaps another range on this object. Ranges cannot overlap.')
    expect(screen.getByTestId('so-range-from')).toHaveProperty('value', '8')
  })

  it('removes a range through Rust and opens one to give it settings, with the picker cut for a range', async () => {
    await openB()
    fireEvent.click(screen.getByTestId('so-range-remove-0'))
    await waitFor(() => expect(sent('slice_object_remove_range')).toHaveLength(1))
    expect(sent('slice_object_remove_range')[0].args).toEqual({ objectId: 4, index: 0 })

    fireEvent.click(screen.getByTestId('so-range-0'))
    expect((await screen.findByTestId('so-title')).textContent).toBe('5 to 9 mm')
    expect(screen.getByTestId('so-own-none').textContent).toMatch(/^No settings yet\. Add one, like Sparse infill density at 100%\.$/)
    expect(screen.queryByTestId('so-add-range')).toBeNull()
    fireEvent.click(screen.getByTestId('so-add-setting'))
    await screen.findByTestId('so-picker')
    expect(last(sent('slice_object_settings_view')).args.range).toBe(0)
    fireEvent.click(screen.getByTestId('ss-open-wall_loops'))
    fireEvent.change(screen.getByTestId('ss-control-wall_loops-0'), { target: { value: '4' } })
    await waitFor(() => expect(sent('slice_object_set')).toHaveLength(1))
    expect(sent('slice_object_set')[0].args).toMatchObject({ objectId: 4, range: 0, key: 'wall_loops', values: ['4'] })
  })
})

// ------------------------------------------------------------------------------------- on the slice screen

const slicingSetup: SliceSetup = {
  subtitle: 'Sliced on your Mac with OrcaSlicer',
  printers: [{ id: 'acme-a1', name: 'Acme A1', kind: 'Acme A1' }],
  printerId: 'acme-a1',
  blocked: null,
  noProfiles: null,
  presetsProblem: null,
  presets: [
    { id: 'machine', title: 'Printer and nozzle', chosen: 'M', countText: '1 available', options: [{ name: 'M', caution: null, unverified: null }] },
    { id: 'process', title: 'Print profile', chosen: 'P', countText: '1 available', options: [{ name: 'P', caution: null, unverified: null }] },
    { id: 'filament', title: 'Filament', chosen: 'F', countText: '1 available', options: [{ name: 'F', caution: null, unverified: null }] },
  ],
  cannotSlice: null,
}
const defaults: PlateInput = {
  options: { plate: 0, arrange: true, orient: false, rotateZ: 0, rotateX: 0, rotateY: 0, scalePercent: 100, copies: 1 },
  knownCount: null,
}
const plateFor = (input: PlateInput | null): PlateView => {
  const i = input ?? defaults
  return {
    title: 'Plate',
    summary: 'As in the file',
    hintClosed: 'Click to arrange',
    hintOpen: 'Arrange',
    picker: {
      title: 'Which plate',
      options: [{ value: 0, label: 'All plates' }, { value: 2, label: 'Plate 2 only' }],
      value: i.options.plate,
      note: 'note',
    },
    toggles: [],
    steppers: [],
    copiesNote: null,
    reset: null,
    input: i,
  } as PlateView
}

describe('the Objects row on the slice screen', () => {
  beforeEach(() => {
    Object.assign(handlers, {
      slicing_setup: () => slicingSetup,
      slicer_my_presets: () => ({ presets: [], problem: null, noneText: '' }),
      slice_plate_view: (a: any) => plateFor(a.plate),
      slice_plate_set: (a: any) => plateFor({ ...(a.plate ?? defaults), options: { ...(a.plate ?? defaults).options, plate: a.value } }),
      slice_ask_words: () => {
        throw 'no'
      },
      slice_objects_row: () => row1,
    })
  })

  const file = { path: MODEL, name: 'Two parts.3mf' } as unknown as FileRow

  // MUTATION: draw the row from the screen's own state instead of Rust's words, or hide the pill.
  it('says what Rust says: the count of objects and how many were changed', async () => {
    render(<Slice row={file} />)
    await screen.findByTestId('slice-setup')
    expect((await screen.findByTestId('slice-objects-subtitle')).textContent).toBe(row1.subtitle)
    expect(screen.getByTestId('slice-objects-pill').textContent).toBe('1 changed')
    expect(sent('slice_objects_row')[0].args.modelPath).toBe(MODEL)
    for (const c of STARTS) expect(sent(c)).toEqual([])
    expect(sent('slice_objects_open')).toEqual([])
  })

  // MUTATION: ask Rust for the row only once, so a change of plate leaves the old changes on screen.
  it('asks Rust again when the plate changes, because the changes belong to one plate', async () => {
    render(<Slice row={file} />)
    await screen.findByTestId('slice-objects-row')
    const before = sent('slice_objects_row').length
    fireEvent.click(screen.getByTestId('slice-plate-open'))
    fireEvent.change(screen.getByTestId('slice-plate-picker'), { target: { value: '2' } })
    await waitFor(() => expect(sent('slice_objects_row').length).toBeGreaterThan(before))
    expect(last(sent('slice_objects_row')).args.plate.options.plate).toBe(2)
  })

  it('opens the Objects screen from the row, which reads the hub, and Done comes back to the slice screen', async () => {
    render(<Slice row={file} />)
    fireEvent.click(await screen.findByTestId('slice-objects-row'))
    await screen.findByTestId('so-object-4')
    expect(sent('slice_objects_open')).toHaveLength(1)
    fireEvent.click(screen.getByTestId('so-back'))
    await screen.findByTestId('slice-setup')
  })

  // MUTATION: put the object edits in the Slice button's request from the screen.
  it('slices with a request that carries no object data: Rust reads what it holds', async () => {
    slicing = true
    handlers.slicing_start = () => ({
      jobId: 'j',
      sentPlate: 0,
      view: { kind: 'done', title: 'Sliced', tiles: [], warnings: [], canQueue: true, noGcode: null, planExpected: false, plateCount: 1 } as SliceJob,
    })
    handlers.slice_plan = () => ({ kind: 'note', text: 'x' })
    render(<Slice row={file} />)
    fireEvent.click(await screen.findByTestId('slice-button'))
    await screen.findByTestId('slice-done')
    const a = sent('slicing_start')[0].args
    expect(Object.keys(a).sort()).toEqual(['filament', 'machine', 'modelPath', 'plate', 'printerId', 'process'])
  })
})
