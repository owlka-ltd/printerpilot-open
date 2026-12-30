// The Slice screen's "My saved presets" chooser after "All settings" renamed or deleted some (slice 15b). The hub's list is
// the truth: closing the settings reads it again, and the preset in use follows it (new name if renamed, none if deleted).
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
import type { FileRow, SliceSetup } from '../api'

const row = { path: '/Users/alex/Desktop/benchy.3mf', name: 'benchy.3mf' } as unknown as FileRow
const setup: SliceSetup = {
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
const words = { renameButton: 'Rename', deleteButton: 'Delete', renameTitle: 'Rename preset', nameLabel: 'Name', renameYes: 'Rename', renameNo: 'Cancel' }
const rowOf = (id: string, name: string) => ({
  id, name, note: null, summary: '1 setting changed',
  deleteConfirm: { title: `Delete “${name}”?`, body: 'It is removed from your Mac.', yes: 'Delete preset', no: 'Keep it' },
})

/** The hub's list, as the hub keeps it. */
let hub: { id: string; name: string }[] = []
const listView = () => ({ presets: hub.map((p) => rowOf(p.id, p.name)), problem: null, noneText: 'None yet.', words })
const settingsView = {
  title: 'All settings', summary: 'x', banners: [], changedCount: 1, changedText: '1 changed from the preset.', filtering: false,
  matchText: null, highlights: [], sections: [], empty: null, truncated: null, edits: {}, dropped: null,
}

beforeEach(() => {
  calls.length = 0
  hub = [{ id: 'p1', name: 'Strong walls' }, { id: 'p2', name: 'PETG fast' }, { id: 'p3', name: 'Keeper' }]
  handlers = {
    slicing_setup: () => setup,
    slicer_my_presets: () => listView(),
    slice_plate_view: () => null,
    slice_ask_words: () => null,
    slicer_my_preset_use: (a) => ({
      id: a.presetId, name: hub.find((p) => p.id === a.presetId)!.name, picks: { machine: 'M', process: 'P', filament: 'F', changed: null }, edits: {}, notes: [],
    }),
    slicer_settings_view: () => settingsView,
    slicer_my_preset_rename: (a) => {
      hub = hub.map((p) => (p.id === a.presetId ? { ...p, name: a.name } : p))
      return { note: 'Renamed.', saved: listView() }
    },
    slicer_my_preset_delete: (a) => {
      hub = hub.filter((p) => p.id !== a.presetId)
      return { note: 'Deleted.', saved: listView() }
    },
  }
})
afterEach(cleanup)

const chooser = () => screen.getByTestId('slice-saved') as HTMLSelectElement
const optionNames = () => Array.from(chooser().options).map((o) => o.textContent)

async function openSettingsWithP1InUse() {
  render(<Slice row={row} />)
  await screen.findByTestId('slice-setup')
  await waitFor(() => expect(optionNames()).toHaveLength(4))
  fireEvent.change(chooser(), { target: { value: 'p1' } })
  await waitFor(() => expect(chooser().value).toBe('p1'))
  fireEvent.click(await screen.findByTestId('slice-all-settings'))
  await screen.findByTestId('ss-saved-p1')
}

describe('the saved-presets chooser after All settings changed the hub\'s list', () => {
  // MUTANT: drop `loadSaved` from Slice's onClose -> the chooser still lists the deleted preset and the old name.
  it('shows exactly the hub\'s list, and the preset in use under its new name', async () => {
    await openSettingsWithP1InUse()
    fireEvent.click(screen.getByTestId('ss-saved-rename-p1'))
    fireEvent.change(screen.getByTestId('ss-rename-name'), { target: { value: 'Tougher walls' } })
    fireEvent.click(screen.getByTestId('ss-rename-yes'))
    await waitFor(() => expect(screen.getByTestId('ss-saved-p1').textContent).toContain('Tougher walls'))
    fireEvent.click(screen.getByTestId('ss-saved-delete-p2'))
    fireEvent.click(screen.getByText('Delete preset'))
    await waitFor(() => expect(screen.queryByTestId('ss-saved-p2')).toBeNull())
    fireEvent.click(screen.getByTestId('ss-done'))

    await screen.findByTestId('slice-setup')
    await waitFor(() => expect(optionNames()).toEqual(['Choose one…', 'Tougher walls · 1 setting changed', 'Keeper · 1 setting changed']))
    expect(chooser().value).toBe('p1')
    // The preset in use is the renamed one: Save offers to update it under its new name.
    fireEvent.click(screen.getByTestId('slice-all-settings'))
    expect((await screen.findByTestId('ss-save-update')).textContent).toBe('Update \u201CTougher walls\u201D')
  })

  // MUTANT: remove the effect that checks `active` against the list -> the chooser's value stays 'p1', a preset that is gone.
  it('no preset is in use once the one in use was deleted', async () => {
    await openSettingsWithP1InUse()
    fireEvent.click(screen.getByTestId('ss-saved-delete-p1'))
    fireEvent.click(screen.getByText('Delete preset'))
    await waitFor(() => expect(screen.queryByTestId('ss-saved-p1')).toBeNull())
    fireEvent.click(screen.getByTestId('ss-done'))

    await screen.findByTestId('slice-setup')
    await waitFor(() => expect(optionNames()).toEqual(['Choose one…', 'PETG fast · 1 setting changed', 'Keeper · 1 setting changed']))
    expect(chooser().value).toBe('')
    // Nothing is in use, so Save cannot offer to update a preset that is gone.
    fireEvent.click(screen.getByTestId('slice-all-settings'))
    await screen.findByTestId('ss-save-new')
    expect(screen.queryByTestId('ss-save-update')).toBeNull()
  })
})
