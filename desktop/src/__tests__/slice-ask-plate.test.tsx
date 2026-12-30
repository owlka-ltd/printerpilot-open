// The Plate section, "Ask for a change" and the plan card on the slice screen (the desktop mirrors the phone). Rust shapes every word and
// every body; these tests pin what the screen DRAWS from that shape and which commands a click sends. The rules that matter most are
// negative: choosing a plate control and typing send nothing that slices or asks, an example only fills the box, and a missing plan is a
// calm note that leaves the finished slice on screen.
//
// MUTATION lines are written above the test they cover.
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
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
import type { AskDone, AskState, FileRow, PlanView, PlateInput, PlateView, SliceJob, SliceSetup } from '../api'

const sent = (cmd: string) => calls.filter((c) => c.cmd === cmd)
/** Commands that slice or ask the assistant. Choosing, typing and looking call none of them. */
const STARTS = ['slicing_start', 'slicing_start_changed', 'slice_ask', 'slice_ask_apply']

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

const defaults: PlateInput = {
  options: { plate: 0, arrange: true, orient: false, rotateZ: 0, rotateX: 0, rotateY: 0, scalePercent: 100, copies: 1 },
  knownCount: null,
}

/** A stand-in for Rust's `slice_plate::view`: a project with a picker and a turn stepper, the summary following the input. */
function plateFor(input: PlateInput | null, over: Partial<PlateView> = {}): PlateView {
  const i = input ?? defaults
  return {
    title: 'Plate',
    summary: i.options.rotateZ ? `Turned ${i.options.rotateZ}°` : 'As in the file',
    hintClosed: 'Click to arrange, orient, rotate or resize',
    hintOpen: 'Arrange, orient, rotate, size and which plate',
    picker: {
      title: 'Which plate',
      options: [{ value: 0, label: 'All plates' }, { value: 1, label: 'Plate 1 only' }, { value: 2, label: 'Plate 2 only' }],
      value: i.options.plate,
      note: "All plates slices every plate and sends the first to the queue. A plate number past the file's last plate will fail, and say so.",
    },
    toggles: [
      {
        id: 'arrange',
        title: 'Arrange on the plate',
        on: i.options.arrange && !i.options.rotateZ,
        disabled: !!i.options.rotateZ,
        note: i.options.rotateZ ? ARRANGE_OFF_LINE : 'Orca packs the objects onto the plate.',
      },
      { id: 'orient', title: 'Auto-orient', on: i.options.orient, disabled: false, note: 'Orca turns each object onto the side it prints best on.' },
    ],
    steppers: [{ id: 'rotateZ', title: 'Turn on the plate', value: i.options.rotateZ, text: `${i.options.rotateZ}°`, min: -180, max: 180, step: 15 }],
    copiesNote: "For copies of a project, use Copies on the model's 3D view: it packs them to fit this bed.",
    reset: i.options.rotateZ ? 'Put the plate back as in the file' : null,
    input: i,
    ...over,
  }
}

const done = (over: Record<string, unknown> = {}): SliceJob =>
  ({
    kind: 'done',
    title: 'Sliced for Acme A1',
    tiles: [{ id: 'time', label: 'Print time', value: '2h 14m' }],
    warnings: [],
    canQueue: true,
    noGcode: null,
    planExpected: false,
    plateCount: 1,
    ...over,
  }) as SliceJob

const card: PlanView = {
  kind: 'card',
  title: 'What your changes did',
  deltas: 'Print time +10m · Filament -2.1 g',
  risks: ['A thin wall at layer 40 may not print.'],
  changesLabel: '2 settings changed',
  changes: [
    { key: 'wall_loops', label: 'Wall count', from: '2', to: '4' },
    { key: 'sparse_infill_density', label: 'Infill density', from: '15%', to: '40%' },
  ],
}

