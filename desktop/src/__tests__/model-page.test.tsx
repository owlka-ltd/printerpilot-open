// THE ONE MODEL PAGE (redesign, mockups mac-07/08/09/16). Pins: one button whose states follow the phone's; NO Slice before
// the printer and the colours it REPORTS as loaded are confirmed; the confirmation is cleared when the printer or its
// loaded colours change; a slice goes out ONCE however fast the button is pressed; the colours follow the report, in
// several colours, never the file's own order. Every hub answer is a fixture; nothing reaches a hub or a printer.
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { LoadedReport, ModelInspected, SliceRunView } from '../api'

const calls: { cmd: string; args: any }[] = []
let loadedNow: LoadedReport
let kept: any = null
let sliceAnswer: SliceRunView
let pollAnswer: SliceRunView
let inLibrary = true

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any) => {
    calls.push({ cmd, args })
    switch (cmd) {
      case 'model_page_get':
        return kept
      case 'model_page_put':
        return true
      case 'model_page_inspect':
        if (inspectGate) await inspectGate
        return inspectedNow
      case 'model_page_loaded':
        return loadedNow
      case 'printers':
        return [{ id: 'u1', name: 'Snapmaker U1', state_label: 'Ready', photo_key: 'snapmaker-u1', group: 'ready' }, { id: 'max', name: 'Sovol SV08 Max', state_label: 'Printing', photo_key: null, group: 'onTrack' }]
      case 'make_fits':
        return null
      case 'slicing_setup':
        return {
          presets: [
            { id: 'machine', chosen: 'M', options: [{ name: 'M' }] },
            { id: 'process', chosen: 'P', options: ['0.20 Standard @Snapmaker U1 (0.4 nozzle)', '0.16 Optimal @Snapmaker U1 (0.4 nozzle)', '0.28 Draft @Snapmaker U1 (0.4 nozzle)'].map((name) => ({ name })) },
            { id: 'filament', chosen: 'Snapmaker PLA', options: ['Snapmaker PLA', 'Snapmaker PETG', 'Generic PLA Silk'].map((name) => ({ name })) },
          ],
        }
      case 'slicer_settings_view':
        return { title: 'Settings', summary: '', banners: [], changedCount: 0, changedText: '', filtering: !!(args as any)?.query?.text || ['simple', 'advanced', 'expert'].includes((args as any)?.query?.level), matchText: null, highlights: [{ key: 'wall_loops', label: 'Walls', value: '3', changed: false, was: null }], sections: [], empty: null, truncated: null, edits: args.edits, dropped: null }
      case 'model_page_slice':
        // Answer slowly, so a second click lands while the first is still being sent.
        await new Promise((r) => setTimeout(r, 30))
        return sliceAnswer
      case 'model_page_poll':
        return pollAnswer
      case 'model_page_cancel':
        return { run: args.run, stage: 'cancelled', line: 'Slicing stopped. Nothing was sent to the printer.', elapsed: '', failure: null, failedSetting: null, preview: null }
      case 'modelwork_library':
        return { countText: '', models: inLibrary ? [{ id: 'm1', name: 'Slinky slipper v2.3mf', format: '3MF', detail: '', problem: null, path: '/lib/Slinky slipper v2.3mf' }] : [], stepFiles: [], designs: [], othersNote: null, unreadableNote: null, empty: null }
      default:
        return null
    }
  },
}))

import ModelPage from '../ModelPage'
import {
  searchPresets,
  button,
  changeSettings,
  choosePrinter,
  colourRows,
  confirm,
  confirmBlocked,
  freshState,
  fromKept,
  isConfirmed,
  nothingToConfirm,
  maySlice,
  reconcile,
  setHead,
  sliceMap,
  sliced,
} from '../modelPageLogic'

