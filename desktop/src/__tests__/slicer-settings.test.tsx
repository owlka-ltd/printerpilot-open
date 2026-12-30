// "All settings" and saved presets (the desktop mirrors the phone). Rust shapes every word and decides every value; these tests pin what
// the screen DRAWS from that shape and which commands a click sends. The rule that matters most is negative: searching and editing are
// Rust checks that send nothing to the hub, and the only write is the Save click.
//
// MUTATION lines are written above the test they cover.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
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

import SlicerSettings from '../SlicerSettings'
import type { SettingEdits, SettingRow, SlicerSettingsView } from '../api'

const sent = (cmd: string) => calls.filter((c) => c.cmd === cmd)
/** Commands that write on the hub. Browsing and editing call none of them. */
const WRITES = ['slicer_my_preset_save', 'slicer_my_preset_rename', 'slicer_my_preset_delete', 'slicing_start', 'slicing_start_changed']

const target = { printerId: 'acme-a1', machine: 'M', process: 'P', filament: 'F' }

const control = (over: Partial<NonNullable<SettingRow['control']>>) => ({
  kind: 'number' as const, values: ['2'], choices: [], unit: null, rangeNote: null, nullableNote: null, noValueNote: null,
  multiNote: null, hint: null, multiline: false, ...over,
})
const rowOf = (over: Partial<SettingRow> & { key: string; title: string }): SettingRow => ({
  valueText: '', changed: false, was: null, level: null, viewOnly: null, presetText: null, warning: null, control: control({}), ...over,
})

/** A stand-in for Rust: two pages, the rows below, and the changes it was handed marked as changed. */
function viewFor(edits: SettingEdits, q: any): SlicerSettingsView {
  const base: SettingRow[] = [
    rowOf({ key: 'wall_loops', title: 'Wall count', valueText: '2', control: control({ values: ['2'], rangeNote: 'Between 0 and 1000' }) }),
    rowOf({ key: 'brim_type', title: 'Brim', valueText: 'Automatic (only where needed)', control: control({ kind: 'choice', values: ['auto_brim'], choices: [{ value: 'auto_brim', name: 'Automatic (only where needed)' }, { value: 'no_brim', name: 'No brim' }] }) }),
    rowOf({ key: 'print_time', title: 'Print time', valueText: 'No value to show', control: null, viewOnly: 'This is something OrcaSlicer works out, not something you set.' }),
  ]
  const rows = base.map((r) =>
    edits[r.key] ? { ...r, changed: true, was: r.valueText, valueText: edits[r.key][0], control: r.control && { ...r.control, values: edits[r.key] } } : r,
  )
  const text = (q.text as string).toLowerCase()
  const shown = text ? rows.filter((r) => r.title.toLowerCase().includes(text) || r.key.includes(text)) : rows
  const filtering = text !== ''
  const sec = (id: string, title: string, rs: SettingRow[]) => ({
    id, title, count: rs.length, changed: rs.filter((r) => r.changed).length,
    open: filtering || q.open === id, groups: filtering || q.open === id ? [{ id: 'g', title: 'Walls', rows: rs }] : [],
  })
  return {
    title: 'All settings', summary: '3 settings from OrcaSlicer 2.4.2. 2 can be changed.', banners: [],
    changedCount: Object.keys(edits).length,
    changedText: Object.keys(edits).length ? `${Object.keys(edits).length} changed from the preset.` : 'Nothing changed from the preset.',
    filtering, matchText: filtering ? `${shown.length} of 3 settings` : null,
    highlights: [{ key: 'wall_loops', label: 'Walls', value: edits.wall_loops?.[0] ?? '2', changed: !!edits.wall_loops, was: edits.wall_loops ? '2' : null }],
    sections: filtering ? [sec('process.strength', 'Print: Strength', shown)] : [sec('process.strength', 'Print: Strength', rows.slice(0, 2)), sec('other.other', 'Other settings', rows.slice(2))],
    empty: filtering && shown.length === 0 ? 'No setting matches that.' : null, truncated: null, edits, dropped: null,
  }
}