const asked = (over: Partial<AskState> = {}): AskState => ({
  request: 'make this stronger',
  message: 'Tried 2 changes.',
  applied: [
    { key: 'wall_loops', label: 'Wall count', sentence: 'Wall count: 2 to 4. thin arms need more outlines', isPreset: false, diff: null },
    { key: 'sparse_infill_density', label: 'Infill density', sentence: 'Infill density: 15% to 40%. a denser inside makes it stronger', isPreset: false, diff: null },
  ],
  held: [],
  header: 'WHAT THE ASSISTANT DID',
  requestLine: 'You asked: “make this stronger”',
  emptyText: null,
  refusedLines: [],
  leftOutLines: [],
  undoLabel: 'Undo what the assistant changed',
  snapshot: { wall_loops: null, sparse_infill_density: null },
  ...over,
})

const heldGcode = {
  key: 'machine_start_gcode',
  label: 'Machine start G-code',
  sentence: 'Machine start G-code: 2 line(s) added, 0 removed. beep once when the print begins',
  why: 'beep once when the print begins',
  gateReason: 'This is a safety check, not a limit: this is a script of commands your printer runs.',
  diff: { added: ['G28', 'M300 S440 P200'], removed: [] },
  header: 'NOT APPLIED. NEEDS YOUR YES',
  whyLine: 'Why it wanted this: beep once when the print begins',
  applyLabel: 'Apply this change and slice again',
  leaveLabel: 'Leave it out',
}

const ARRANGE_OFF_LINE = 'Off while the model is tipped or turned, so it keeps the angle you set.'

const words = {
  title: 'Ask for a change',
  rowText: 'Say what you want, like “make it stronger”. It changes the settings for you and shows you what it did.',
  sheetText: 'Your Mac proposes changes to any setting, then slices again so you can see what it did. You can undo all of it.',
  placeholder: 'Make it stronger',
  examples: ['Make it stronger', 'Use less filament'],
  working: 'Asking your Mac…',
  button: 'Ask',
}

const started = (view: SliceJob, sentPlate = 0) => ({ jobId: 'job1', view, sentPlate })

beforeEach(() => {
  calls.length = 0
  handlers = {
    slicing_setup: () => setup,
    slicer_my_presets: () => ({ presets: [], problem: null, noneText: '' }),
    slice_plate_view: (a) => plateFor(a.plate),
    slice_plate_set: (a) => {
      const base = a.plate ?? defaults
      const key = ({ rotateZ: 'rotateZ', arrange: 'arrange', orient: 'orient', plate: 'plate' } as Record<string, string>)[a.field]
      return plateFor({ ...base, options: { ...base.options, [key]: a.field === 'arrange' || a.field === 'orient' ? a.value !== 0 : a.value } })
    },
    slice_plate_reset: () => plateFor(defaults),
    slice_plate_learn: (a) => plateFor({ ...(a.plate ?? defaults), knownCount: a.plateCount }),
    slice_ask_words: () => words,
  }
})
afterEach(cleanup)

const renderSlice = async () => {
  render(<Slice row={row} />)
  await screen.findByTestId('slice-setup')
  await screen.findByTestId('slice-plate')
}