const inspected: ModelInspected = {
  colours: [
    { number: 1, colour: '#D63A3A', name: 'Red' },
    { number: 2, colour: '#F4F4F1', name: 'White' },
  ],
  printers: [
    { printerId: 'u1', name: 'U1', fits: true, note: null, suggested: { '1': 1, '2': 0 }, basisSentence: null, oneColourOffered: false, machine: 'Snapmaker U1 (0.4 nozzle)', process: '0.20 Standard @Snapmaker U1 (0.4 nozzle)' },
    { printerId: 'max', name: 'SV08 Max', fits: false, note: 'This uses 2 colours and your printer has one.', suggested: {}, basisSentence: null, oneColourOffered: true, machine: null, process: null },
  ],
  fitsText: 'U1 only',
  sizeText: '38 mm wide, 112 mm tall',
  designer: null,
}

const head = (tool: number, name: string, hex: string) => ({ tool, label: `Head ${tool + 1}`, colour: hex, colourName: name, material: 'PLA', text: `Head ${tool + 1} · ${name} PLA` })
function u1(fingerprint = 'A', heads = [head(0, 'White', '#F4F4F1'), head(1, 'Red', '#D63A3A'), head(2, 'Green', '#2E9E4E'), head(3, 'Black', '#111111')]): LoadedReport {
  return { printerId: 'u1', printerName: 'Snapmaker U1', shortName: 'U1', heads, sentence: 'The U1 reports head 1 White, 2 Red, 3 Green, 4 Black.', fingerprint, stateWord: 'Ready', canStartNow: true, whyNotNow: null, cameraId: 'cam', online: true }
}

let inspectedNow: ModelInspected = inspected

const ctx = (over: Partial<Parameters<typeof button>[1]> = {}) => ({ loaded: u1(), run: null, pressing: false, slicedClock: '21:41', ...over })

let inspectGate: Promise<void> | null = null

beforeEach(() => {
  calls.length = 0
  kept = null
  inspectGate = null
  loadedNow = u1()
  inspectedNow = inspected
  sliceAnswer = { run: 7, stage: 'preparing', line: 'Preparing it for the U1…', elapsed: '0 s', failure: null, failedSetting: null, preview: null }
  pollAnswer = sliceAnswer
  inLibrary = true
})
afterEach(cleanup)

describe('the one button (logic)', () => {
  // MUTATION: offer Slice on step 1, or before the confirmation -> red.
  it('says Next on step 1, nothing before the confirmation, Slice for the printer after it, then Print', () => {
    let s = freshState()
    expect(button(s, ctx())).toMatchObject({ kind: 'next', label: 'Next: printer and colours' })
    s = { ...choosePrinter(s, 'u1', inspected.printers[0]), step: 'settings' }
    const before = button(s, ctx())
    expect(before.kind).toBe('none')
    expect(before.label).toBeNull()
    expect(before.caption).toBe('Slice appears once you have confirmed the printer and colours')
    expect(maySlice(s, ctx())).toBe(false)
    s = confirm(s, u1(), '2025-02-02T21:40:00Z')
    expect(button(s, ctx())).toMatchObject({ kind: 'slice', label: 'Slice for Snapmaker U1', caption: 'Printer and colours confirmed' })
    s = sliced(s, 'job-1', '2025-02-02T21:41:00Z')
    expect(button(s, ctx())).toMatchObject({ kind: 'print', label: 'Print', caption: 'Sliced 21:41 · changing a setting means slicing again' })
  })

  // MUTATION: drop the readingColours guard in button() -> red.
  it('offers no Slice while the file\'s colours are still being read', () => {
    const s = confirm({ ...choosePrinter(freshState(), 'u1', inspected.printers[0]), step: 'settings' }, u1(), 'x')
    expect(button(s, ctx({ readingColours: true }))).toMatchObject({ kind: 'none', caption: "Reading the file's colours…" })
    expect(maySlice(s, ctx({ readingColours: true }))).toBe(false)
    expect(maySlice(s, ctx({ readingColours: false }))).toBe(true)
  })

  // MUTATION: let a press go out while one is being sent or a run is going -> red.
  it('cannot be pressed again while a slice is being sent or is running, and offers Cancel while it runs', () => {
    const s = confirm({ ...choosePrinter(freshState(), 'u1', inspected.printers[0]), step: 'settings' }, u1(), 'x')
    expect(maySlice(s, ctx())).toBe(true)
    expect(maySlice(s, ctx({ pressing: true }))).toBe(false)
    const running = { run: 1, stage: 'slicing' as const, line: 'Slicing for the U1…', elapsed: '3 s', failure: null, failedSetting: null, preview: null }
    expect(maySlice(s, ctx({ run: running }))).toBe(false)
    expect(button(s, ctx({ run: running }))).toMatchObject({ kind: 'slicing', enabled: false, cancel: true, caption: 'Slicing for the U1…' })
    const failed = { ...running, stage: 'failed' as const, failure: 'x' }
    expect(button(s, ctx({ run: failed }))).toMatchObject({ kind: 'slice', label: 'Slice again', caption: 'Your settings and colour choices are kept' })
  })

  it('says the Mac is unreachable instead of offering Slice when it is', () => {
    const s = confirm({ ...choosePrinter(freshState(), 'u1', inspected.printers[0]), step: 'settings' }, u1(), 'x')
    expect(button(s, ctx({ offline: true }))).toMatchObject({ kind: 'none', caption: 'Your Mac is not reachable. The slice will not start.' })
  })
})

