// The three cards the phone's "Print details" has and the job detail lacked: how many parts came out usable (steppers and
// Save), the slicer settings (including "the hub recorded none") and the bed it printed on. Every sentence and limit comes
// from Rust (`printdetails/tests.rs` pins those); this pins what the screen does with them. The mocked `invoke` is the only door.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { BedHint, BedState } from '../api'

type Call = { cmd: string; args: Record<string, unknown> }
const calls: Call[] = []
let answers: Record<string, unknown> = {}
let failures: Record<string, string> = {}

const usable = (attempted: number, usableN: number) => ({
  question: 'How many parts came out usable?',
  attempted,
  usable: usableN,
  attemptedLabel: `Printed: ${attempted}`,
  usableLabel: `Usable: ${usableN}`,
  attemptedMin: 1,
  attemptedMax: 999,
  usableMin: 0,
  usableMax: attempted,
  saveLabel: `Save ${usableN} of ${attempted} usable`,
})

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: Record<string, unknown>) => {
    calls.push({ cmd, args })
    if (failures[cmd]) throw failures[cmd]
    // A stand-in for Rust's limits, just enough to drive the screen (the real rules are tested in printdetails/tests.rs).
    if (cmd === 'usable_adjust') {
      const a = args as { attempted: number; usable: number; field: string; to: number }
      const attempted = a.field === 'attempted' ? a.to : a.attempted
      const u = a.field === 'usable' ? a.to : Math.min(a.usable, attempted)
      return usable(attempted, u)
    }
    if (cmd in answers) return answers[cmd]
    throw new Error(`unexpected command ${cmd}`)
  },
}))

import { BedCard, SlicedWithCard, UsableCard } from '../PrintDetails'

beforeEach(() => {
  calls.length = 0
  answers = {}
  failures = {}
  HTMLCanvasElement.prototype.getContext = (() => null) as never
})
afterEach(() => cleanup())

describe('how many parts came out usable', () => {
  // MUTATION: make Save send attempted and usable swapped, or skip the jobUsableSave call -> red.
  it('starts from what Rust sent, steps through Rust, and Save sends both numbers then asks the screen to re-read', async () => {
    const onSaved = vi.fn()
    answers['job_usable_save'] = null
    render(<UsableCard printerId="sv08" printId="p1" start={usable(4, 3)} onSaved={onSaved} />)
    expect(screen.getByText('How many parts came out usable?')).toBeTruthy()
    expect(screen.getByText('Printed: 4')).toBeTruthy()
    expect(screen.getByText('Usable: 3')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'One fewer printed' }))
    await screen.findByText('Printed: 3')
    const step = calls.find((c) => c.cmd === 'usable_adjust')!
    expect(step.args).toEqual({ attempted: 4, usable: 3, field: 'attempted', to: 3 })
    fireEvent.click(screen.getByRole('button', { name: 'One fewer usable' }))
    await screen.findByText('Usable: 2')
    fireEvent.click(screen.getByRole('button', { name: 'Save 2 of 3 usable' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1))
    expect(calls.find((c) => c.cmd === 'job_usable_save')!.args).toEqual({ printerId: 'sv08', printId: 'p1', usable: 2, attempted: 3 })
  })

  // MUTATION: drop the disabled={value >= max} / {value <= min} on Stepper -> red.
  it('does not offer a step past the limits Rust sent', () => {
    render(<UsableCard printerId="sv08" printId="p1" start={usable(1, 1)} onSaved={() => {}} />)
    expect((screen.getByRole('button', { name: 'One fewer printed' }) as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: 'One more usable' }) as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: 'One more printed' }) as HTMLButtonElement).disabled).toBe(false)
  })

  // MUTATION: swallow the error in save() -> red.
  it('says when the save failed and does not claim it saved', async () => {
    const onSaved = vi.fn()
    failures['job_usable_save'] = 'The hub is not answering.'
    render(<UsableCard printerId="sv08" printId="p1" start={usable(2, 2)} onSaved={onSaved} />)
    fireEvent.click(screen.getByTestId('usable-save'))
    await screen.findByText('The hub is not answering.')
    expect(onSaved).not.toHaveBeenCalled()
  })
})

const settings = {
  recorded: true,
  title: 'Sliced with',
  note: 'These are the settings this file was sliced with. To change them, open the model in Make.',
  noneWords: null,
  keyHeading: 'Key settings',
  keyLines: [{ key: 'layer_height', label: 'Layer height', value: '0.2 mm' }],
  allHeading: 'All 2 settings',
  searchPrompt: 'Search settings',
  entries: [
    { key: 'layer_height', value: '0.2', haystack: 'layer_height\n0.2' },
    { key: 'sparse_infill_pattern', value: 'gyroid', haystack: 'sparse_infill_pattern\ngyroid' },
  ],
}

