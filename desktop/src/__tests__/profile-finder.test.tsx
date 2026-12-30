// "Find a filament profile" (the hub's finder, `profile_finder.rs`). This pins what the WINDOW sends: a search only from the
// button or Enter, Import once from the row's own button and never where the hub said it cannot be imported, what the import
// changed shown whole, and My presets read again afterwards. And the entry is absent on a hub without the finder.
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

import ProfileFinder from '../ProfileFinder'
import Slice from '../Slice'
import type { FileRow, ProfileHit, SliceSetup } from '../api'

const hit = (profile: string, canImport: boolean): ProfileHit => ({
  name: profile.split(' @')[0], subtitle: 'Polymaker · PLA', profile, vendor: 'OrcaFilamentLibrary', nozzle: 'Nozzle 210 °C', bed: ['Bed, Textured PEI Plate: 55 °C'],
  materialFacts: 'Density 1.31 g/cm³', fit: canImport ? 'Fits this printer as it is.' : 'Made for other printers: importing adapts it to this one.', fits: canImport,
  canImport, notes: canImport ? [] : ['The slicer has no PLA profile for this printer.'], also: null,
})
beforeEach(() => {
  calls.length = 0
  handlers = {
    filament_profiles_search: () => ({ title: 'Find a filament profile', found: '2 found', note: null, empty: null,
      results: [hit('Polymaker PolyTerra PLA @System', true), hit('Odd PLA @BBL A1', false)] }),
    filament_profile_import: () => ({ title: 'Added to My presets', name: 'Polymaker PolyTerra PLA', basedOn: null, copied: ['Nozzle temperature: 210'],
      adapted: ['Cool plate temperature: 50 (was 35)'], kept: ['Pressure advance: 0.04 (tuned to this printer)'], notes: ['Raised to 50 C.'], whereText: 'It is in My presets for Snapmaker U1.' }),
  }
})
afterEach(cleanup)
const sent = (cmd: string) => calls.filter((c) => c.cmd === cmd)

describe('find a filament profile', () => {
  // MUTATION: search on every keystroke, offer Import where canImport is false, or drop `adapted` from the result -> red.
  it('searches on the button only, imports once from the row, and shows what changed', async () => {
    let reloaded = 0
    render(<ProfileFinder printerId="u1" printerName="Snapmaker U1" onImported={() => reloaded++} onClose={() => {}} />)
    fireEvent.change(screen.getByTestId('profile-finder-query'), { target: { value: 'polyterra' } })
    expect(sent('filament_profiles_search')).toHaveLength(0)
    fireEvent.click(screen.getByTestId('profile-finder-search'))
    await screen.findByTestId('profile-hit-Polymaker PolyTerra PLA @System')
    expect(sent('filament_profiles_search')[0].args).toEqual({ query: 'polyterra', printerId: 'u1' })
    expect(screen.queryByTestId('profile-import-Odd PLA @BBL A1')).toBeNull()
    expect(screen.getByText('The slicer has no PLA profile for this printer.')).toBeTruthy()
    fireEvent.click(screen.getByTestId('profile-import-Polymaker PolyTerra PLA @System'))
    const done = await screen.findByTestId('profile-imported-Polymaker PolyTerra PLA @System')
    expect(done.textContent).toContain('Cool plate temperature: 50 (was 35)')
    expect(done.textContent).toContain('Pressure advance: 0.04')
    expect(sent('filament_profile_import')).toHaveLength(1)
    expect(sent('filament_profile_import')[0].args).toEqual({ printerId: 'u1', printerName: 'Snapmaker U1', profile: 'Polymaker PolyTerra PLA @System', vendor: 'OrcaFilamentLibrary' })
    expect(reloaded).toBe(1)
  })

  // MUTATION: show the entry whatever `filament_profiles_available` says -> red.
  it('is offered on the slice screen only when the hub has the finder', async () => {
    const setup: SliceSetup = {
      subtitle: 's', printers: [{ id: 'u1', name: 'Snapmaker U1', kind: '' }], printerId: 'u1', blocked: null, noProfiles: null, presetsProblem: null,
      presets: [
        { id: 'machine', title: 'M', chosen: 'M', countText: '', options: [{ name: 'M', caution: null, unverified: null }] },
        { id: 'process', title: 'P', chosen: 'P', countText: '', options: [{ name: 'P', caution: null, unverified: null }] },
        { id: 'filament', title: 'F', chosen: 'F', countText: '', options: [{ name: 'F', caution: null, unverified: null }] },
      ],
      cannotSlice: null,
    }
    const row = { path: '/x.3mf', name: 'x.3mf' } as unknown as FileRow
    for (const available of [false, true]) {
      calls.length = 0
      handlers = { slicing_setup: () => setup, slicer_my_presets: () => ({ presets: [], problem: null, noneText: null, words: {} }), filament_profiles_available: () => available }
      render(<Slice row={row} />)
      await screen.findByTestId('slice-setup')
      await waitFor(() => expect(sent('filament_profiles_available')).toHaveLength(1))
      await new Promise((r) => setTimeout(r, 0))
      expect(screen.queryByTestId('slice-find-profile') !== null).toBe(available)
      cleanup()
    }
  })
})