describe('the confirmation is for one printer and one report (logic)', () => {
  const confirmed = () => confirm({ ...choosePrinter(freshState(), 'u1', inspected.printers[0]), step: 'settings' }, u1('A'), 'x')

  // MUTATION: drop the fingerprint comparison in isConfirmed or reconcile -> red (the white-newts case).
  it('is cleared when the printer reports different loaded colours, with the finished slice', () => {
    const s = sliced(confirmed(), 'job-1', 'y')
    expect(isConfirmed(s, u1('A'))).toBe(true)
    const after = reconcile(s, u1('B'))
    expect(after.confirmed).toBeNull()
    expect(after.slice_job).toBeNull()
    expect(after.step).toBe('settings')
    expect(button(after, ctx({ loaded: u1('B') })).kind).toBe('none')
    expect(reconcile(s, u1('A'))).toBe(s)
  })

  it('is cleared when another printer is chosen or a colour is moved to another head', () => {
    expect(choosePrinter(confirmed(), 'max', inspected.printers[1]).confirmed).toBeNull()
    const moved = setHead(confirmed(), 1, 3)
    expect(moved.confirmed).toBeNull()
    expect(moved.told).toBe(true)
  })

  it('survives a changed setting, which only means slicing again', () => {
    const s = sliced(confirmed(), 'job-1', 'y')
    const changed = changeSettings(s, { wall_loops: ['3'] })
    expect(changed.confirmed).not.toBeNull()
    expect(changed.slice_job).toBeNull()
    expect(changed.step).toBe('settings')
  })

  it('reads a page the phone kept, and a preview with no slice behind it is the settings step', () => {
    const s = fromKept({ step: 'preview', printer_id: 'u1', confirmed: { printer_id: 'u1', colours: 'A', map: {}, at: 'x' }, map: {}, copies: 2 })
    expect(s.step).toBe('settings')
    expect(s.copies).toBe(2)
    expect(s.confirmed?.colours).toBe('A')
  })
})