describe('sliced with', () => {
  // MUTATION: stop rendering keyLines, or render the entries without the search filter -> red.
  it('shows the key settings, then every setting, which a search narrows', async () => {
    answers['job_settings'] = settings
    render(<SlicedWithCard printerId="sv08" printId="p1" />)
    await screen.findByText('Layer height')
    expect(screen.getByText('0.2 mm')).toBeTruthy()
    expect(screen.getByText(settings.note)).toBeTruthy()
    expect(screen.getByText('All 2 settings')).toBeTruthy()
    expect(calls[0]).toEqual({ cmd: 'job_settings', args: { printerId: 'sv08', printId: 'p1' } })
    const all = screen.getByTestId('settings-all')
    expect(all.textContent).toContain('sparse_infill_pattern')
    fireEvent.change(screen.getByLabelText('Search settings'), { target: { value: ' GYROID ' } })
    expect(screen.getByTestId('settings-all').textContent).toContain('sparse_infill_pattern')
    expect(screen.getByTestId('settings-all').textContent).not.toContain('layer_height')
    expect(screen.queryByTestId('settings-key')).toBeNull()
  })

  // MUTATION: render nothing when recorded is false -> red.
  it('says so when the hub recorded none, instead of drawing an empty card', async () => {
    answers['job_settings'] = { ...settings, recorded: false, noneWords: 'The hub recorded no slicer settings for this print.', keyLines: [], entries: [] }
    render(<SlicedWithCard printerId="sv08" printId="p1" />)
    expect((await screen.findByTestId('settings-none')).textContent).toBe('The hub recorded no slicer settings for this print.')
    expect(screen.queryByTestId('settings-all')).toBeNull()
  })

  it('a read that failed is not reported as "none recorded"', async () => {
    failures['job_settings'] = 'The hub is not answering.'
    render(<SlicedWithCard printerId="sv08" printId="p1" />)
    await screen.findByText(/couldn't be loaded/)
    expect(screen.queryByTestId('settings-none')).toBeNull()
  })
})

const hint = (state: BedState, words: string | null = null): BedHint => ({ title: 'The bed it printed on', state, words })
const bed = (over: Record<string, unknown>) => ({
  title: 'The bed it printed on',
  state: 'captured',
  words: null,
  mesh: [[0, 0.1, 0], [0.1, 0.2, 0.1], [0, 0.1, 0]],
  profile: 'default',
  whenNote: 'This is the bed as it was when the print began.',
  ...over,
})

describe('the bed it printed on', () => {
  // MUTATION: render the mesh picture without reusing MeshPreview (or drop the Turn it over button) -> red.
  it('draws the recorded mesh with the printer page picture and opens the turnable view', async () => {
    answers['job_bed'] = bed({})
    render(<BedCard printerId="sv08" printId="p1" hint={hint('captured')} />)
    await screen.findByTestId('mesh-preview')
    expect(calls[0]).toEqual({ cmd: 'job_bed', args: { printerId: 'sv08', printId: 'p1' } })
    expect(screen.getByText(/as it was when the print began/)).toBeTruthy()
    expect(screen.getByText(/Profile: default/)).toBeTruthy()
    expect(screen.queryByTestId('mesh-dialog')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Turn it over' }))
    expect(screen.getByTestId('mesh-dialog')).toBeTruthy()
    fireEvent.click(screen.getByTestId('mesh-close'))
    expect(screen.queryByTestId('mesh-dialog')).toBeNull()
  })

  // MUTATION: draw MeshPreview whenever a mesh field exists, or fall back to a flat bed for the words states -> red.
  it('a bed the printer cannot measure is words and never a picture', async () => {
    const words = "This printer can't measure its bed, so there is no reading for this print. That is not the same as a flat bed."
    answers['job_bed'] = bed({ state: 'unsupported', words, mesh: null, profile: null, whenNote: null })
    render(<BedCard printerId="sv08" printId="p1" hint={hint('unsupported', words)} />)
    expect(screen.getByTestId('bed-words').textContent).toBe(words)
    await waitFor(() => expect(calls.length).toBe(1))
    expect(screen.queryByTestId('mesh-preview')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Turn it over' })).toBeNull()
  })

  it('a bed reading that fails to load is said in words', async () => {
    failures['job_bed'] = 'The hub is not answering.'
    render(<BedCard printerId="sv08" printId="p1" hint={hint('captured')} />)
    await screen.findByText("The bed reading for this print couldn't be loaded just now.")
    expect(screen.queryByTestId('mesh-preview')).toBeNull()
  })
})
