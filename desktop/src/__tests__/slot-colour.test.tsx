// WAVE 3 (a), (b), (d) on the Mac's printer page: the colour tap, the AMS humidity lines and the run-out words. Rust decides who may be
// tapped and every word (`materials/tests.rs`, `ams/tests.rs`, `filament/tests.rs`); this pins what the screen does with them.
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
let answer: any = { kind: 'sent', response: null }
let filament: unknown = null
let hubRefusal: string | null = null
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any) => {
    calls.push({ cmd, args })
    if (cmd === 'printer_filament') return filament
    if (cmd === 'printer_command') return answer
    if (cmd === 'filament_save_colour') {
      if (hubRefusal) throw new Error(hubRefusal)
      return null
    }
    throw new Error(`unexpected command ${cmd}`)
  },
}))

import Filament from '../Filament'
import type { AmsView, MaterialSwatch, PaletteColour } from '../api'
import { CONFIRM_TIMEOUT_MS, stageOf } from '../slotColour'

const palette: PaletteColour[] = [
  { name: 'Blue', hex: '#0A2989' },
  { name: 'Green', hex: '#00AE42' },
]
const sw = (o: Partial<MaterialSwatch>): MaterialSwatch => ({
  colour: '#00AE42', active: false, text: null, low: null, spoken: 'PLA slot 3', slot: '3', place: 'AMS 1, slot 4', settable: true,
  colourName: 'Green', unconfirmed: true, ...o,
})
const sent = () => calls.filter((c) => c.cmd === 'printer_command')