describe('multi-colour matching follows what the printer reports (logic)', () => {
  // MUTATION: map rows by the file's colour order instead of the reported head -> red.
  it('draws each colour on the head the printer reports, and sends that map', () => {
    const s = choosePrinter(freshState(), 'u1', inspected.printers[0])
    const rows = colourRows(inspected, u1(), s)
    expect(rows.map((r) => `${r.name} -> ${r.head?.text}`)).toEqual(['Red -> Head 2 · Red PLA', 'White -> Head 1 · White PLA'])
    expect(sliceMap(rows, u1(), s)).toEqual({ '1': 1, '2': 0 })
    expect(confirmBlocked(rows, u1(), s)).toBeNull()
  })

  it('a reloaded printer changes what each row says, and a head the printer no longer reports must be chosen again', () => {
    const s = choosePrinter(freshState(), 'u1', inspected.printers[0])
    const swapped = u1('B', [head(0, 'Red', '#D63A3A'), head(1, 'White', '#F4F4F1')])
    const rows = colourRows(inspected, swapped, s)
    expect(rows[0].head?.text).toBe('Head 2 · White PLA')
    const two = u1('C', [head(0, 'White', '#F4F4F1')])
    const moved = setHead(s, 1, 3)
    const gone = colourRows(inspected, { ...two, heads: [head(0, 'White', '#F4F4F1'), head(1, 'Red', '#D63A3A')] }, moved)
    expect(gone[0].head).toBeNull()
    expect(confirmBlocked(gone, two, moved)).toBe('Choose a head for every colour.')
  })
})

describe('a printer that does not say what filament it holds', () => {
  const silent = (): LoadedReport => ({ ...u1('none', []), printerId: 'max', printerName: 'Sovol SV08 Max', shortName: 'SV08 Max', sentence: null })
  const one: ModelInspected = { ...inspected, colours: [{ number: 1, colour: '#F4F4F1', name: 'White' }] }
  const onMax = () => ({ ...choosePrinter(freshState(), 'max', inspected.printers[1]), step: 'settings' as const })

  // MUTATION: nothingToConfirm always false -> red; drop its colours, heads, online or unread condition -> red.
  it('slices a one-colour model without a confirm, and still asks for several colours or a printer that reports', () => {
    const s = onMax()
    expect(nothingToConfirm(one, silent(), s)).toBe(true)
    expect(button(s, ctx({ loaded: silent(), nothingToConfirm: true }))).toMatchObject({ kind: 'slice', label: 'Slice for Sovol SV08 Max', caption: 'Nothing is sliced until you press this' })
    expect(button(s, ctx({ loaded: silent(), nothingToConfirm: true, readingColours: true })).kind).toBe('none')
    expect(nothingToConfirm(inspected, silent(), s)).toBe(false)
    expect(nothingToConfirm({ ...inspected, onlyColour: 2 }, silent(), s)).toBe(true) // lists several, uses one
    expect(nothingToConfirm(one, null, s)).toBe(false)
    // Could not be read: unknown, not one colour. Offline: not "does not say".
    expect(nothingToConfirm(null, silent(), s)).toBe(false)
    expect(nothingToConfirm(one, { ...silent(), online: false }, s)).toBe(false)
    const u = { ...choosePrinter(freshState(), 'u1', inspected.printers[0]), step: 'settings' as const }
    expect(nothingToConfirm(one, u1(), u)).toBe(false)
  })

  // MUTATION: keep the confirm box on the screen -> red.
  it('says so on the page, with Slice there and no confirm', async () => {
    loadedNow = silent()
    render(<ModelPage path="/lib/Slinky slipper v2.3mf" name="Slinky slipper v2" onBack={() => {}} />)
    fireEvent.click(await screen.findByTestId('mp-button'))
    fireEvent.click(await screen.findByTestId('mp-printer-max'))
    fireEvent.click(await screen.findByTestId('mp-one-colour'))
    expect((await screen.findByTestId('mp-nothing-to-confirm')).textContent).toContain('The SV08 Max doesn’t say what filament is loaded')
    expect(screen.queryByTestId('mp-confirm')).toBeNull()
    expect((await screen.findByTestId('mp-button')).textContent).toBe('Slice for Sovol SV08 Max')
    expect(calls.some((c) => c.cmd === 'model_page_slice')).toBe(false)
  })
})

