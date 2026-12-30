// Orca's calibration prints on the Slice screen (slice 15a). Rust decides which tests are offered, what is wrong with a typed
// value, why Slice is off, the request and every sentence (`calibration.rs`, pinned in its own tests); this pins what the
// screen DOES with the views it is given: that opening it sends nothing that writes, that the Slice button sends ONE request
// however many times it is clicked, that the hub's words reach the customer, and that nothing here can start a print.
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
import type { CalibrationJob, CalibrationScreen, CalibrationTest, FileRow, SliceSetup } from '../api'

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
const words = {
  entryTitle: 'Calibrate',
  entryText: "OrcaSlicer's calibration prints: temperature, flow, pressure advance, speed limits.",
  asking: 'Asking your Mac which tests it can make…',
  cantTitle: "Can't make calibration prints",
  retry: 'Try again',
  notOfferedTitle: 'Not offered',
  footer: 'Each test is OrcaSlicer\'s own calibration model, sliced on your Mac. Nothing prints until you add it to the queue and start it there.',
  filamentLabel: 'Filament',
  filamentChoose: 'Choose…',
  whatItTellsYou: 'What it tells you',
  howToRead: 'How to read it',
  settingsTitle: 'Settings for this test',
  sliceButton: 'Slice this test',
  slicingButton: 'Slicing…',
  seeLayers: 'See the layers',
  queueNote: 'Adding it does not start it. Start it from the queue when the printer is ready.',
  back: 'All tests',
  close: 'Close',
}
const tower: CalibrationTest = {
  id: 'temperature_tower',
  name: 'Temperature tower',
  group: 'temperature',
  whatItTellsYou: 'Which nozzle temperature this filament prints best at.',
  howToRead: 'Pick the block with the cleanest overhangs.',
  available: true,
  whyNot: null,
  rowText: 'Which nozzle temperature this filament prints best at.',
  params: [
    { key: 'start', label: 'Hottest (bottom block)', unit: '°C', kind: 'integer', defaultValue: '230', min: 160, max: 500, step: 5, multipleOf: 5, choices: [], help: null },
    { key: 'end', label: 'Coolest (top block)', unit: '°C', kind: 'integer', defaultValue: '190', min: 155, max: 495, step: 5, multipleOf: 5, choices: [], help: null },
    { key: 'brim', label: 'Brim', unit: '', kind: 'bool', defaultValue: '0', min: null, max: null, step: null, multipleOf: null, choices: [], help: 'Off unless you turn it on.' },
  ],
}
const faded: CalibrationTest = { ...tower, id: 'vfa', name: 'Vertical fine artifacts (VFA)', available: false, whyNot: 'Not on this printer.', rowText: 'Not on this printer.', params: [] }
const listed: CalibrationScreen = {
  title: 'Calibrate Acme A1',
  filaments: [{ name: 'Generic PLA', unverified: null }, { name: 'Acme PLA', unverified: null }],
  filament: 'Generic PLA',
  list: { tests: [tower, faded], notOffered: [{ id: 'retraction_tower', name: 'Retraction tower', whyNot: 'Orca changes retraction inside its own writer.' }] },
  failure: null,
}
const running: CalibrationJob = { kind: 'running', text: 'making the calibration model', elapsed: '2s', progress: null }
const ready: CalibrationJob = {
  kind: 'ready',
  title: 'Ready to print',
  summary: '1h 2m · 36 g of filament',
  run: { bands: ['0 to 10 mm: 230 °C', '10 to 20 mm: 225 °C'], squares: [], verified: { message: 'All 7 steps are in the finished file.', ok: true }, notes: [] },
  warnings: ['I assumed a 0.4 mm nozzle.'],
  canQueue: true,
  noGcode: null,
  queueLabel: 'Add to the queue for Acme A1',
}

const cmds = () => calls.map((c) => c.cmd)
const sent = (cmd: string) => calls.filter((c) => c.cmd === cmd)

