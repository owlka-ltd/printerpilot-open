// The slice screen's OrcaSlicer version note, the 2.5 preview (its settings list and "Compare with 2.5") and colour mixing.
// The views are what Rust returns (`slicer_orca.rs`, `slice_mix.rs`); their words and figures are pinned there. This pins what
// the WINDOW does: Slice off with the hub's sentence on a mismatch, the preview offered only while the preview is on, mixing
// offered while the hub reports `can_mix` (whatever the preview says) and its reason shown when it cannot,
// choosing a mix sends only `slice_mix_change` (never a slice), the cost is shown before Slice, and the compare starts from its
// own button once.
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
import OrcaPreview from '../SliceOrca'
import type { FileRow, MixView, OrcaStatus, SliceSetup } from '../api'

const row = { path: '/Users/alex/Desktop/owl.3mf', name: 'owl.3mf' } as unknown as FileRow
const setup: SliceSetup = {
  subtitle: 'Sliced on your Mac with OrcaSlicer',
  printers: [{ id: 'u1', name: 'Snapmaker U1', kind: 'Snapmaker U1' }],
  printerId: 'u1',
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
const preview = { title: 'OrcaSlicer 2.5 preview', hint: 'See the 2.5 settings list.', version: 'OrcaSlicer 2.5.0-beta', problem: null }
const mismatch: OrcaStatus = {
  version: { blocks: true, title: 'OrcaSlicer is not the version', message: 'This Mac has OrcaSlicer 2.5.0 installed, but the list is for 2.4.2.', fix: 'Install 2.4.2.' },
  preview: null,
  mixing: { available: true, reason: null, fix: null },
  compare: null,
}
const canMix = { available: true, reason: null, fix: null }
const setBack = {
  available: false,
  reason: 'Colour mixing needs OrcaSlicer 2.5, and this hub is set back to OrcaSlicer 2.4.2. Normal slicing is not affected.',
  fix: "To mix colours again, delete the file orca_use_2_4_2 in the hub's settings folder.",
}
const mixOff: MixView = {
  predictedLocal: null, predictedGradient: null, predictedMissing: null,
  title: 'Colour mixing', badge: 'OrcaSlicer 2.5', intro: 'Print two or three loaded filaments...', unavailable: null, on: false,
  filaments: [
    { number: 1, colour: '#000000', colourText: '#000000', label: 'Head 1 · Generic PLA', material: 'PLA', chosen: false, disabled: null },
    { number: 2, colour: '#FFFFFF', colourText: '#FFFFFF', label: 'Head 2 · Generic PLA', material: 'PLA', chosen: false, disabled: null },
  ],
  shares: [], canGradient: false, gradient: null, fineLayers: false, fineNote: 'Fine layers...', wholeModel: true, objects: [],
  objectsProblem: null, problem: null, note: null, summary: null,
}
const mixOn: MixView = {
  ...mixOff,
  on: true,
  filaments: mixOff.filaments.map((f) => ({ ...f, chosen: true })),
  shares: [
    { index: 0, number: 1, colour: '#000000', label: 'Filament 1', value: 50, valueText: '50%', adjustable: true },
    { index: 1, number: 2, colour: '#FFFFFF', label: 'Filament 2', value: 50, valueText: '50%', adjustable: false },
  ],
  canGradient: true,
  predictedLocal: '#BCBCBC',
  summary: 'Mixing filament 1 50%, filament 2 50%, on the whole model.',
}
let mixNow: MixView = mixOff

beforeEach(() => {
  calls.length = 0
  mixNow = mixOff
  handlers = {
    slicing_setup: () => setup,
    slicer_my_presets: () => ({ presets: [], problem: null, noneText: null, words: {} }),
    slice_plate_view: () => null,
    slice_ask_words: () => null,
    slicer_orca_status: () => ({ version: null, preview, mixing: canMix }),
    slice_mix_open: () => mixNow,
    slice_mix_change: (a) => {
      // Rust works the colour out again on every change; here a share of 70 for black gives a darker grey.
      mixNow = a.change.op === 'on' ? mixOn : a.change.op === 'off' ? mixOff : a.change.op === 'share' ? { ...mixOn, predictedLocal: '#8B8B8B' } : mixNow
      return mixNow
    },
    slice_mix_check: () => ({
      predicted: '#BCBCBC', predictedNote: null, assumption: 'Averaged in linear light.',
      estimate: 'About 18 extra tool changes, roughly 8 more minutes.', estimateNotes: [], problem: null,
    }),
    slicing_start: () => ({ jobId: 'j1', view: { kind: 'running', title: 'Slicing', elapsed: '0s', progress: null, message: null, baselineNote: null, closingNote: '' }, sentPlate: 0 }),
    slicer_preview_list: (a) => ({
      title: 'OrcaSlicer 2.5 settings (preview)', message: 'This is the settings list for the OrcaSlicer 2.5.0-beta preview.', note: null,
      counts: '3 settings: 1 new, 1 changed, 1 removed', version: null, shown: null, empty: null,
      rows: a.filter === 'new'
        ? [{ key: 'mixed_filament_height', label: 'Mixed filament height', kind: 'new', badge: 'New in 2.5', category: null }]
        : [
            { key: 'mixed_filament_height', label: 'Mixed filament height', kind: 'new', badge: 'New in 2.5', category: null },
            { key: 'bridge_speed', label: 'Bridge speed', kind: 'changed', badge: 'Changed', category: null },
          ],
    }),
    slicer_compare_start: () => ({
      compareId: 'c1',
      view: { state: 'done', title: 'OrcaSlicer 2.4 and 2.5, side by side', message: null, normalTitle: 'OrcaSlicer 2.4.2', previewTitle: 'OrcaSlicer 2.5.0-beta',
        rows: [{ id: 'print_time_s', label: 'Print time', normal: '1h 0m', preview: '1h 4m', change: '+4m (+7%)', same: false }],
        sentences: ['2.5 takes 4 minutes longer.'], settings: [], settingsCount: null, note: null },
    }),
  }
})
afterEach(cleanup)
const sent = (cmd: string) => calls.filter((c) => c.cmd === cmd)
const last = (cmd: string) => sent(cmd)[sent(cmd).length - 1]

describe('the OrcaSlicer version note', () => {
  // MUTATION: drop `heldBack` from the Slice button's `disabled` -> Slice stays on against a refusing hub -> red.
  it('turns Slice off on a mismatch, with the hubs own sentence and fix, and nothing is offered from the preview', async () => {
    handlers.slicer_orca_status = () => mismatch
    render(<Slice row={row} />)
    const note = await screen.findByTestId('slice-orca-version')
    expect(note.textContent).toContain('This Mac has OrcaSlicer 2.5.0 installed')
    expect(screen.getByTestId('slice-orca-version-fix').textContent).toBe('Install 2.4.2.')
    expect((screen.getByTestId('slice-button') as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByTestId('slice-held-reason')).toBeTruthy()
    expect(screen.queryByTestId('slice-orca-preview-row')).toBeNull()
    expect(screen.queryByTestId('slice-mix-row')).toBeNull()
    expect(sent('slice_mix_open')).toHaveLength(0)
  })

  // MUTATION: render the banner for `version: null` -> red.
  it('says nothing when OrcaSlicer matches, and Slice is on', async () => {
    handlers.slicer_orca_status = () => ({ version: null, preview: null, mixing: null })
    render(<Slice row={row} />)
    await screen.findByTestId('slice-setup')
    await waitFor(() => expect(sent('slicer_orca_status')).toHaveLength(1))
    expect(sent('slicer_orca_status')[0].args).toEqual({ printerId: 'u1' })
    expect(screen.queryByTestId('slice-orca-version')).toBeNull()
    expect((screen.getByTestId('slice-button') as HTMLButtonElement).disabled).toBe(false)
  })
})

describe('colour mixing on the slice screen', () => {
  // MUTATION: have a mix change call `slicing_start` (or anything but slice_mix_change), or drop the row's estimate -> red.
  // MUTATION: gate the row on `orca.preview` again (the regression) -> no row with the preview off -> red.
  it('is offered on a hub that can mix with the preview OFF; choosing sends only slice_mix_change; the cost shows before Slice', async () => {
    handlers.slicer_orca_status = () => ({ version: null, preview: null, mixing: canMix })
    render(<Slice row={row} />)
    fireEvent.click(await screen.findByTestId('slice-mix-row'))
    fireEvent.click(await screen.findByTestId('slice-mix-toggle'))
    await screen.findByTestId('slice-mix-share-0')
    fireEvent.change(screen.getByLabelText('Filament 1 share'), { target: { value: '70' } })
    await waitFor(() => expect(sent('slice_mix_change').map((c) => c.args.change.op)).toEqual(['on', 'share']))
    expect(sent('slice_mix_change')[1].args.change).toEqual({ op: 'share', index: 0, value: 70 })
    expect((await screen.findByTestId('slice-mix-estimate')).textContent).toBe('About 18 extra tool changes, roughly 8 more minutes.')
    // The big swatch is Rust's colour for the ratio NOW: it moved with the slider, before any hub answer.
    await waitFor(() => expect(screen.getByTestId('slice-mix-swatch').getAttribute('aria-label')).toBe('Predicted colour #8B8B8B'))
    expect(sent('slice_mix_check')[0].args).toEqual({ modelPath: row.path, printerId: 'u1', machine: 'M' })
    fireEvent.click(screen.getByTestId('slice-mix-done'))
    expect((await screen.findByTestId('slice-mix-row-estimate')).textContent).toContain('18 extra tool changes')
    expect(sent('slicing_start')).toHaveLength(0)
    // The Slice click is still the one slice; Rust adds the mix to it.
    fireEvent.click(screen.getByTestId('slice-button'))
    await waitFor(() => expect(sent('slicing_start')).toHaveLength(1))
  })

  // MUTATION: drop the `canMix` guard -> the mixing read happens on a hub that does not say it can mix -> red.
  it('is absent, and nothing is read for it, from a hub that does not say whether it can mix', async () => {
    handlers.slicer_orca_status = () => ({ version: null, preview: null, mixing: null })
    render(<Slice row={row} />)
    await screen.findByTestId('slice-setup')
    await waitFor(() => expect(sent('slicer_orca_status')).toHaveLength(1))
    expect(screen.queryByTestId('slice-mix-row')).toBeNull()
    expect(screen.queryByTestId('slice-mix-unavailable')).toBeNull()
    expect(sent('slice_mix_open')).toHaveLength(0)
  })

  // MUTATION: drop `<MixUnavailableRow>` -> a hub set back to 2.4.2 hides mixing in silence -> red.
  it('on a hub set back to OrcaSlicer 2.4.2, says why in the hubs words instead of hiding, and reads nothing', async () => {
    handlers.slicer_orca_status = () => ({ version: null, preview: null, mixing: setBack })
    render(<Slice row={row} />)
    expect((await screen.findByTestId('slice-mix-unavailable-reason')).textContent).toBe(setBack.reason)
    expect(screen.getByTestId('slice-mix-unavailable-fix').textContent).toBe(setBack.fix)
    expect(screen.queryByTestId('slice-mix-row')).toBeNull()
    expect(sent('slice_mix_open')).toHaveLength(0)
    expect((screen.getByTestId('slice-button') as HTMLButtonElement).disabled).toBe(false)
  })

  // MUTATION: drop the mix problem from `heldBack` -> Slice on with a mix that cannot be sent -> red.
  it('keeps Slice off while the mix cannot be sent, and says why', async () => {
    mixNow = { ...mixOn, problem: 'Choose two or three filaments to mix.' }
    render(<Slice row={row} />)
    expect((await screen.findByTestId('slice-held-reason')).textContent).toBe('Choose two or three filaments to mix.')
    expect((screen.getByTestId('slice-button') as HTMLButtonElement).disabled).toBe(true)
  })

  // MUTATION: drop `<MixReportCard>` from the finished slice -> red.
  it('shows what mixing really added after the slice', async () => {
    handlers.slicing_start = () => ({
      jobId: 'j2', sentPlate: 0,
      view: { kind: 'done', title: 'Sliced for Snapmaker U1', tiles: [], warnings: [], canQueue: false, noGcode: 'none', planExpected: false, plateCount: 1,
        mix: { title: 'Colour mixing', swatches: [{ colour: '#BCBCBC', label: 'Filaments 1 + 2 at 50:50' }], lines: ['Against the same slice without mixing: 12 more tool changes and 6m more time.'] } },
    })
    render(<Slice row={row} />)
    await screen.findByTestId('slice-setup')
    fireEvent.click(screen.getByTestId('slice-button'))
    const r = await screen.findByTestId('slice-mix-report')
    expect(r.textContent).toContain('12 more tool changes')
  })
})

describe('the 2.5 preview screen', () => {
  // MUTATION: drop the preview message, send the compare on load, or let a second click start a second compare -> red.
  it('is labelled a preview, filters by asking Rust, and compares only from its button, once', async () => {
    render(<OrcaPreview modelPath={row.path} plate={null} target={{ printerId: 'u1', machine: 'M', process: 'P', filament: 'F' }} problem={null} onClose={() => {}} />)
    expect((await screen.findByTestId('orca-preview-message')).textContent).toContain('preview')
    expect(screen.getByTestId('orca-row-bridge_speed').textContent).toContain('Changed')
    fireEvent.click(screen.getByTestId('orca-filter-new'))
    await waitFor(() => expect(screen.queryByTestId('orca-row-bridge_speed')).toBeNull())
    expect(last('slicer_preview_list').args).toEqual({ query: '', filter: 'new' })
    expect(sent('slicer_compare_start')).toHaveLength(0)
    fireEvent.click(screen.getByTestId('orca-compare-button'))
    expect((await screen.findByTestId('orca-compare-print_time_s')).textContent).toContain('+4m (+7%)')
    expect(screen.getByTestId('orca-compare-sentences').textContent).toBe('2.5 takes 4 minutes longer.')
    expect(sent('slicer_compare_start')).toHaveLength(1)
    expect(sent('slicer_compare_start')[0].args).toEqual({ modelPath: row.path, printerId: 'u1', machine: 'M', process: 'P', filament: 'F', plate: null })
  })

  // MUTATION: ignore `problem` -> the compare button stays on against a preview app of another version -> red.
  it('turns Compare off when the preview app is not the version of its list', async () => {
    render(
      <OrcaPreview modelPath={row.path} plate={null} target={{ printerId: 'u1', machine: 'M', process: 'P', filament: 'F' }}
        problem={{ blocks: true, title: 't', message: 'The preview app is 2.5.0-alpha.', fix: null }} onClose={() => {}} />,
    )
    await screen.findByTestId('orca-preview-message')
    expect((screen.getByTestId('orca-compare-button') as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByText('The preview app is 2.5.0-alpha.')).toBeTruthy()
  })
})

describe('Compare settings on the slice screen (hub can_compare, not the retired preview)', () => {
  const offer = {
    title: 'Compare with OrcaSlicer 2.4.2',
    hint: 'Slices this file on OrcaSlicer 2.5.1 and on OrcaSlicer 2.4.2, then lists the settings and figures that came out different. Nothing is sent to a printer.',
    enabled: true, reason: null, fix: null, note: null,
  }
  const h3cReason = 'Compare slices a file on two versions of OrcaSlicer, and this printer is sliced only by Bambu Studio, so there is no second slicer to compare with.'
  const done = {
    compareId: 'c9',
    view: {
      state: 'done', title: 'OrcaSlicer 2.5.1 and 2.4.2, side by side', message: null, normalTitle: 'OrcaSlicer 2.5.1', previewTitle: 'OrcaSlicer 2.4.2',
      rows: [{ id: 'print_time_s', label: 'Print time', normal: '1h 0m', preview: '1h 4m', change: '+4m (+7%)', same: false }],
      sentences: ['2.4.2 takes 4 minutes longer.'],
      settings: [{ label: 'Wall loops', normal: '3', preview: '2' }], settingsCount: '1 setting differs; 0 exist only in the second version; 0 only in the first.', note: null,
    },
  }

  // MUTATION: drop `orca.compare &&` or gate the row on `orca.preview` -> no row with the preview off -> red.
  it('shows the row from can_compare with the preview off; one click starts exactly one compare and shows the versions', async () => {
    handlers.slicer_orca_status = () => ({ version: null, preview: null, mixing: canMix, compare: offer })
    handlers.slicer_compare_start = () => done
    render(<Slice row={row} />)
    const btn = (await screen.findByTestId('slice-compare-row')) as HTMLButtonElement
    expect(btn.textContent).toContain('Compare with OrcaSlicer 2.4.2')
    expect(btn.disabled).toBe(false)
    expect(sent('slicer_compare_start')).toHaveLength(0)
    fireEvent.click(btn)
    fireEvent.click(btn)
    const card = await screen.findByTestId('orca-compare')
    expect(card.textContent).toContain('OrcaSlicer 2.5.1 and 2.4.2, side by side')
    expect(card.textContent).toContain('OrcaSlicer 2.5.1')
    expect(card.textContent).toContain('OrcaSlicer 2.4.2')
    expect(screen.getByTestId('orca-compare-print_time_s').textContent).toContain('+4m (+7%)')
    expect(screen.getByTestId('orca-compare-sentences').textContent).toBe('2.4.2 takes 4 minutes longer.')
    expect(screen.getByTestId('orca-compare-settings').textContent).toContain('Wall loops: 3 → 2')
    expect(sent('slicer_compare_start')).toHaveLength(1)
    expect(sent('slicer_compare_start')[0].args).toEqual({ modelPath: row.path, printerId: 'u1', machine: 'M', process: 'P', filament: 'F', plate: null })
    expect(sent('slicing_start')).toHaveLength(0)
  })

  // MUTATION: let a click while running start another -> two starts -> red.
  it('a click while a comparison is running does nothing, and polling follows it to the end', async () => {
    handlers.slicer_orca_status = () => ({ version: null, preview: null, mixing: null, compare: offer })
    handlers.slicer_compare_start = () => ({ compareId: 'c9', view: { ...done.view, state: 'running', title: 'Slicing with both versions', rows: [], sentences: [], settings: [], settingsCount: null } })
    handlers.slicer_compare_view = () => done.view
    render(<Slice row={row} />)
    fireEvent.click(await screen.findByTestId('slice-compare-row'))
    await screen.findByText('Slicing with both versions')
    expect((screen.getByTestId('slice-compare-row') as HTMLButtonElement).disabled).toBe(true)
    fireEvent.click(screen.getByTestId('slice-compare-row'))
    await screen.findByTestId('orca-compare-print_time_s', undefined, { timeout: 5000 })
    expect(sent('slicer_compare_start')).toHaveLength(1)
    expect(sent('slicer_compare_view')[0].args).toEqual({ compareId: 'c9' })
  })

  // MUTATION: drop the note from the row, or the profiles note from the card -> red.
  it('says before the click that 2.4.2 borrows the presets, and the card repeats it', async () => {
    const note = 'OrcaSlicer 2.4.2 has no presets for this printer, so it slices with the OrcaSlicer 2.5.1 presets. The comparison shows what the slicer itself changes.'
    handlers.slicer_orca_status = () => ({ version: null, preview: null, mixing: null, compare: { ...offer, note } })
    handlers.slicer_compare_start = () => ({ ...done, view: { ...done.view, note: 'Both slices used the OrcaSlicer 2.5.1 presets.' } })
    render(<Slice row={row} />)
    expect((await screen.findByTestId('slice-compare-note')).textContent).toBe(note)
    expect(sent('slicer_compare_start')).toHaveLength(0)
    fireEvent.click(screen.getByTestId('slice-compare-row'))
    expect((await screen.findByTestId('orca-compare')).textContent).toContain('Both slices used the OrcaSlicer 2.5.1 presets.')
  })

  // MUTATION: ignore `enabled` -> the H3C row is clickable and starts a compare the hub refuses -> red.
  it('on a printer only Bambu Studio slices, is disabled and shows the hubs reason', async () => {
    handlers.slicer_orca_status = () => ({ version: null, preview: null, mixing: null, compare: { ...offer, title: 'Compare settings', enabled: false, reason: h3cReason } })
    render(<Slice row={row} />)
    const btn = (await screen.findByTestId('slice-compare-row')) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    expect(screen.getByTestId('slice-compare-reason').textContent).toBe(h3cReason)
    fireEvent.click(btn)
    expect(sent('slicer_compare_start')).toHaveLength(0)
  })

  // MUTATION: drop the compare guard from an older hub's status -> a row appears that cannot work -> red.
  it('is absent from a hub that does not send can_compare', async () => {
    handlers.slicer_orca_status = () => ({ version: null, preview: null, mixing: canMix, compare: null })
    render(<Slice row={row} />)
    await screen.findByTestId('slice-mix-row')
    expect(screen.queryByTestId('slice-compare-row')).toBeNull()
  })

  // MUTATION: drop `mixChosen` -> compare enabled with a mix chosen, which the hub refuses -> red.
  it('is off while a mix is chosen, and says a comparison cannot include a mixed colour', async () => {
    mixNow = mixOn
    handlers.slicer_orca_status = () => ({ version: null, preview: null, mixing: canMix, compare: offer })
    render(<Slice row={row} />)
    expect((await screen.findByTestId('slice-compare-reason')).textContent).toContain('cannot include a mixed colour')
    expect((screen.getByTestId('slice-compare-row') as HTMLButtonElement).disabled).toBe(true)
  })
})

describe('the mixing sheet, drawn', () => {
  // MUTATION: draw a grey (or any) swatch when Rust has no colour, or render the switches as bare checkboxes -> red.
  it('shows no made-up colour when one is unknown, and the gradient is a labelled switch', async () => {
    const { default: SliceMix } = await import('../SliceMix')
    const v = { ...mixOn, predictedLocal: null, predictedMissing: 'The printer did not report the colour of every filament in this mix, so no colour can be predicted.' }
    render(<SliceMix modelPath="/m" plate={null} view={v} check={null} onView={() => {}} onClose={() => {}} />)
    expect(screen.queryByTestId('slice-mix-swatch')).toBeNull()
    expect(screen.getByText(/did not report the colour/)).toBeTruthy()
    const sw = screen.getByTestId('slice-mix-gradient')
    expect(sw.getAttribute('role')).toBe('switch')
    expect(screen.getByLabelText('Gradient')).toBe(sw)
  })
})

describe('colour mixing on the Bambu Lab H3C (Bambu Studio mixes there)', () => {
  const h3cSetup: SliceSetup = { ...setup, printers: [{ id: 'h3c', name: 'Bambu Lab H3C', kind: 'Bambu Lab H3C' }], printerId: 'h3c', trayMapped: true }
  const trays = {
    trays: [1, 2, 3, 4, 5].map((slot) => ({ slot, label: `AMS 1, slot ${slot}`, colourHex: '#FFFFFF', material: 'PLA Basic', type: 'PLA', tool: 0, remainingPct: 80, addressable: true })),
    problem: null,
  }
  const bambuYes = { available: true, reason: null, fix: null, engine: 'bambu_studio' }
  const bambuNo = {
    available: false,
    reason: 'Colour mixing on this printer needs Bambu Studio. Bambu Studio is not installed at /Applications/BambuStudio.app.',
    fix: 'Install Bambu Studio 02.09 or newer on the computer PrinterPilot runs on.',
    engine: 'bambu_studio',
  }

  // MUTATION: ask `slicer_orca_status` without the printer, or drop `trayMapped` from `slice_mix_open` -> red.
  // MUTATION: keep the OrcaSlicer version gate for a Bambu Studio printer -> the H3C loses mixing on an Orca mismatch -> red.
  it('asks whether THIS printer can mix, opens the mix from its trays, and is not held up by the OrcaSlicer version', async () => {
    handlers.slicing_setup = () => h3cSetup
    handlers.printer_trays = () => trays
    handlers.slicer_orca_status = (a) => (a.printerId === 'h3c' ? { ...mismatch, mixing: bambuYes } : { version: null, preview: null, mixing: canMix })
    render(<Slice row={row} />)
    await screen.findByTestId('slice-mix-row')
    expect(sent('slicer_orca_status').some((c) => c.args.printerId === 'h3c')).toBe(true)
    await waitFor(() => expect(last('slice_mix_open').args).toEqual({ modelPath: row.path, printerId: 'h3c', trayMapped: true }))
  })

  // MUTATION: hide the row instead of showing the hub's reason -> red.
  it('with Bambu Studio missing, shows the hubs reason and fix on a disabled row and reads nothing for it', async () => {
    handlers.slicing_setup = () => h3cSetup
    handlers.printer_trays = () => trays
    handlers.slicer_orca_status = () => ({ version: null, preview: null, mixing: bambuNo })
    render(<Slice row={row} />)
    expect((await screen.findByTestId('slice-mix-unavailable-reason')).textContent).toBe(bambuNo.reason)
    expect(screen.getByTestId('slice-mix-unavailable-fix').textContent).toBe(bambuNo.fix)
    expect(screen.queryByTestId('slice-mix-row')).toBeNull()
    expect(sent('slice_mix_open')).toHaveLength(0)
  })

  // MUTATION: draw "Chosen objects" for a loose model on the H3C, or drop the recipe basis -> red.
  it('offers only the whole model for a loose model, and shows where Bambus recipes come from', async () => {
    const { default: SliceMix } = await import('../SliceMix')
    handlers.slice_mix_match = () => ({
      target: '#8E7CC3', assumption: null, empty: null, measured: true, note: 'Bambu measured these with fine layers on.',
      basis: "These are Bambu's own measured colour recipes for CMYKW PLA.",
      suggestions: [{ components: [1, 2], ratio: [40, 60], predicted: '#7F5FA0', swatches: ['#00AEEF', '#EC008C'], recipe: 'AMS 1, slot 1 40% + AMS 1, slot 2 60%', closeness: null, sentence: 'Bambu measured this mix as #7F5FA0.' }],
    })
    const v = { ...mixOn, badge: 'Bambu Studio', wholeModelOnly: true }
    render(<SliceMix modelPath="/bust.stl" plate={null} view={v} check={null} onView={() => {}} onClose={() => {}} />)
    expect(screen.queryByTestId('slice-mix-chosen')).toBeNull()
    expect(screen.getByTestId('slice-mix-whole-only').textContent).toContain('colours all of it')
    fireEvent.click(screen.getByTestId('slice-mix-match'))
    expect((await screen.findByTestId('slice-mix-basis')).textContent).toBe("These are Bambu's own measured colour recipes for CMYKW PLA.")
    expect(screen.getByTestId('slice-mix-suggestion-0').textContent).toContain('AMS 1, slot 1 40%')
  })
})