describe('a project that lists several colours and uses one (screen)', () => {
  // MUTATION: draw every row, or drop onlyColour from nothingToConfirm -> red.
  it('shows the one it uses and offers Slice', async () => {
    loadedNow = { ...u1('none', []), printerId: 'max', printerName: 'Sovol SV08 Max', shortName: 'SV08 Max', sentence: null }
    inspectedNow = { ...inspected, onlyColour: 2, material: 'PETG' }
    render(<ModelPage path="/lib/Slinky slipper v2.3mf" name="Slinky slipper v2" onBack={() => {}} />)
    fireEvent.click(await screen.findByTestId('mp-button'))
    fireEvent.click(await screen.findByTestId('mp-printer-max'))
    expect((await screen.findByTestId('mp-nothing-to-confirm')).textContent).toContain('It will be sliced for PETG. Load that before you print')
    expect(screen.queryByTestId('mp-colour-1')).toBeNull()
    expect(screen.getByTestId('mp-colour-2')).toBeTruthy()
    expect((await screen.findByTestId('mp-button')).textContent).toBe('Slice for Sovol SV08 Max')
  })
})

describe('the model page (screen)', () => {
  async function toSettings() {
    render(<ModelPage path="/lib/Slinky slipper v2.3mf" name="Slinky slipper v2" onBack={() => {}} />)
    const next = await screen.findByTestId('mp-button')
    expect(next.textContent).toBe('Next: printer and colours')
    expect(screen.getByTestId('mp-caption').textContent).toBe('Slice appears once the printer and colours are confirmed')
    fireEvent.click(next)
    fireEvent.click(await screen.findByTestId('mp-printer-u1'))
    await screen.findByTestId('mp-reported')
  }

  // MUTATION: render the Slice button before the confirmation -> red.
  it('shows the printer and its reported colours and has no Slice until they are confirmed', async () => {
    await toSettings()
    expect(screen.queryByTestId('mp-button')).toBeNull()
    expect(screen.getByTestId('mp-reported').textContent).toContain('The U1 reports head 1 White, 2 Red, 3 Green, 4 Black.')
    expect((screen.getByTestId('mp-head-1') as HTMLSelectElement).value).toBe('1')
    fireEvent.click(screen.getByTestId('mp-confirm'))
    expect((await screen.findByTestId('mp-button')).textContent).toBe('Slice for Snapmaker U1')
    expect(calls.some((c) => c.cmd === 'model_page_slice')).toBe(false)
  })

  // MUTATION: drop the mismatch warning or keep the plain Confirm label on a clash -> red (user.prep.colours-match-heads,
  // found missing by the Mac UX sweep).
  it('warns when a colour goes on a head loaded with a clearly different colour, and the confirm says so', async () => {
    await toSettings()
    expect(screen.queryByTestId('mp-mismatch-1')).toBeNull()
    expect(screen.getByTestId('mp-confirm').textContent).toBe('Confirm printer and colours')
    fireEvent.change(screen.getByTestId('mp-head-1'), { target: { value: '2' } }) // red onto the green head
    expect((await screen.findByTestId('mp-mismatch-1')).textContent).toContain('Red would print in Green loaded on head 3')
    expect(screen.getByTestId('mp-confirm').textContent).toBe('Use these colours anyway')
    expect(screen.queryByTestId('mp-button')).toBeNull()
    fireEvent.click(screen.getByTestId('mp-confirm'))
    expect((await screen.findByTestId('mp-button')).textContent).toBe('Slice for Snapmaker U1')
  })

  // MUTATION: leave the button live while a slice is sent and drop the guards in ModelPage.press -> three slices -> red.
  it('slices once however fast it is pressed, with the confirmed colours', async () => {
    await toSettings()
    fireEvent.click(screen.getByTestId('mp-confirm'))
    const b = await screen.findByTestId('mp-button')
    fireEvent.click(b)
    fireEvent.click(b)
    fireEvent.click(b)
    await waitFor(() => expect(screen.getByTestId('mp-cancel')).toBeTruthy())
    const slices = calls.filter((c) => c.cmd === 'model_page_slice')
    expect(slices).toHaveLength(1)
    expect(slices[0].args).toMatchObject({ printerId: 'u1', colourMap: { '1': 1, '2': 0 }, told: false, copies: 1 })
  })

  // MUTATION: stop re-reading the printer, or stop reconciling -> the Slice button survives a reload -> red.
  it('takes the Slice button away again when the printer reports different colours', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      await toSettings()
      fireEvent.click(screen.getByTestId('mp-confirm'))
      await screen.findByTestId('mp-button')
      loadedNow = u1('B', [head(0, 'Red', '#D63A3A'), head(1, 'White', '#F4F4F1'), head(2, 'Green', '#2E9E4E'), head(3, 'Black', '#111111')])
      await act(async () => {
        await vi.advanceTimersByTimeAsync(5500)
      })
      await waitFor(() => expect(screen.queryByTestId('mp-button')).toBeNull())
      expect(screen.getByTestId('mp-confirm-ask')).toBeTruthy()
    } finally {
      vi.useRealTimers()
    }
  })

  it('names the setting a failed slice refused, with Open that setting and Ask the chat', async () => {
    sliceAnswer = { run: 8, stage: 'failed', line: null, elapsed: '2 s', failure: 'The slicer would not accept wall loops 3 with spiral vase on.', failedSetting: { key: 'wall_loops', search: 'wall loops' }, preview: null }
    await toSettings()
    fireEvent.click(screen.getByTestId('mp-confirm'))
    fireEvent.click(await screen.findByTestId('mp-button'))
    const f = await screen.findByTestId('mp-slice-failed')
    expect(f.textContent).toContain('Slicing failed. Nothing was sent to the printer.')
    expect(f.textContent).toContain('wall loops 3')
    expect(screen.getByTestId('mp-open-setting')).toBeTruthy()
    expect(screen.getByTestId('mp-ask-chat')).toBeTruthy()
    expect((await screen.findByTestId('mp-button')).textContent).toBe('Slice again')
    fireEvent.click(screen.getByTestId('mp-open-setting'))
    await waitFor(() => expect((screen.getByTestId('mp-settings-search') as HTMLInputElement).value).toBe('wall loops'))
  })

  it('picks up the page where it was left on the phone', async () => {
    kept = { state: { step: 'settings', printer_id: 'u1', confirmed: { printer_id: 'u1', colours: 'A', map: { '1': 1, '2': 0 }, at: '2025-02-02T21:40:00Z' }, map: { '1': 1, '2': 0 }, copies: 2 }, updatedAt: '2025-02-02T21:40:00Z' }
    render(<ModelPage path="/lib/Slinky slipper v2.3mf" name="Slinky slipper v2" onBack={() => {}} />)
    expect((await screen.findByTestId('mp-button')).textContent).toBe('Slice for Snapmaker U1')
    expect(screen.getByTestId('mp-kept')).toBeTruthy()
  })

  // MUTATION: offer Slice before the file's colours are read (drop readingColours) -> red. The Mac sweep: a kept,
  // confirmed page offered Slice at once, a press beat /v1/adapt/inspect, the map carried only colour 1 and the hub
  // refused it with "Colour 2 has no filament chosen".
  it('offers no Slice until the file\'s colours are read, then slices with every colour', async () => {
    let release!: () => void
    inspectGate = new Promise<void>((r) => (release = r))
    kept = { state: { step: 'settings', printer_id: 'u1', confirmed: { printer_id: 'u1', colours: 'A', map: { '1': 1, '2': 0 }, at: '2025-02-02T21:40:00Z' }, map: { '1': 1, '2': 0 } }, updatedAt: '2025-02-02T21:40:00Z' }
    render(<ModelPage path="/lib/Slinky slipper v2.3mf" name="Slinky slipper v2" onBack={() => {}} />)
    await waitFor(() => expect(calls.some((c) => c.cmd === 'model_page_loaded')).toBe(true))
    await waitFor(() => expect(screen.getByText("Reading the file's colours…")).toBeTruthy())
    expect(screen.queryByText('Slice for Snapmaker U1')).toBeNull()
    const early = screen.queryByTestId('mp-button')
    if (early) fireEvent.click(early)
    await new Promise((r) => setTimeout(r, 50))
    expect(calls.some((c) => c.cmd === 'model_page_slice')).toBe(false)
    release()
    expect((await screen.findByText('Slice for Snapmaker U1')).textContent).toBe('Slice for Snapmaker U1')
    fireEvent.click(screen.getByTestId('mp-button'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'model_page_slice')).toBe(true))
    expect(calls.find((c) => c.cmd === 'model_page_slice')!.args.colourMap).toEqual({ '1': 1, '2': 0 })
  })

  // MUTATION: drop the unmount flush (a change made within the save pause is lost when he leaves) -> red.
  it('keeps a change made just before he leaves the page', async () => {
    const page = render(<ModelPage path="/lib/Slinky slipper v2.3mf" name="Slinky slipper v2" onBack={() => {}} />)
    fireEvent.click(await screen.findByTestId('mp-button'))
    fireEvent.click(await screen.findByTestId('mp-printer-u1'))
    fireEvent.click(await screen.findByTestId('mp-preset-process'))
    fireEvent.click(screen.getByTestId('mp-preset-option-0.16 Optimal @Snapmaker U1 (0.4 nozzle)'))
    page.unmount() // straight away: well inside the pause before the page is kept
    expect(calls.filter((c) => c.cmd === 'model_page_put').pop()?.args.page).toMatchObject({ printer_id: 'u1', preset: '0.16 Optimal @Snapmaker U1 (0.4 nozzle)' })
  })
})