beforeEach(() => {
  calls.length = 0
  handlers = {
    slicing_setup: () => setup,
    slicer_my_presets: () => ({ presets: [], problem: null, noneText: null, words: {} }),
    slice_plate_view: () => null,
    slice_ask_words: () => null,
    calibration_words: () => words,
    calibration_open: () => listed,
    calibration_tests: (a: any) => ({ ...listed, filament: a.filament }),
    // Rust's rule, in miniature: 197 is not a multiple of 5.
    calibration_check: (a: any) =>
      a.values?.end === '197'
        ? { problems: ['Coolest (top block): a multiple of 5.'], cannotSlice: 'Coolest (top block): a multiple of 5.' }
        : a.slicing
          ? { problems: [], cannotSlice: 'Slicing a test already.' }
          : { problems: [], cannotSlice: null },
    calibration_start: () => ({ jobId: 'job1', view: running }),
    calibration_job: () => ready,
    calibration_add_to_queue: () => ({ text: 'In the queue for Acme A1. Start it from the queue when the printer is ready.' }),
  }
})
afterEach(() => cleanup())

async function openScreen() {
  render(<Slice row={row} />)
  fireEvent.click(await screen.findByTestId('calibration-entry'))
  await screen.findByTestId('calibration-test-temperature_tower')
}

async function openTower() {
  await openScreen()
  fireEvent.click(screen.getByTestId('calibration-test-temperature_tower'))
  await screen.findByTestId('calibration-slice')
}

describe('the Calibrate card and the list', () => {
  // MUTATION: render the card without the printer chosen, or have the card start anything -> red.
  it('shows the card on the slice screen, opens the screen on a click, and sends only reads to do it', async () => {
    await openScreen()
    expect(screen.getByText('Calibrate Acme A1')).toBeTruthy()
    expect(cmds()).toContain('calibration_open')
    expect(cmds()).not.toContain('calibration_start')
    expect(cmds()).not.toContain('calibration_add_to_queue')
    expect(sent('calibration_open')[0].args).toEqual({ printerId: 'acme-a1', printerName: 'Acme A1' })
  })

  // MUTATION: draw `whatItTellsYou` for an unavailable test, or drop the not-offered list -> red.
  it('lists the tests, a faded one with its reason, and the ones not offered with theirs', async () => {
    await openScreen()
    expect(screen.getByText('Temperature tower')).toBeTruthy()
    expect(screen.getByTestId('calibration-test-vfa').textContent).toContain('Not on this printer.')
    expect(screen.getByTestId('calibration-not-offered-retraction_tower').textContent).toContain('Orca changes retraction inside its own writer.')
    expect(screen.getByText(words.footer)).toBeTruthy()
  })

  // MUTATION: drop the retry card, or make Try again do anything but ask again -> red.
  it('shows the retry card with the hub\'s sentence, and Try again asks once more', async () => {
    let n = 0
    handlers.calibration_open = () => {
      n += 1
      return n === 1
        ? { ...listed, list: null, failure: "Your Mac's hub is too old to make calibration prints. Update the PrinterPilot hub on your Mac." }
        : listed
    }
    render(<Slice row={row} />)
    fireEvent.click(await screen.findByTestId('calibration-entry'))
    const card = await screen.findByTestId('calibration-retry-card')
    expect(card.textContent).toContain("Can't make calibration prints")
    expect(card.textContent).toContain("Your Mac's hub is too old to make calibration prints.")
    fireEvent.click(screen.getByTestId('calibration-retry'))
    await screen.findByTestId('calibration-test-temperature_tower')
    expect(sent('calibration_open')).toHaveLength(2)
    expect(sent('calibration_start')).toHaveLength(0)
  })

  it('"Connect to your hub first" reaches the screen as the hub\'s sentence on the same card', async () => {
    handlers.calibration_open = () => ({ ...listed, filaments: [], filament: null, list: null, failure: 'Connect to your hub first. The Mac makes the calibration prints.' })
    render(<Slice row={row} />)
    fireEvent.click(await screen.findByTestId('calibration-entry'))
    expect((await screen.findByTestId('calibration-retry-card')).textContent).toContain('Connect to your hub first. The Mac makes the calibration prints.')
  })

  // MUTATION: choosing a filament slices, or forgets what was typed for the old one -> red.
  it('choosing another filament asks for the tests again, with that filament, and slices nothing', async () => {
    await openScreen()
    fireEvent.change(screen.getByTestId('calibration-filament'), { target: { value: 'Acme PLA' } })
    await waitFor(() => expect(sent('calibration_tests')).toHaveLength(1))
    expect(sent('calibration_tests')[0].args.filament).toBe('Acme PLA')
    expect(sent('calibration_start')).toHaveLength(0)
  })
})