describe('the Plate section', () => {
  // MUTATION: slice_plate_view called from a button handler that also slices, or the section opened by default.
  it('is one folded line that says "As in the file", and choosing in it slices and asks nothing', async () => {
    await renderSlice()
    expect(screen.getByTestId('slice-plate-summary').textContent).toBe('As in the file')
    expect(screen.getByText('Click to arrange, orient, rotate or resize')).toBeTruthy()
    expect(screen.queryByTestId('slice-plate-controls')).toBeNull()

    fireEvent.click(screen.getByTestId('slice-plate-open'))
    expect(screen.getByText('Arrange, orient, rotate, size and which plate')).toBeTruthy()
    fireEvent.change(screen.getByTestId('slice-plate-picker'), { target: { value: '2' } })
    fireEvent.click(screen.getByTestId('slice-plate-orient'))
    fireEvent.click(screen.getByTestId('slice-plate-rotateZ-more'))
    fireEvent.click(screen.getByTestId('slice-plate-rotateZ-more'))
    await waitFor(() => expect(screen.getByTestId('slice-plate-summary').textContent).toBe('Turned 15°'))
    for (const c of STARTS) expect(sent(c), `${c} must not run while choosing`).toEqual([])
    const setCalls = sent('slice_plate_set').map((c) => [c.args.field, c.args.value])
    expect(setCalls[0]).toEqual(['plate', 2])
    expect(setCalls[1]).toEqual(['orient', 1])
    expect(setCalls[2]).toEqual(['rotateZ', 15])
  })

  // MUTATION: drop `disabled={t.disabled}` from the checkbox, or stop drawing the note Rust gives under it.
  it('shows Arrange disabled and off with its line while turned, and enabled again with his earlier choice when the turn is back at 0', async () => {
    await renderSlice()
    fireEvent.click(screen.getByTestId('slice-plate-open'))
    const arrange = () => screen.getByTestId('slice-plate-arrange') as HTMLInputElement
    expect(arrange().disabled).toBe(false)
    expect(arrange().checked).toBe(true)
    fireEvent.click(screen.getByTestId('slice-plate-rotateZ-more'))
    await waitFor(() => expect(arrange().disabled).toBe(true))
    expect(arrange().checked).toBe(false)
    expect(screen.getByText(ARRANGE_OFF_LINE)).toBeTruthy()
    fireEvent.click(screen.getByTestId('slice-plate-rotateZ-less'))
    await waitFor(() => expect(arrange().disabled).toBe(false))
    expect(arrange().checked).toBe(true)
    expect(screen.queryByText(ARRANGE_OFF_LINE)).toBeNull()
  })

  // MUTATION: draw a picker even when Rust gave none (an STL), or invent the copies control for a project.
  it('draws the picker only when Rust gives one, and says what to do about copies on a project', async () => {
    handlers.slice_plate_view = () => plateFor(null, { picker: null, hintOpen: 'Arrange, orient, rotate, size and copies', copiesNote: null })
    await renderSlice()
    fireEvent.click(screen.getByTestId('slice-plate-open'))
    expect(screen.queryByTestId('slice-plate-picker')).toBeNull()
    expect(screen.queryByTestId('slice-plate-copies-note')).toBeNull()

    cleanup()
    handlers.slice_plate_view = (a) => plateFor(a.plate)
    await renderSlice()
    fireEvent.click(screen.getByTestId('slice-plate-open'))
    expect(screen.getByTestId('slice-plate-picker-note').textContent).toMatch(/^All plates slices every plate/)
    expect(screen.getByTestId('slice-plate-copies-note').textContent).toMatch(/use Copies on the model's 3D view/)
  })

  it('stops a stepper at the end of its range and offers the reset only when something changed', async () => {
    handlers.slice_plate_view = () => plateFor(null, { steppers: [{ id: 'rotateZ', title: 'Turn on the plate', value: 180, text: '180°', min: -180, max: 180, step: 15 }] })
    await renderSlice()
    fireEvent.click(screen.getByTestId('slice-plate-open'))
    expect((screen.getByTestId('slice-plate-rotateZ-more') as HTMLButtonElement).disabled).toBe(true)
    expect(screen.queryByTestId('slice-plate-reset')).toBeNull()
  })

  // MUTATION: reset in the screen (set the state itself) instead of asking Rust, or leave the old plate in `slicing_start`.
  it('puts the plate back through Rust, and the Slice button carries exactly the plate Rust last described', async () => {
    handlers.slicing_start = () => started(done())
    handlers.slice_plan = () => card
    await renderSlice()
    fireEvent.click(screen.getByTestId('slice-plate-open'))
    fireEvent.click(screen.getByTestId('slice-plate-rotateZ-more'))
    await waitFor(() => expect(screen.getByTestId('slice-plate-reset')).toBeTruthy())
    fireEvent.click(screen.getByTestId('slice-plate-reset'))
    await waitFor(() => expect(screen.getByTestId('slice-plate-summary').textContent).toBe('As in the file'))
    expect(sent('slice_plate_reset').length).toBe(1)

    // Turn it again, then slice: the request carries that plate, untouched by the screen.
    fireEvent.click(screen.getByTestId('slice-plate-rotateZ-more'))
    await waitFor(() => expect(screen.getByTestId('slice-plate-summary').textContent).toBe('Turned 15°'))
    fireEvent.click(screen.getByTestId('slice-button'))
    await screen.findByTestId('slice-done')
    const [call] = sent('slicing_start')
    expect(call.args.plate).toEqual({ ...defaults, options: { ...defaults.options, rotateZ: 15 } })
    expect(call.args.modelPath).toBe(row.path)
  })

  it('learns how many plates the file has from a finished slice of all of them', async () => {
    handlers.slicing_start = () => started(done({ plateCount: 3 }), 0)
    await renderSlice()
    fireEvent.click(screen.getByTestId('slice-button'))
    await screen.findByTestId('slice-done')
    await waitFor(() => expect(sent('slice_plate_learn').length).toBe(1))
    expect(sent('slice_plate_learn')[0].args).toMatchObject({ modelPath: row.path, sentPlate: 0, plateCount: 3 })
  })
})

describe('Ask for a change', () => {
  it('opens a box that says it slices again, and an example only fills it', async () => {
    await renderSlice()
    expect(screen.queryByTestId('slice-ask-box')).toBeNull()
    fireEvent.click(screen.getByTestId('slice-ask-row'))
    expect(screen.getByTestId('slice-ask-box').textContent).toMatch(/then slices again so you can see what it did/)
    expect((screen.getByTestId('slice-ask-submit') as HTMLButtonElement).disabled).toBe(true)
    fireEvent.click(screen.getByText('Use less filament'))
    expect((screen.getByTestId('slice-ask-text') as HTMLTextAreaElement).value).toBe('Use less filament')
    for (const c of STARTS) expect(sent(c), `${c} must not run for an example`).toEqual([])
    expect((screen.getByTestId('slice-ask-submit') as HTMLButtonElement).disabled).toBe(false)
  })

  // MUTATION: send `plate` or `edits` as something other than the screen's own, or call slice_ask a second time.
  it('Ask sends one slice_ask with the choices, the changes, the plate and what he said, then follows the slice it started', async () => {
    handlers.slice_ask = (): AskDone => ({
      asked: asked(),
      edits: { wall_loops: ['4'], sparse_infill_density: ['40%'] },
      picks: null,
      started: started(done({ planExpected: true })),
    })
    handlers.slice_plan = () => card
    await renderSlice()
    fireEvent.click(screen.getByTestId('slice-ask-row'))
    fireEvent.change(screen.getByTestId('slice-ask-text'), { target: { value: 'make this stronger' } })
    fireEvent.click(screen.getByTestId('slice-ask-submit'))
    await screen.findByTestId('slice-done')
    const asks = sent('slice_ask')
    expect(asks.length).toBe(1)
    expect(asks[0].args).toEqual({
      modelPath: row.path, printerId: 'acme-a1', machine: 'M', process: 'P', filament: 'F',
      edits: {}, plate: defaults, text: 'make this stronger', asked: null,
    })
    expect(sent('slicing_start').length + sent('slicing_start_changed').length).toBe(0)
    // The result view carries what the assistant did, with the exact sentences, and the plan card.
    const a = screen.getByTestId('slice-asked')
    expect(within(a).getByText('Wall count: 2 to 4. thin arms need more outlines')).toBeTruthy()
    expect(within(a).getByTestId('asked-request').textContent).toBe('You asked: “make this stronger”')
    await screen.findByTestId('slice-plan')
  })

  it('shows the hub\'s own words when the ask fails, starts nothing and keeps the box', async () => {
    handlers.slice_ask = () => {
      throw 'No AI is set up on this hub, so I cannot work that out from a description. Sign in to Claude on the Mac running the hub.'
    }
    await renderSlice()
    fireEvent.click(screen.getByTestId('slice-ask-row'))
    fireEvent.change(screen.getByTestId('slice-ask-text'), { target: { value: 'stronger' } })
    fireEvent.click(screen.getByTestId('slice-ask-submit'))
    const p = await screen.findByTestId('slice-ask-problem')
    expect(p.textContent).toMatch(/^No AI is set up on this hub/)
    expect(screen.getByTestId('slice-ask-box')).toBeTruthy()
    expect(screen.queryByTestId('slice-running')).toBeNull()
    expect(screen.queryByTestId('slice-done')).toBeNull()
  })

  // MUTATION: apply an ask's result to the screen's changes but drop the profile switch, or start the slice when none began.
  it('when nothing was started the card stays on the setup screen, a switched profile is chosen again, and no slice runs', async () => {
    handlers.slice_ask = (): AskDone => ({
      asked: asked({ applied: [], undoLabel: null, emptyText: 'I could not find a change to make for that. Nothing was changed.', refusedLines: ['Not changed: Infill density. outside the allowed range 0.0 to 100.0'] }),
      edits: {},
      picks: { machine: 'M', process: 'P', filament: 'Generic PLA', changed: 'process' },
      started: null,
    })
    await renderSlice()
    const before = sent('slicing_setup').length
    fireEvent.click(screen.getByTestId('slice-ask-row'))
    fireEvent.change(screen.getByTestId('slice-ask-text'), { target: { value: 'much faster' } })
    fireEvent.click(screen.getByTestId('slice-ask-submit'))
    expect((await screen.findByTestId('asked-empty')).textContent).toBe('I could not find a change to make for that. Nothing was changed.')
    expect(screen.getByTestId('asked-refused').textContent).toMatch(/Not changed: Infill density/)
    expect(screen.queryByTestId('asked-undo')).toBeNull()
    await waitFor(() => expect(sent('slicing_setup').length).toBe(before + 1))
    expect(sent('slicing_setup').pop()!.args.picks).toEqual({ machine: 'M', process: 'P', filament: 'Generic PLA', changed: 'process' })
    expect(screen.queryByTestId('slice-running')).toBeNull()
  })

  // MUTATION: Undo without asking Rust (clearing the card only), or forget to say the slice on screen is stale.
  it('Undo goes through Rust with what the assistant did and the changes, and says what it put back', async () => {
    const a = asked()
    handlers.slice_ask = (): AskDone => ({ asked: a, edits: { wall_loops: ['4'] }, picks: null, started: started(done()) })
    handlers.slice_ask_undo = () => ({
      edits: {},
      picks: null,
      note: "Put back. The slice on screen still has the assistant's changes; slice again to see it as it was.",
    })
    await renderSlice()
    fireEvent.click(screen.getByTestId('slice-ask-row'))
    fireEvent.change(screen.getByTestId('slice-ask-text'), { target: { value: 'make this stronger' } })
    fireEvent.click(screen.getByTestId('slice-ask-submit'))
    await screen.findByTestId('slice-done')
    fireEvent.click(screen.getByTestId('asked-undo'))
    await waitFor(() => expect(screen.getByTestId('asked-note').textContent).toMatch(/^Put back\. The slice on screen still has/))
    expect(sent('slice_ask_undo')[0].args).toEqual({ asked: a, edits: { wall_loops: ['4'] }, sliced: true })
    expect(screen.queryByTestId('slice-asked')).toBeNull()
    expect(sent('slice_ask').length).toBe(1)
  })

  // MUTATION: apply on a click of the card itself, or send the held change without its key.
  it('a held change shows its exact lines, applies only on its own button, and can be left out', async () => {
    const a = asked({ applied: [], undoLabel: null, emptyText: 'Nothing has been changed yet.', held: [heldGcode] })
    handlers.slice_ask = (): AskDone => ({ asked: a, edits: {}, picks: null, started: null })
    handlers.slice_ask_leave_out = (x) => ({ ...x.asked, held: [], leftOutLines: ['You left this out: Machine start G-code: 2 line(s) added, 0 removed. beep once when the print begins'] })
    await renderSlice()
    fireEvent.click(screen.getByTestId('slice-ask-row'))
    fireEvent.change(screen.getByTestId('slice-ask-text'), { target: { value: 'beep when it starts' } })
    fireEvent.click(screen.getByTestId('slice-ask-submit'))
    const held = await screen.findByTestId('slice-held-machine_start_gcode')
    expect(within(held).getByText('NOT APPLIED. NEEDS YOUR YES')).toBeTruthy()
    expect(within(held).getByTestId('slice-diff').textContent).toBe('+ G28+ M300 S440 P200')
    expect(within(held).getByText('Why it wanted this: beep once when the print begins')).toBeTruthy()
    expect(screen.getByTestId('asked-empty').textContent).toBe('Nothing has been changed yet.')
    fireEvent.click(held)
    expect(sent('slice_ask_apply')).toEqual([])

    fireEvent.click(screen.getByTestId('slice-held-leave-machine_start_gcode'))
    await waitFor(() => expect(screen.getByTestId('asked-left-out').textContent).toMatch(/^You left this out: Machine start G-code/))
    expect(screen.queryByTestId('slice-held-machine_start_gcode')).toBeNull()
    expect(sent('slice_ask_apply')).toEqual([])
  })

  it('Apply this change sends exactly that key with what the assistant did, and follows the slice it starts', async () => {
    const a = asked({ applied: [], undoLabel: null, emptyText: 'Nothing has been changed yet.', held: [heldGcode] })
    handlers.slice_ask = (): AskDone => ({ asked: a, edits: {}, picks: null, started: null })
    const after = asked({ held: [], applied: [{ key: 'machine_start_gcode', label: 'Machine start G-code', sentence: heldGcode.sentence, isPreset: false, diff: heldGcode.diff }] })
    handlers.slice_ask_apply = (): AskDone => ({ asked: after, edits: { machine_start_gcode: ['G28\nM300 S440 P200\n'] }, picks: null, started: started(done()) })
    await renderSlice()
    fireEvent.click(screen.getByTestId('slice-ask-row'))
    fireEvent.change(screen.getByTestId('slice-ask-text'), { target: { value: 'beep when it starts' } })
    fireEvent.click(screen.getByTestId('slice-ask-submit'))
    await screen.findByTestId('slice-held-machine_start_gcode')
    fireEvent.click(screen.getByTestId('slice-held-apply-machine_start_gcode'))
    await screen.findByTestId('slice-done')
    const [call] = sent('slice_ask_apply')
    expect(call.args).toMatchObject({ modelPath: row.path, printerId: 'acme-a1', machine: 'M', process: 'P', filament: 'F', key: 'machine_start_gcode', asked: a, edits: {} })
    expect(sent('slice_ask').length).toBe(1)
  })

  // 12f. MUTATION: draw the refusal text without splitting it (one run-on line), or draw only its first line.
  it('a refused Apply shows the hub\'s headline and then each refused setting on its own line, in order, verbatim', async () => {
    const a = asked({ applied: [], undoLabel: null, emptyText: 'Nothing has been changed yet.', held: [heldGcode] })
    handlers.slice_ask = (): AskDone => ({ asked: a, edits: {}, picks: null, started: null })
    const lockedLine = 'Wall loops is locked, so it cannot be changed. Unlock it first if you want it to change.'
    const noReasonLine = 'No reason was given for changing Sparse infill density; every change needs one.'
    handlers.slice_ask_apply = () => {
      throw `Some requested changes were refused. Fix or remove them and try again.\n${lockedLine}\n${noReasonLine}`
    }
    await renderSlice()
    fireEvent.click(screen.getByTestId('slice-ask-row'))
    fireEvent.change(screen.getByTestId('slice-ask-text'), { target: { value: 'beep when it starts' } })
    fireEvent.click(screen.getByTestId('slice-ask-submit'))
    await screen.findByTestId('slice-held-machine_start_gcode')
    fireEvent.click(screen.getByTestId('slice-ask-row')) // close the box, so the problem shows under the card
    fireEvent.click(screen.getByTestId('slice-held-apply-machine_start_gcode'))
    const p = await screen.findByTestId('asked-problem')
    expect(p.firstElementChild!.textContent).toBe('Some requested changes were refused. Fix or remove them and try again.')
    const items = within(p).getAllByRole('listitem').map((li) => li.textContent)
    expect(items).toEqual([lockedLine, noReasonLine])
    expect(screen.queryByTestId('slice-done')).toBeNull()
  })
})

describe('the plan card', () => {
  // MUTATION: ask for the plan on a slice that owes none, or draw a figure Rust did not give.
  it('is asked for once after a slice that carried changes and draws what Rust gave', async () => {
    handlers.slicing_start = () => started(done({ planExpected: true }))
    handlers.slice_plan = () => card
    await renderSlice()
    fireEvent.click(screen.getByTestId('slice-button'))
    const plan = await screen.findByTestId('slice-plan')
    expect(within(plan).getByTestId('slice-plan-deltas').textContent).toBe('Print time +10m · Filament -2.1 g')
    expect(within(plan).getByText('A thin wall at layer 40 may not print.')).toBeTruthy()
    expect(within(plan).getByText('2 settings changed')).toBeTruthy()
    expect(within(plan).getByTestId('slice-plan-change-wall_loops').textContent).toBe('Wall count2 → 4')
    expect(sent('slice_plan').length).toBe(1)
    expect(sent('slice_plan')[0].args).toEqual({ jobId: 'job1' })
  })

  it('is not asked for after a slice that changed nothing', async () => {
    handlers.slicing_start = () => started(done({ planExpected: false }))
    await renderSlice()
    fireEvent.click(screen.getByTestId('slice-button'))
    await screen.findByTestId('slice-done')
    await waitFor(() => expect(sent('slice_plate_learn').length).toBe(1))
    expect(sent('slice_plan')).toEqual([])
    expect(screen.queryByTestId('slice-plan')).toBeNull()
    expect(screen.queryByTestId('slice-plan-note')).toBeNull()
  })

  // THE 404: the hub has no plan for the job. Rust turns its sentence into a note; the finished slice stays and can be queued.
  // MUTATION: let the plan's failure replace the finished slice with an error, or hide the note.
  it('shows the hub\'s 404 as a calm note and leaves the finished slice, its numbers and Add to queue in place', async () => {
    handlers.slicing_start = () => started(done({ planExpected: true }))
    handlers.slice_plan = (): PlanView => ({ kind: 'note', text: 'This slice changed no settings, so there is nothing to compare.' })
    await renderSlice()
    fireEvent.click(screen.getByTestId('slice-button'))
    const note = await screen.findByTestId('slice-plan-note')
    expect(note.textContent).toBe('This slice changed no settings, so there is nothing to compare.')
    expect(screen.queryByTestId('slice-plan')).toBeNull()
    expect(screen.getByTestId('slice-done-title').textContent).toBe('Sliced for Acme A1')
    expect(screen.getByTestId('slice-metric-time').textContent).toMatch(/2h 14m/)
    expect((screen.getByTestId('slice-add-to-queue') as HTMLButtonElement).disabled).toBe(false)
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('a plan call that itself fails is a note too, in the words it failed with', async () => {
    handlers.slicing_start = () => started(done({ planExpected: true }))
    handlers.slice_plan = () => {
      throw "Your Mac didn't answer in time, and the request wasn't sent. Nothing was changed."
    }
    await renderSlice()
    fireEvent.click(screen.getByTestId('slice-button'))
    const note = await screen.findByTestId('slice-plan-note')
    expect(note.textContent).toMatch(/^Your Mac didn't answer in time/)
    expect(screen.getByTestId('slice-done')).toBeTruthy()
  })

  it('waits for a running slice to finish before asking for its plan', async () => {
    const running: SliceJob = { kind: 'running', title: 'Slicing with your changes', elapsed: '1s', progress: null, message: null, baselineNote: null, closingNote: 'x' }
    handlers.slicing_start = () => started(running)
    handlers.slicing_job = () => done({ planExpected: true })
    handlers.slice_plan = () => card
    await renderSlice()
    fireEvent.click(screen.getByTestId('slice-button'))
    await screen.findByTestId('slice-running')
    expect(sent('slice_plan')).toEqual([])
    await screen.findByTestId('slice-plan')
    expect(sent('slice_plan').length).toBe(1)
  })
})