const savedWords = { renameButton: 'Rename', deleteButton: 'Delete', renameTitle: 'Rename preset', nameLabel: 'Name', renameYes: 'Rename', renameNo: 'Cancel' }
const savedRow = (id: string, name: string) => ({
  id, name, note: null, summary: '1 setting changed',
  deleteConfirm: {
    title: `Delete \u201C${name}\u201D?`,
    body: 'It is removed from your Mac. The settings on screen stay as they are.',
    yes: 'Delete preset',
    no: 'Keep it',
  },
})
const savedList = (rows = [savedRow('p1', 'Strong walls'), savedRow('p2', 'PETG fast')]) => ({
  presets: rows, problem: null, noneText: "You haven't saved any presets for this printer yet.", words: savedWords,
})

function Harness({ onSaved = () => {} }: { onSaved?: (p: any) => void }) {
  const [edits, setEdits] = useState<SettingEdits>({})
  return (
    <>
      <SlicerSettings target={target} edits={edits} onEdits={setEdits} onClose={() => {}} activePreset={null} onSaved={onSaved} />
      <div data-testid="held">{JSON.stringify(edits)}</div>
    </>
  )
}

beforeEach(() => {
  calls.length = 0
  handlers = {
    slicer_settings_view: (a) => viewFor(a.edits, a.query),
    slicer_settings_set: (a) => {
      if (a.values[0] === 'lots') return { edits: a.edits, problem: 'Enter a whole number.' }
      return { edits: { ...a.edits, [a.key]: a.values }, problem: null }
    },
    slicer_settings_reset: (a) => {
      const e = { ...a.edits }
      if (a.key) delete e[a.key]
      else return {}
      return e
    },
    slicer_my_presets: () => savedList(),
    slicer_my_preset_save: () => ({ id: 'p1', name: 'Strong walls', text: 'Saved "Strong walls". Next time, choose it from your saved presets for this printer.' }),
  }
})
afterEach(cleanup)