describe('one test', () => {
  // MUTATION: slice from `choose` in Calibration.tsx (a change of choice must never start a slice) -> red.
  it('choosing another filament while a test is open asks for the tests again and slices nothing', async () => {
    await openTower()
    fireEvent.change(screen.getByTestId('calibration-filament'), { target: { value: 'Acme PLA' } })
    await waitFor(() => expect(sent('calibration_tests')).toHaveLength(1))
    expect(sent('calibration_tests')[0].args.filament).toBe('Acme PLA')
    expect(sent('calibration_start')).toHaveLength(0)
    expect(sent('calibration_add_to_queue')).toHaveLength(0)
  })

  it('shows what it tells you and how to read it, with the hub\'s defaults in the boxes', async () => {
    await openTower()
    expect(screen.getByText('Which nozzle temperature this filament prints best at.', { selector: '.pp-body' })).toBeTruthy()
    expect(screen.getByTestId('calibration-how-to-read').textContent).toBe('Pick the block with the cleanest overhangs.')
    expect((screen.getByTestId('calibration-param-start') as HTMLInputElement).value).toBe('230')
    expect((screen.getByTestId('calibration-param-end') as HTMLInputElement).value).toBe('190')
    expect((screen.getByTestId('calibration-param-brim') as HTMLInputElement).checked).toBe(false)
  })

  // MUTATION: enable the button whatever Rust says, or hide Rust's reason -> red.
  it('turns Slice off with Rust\'s reason when a typed value is wrong, and on again when it is fixed', async () => {
    await openTower()
    expect((screen.getByTestId('calibration-slice') as HTMLButtonElement).disabled).toBe(false)
    fireEvent.change(screen.getByTestId('calibration-param-end'), { target: { value: '197' } })
    await waitFor(() => expect((screen.getByTestId('calibration-slice') as HTMLButtonElement).disabled).toBe(true))
    expect(screen.getByTestId('calibration-param-problem').textContent).toBe('Coolest (top block): a multiple of 5.')
    expect(screen.getByTestId('calibration-cannot-slice').textContent).toBe('Coolest (top block): a multiple of 5.')
    fireEvent.change(screen.getByTestId('calibration-param-end'), { target: { value: '200' } })
    await waitFor(() => expect((screen.getByTestId('calibration-slice') as HTMLButtonElement).disabled).toBe(false))
    expect(sent('calibration_start')).toHaveLength(0)
  })

  // MUTATION: remove the `starting` guard in Calibration.tsx `slice` -> two requests -> red.
  it('a double click on Slice sends ONE request, with what was typed', async () => {
    let release: (v: unknown) => void = () => undefined
    handlers.calibration_start = () => new Promise((r) => (release = r))
    await openTower()
    fireEvent.change(screen.getByTestId('calibration-param-end'), { target: { value: '200' } })
    await waitFor(() => expect(sent('calibration_check').length).toBeGreaterThan(1))
    const button = screen.getByTestId('calibration-slice')
    fireEvent.click(button)
    fireEvent.click(button)
    fireEvent.click(button)
    release({ jobId: 'job1', view: running })
    await screen.findByTestId('calibration-slicing')
    expect(sent('calibration_start')).toHaveLength(1)
    const a = sent('calibration_start')[0].args
    expect(a.printerId).toBe('acme-a1')
    expect(a.filament).toBe('Generic PLA')
    expect(a.values).toEqual({ end: '200' })
    expect(a.test.id).toBe('temperature_tower')
  })

  // MUTATION: swallow the error, or replace it with a sentence of the screen's own -> red.
  it('shows a refusal in the hub\'s words and starts nothing else', async () => {
    handlers.calibration_start = () => {
      throw new Error('Hottest (bottom block) must be a multiple of 5 °C, because that is how the model is labelled.')
    }
    await openTower()
    fireEvent.click(screen.getByTestId('calibration-slice'))
    expect((await screen.findByTestId('calibration-problem')).textContent).toBe(
      'Hottest (bottom block) must be a multiple of 5 °C, because that is how the model is labelled.',
    )
    expect(sent('calibration_start')).toHaveLength(1)
    expect(sent('calibration_job')).toHaveLength(0)
    // The button is usable again: a refusal is not a stuck "Slicing…".
    await waitFor(() => expect((screen.getByTestId('calibration-slice') as HTMLButtonElement).disabled).toBe(false))
  })

  // MUTATION: stop polling a running job, or read the bands from anywhere but the view -> red.
  it('follows the slice to the finished test and shows what the hub says it contains', async () => {
    await openTower()
    fireEvent.click(screen.getByTestId('calibration-slice'))
    await screen.findByTestId('calibration-slicing')
    expect(screen.getByTestId('calibration-slicing').textContent).toContain('making the calibration model')
    const result = await screen.findByTestId('calibration-result', {}, { timeout: 4000 })
    expect(result.textContent).toContain('Ready to print')
    expect(result.textContent).toContain('1h 2m · 36 g of filament')
    expect(screen.getByTestId('calibration-bands').textContent).toContain('0 to 10 mm: 230 °C')
    expect(screen.getByTestId('calibration-bands').textContent).toContain('10 to 20 mm: 225 °C')
    expect(screen.getByTestId('calibration-verified').textContent).toBe('All 7 steps are in the finished file.')
    expect(result.textContent).toContain('I assumed a 0.4 mm nozzle.')
    expect(sent('calibration_job')[0].args).toEqual({ jobId: 'job1', printerName: 'Acme A1' })
  })

  it('a failed slice shows the hub\'s message and offers no queue button', async () => {
    handlers.calibration_job = () => ({ kind: 'failed', title: "This didn't slice", message: 'Nothing was sliced.', said: null, raw: null })
    await openTower()
    fireEvent.click(screen.getByTestId('calibration-slice'))
    expect((await screen.findByTestId('calibration-failed', {}, { timeout: 4000 })).textContent).toContain('Nothing was sliced.')
    expect(screen.queryByTestId('calibration-queue')).toBeNull()
  })
})