describe('choosing and searching the profiles', () => {
  it('finds a profile by any words of its name', () => {
    const names = ['0.20 Standard @U1', '0.16 Optimal @U1', '0.28 Draft @U1']
    expect(searchPresets(names, 'opt 0.16')).toEqual(['0.16 Optimal @U1'])
    expect(searchPresets(names, '')).toEqual(names)
  })

  // MUTATION: leave the chosen profiles off the Slice call -> red.
  it('searches the print and filament profiles, and the ones chosen go with Slice', async () => {
    render(<ModelPage path="/lib/Slinky slipper v2.3mf" name="Slinky slipper v2" onBack={() => {}} />)
    fireEvent.click(await screen.findByTestId('mp-button'))
    fireEvent.click(await screen.findByTestId('mp-printer-u1'))
    fireEvent.click(await screen.findByTestId('mp-preset-process'))
    fireEvent.change(screen.getByTestId('mp-preset-process-search'), { target: { value: 'optimal' } })
    expect(screen.queryByTestId('mp-preset-option-0.28 Draft @Snapmaker U1 (0.4 nozzle)')).toBeNull()
    fireEvent.click(screen.getByTestId('mp-preset-option-0.16 Optimal @Snapmaker U1 (0.4 nozzle)'))
    fireEvent.click(await screen.findByTestId('mp-preset-filament'))
    fireEvent.click(screen.getByTestId('mp-preset-option-Snapmaker PETG'))
    expect(screen.getByTestId('mp-preset-process').textContent).toContain('0.16 Optimal')
    fireEvent.click(screen.getByTestId('mp-confirm'))
    fireEvent.click(await screen.findByTestId('mp-button'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'model_page_slice')).toBe(true))
    expect(calls.find((c) => c.cmd === 'model_page_slice')!.args).toMatchObject({ process: '0.16 Optimal @Snapmaker U1 (0.4 nozzle)', filament: 'Snapmaker PETG' })
    // Kept on the hub for the phone, under the names the phone reads.
    await waitFor(() =>
      expect(calls.filter((c) => c.cmd === 'model_page_put').pop()?.args.page).toMatchObject({ preset: '0.16 Optimal @Snapmaker U1 (0.4 nozzle)', filament_preset: 'Snapmaker PETG' }),
    )
  })
})