describe('All settings', () => {
  it('draws the pages Rust gives, in its order, and opens one to show its rows', async () => {
    render(<Harness />)
    const pages = await screen.findAllByTestId(/^ss-page-/)
    expect(pages.map((p) => p.textContent)).toEqual(['Print: Strength2', 'Other settings1'])
    expect(screen.queryByTestId('ss-row-wall_loops')).toBeNull()
    fireEvent.click(screen.getByTestId('ss-page-process.strength'))
    expect(await screen.findByTestId('ss-row-wall_loops')).toBeTruthy()
    expect(screen.getByTestId('ss-value-wall_loops').textContent).toBe('2')
    expect(document.querySelector('.ss-group-title')!.textContent).toBe('Walls') // the group's title, as Rust gave it
    expect(screen.getByTestId('ss-summary').textContent).toContain('3 settings from OrcaSlicer')
  })

  // MUTANT: make the search box call nothing / filter in React -> the query never reaches Rust and this goes red.
  it('searching asks Rust for the matches and sends nothing to the hub', async () => {
    render(<Harness />)
    fireEvent.change(await screen.findByTestId('ss-search'), { target: { value: 'brim' } })
    expect(await screen.findByTestId('ss-row-brim_type')).toBeTruthy()
    expect(screen.queryByTestId('ss-row-wall_loops')).toBeNull()
    expect(screen.getByTestId('ss-changed-text').textContent).toContain('1 of 3 settings')
    expect(sent('slicer_settings_view').some((c) => c.args.query.text === 'brim')).toBe(true)
    fireEvent.change(screen.getByTestId('ss-search'), { target: { value: 'zzz' } })
    expect((await screen.findByTestId('ss-empty')).textContent).toContain('No setting matches that.')
    expect(calls.filter((c) => WRITES.includes(c.cmd))).toEqual([])
  })

  // MUTANT: drop the `change` call in Control's onChange -> the value is never taken.
  it('changing a value goes through Rust, marks it changed against the preset, and is held for the Slice button', async () => {
    render(<Harness />)
    fireEvent.click(await screen.findByTestId('ss-page-process.strength'))
    fireEvent.click(await screen.findByTestId('ss-open-wall_loops'))
    fireEvent.change(await screen.findByTestId('ss-control-wall_loops-0'), { target: { value: '4' } })
    await waitFor(() => expect(screen.getByTestId('held').textContent).toBe('{"wall_loops":["4"]}'))
    expect(sent('slicer_settings_set')[0].args).toMatchObject({ printerId: 'acme-a1', key: 'wall_loops', values: ['4'] })
    await waitFor(() => expect(screen.getByTestId('ss-value-wall_loops').textContent).toContain('was 2'))
    expect(screen.getByTestId('ss-changed-text').textContent).toContain('1 changed from the preset.')
    // A choice sends the choice's value, not its name.
    fireEvent.click(screen.getByTestId('ss-open-brim_type'))
    fireEvent.change(await screen.findByTestId('ss-control-brim_type-0'), { target: { value: 'no_brim' } })
    await waitFor(() => expect(screen.getByTestId('held').textContent).toContain('"brim_type":["no_brim"]'))
    expect(calls.filter((c) => WRITES.includes(c.cmd))).toEqual([])
  })

  it('a value Rust refuses shows its sentence and changes nothing', async () => {
    render(<Harness />)
    fireEvent.click(await screen.findByTestId('ss-page-process.strength'))
    fireEvent.click(await screen.findByTestId('ss-open-wall_loops'))
    fireEvent.change(await screen.findByTestId('ss-control-wall_loops-0'), { target: { value: 'lots' } })
    expect((await screen.findByTestId('ss-problem-wall_loops')).textContent).toBe('Enter a whole number.')
    expect(screen.getByTestId('held').textContent).toBe('{}')
  })

  it('a setting that cannot be changed says why and offers no control', async () => {
    render(<Harness />)
    fireEvent.change(await screen.findByTestId('ss-search'), { target: { value: 'print' } })
    fireEvent.click(await screen.findByTestId('ss-open-print_time'))
    expect((await screen.findByTestId('ss-why-print_time')).textContent).toContain('OrcaSlicer works out')
    expect(screen.queryByTestId('ss-edit-print_time')).toBeNull()
  })

  it('reset puts a setting back through Rust', async () => {
    render(<Harness />)
    fireEvent.click(await screen.findByTestId('ss-page-process.strength'))
    fireEvent.click(await screen.findByTestId('ss-open-wall_loops'))
    fireEvent.change(await screen.findByTestId('ss-control-wall_loops-0'), { target: { value: '4' } })
    await waitFor(() => expect(screen.getByTestId('held').textContent).toContain('wall_loops'))
    fireEvent.click(await screen.findByTestId('ss-reset-wall_loops'))
    await waitFor(() => expect(screen.getByTestId('held').textContent).toBe('{}'))
    expect(sent('slicer_settings_reset')[0].args).toEqual({ key: 'wall_loops', edits: { wall_loops: ['4'] } })
  })
})

describe('saving as a preset', () => {
  // MUTANT: let the Save button run with a blank name -> Rust is still asked; here it is the one write, only on the click.
  it('Save is offered only once something is changed, and its click is the only write', async () => {
    const saved: any[] = []
    render(<Harness onSaved={(p) => saved.push(p)} />)
    await screen.findByTestId('ss-search')
    expect(screen.queryByTestId('ss-save')).toBeNull()
    fireEvent.click(await screen.findByTestId('ss-page-process.strength'))
    fireEvent.click(await screen.findByTestId('ss-open-wall_loops'))
    fireEvent.change(await screen.findByTestId('ss-control-wall_loops-0'), { target: { value: '5' } })
    fireEvent.change(await screen.findByTestId('ss-save-name'), { target: { value: 'Strong walls' } })
    expect(sent('slicer_my_preset_save')).toHaveLength(0)
    fireEvent.click(await screen.findByTestId('ss-save-new'))
    await waitFor(() => expect(sent('slicer_my_preset_save')).toHaveLength(1))
    expect(sent('slicer_my_preset_save')[0].args).toEqual({ ...target, edits: { wall_loops: ['5'] }, name: 'Strong walls', replaceId: null })
    expect((await screen.findByTestId('ss-save-note')).textContent).toContain('Saved "Strong walls"')
    expect(saved).toHaveLength(1)
    expect(sent('slicing_start_changed')).toHaveLength(0)
  })

  it('the hub\'s refusal of a name is shown in its words', async () => {
    handlers.slicer_my_preset_save = () => {
      throw new Error('You already have a preset called X for this printer. Pick another name, or change the one you have.')
    }
    render(<Harness />)
    fireEvent.click(await screen.findByTestId('ss-page-process.strength'))
    fireEvent.click(await screen.findByTestId('ss-open-wall_loops'))
    fireEvent.change(await screen.findByTestId('ss-control-wall_loops-0'), { target: { value: '5' } })
    fireEvent.click(await screen.findByTestId('ss-save-new'))
    expect((await screen.findByTestId('ss-save-note')).textContent).toContain('You already have a preset called X')
  })
})