describe('nothing here prints', () => {
  // MUTATION: make the queue button, the layers button or anything else call a start/pause/cancel command -> red.
  it('adding to the queue is the customer\'s own click, sends one request, and no print command exists anywhere on the screen', async () => {
    await openTower()
    fireEvent.click(screen.getByTestId('calibration-slice'))
    await screen.findByTestId('calibration-queue', {}, { timeout: 4000 })
    expect(screen.getByText(words.queueNote)).toBeTruthy()
    expect(sent('calibration_add_to_queue')).toHaveLength(0)
    fireEvent.click(screen.getByTestId('calibration-queue'))
    fireEvent.click(screen.getByTestId('calibration-queue'))
    expect((await screen.findByTestId('calibration-queued')).textContent).toBe('In the queue for Acme A1. Start it from the queue when the printer is ready.')
    expect(sent('calibration_add_to_queue')).toHaveLength(1)
    expect(sent('calibration_add_to_queue')[0].args).toEqual({ jobId: 'job1', printerId: 'acme-a1', printerName: 'Acme A1', testName: 'Temperature tower' })
    for (const c of cmds()) {
      expect(c).not.toMatch(/start_print|queue_start|printer_command|pause|resume|cancel|stop/)
    }
    expect(screen.queryByRole('button', { name: /^(Start|Pause|Resume|Cancel|Stop)/ })).toBeNull()
  })

  it('a queue add the hub refuses is shown in its words and can be tried again', async () => {
    let n = 0
    handlers.calibration_add_to_queue = () => {
      n += 1
      if (n === 1) throw new Error('That file was prepared for another printer. Slice it again.')
      return { text: 'In the queue for Acme A1. Start it from the queue when the printer is ready.' }
    }
    await openTower()
    fireEvent.click(screen.getByTestId('calibration-slice'))
    fireEvent.click(await screen.findByTestId('calibration-queue', {}, { timeout: 4000 }))
    expect((await screen.findByTestId('calibration-queue-problem')).textContent).toBe('That file was prepared for another printer. Slice it again.')
    fireEvent.click(screen.getByTestId('calibration-queue'))
    await screen.findByTestId('calibration-queued')
  })
})