describe('lay flat', () => {
  // MUTATION: leave Lay flat disabled, or open it with no face picked able to send -> red.
  it('opens the face picker for a Library model, and sends nothing until a face is picked and the button pressed', async () => {
    render(<ModelPage path="/lib/Slinky slipper v2.3mf" name="Slinky slipper v2" onBack={() => {}} />)
    const tile = await screen.findByTestId('mp-lay-flat')
    await waitFor(() => expect((tile as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(tile)
    expect(screen.getByTestId('lay-flat-note').textContent).toBe('Click the face that should sit on the bed.')
    expect((screen.getByTestId('lay-flat-go') as HTMLButtonElement).disabled).toBe(true)
    fireEvent.click(screen.getByTestId('lay-flat-go'))
    expect(calls.some((c) => c.cmd === 'model_lay_flat')).toBe(false)
  })

  it('is not offered for a file that is not in the Library', async () => {
    inLibrary = false
    render(<ModelPage path="/lib/Slinky slipper v2.3mf" name="Slinky slipper v2" onBack={() => {}} />)
    await screen.findByTestId('mp-button')
    await waitFor(() => expect(calls.some((c) => c.cmd === 'modelwork_library')).toBe(true))
    expect((screen.getByTestId('mp-lay-flat') as HTMLButtonElement).disabled).toBe(true)
  })
})

describe('cancel', () => {
  // MUTATION: have Cancel only forget the run on this Mac (no model_page_cancel) -> red. The hub kills the slicer for it.
  it('asks the hub to stop the slicer, says nothing was sent, and offers Slice again', async () => {
    render(<ModelPage path="/lib/Slinky slipper v2.3mf" name="Slinky slipper v2" onBack={() => {}} />)
    fireEvent.click(await screen.findByTestId('mp-button'))
    fireEvent.click(await screen.findByTestId('mp-printer-u1'))
    fireEvent.click(await screen.findByTestId('mp-confirm'))
    fireEvent.click(await screen.findByTestId('mp-button'))
    fireEvent.click(await screen.findByTestId('mp-cancel'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'model_page_cancel')).toBe(true))
    expect(calls.find((c) => c.cmd === 'model_page_cancel')!.args).toEqual({ run: 7 })
    expect(await screen.findByText('Slicing stopped. Nothing was sent to the printer.')).toBeTruthy()
    expect((await screen.findByTestId('mp-button')).textContent).toBe('Slice for Snapmaker U1')
  })
})

describe('a slice of something he has since changed', () => {
  // Review. MUTATION: keep a finished run whatever changed while it sliced (drop the signature check) -> Print offers the
  // old slice -> red.
  it('is not kept: a change while it slices means no Print for that slice', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      render(<ModelPage path="/lib/Slinky slipper v2.3mf" name="Slinky slipper v2" onBack={() => {}} />)
      fireEvent.click(await screen.findByTestId('mp-button'))
      fireEvent.click(await screen.findByTestId('mp-printer-u1'))
      fireEvent.click(await screen.findByTestId('mp-confirm'))
      fireEvent.click(await screen.findByTestId('mp-button'))
      await screen.findByTestId('mp-cancel')
      // While it slices he changes the copies (the printer and colours stay confirmed).
      fireEvent.click(screen.getByTestId('mp-step-model'))
      fireEvent.click(await screen.findByTestId('mp-copies'))
      fireEvent.click(screen.getByTestId('mp-step-settings'))
      pollAnswer = {
        run: 7, stage: 'done', line: null, elapsed: '40 s', failure: null, failedSetting: null,
        preview: { slicedJob: 'old-slice', printerId: 'u1', printerName: 'Snapmaker U1', figures: [], checks: [], bedC: 60, plate: null, timeText: '1 h', picture: '/v1/queue/candidates/old-slice/picture', layers: null },
      }
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1500)
      })
      expect(await screen.findByText('Something changed while it was slicing, so that slice was not kept. Slice again.')).toBeTruthy()
      expect((await screen.findByTestId('mp-button')).textContent).toBe('Slice for Snapmaker U1')
      expect(screen.queryByText('Print')).toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })
})