describe('when the settings cannot be read', () => {
  it('shows the sentence with Try again, which asks again with refresh', async () => {
    let fail = true
    handlers.slicer_settings_view = (a) => {
      if (fail) throw new Error('This hub can\'t list slicer settings yet. Update the PrinterPilot hub on your Mac.')
      return viewFor(a.edits, a.query)
    }
    render(<Harness />)
    expect((await screen.findByTestId('ss-error')).textContent).toContain('Update the PrinterPilot hub on your Mac')
    fail = false
    fireEvent.click(screen.getByTestId('ss-retry'))
    expect(await screen.findByTestId('ss-search')).toBeTruthy()
    expect(sent('slicer_settings_view').slice(-1)[0].args.refresh).toBe(true)
  })
})

describe('renaming and deleting a saved preset', () => {
  // MUTANT: drop the `slicerMyPresets` call on mount -> no rows are drawn and everything below goes red.
  it('lists the saved presets Rust gives, each with Rename and Delete, and sends nothing until one is pressed', async () => {
    render(<Harness />)
    expect((await screen.findByTestId('ss-saved-p1')).textContent).toContain('Strong walls')
    expect(screen.getByTestId('ss-saved-p2').textContent).toContain('PETG fast')
    expect(screen.getByTestId('ss-saved-rename-p1').textContent).toBe('Rename')
    expect(screen.getByTestId('ss-saved-delete-p1').textContent).toBe('Delete')
    expect(sent('slicer_my_presets')[0].args).toEqual({ printerId: 'acme-a1' })
    expect(calls.filter((c) => WRITES.includes(c.cmd))).toEqual([])
  })

  // MUTANT: send the rename from the row's button instead of the box's Rename button -> the first assertion goes red.
  it('Rename opens a name box with the current name, and only its Rename button sends, with the typed name', async () => {
    handlers.slicer_my_preset_rename = (a) => ({ note: `Renamed to \u201C${a.name}\u201D.`, saved: savedList([savedRow('p1', a.name), savedRow('p2', 'PETG fast')]) })
    render(<Harness />)
    fireEvent.click(await screen.findByTestId('ss-saved-rename-p1'))
    expect(sent('slicer_my_preset_rename')).toEqual([])
    expect(screen.getByRole('dialog').textContent).toContain('Rename preset')
    const box = screen.getByTestId('ss-rename-name') as HTMLInputElement
    expect(box.value).toBe('Strong walls')
    fireEvent.change(box, { target: { value: 'Tougher walls' } })
    fireEvent.click(screen.getByTestId('ss-rename-yes'))
    await waitFor(() => expect(sent('slicer_my_preset_rename')).toHaveLength(1))
    expect(sent('slicer_my_preset_rename')[0].args).toEqual({ printerId: 'acme-a1', presetId: 'p1', name: 'Tougher walls' })
    // The list shown is the one Rust handed back from the hub.
    await waitFor(() => expect(screen.getByTestId('ss-saved-p1').textContent).toContain('Tougher walls'))
    expect(screen.getByTestId('ss-saved-note').textContent).toBe('Renamed to \u201CTougher walls\u201D.')
    expect(screen.queryByTestId('ss-rename')).toBeNull()
  })

  it('Cancel on the rename box sends nothing', async () => {
    render(<Harness />)
    fireEvent.click(await screen.findByTestId('ss-saved-rename-p1'))
    fireEvent.click(screen.getByTestId('ss-rename-no'))
    expect(screen.queryByTestId('ss-rename')).toBeNull()
    expect(calls.filter((c) => WRITES.includes(c.cmd))).toEqual([])
  })

  // MUTANT: make the Delete button call `slicerMyPresetDelete` directly (no question) -> the first expect goes red.
  it('Delete asks first in the phone\'s words; Keep it sends nothing; Delete preset sends once, confirmed', async () => {
    handlers.slicer_my_preset_delete = () => ({
      note: 'Deleted \u201CStrong walls\u201D. The settings on screen are not changed.',
      saved: savedList([savedRow('p2', 'PETG fast')]),
    })
    render(<Harness />)
    fireEvent.click(await screen.findByTestId('ss-saved-delete-p1'))
    expect(sent('slicer_my_preset_delete')).toEqual([])
    const ask = screen.getByTestId('ss-delete-ask')
    expect(ask.textContent).toContain('Delete \u201CStrong walls\u201D?')
    expect(ask.textContent).toContain('It is removed from your Mac. The settings on screen stay as they are.')
    fireEvent.click(screen.getByText('Keep it'))
    expect(screen.queryByTestId('ss-delete-ask')).toBeNull()
    expect(sent('slicer_my_preset_delete')).toEqual([])

    fireEvent.click(screen.getByTestId('ss-saved-delete-p1'))
    fireEvent.click(screen.getByText('Delete preset'))
    await waitFor(() => expect(sent('slicer_my_preset_delete')).toHaveLength(1))
    expect(sent('slicer_my_preset_delete')[0].args).toEqual({ printerId: 'acme-a1', presetId: 'p1', name: 'Strong walls', confirmed: true })
    await waitFor(() => expect(screen.queryByTestId('ss-saved-p1')).toBeNull())
    expect(screen.getByTestId('ss-saved-p2')).toBeTruthy()
    expect(screen.getByTestId('ss-saved-note').textContent).toContain('Deleted \u201CStrong walls\u201D.')
  })

  // MUTANT: remove both `working.current` and `disabled={busy}` -> two requests go out.
  it('a double click on Delete preset sends ONE request, and the buttons are disabled while it is in flight', async () => {
    let release: (v: unknown) => void = () => {}
    handlers.slicer_my_preset_delete = () =>
      new Promise((res) => {
        release = res
      })
    render(<Harness />)
    fireEvent.click(await screen.findByTestId('ss-saved-delete-p1'))
    const yes = screen.getByTestId('ss-delete-yes')
    fireEvent.click(yes)
    fireEvent.click(yes)
    fireEvent.click(yes)
    await waitFor(() => expect(sent('slicer_my_preset_delete')).toHaveLength(1))
    expect((screen.getByTestId('ss-saved-rename-p2') as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByTestId('ss-saved-delete-p2') as HTMLButtonElement).disabled).toBe(true)
    release({ note: 'Deleted.', saved: savedList([savedRow('p2', 'PETG fast')]) })
    await waitFor(() => expect((screen.getByTestId('ss-saved-delete-p2') as HTMLButtonElement).disabled).toBe(false))
    expect(sent('slicer_my_preset_delete')).toHaveLength(1)
  })

  // MUTANT: swallow the error in `manage` -> no sentence is shown.
  it('a refusal shows the hub\'s own words and reads the list again', async () => {
    handlers.slicer_my_preset_rename = () => {
      throw new Error('You already have a preset called PETG fast for this printer. Pick another name, or change the one you have.')
    }
    render(<Harness />)
    fireEvent.click(await screen.findByTestId('ss-saved-rename-p1'))
    fireEvent.change(screen.getByTestId('ss-rename-name'), { target: { value: 'PETG fast' } })
    fireEvent.click(screen.getByTestId('ss-rename-yes'))
    const note = await screen.findByTestId('ss-saved-note')
    // MUTANT: close the rename box on a refusal -> the typed name is gone and this goes red.
    expect((screen.getByTestId('ss-rename-name') as HTMLInputElement).value).toBe('PETG fast')
    expect(note.textContent).toBe('You already have a preset called PETG fast for this printer. Pick another name, or change the one you have.')
    expect(note.getAttribute('role')).toBe('alert')
    await waitFor(() => expect(sent('slicer_my_presets').length).toBeGreaterThan(1))
  })
})