beforeEach(() => {
  calls.length = 0
  answer = { kind: 'sent', response: null }
  filament = null
  hubRefusal = null
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('the colour tap', () => {
  // MUTANT: draw every dot as a plain span -> no button on a settable reel.
  it('a settable dot is a button and an old hub’s dot is not', async () => {
    render(<Filament printerId="a1" stateKey="idle" expectState="idle" materials={[sw({}), sw({ slot: '4', settable: false, notSettableWhy: "Colour read from the reel's tag" })]} palette={palette} />)
    expect(await screen.findByTestId('swatch-set-3')).toBeTruthy()
    expect(screen.queryByTestId('swatch-set-4')).toBeNull()
    expect(screen.getByTestId('not-settable-4').textContent).toContain("Colour read from the reel's tag")
    cleanup()
    render(<Filament printerId="a1" stateKey="idle" materials={[{ colour: '#112233', active: false, text: null, low: null, spoken: 'PLA slot 0' }]} />)
    await screen.findByTestId('materials-strip')
    expect(screen.queryByTestId('swatch-set-0')).toBeNull()
    expect(screen.queryByTestId('colour-popover')).toBeNull()
  })

  // MUTANT: wait for the printer before changing the dot, or send nothing / the wrong colour.
  it('picking a colour changes the dot and says Saving at once, and sends one slot_colour command', async () => {
    render(<Filament printerId="a1" stateKey="idle" expectState="idle" materials={[sw({})]} palette={palette} />)
    fireEvent.click(await screen.findByTestId('swatch-set-3'))
    expect(screen.getByTestId('colour-popover').textContent).toContain('Colour of AMS 1, slot 4')
    expect(screen.getByTestId('colour-now').textContent).toBe('Now: Green (typed in)')
    fireEvent.click(screen.getByTestId('colour-Blue'))
    expect(screen.getByText('Saving…')).toBeTruthy()
    expect(screen.queryByTestId('colour-popover')).toBeNull()
    const dot = screen.getByTestId('swatch-set-3').querySelector('.material-dot') as HTMLElement
    expect(dot.style.background).toBe('rgb(10, 41, 137)')
    expect(dot.className).toContain('hatched')
    await waitFor(() => expect(sent()).toHaveLength(1))
    expect(sent()[0].args).toMatchObject({ printerId: 'a1', expectState: 'idle', request: { kind: 'slotColour', slot: 3, colourHex: '#0A2989' } })
  })

  // MUTANT: never clear pending -> the spinner stays after the printer reports the colour.
  it('the printer’s own report ends the saving state', async () => {
    const { rerender } = render(<Filament printerId="a1" stateKey="idle" expectState="idle" materials={[sw({})]} palette={palette} />)
    fireEvent.click(await screen.findByTestId('swatch-set-3'))
    fireEvent.click(screen.getByTestId('colour-Blue'))
    await screen.findByText('Saving…')
    rerender(<Filament printerId="a1" stateKey="idle" expectState="idle" materials={[sw({ colour: '#0A2989' })]} palette={palette} />)
    await waitFor(() => expect(screen.queryByText('Saving…')).toBeNull())
    expect(screen.queryByTestId('swatch-failed-3')).toBeNull()
  })

  // MUTANT: no timeout -> the dot stays on the new colour for ever.
  it('with no report in ten seconds the old colour comes back and the row says so, with Try again', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    render(<Filament printerId="a1" stateKey="idle" expectState="idle" materials={[sw({})]} palette={palette} />)
    fireEvent.click(await screen.findByTestId('swatch-set-3'))
    fireEvent.click(screen.getByTestId('colour-Blue'))
    await screen.findByText('Saving…')
    await act(async () => {
      vi.advanceTimersByTime(CONFIRM_TIMEOUT_MS + 50)
    })
    const dot = screen.getByTestId('swatch-set-3').querySelector('.material-dot') as HTMLElement
    expect(dot.style.background).toBe('rgb(0, 174, 66)')
    expect(screen.getByTestId('swatch-failed-3').textContent).toContain("The printer didn't take the new colour")
    expect(screen.getByTestId('swatch-retry-3')).toBeTruthy()
  })

  it('a refusal puts the old colour back straight away, in the hub’s words', async () => {
    answer = { kind: 'refused', message: 'That reel is feeding the print' }
    render(<Filament printerId="a1" stateKey="idle" expectState="idle" materials={[sw({})]} palette={palette} />)
    fireEvent.click(await screen.findByTestId('swatch-set-3'))
    fireEvent.click(screen.getByTestId('colour-Blue'))
    await waitFor(() => expect(screen.getByTestId('swatch-failed-3').textContent).toContain('That reel is feeding the print'))
    expect(screen.queryByText('Saving…')).toBeNull()
  })

  // MUTANT: send before asking mid-print, or ask without the hub's wording.
  it('mid-print it asks first, in Rust’s words, and sends nothing on Not now', async () => {
    const m = sw({ midPrintConfirm: 'Change the colour of AMS 1, slot 4 while the A1 is printing? It does not touch the print.' })
    render(<Filament printerId="a1" stateKey="printing" expectState="printing" materials={[m]} palette={palette} />)
    fireEvent.click(await screen.findByTestId('swatch-set-3'))
    fireEvent.click(screen.getByTestId('colour-Blue'))
    expect(screen.getByTestId('colour-confirm').textContent).toContain('while the A1 is printing? It does not touch the print.')
    expect(sent()).toHaveLength(0)
    fireEvent.click(screen.getByTestId('colour-confirm-no'))
    expect(sent()).toHaveLength(0)
    fireEvent.click(screen.getByTestId('colour-Blue'))
    fireEvent.click(screen.getByTestId('colour-confirm-yes'))
    await waitFor(() => expect(sent()).toHaveLength(1))
    expect(sent()[0].args.customerConfirmed).toBe(true)
    expect(sent()[0].args.expectState).toBe('printing')
  })

  it('a reel the print uses shows no button and the after-the-print sentence', async () => {
    render(<Filament printerId="a1" stateKey="printing" materials={[sw({ settable: false, notSettableWhy: 'Change this colour after the print' })]} palette={palette} />)
    await screen.findByTestId('materials-strip')
    expect(screen.queryByTestId('swatch-set-3')).toBeNull()
    expect(screen.getByTestId('not-settable-3').textContent).toBe('AMS 1, slot 4: Change this colour after the print')
  })

  it('stageOf: done on the report, failed only after the limit', () => {
    const p = { slot: '3', hex: '#0A2989', was: '#00AE42', startedAt: 1000 }
    expect(stageOf(p, '#0a2989', 1001)).toBe('done')
    expect(stageOf(p, '#00AE42', 1000 + CONFIRM_TIMEOUT_MS - 1)).toBe('saving')
    expect(stageOf(p, '#00AE42', 1000 + CONFIRM_TIMEOUT_MS)).toBe('failed')
  })
})

describe('the AMS humidity lines and the run-out words', () => {
  const ams: AmsView = {
    lines: [{ unit: 'AMS 1', text: 'AMS 1 · 46% humidity · 27°C', damp: true, drying: 'Drying: 2 h 10 m left', note: null, spoken: 'x' }],
    footnote: null,
  }
  // MUTANT: never draw the line, or draw "damp" for a line Rust did not call damp.
  it('draws each line above the reels, amber with damp only when Rust says so', async () => {
    render(<Filament printerId="h3c" stateKey="idle" materials={[sw({ settable: false })]} ams={ams} />)
    const line = await screen.findByTestId('ams-line-AMS 1')
    expect(line.textContent).toContain('AMS 1 · 46% humidity · 27°C · damp')
    expect(line.textContent).toContain('Drying: 2 h 10 m left')
    const strip = screen.getByTestId('materials-strip')
    expect(line.compareDocumentPosition(strip) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    cleanup()
    render(<Filament printerId="h3c" stateKey="idle" materials={[sw({ settable: false })]} ams={{ lines: [{ ...ams.lines[0], damp: false, drying: null }], footnote: null }} />)
    expect((await screen.findByTestId('ams-line-AMS 1')).textContent).not.toContain('damp')
  })

  it('an AMS lite shows only the one footnote and no line; an old hub shows nothing', async () => {
    render(<Filament printerId="a1" stateKey="idle" materials={[sw({ settable: false })]} ams={{ lines: [], footnote: 'The AMS lite has no humidity sensor.' }} />)
    expect((await screen.findByTestId('ams-footnote')).textContent).toBe('The AMS lite has no humidity sensor.')
    expect(screen.queryByTestId('ams-lines')).toBeNull()
    cleanup()
    render(<Filament printerId="a1" stateKey="idle" materials={[sw({ settable: false })]} />)
    await screen.findByTestId('materials-strip')
    expect(screen.queryByTestId('ams-footnote')).toBeNull()
  })

  it('shows the run-out sentence beside the reel and the forecast under its figure, in amber and grey', async () => {
    filament = {
      rows: [{
        slotLabel: 'Head 2', spoken: 's', sheet: {}, offer: null,
        reel: { name: 'Red', headline: 'about 80 g left', uncertain: false, tone: 'normal', aside: null, confidenceText: 'counted' },
        forecast: [
          { text: 'Runs out at about 74% of this print (around 03:40)', tone: 'warning', basis: 'the slicer plan' },
          { text: 'About 2 weeks at your usual rate (3 prints)', tone: 'quiet', basis: null },
        ],
      }],
    }
    render(<Filament printerId="u1" stateKey="printing" materials={[sw({ settable: false, runsOut: 'Runs out during this print (around 03:40)' })]} />)
    const f = await screen.findAllByTestId('reel-forecast')
    expect(f.map((e) => e.textContent)).toEqual(['Runs out at about 74% of this print (around 03:40)', 'About 2 weeks at your usual rate (3 prints)'])
    expect(f[0].getAttribute('data-tone')).toBe('warning')
    expect(screen.getByTestId('runs-out-3').textContent).toBe('AMS 1, slot 4: Runs out during this print (around 03:40)')
  })
})

// WAVE 3 (a), SV08 Max: a printer that stores no colour. The hub's reel row carries `hubColours`; the same sheet saves on the hub's own
// record (`filament_save_colour`), sends no printer command, asks no mid-print question, and shows the hub's note under the picker.
describe('a colour saved in PrinterPilot (a printer that stores none)', () => {
  const NOTE = 'Saved in PrinterPilot. The printer does not store colours.'
  const hubDot = (o: Partial<MaterialSwatch> = {}) =>
    sw({ slot: '0', place: 'the loaded reel', colour: '#808080', colourName: 'Grey', unconfirmed: false, savesInHub: true, colourNote: NOTE, ...o })
  const view = (hubColours: MaterialSwatch[]) => ({ rows: [], hubColours, hubPalette: palette })
  const saves = () => calls.filter((c) => c.cmd === 'filament_save_colour')

  // MUTANT: send slot_colour to the printer for a hub dot, or ignore savesInHub -> red.
  it('picking a colour sends the hub save and never a printer command, even mid-print', async () => {
    filament = view([hubDot({ midPrintConfirm: 'Change the colour while the SV08 is printing?' })])
    render(<Filament printerId="sv08" stateKey="printing" expectState="printing" />)
    fireEvent.click(await screen.findByTestId('swatch-set-0'))
    expect(screen.getByTestId('colour-popover').textContent).toContain('Colour of the loaded reel')
    fireEvent.click(screen.getByTestId('colour-Blue'))
    expect(screen.queryByTestId('colour-confirm')).toBeNull()
    await waitFor(() => expect(saves()).toHaveLength(1))
    expect(saves()[0].args).toEqual({ printerId: 'sv08', slot: 0, colourHex: '#0A2989' })
    expect(sent()).toHaveLength(0)
  })

  // MUTANT: drop the note, or show it for a printer that stores the colour.
  it('shows the hub’s note under the picker, and a printer-stored dot has none', async () => {
    filament = view([hubDot()])
    render(<Filament printerId="sv08" stateKey="idle" expectState="idle" materials={[sw({ slot: '5', place: 'AMS 1, slot 6' })]} />)
    fireEvent.click(await screen.findByTestId('swatch-set-0'))
    expect(screen.getByTestId('colour-note').textContent).toBe(NOTE)
    fireEvent.click(screen.getByText('Close'))
    fireEvent.click(screen.getByTestId('swatch-set-5'))
    expect(screen.queryByTestId('colour-note')).toBeNull()
  })

  // MUTANT: wait ten seconds for the printer's report, or swallow the refusal.
  it('a hub refusal comes back in the hub’s words with the old colour', async () => {
    hubRefusal = 'There is no reel in that slot to give a colour to. Add the reel first, then set its colour.'
    filament = view([hubDot()])
    render(<Filament printerId="sv08" stateKey="idle" expectState="idle" />)
    fireEvent.click(await screen.findByTestId('swatch-set-0'))
    fireEvent.click(screen.getByTestId('colour-Blue'))
    await waitFor(() => expect(screen.getByTestId('swatch-failed-0').textContent).toContain('Add the reel first, then set its colour.'))
    expect(screen.queryByText('Saving…')).toBeNull()
    const dot = screen.getByTestId('swatch-set-0').querySelector('.material-dot') as HTMLElement
    expect(dot.style.background).toBe('rgb(128, 128, 128)')
  })

  it('the saved colour is read back from the hub and shown once the save is done', async () => {
    filament = view([hubDot()])
    render(<Filament printerId="sv08" stateKey="idle" expectState="idle" />)
    fireEvent.click(await screen.findByTestId('swatch-set-0'))
    filament = view([hubDot({ colour: '#0A2989', colourName: 'Blue' })])
    fireEvent.click(screen.getByTestId('colour-Blue'))
    await waitFor(() => expect(screen.queryByText('Saving…')).toBeNull())
    const dot = screen.getByTestId('swatch-set-0').querySelector('.material-dot') as HTMLElement
    expect(dot.style.background).toBe('rgb(10, 41, 137)')
    expect(saves()).toHaveLength(1)
  })

  // MUTANT: draw a hub dot (or fall back to settable) when the hub sent no `hubColours`: an old hub must give no colour button.
  it('an old hub that sends no colour fields gives no colour button and no palette', async () => {
    filament = { rows: [] }
    render(<Filament printerId="sv08" stateKey="idle" expectState="idle" materials={[{ colour: '#112233', active: false, text: null, low: null, spoken: 'PLA slot 0' }]} />)
    await screen.findByTestId('materials-strip')
    expect(document.querySelectorAll('[data-testid^="swatch-set-"]').length).toBe(0)
    expect(screen.queryByTestId('colour-popover')).toBeNull()
  })
})
