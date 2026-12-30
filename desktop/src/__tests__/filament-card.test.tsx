// The filament card on the printer page and its correct sheet (the phone's `FilamentLeftRows` / `FilamentCorrectSheet`).
// The view is what `filament::view` returns; its words and figures are pinned in Rust (`filament/tests.rs`). This pins
// what the screen does with it: draws it, hides itself for a hub without the route, sends the two writes with what was
// typed, and reads again afterwards.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

type Call = { cmd: string; args: Record<string, unknown> }
const calls: Call[] = []
let answers: Array<unknown | Error> = []
let writeFails: string | null = null

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: Record<string, unknown>) => {
    calls.push({ cmd, args })
    if (cmd === 'printer_filament') {
      const a = answers.length > 1 ? answers.shift() : answers[0]
      if (a instanceof Error) throw a
      return a
    }
    if (cmd === 'filament_weigh' || cmd === 'filament_add_reel' || cmd === 'filament_fullness') {
      if (writeFails) throw writeFails
      return undefined
    }
    throw new Error(`unexpected command ${cmd}`)
  },
}))

import Filament from '../Filament'

const weighSheet = {
  title: 'Correct this reel', slot: 0, reelId: 'reel-9', reelName: 'Overture PLA', headline: 'about 300 g left (100 m), give or take 9 g',
  confidenceText: 'Counted from finished prints.', heading: 'Put it on the kitchen scales', intro: 'A weight you measured beats anything.',
  gramsLabel: 'Filament left', gramsNote: 'That is the filament alone.', materialLabel: null, button: 'Save this weight', busyButton: 'Saving…',
}
const newSheet = {
  title: 'New reel', slot: 0, reelId: null, reelName: null, headline: null, confidenceText: null, heading: 'The reel that is loaded',
  intro: 'Say what it is.', gramsLabel: 'Starting weight (optional)', gramsNote: null, materialLabel: 'Material, for example PLA',
  button: 'Add this reel', busyButton: 'Saving…',
}
const reelView = (headline: string, uncertain = false) => ({
  rows: [{
    slotLabel: null,
    reel: { name: 'Overture PLA', headline, uncertain, tone: uncertain ? 'warning' : 'normal', aside: uncertain ? 'Last worked out at about 412 g; that is not the answer, only what the count had got to.' : null, confidenceText: 'Counted from finished prints.' },
    offer: null, spoken: `Overture PLA. ${headline}. Counted from finished prints.`, sheet: weighSheet,
  }],
})
const offerView = {
  rows: [{ slotLabel: null, reel: null, offer: { title: 'No reel set up', note: null, action: 'Add one' }, spoken: 'This printer has no reel set up. Add one to track what is left.', sheet: newSheet }],
}

beforeEach(() => {
  calls.length = 0
  answers = []
  writeFails = null
})
afterEach(() => cleanup())
const sent = (cmd: string) => calls.filter((c) => c.cmd === cmd)

describe('the filament card', () => {
  // MUTATION: drop the `if (!view) return null` -> the card shows for a hub without the route -> red.
  it('is not there when the hub has no filament route, and not there when the read fails', async () => {
    answers = [null]
    const { container } = render(<Filament printerId="u1" stateKey="Idle" />)
    await waitFor(() => expect(sent('printer_filament').length).toBe(1))
    expect(container.textContent).toBe('')
    cleanup()
    answers = [new Error('hub down')]
    const again = render(<Filament printerId="u1" stateKey="Idle" />)
    await waitFor(() => expect(sent('printer_filament').length).toBe(2))
    expect(again.container.textContent).toBe('')
  })

  // MUTATION: render the headline from anything but `row.reel.headline` (e.g. a number) -> red.
  it('draws what Rust decided: a figure with the hubs sentence, and an unknown reel with no number', async () => {
    answers = [reelView('Not known', true)]
    render(<Filament printerId="u1" stateKey="Idle" />)
    await screen.findByText('Overture PLA')
    expect(screen.getByText('Not known')).toBeTruthy()
    expect(screen.getByText(/Last worked out at about 412 g; that is not the answer/)).toBeTruthy()
    expect(screen.getByText('Counted from finished prints.')).toBeTruthy()
    const headline = screen.getByText('Not known')
    expect(/\d/.test(headline.textContent ?? '')).toBe(false)
  })

  it('offers "Add one" when nothing is tracked', async () => {
    answers = [offerView]
    render(<Filament printerId="u1" stateKey="Idle" />)
    await screen.findByText('Add one')
    expect(screen.getByText(/No reel set up/)).toBeTruthy()
  })

  // MUTATION: send `grams` under another argument name, or skip the re-read -> red.
  it('weighs a reel with what was typed, then reads the card again', async () => {
    answers = [reelView('about 300 g left (100 m), give or take 9 g'), reelView('about 250 g left (83 m), give or take 5 g')]
    render(<Filament printerId="u1" stateKey="Idle" />)
    fireEvent.click(await screen.findByText('Overture PLA'))
    const save = screen.getByText('Save this weight') as HTMLButtonElement
    expect(save.disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('Filament left'), { target: { value: ' 250 ' } })
    expect(save.disabled).toBe(false)
    fireEvent.click(save)
    await waitFor(() => expect(sent('filament_weigh').length).toBe(1))
    expect(sent('filament_weigh')[0].args).toEqual({ reelId: 'reel-9', grams: ' 250 ' })
    await screen.findByText('about 250 g left (83 m), give or take 5 g')
    expect(screen.queryByTestId('filament-sheet')).toBeNull()
    expect(sent('printer_filament').length).toBe(2)
  })

  // MUTATION: leave `slot` or `printerId` out of the call -> red.
  it('adds a reel with material, optional weight, printer and slot, then reads again', async () => {
    answers = [offerView, reelView('about 800 g left (270 m), give or take 40 g')]
    render(<Filament printerId="sv08" stateKey="Idle" />)
    fireEvent.click(await screen.findByText('Add one'))
    const add = screen.getByText('Add this reel') as HTMLButtonElement
    expect(add.disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('Material, for example PLA'), { target: { value: 'PETG' } })
    fireEvent.change(screen.getByLabelText('Starting weight (optional)'), { target: { value: '800' } })
    fireEvent.click(add)
    await waitFor(() => expect(sent('filament_add_reel').length).toBe(1))
    expect(sent('filament_add_reel')[0].args).toEqual({ printerId: 'sv08', slot: 0, material: 'PETG', grams: '800' })
    await screen.findByText('about 800 g left (270 m), give or take 40 g')
    expect(sent('printer_filament').length).toBe(2)
  })

  it('keeps the sheet open and quotes the refusal when the write fails, without reading again', async () => {
    answers = [reelView('about 300 g left (100 m), give or take 9 g')]
    writeFails = 'That is more filament than the 1000 g this reel started with.'
    render(<Filament printerId="u1" stateKey="Idle" />)
    fireEvent.click(await screen.findByText('Overture PLA'))
    fireEvent.change(screen.getByLabelText('Filament left'), { target: { value: '5000' } })
    fireEvent.click(screen.getByText('Save this weight'))
    await screen.findByText(/more filament than the 1000 g/)
    expect(screen.getByTestId('filament-sheet')).toBeTruthy()
    expect(sent('printer_filament').length).toBe(1)
  })

  it('reads again when the printer changes state', async () => {
    answers = [offerView]
    const { rerender } = render(<Filament printerId="u1" stateKey="Printing" />)
    await screen.findByText('Add one')
    rerender(<Filament printerId="u1" stateKey="Idle" />)
    await waitFor(() => expect(sent('printer_filament').length).toBe(2))
  })
})

const askedView = {
  rows: [{
    slotLabel: 'Slot 2', reel: null, offer: { title: 'Overture', note: 'not tracked', action: 'Track it' }, spoken: 'Slot 2 has Overture loaded.', sheet: newSheet,
    fullness: { question: 'How full is this reel?', slot: 2, choices: [{ fraction: 1, label: 'Full' }, { fraction: 0.75, label: '¾' }, { fraction: 0.5, label: '½' }, { fraction: 0.25, label: '¼' }] },
  }],
}
const countedView = reelView('about 750 g left (250 m), give or take 40 g')

describe('how full is this reel (a reel set on the printer)', () => {
  // MUTATION: draw the line without checking `row.fullness` (always) or never -> red here or in the next test.
  it('shows the question with the hubs four choices, and sends the tapped fraction with printer and slot, then reads again', async () => {
    answers = [askedView, countedView]
    render(<Filament printerId="u1" stateKey="Idle" />)
    expect(await screen.findByText('How full is this reel?')).toBeTruthy()
    for (const l of ['Full', '¾', '½', '¼']) expect(screen.getByText(l)).toBeTruthy()
    fireEvent.click(screen.getByText('¾'))
    await waitFor(() => expect(sent('filament_fullness').length).toBe(1))
    expect(sent('filament_fullness')[0].args).toEqual({ answer: { printerId: 'u1', slot: 2, fraction: 0.75 } })
    await screen.findByText('about 750 g left (250 m), give or take 40 g')
    expect(screen.queryByText('How full is this reel?')).toBeNull()
    expect(sent('printer_filament').length).toBe(2)
  })

  it('shows nothing for a reel the hub does not ask about, or an older hub with no field', async () => {
    answers = [offerView]
    render(<Filament printerId="u1" stateKey="Idle" />)
    await screen.findByText('Add one')
    expect(screen.queryByText('How full is this reel?')).toBeNull()
  })

  // MUTATION: swallow the error, or reword it -> red.
  it('quotes the hubs refusal verbatim and keeps the line so it can be tried again', async () => {
    answers = [askedView]
    writeFails = 'Slot 2 already has a reel. Weigh that reel instead.'
    render(<Filament printerId="u1" stateKey="Idle" />)
    fireEvent.click(await screen.findByText('Full'))
    expect(await screen.findByText(/Slot 2 already has a reel\. Weigh that reel instead\./)).toBeTruthy()
    expect(screen.getByText('How full is this reel?')).toBeTruthy()
    expect(sent('printer_filament').length).toBe(1)
  })
})
