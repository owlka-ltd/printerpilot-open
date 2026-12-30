// "Logo from a picture" in Make, a logo's colours and heads in the workbench, and the Spoolman spools on the filament card with
// "Make a preset". The views are Rust's (`cad/flow.rs`, `spool_preset.rs`), pinned there; this pins what the WINDOW sends and when.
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

import { LogoFromPicture } from '../Make'
import { LogoColoursCard } from '../Workbench'
import { Spools } from '../Filament'
import type { LogoColours, SpoolList } from '../api'

const printers = [{ id: 'u1', name: 'Snapmaker U1' }, { id: 'sv08', name: 'SV08 Max' }]
const colours: LogoColours = {
  title: 'Colours and heads',
  rows: [
    { colour: '#FFFFFF', title: 'Colour 1, the backing', head: 'Head 1', reel: 'on Generic PLA (#FFFFFF)', reelColour: '#FFFFFF', words: 'the same colour', far: false, area: '812 mm²' },
    { colour: '#E91E63', title: 'Colour 2', head: 'Head 2', reel: 'on PLA (#1E88E5)', reelColour: '#1E88E5', words: 'which is a different colour', far: true, area: '120 mm²' },
  ],
  now: [{ colour: '#FFFFFF', title: 'Colour 1, the backing', head: 'Head 2', reel: null, reelColour: null, words: null, far: false, area: null }],
  nowTitle: 'What is loaded on Snapmaker U1 now would put them on these heads instead',
  nowNote: null,
  useNow: { step: 'logo', field: 'heads', text: '2,1', label: 'Use the heads for what is loaded on Snapmaker U1 now' },
  notes: ['Nothing narrower than 0.8 mm prints.'],
  changeHint: 'Type head numbers in colour order.',
}
const spools: SpoolList = {
  heading: 'Spoolman',
  note: null,
  spools: [
    { id: 7, title: 'Polymaker PolyTerra Charcoal', subtitle: 'PLA · 640 g left · spool #7', colour: '#333333', button: 'Make a preset', whyNot: null, presetName: null },
    { id: 8, title: 'Elegoo Mystery', subtitle: 'spool #8', colour: null, button: null, whyNot: 'Spoolman does not say what material this is.', presetName: null },
  ],
}

beforeEach(() => {
  calls.length = 0
  handlers = {
    printers: () => printers,
    cad_make_logo: () => ({ designId: 'd1' }),
    cad_logo_colours: () => colours,
    spoolman_spools: () => spools,
    spool_make_preset: () => ({
      title: 'Preset made', name: 'Polymaker PLA Charcoal (spool #7)', basedOn: 'Based on OrcaSlicer’s “Polymaker PLA”',
      set: ['Nozzle temperature: 215 (from Spoolman)'], notes: ['Spoolman’s bed of 45 C was set as 50 C.'], whereText: 'It is in My presets for SV08 Max.',
    }),
  }
})
afterEach(cleanup)
const sent = (cmd: string) => calls.filter((c) => c.cmd === cmd)
const last = (cmd: string) => sent(cmd)[sent(cmd).length - 1]

describe('Logo from a picture', () => {
  // MUTATION: send the logo on file choice (before the click), drop the bytes, or ignore the chosen printer -> red.
  it('sends the picture, its name, the width and the printer once, on the click, and opens the design', async () => {
    const made: string[] = []
    render(<LogoFromPicture onBack={() => {}} onMade={(id) => made.push(id)} />)
    await waitFor(() => expect((screen.getByTestId('make-logo-printer') as HTMLSelectElement).value).toBe('u1'))
    const svg = new File(['<svg/>'], 'owl.svg', { type: 'image/svg+xml' })
    fireEvent.change(screen.getByTestId('make-logo-file'), { target: { files: [svg] } })
    expect((screen.getByTestId('make-logo-name') as HTMLInputElement).value).toBe('owl')
    fireEvent.change(screen.getByTestId('make-logo-printer'), { target: { value: 'sv08' } })
    expect(sent('cad_make_logo')).toHaveLength(0)
    fireEvent.click(screen.getByTestId('make-logo-go'))
    await waitFor(() => expect(made).toEqual(['d1']))
    expect(sent('cad_make_logo')).toHaveLength(1)
    const a = sent('cad_make_logo')[0].args
    expect(a.name).toBe('owl')
    expect(a.width).toBe(80)
    expect(a.printerId).toBe('sv08')
    expect(a.bytes).toEqual(Array.from(new TextEncoder().encode('<svg/>')))
  })

  // MUTATION: drop `disabled={!file ...}` -> red.
  it('cannot be made without a picture', async () => {
    render(<LogoFromPicture onBack={() => {}} onMade={() => {}} />)
    expect((screen.getByTestId('make-logo-go') as HTMLButtonElement).disabled).toBe(true)
  })
})

describe('a logo\'s colours in the workbench', () => {
  // MUTATION: make "use the heads" call anything but the edit callback (e.g. save), or drop the far-reel words -> red.
  it('lists each colour on its head and offers the reels loaded now as an edit', async () => {
    const used: unknown[] = []
    render(<LogoColoursCard head="r2" locked={false} onUse={(u) => used.push(u)} />)
    expect((await screen.findByTestId('cad-logo-colour-1')).textContent).toContain('which is a different colour')
    expect(screen.getByTestId('cad-logo-colour-0').textContent).toContain('Head 1')
    await waitFor(() => expect(last('cad_logo_colours').args).toEqual({ printerId: 'u1', printerName: 'Snapmaker U1' }))
    fireEvent.click(screen.getByTestId('cad-logo-use-now'))
    expect(used).toEqual([{ step: 'logo', field: 'heads', text: '2,1', label: 'Use the heads for what is loaded on Snapmaker U1 now' }])
    fireEvent.change(screen.getByTestId('cad-logo-printer'), { target: { value: 'sv08' } })
    await waitFor(() => expect(last('cad_logo_colours').args).toEqual({ printerId: 'sv08', printerName: 'SV08 Max' }))
  })

  // MUTATION: draw the card for a design that is not a logo (Rust answers null) -> red.
  it('is absent for a design that is not a logo', async () => {
    handlers.cad_logo_colours = () => null
    const { container } = render(<LogoColoursCard head="r1" locked={false} onUse={() => {}} />)
    await waitFor(() => expect(sent('cad_logo_colours').length).toBeGreaterThan(0))
    expect(container.textContent).toBe('')
  })
})

describe('Spoolman spools on the filament card', () => {
  // MUTATION: send the preset for the wrong spool, offer a button where the hub said why not, or drop the notes -> red.
  it('lists the spools, makes ONE preset from the pressed spool, and shows the notes and where it is', async () => {
    render(<Spools printerId="sv08" printerName="SV08 Max" />)
    await screen.findByTestId('spoolman-card')
    expect(screen.queryByTestId('spool-make-8')).toBeNull()
    expect(screen.getByTestId('spool-why-8').textContent).toBe('Spoolman does not say what material this is.')
    fireEvent.click(screen.getByTestId('spool-make-7'))
    const made = await screen.findByTestId('spool-made-7')
    expect(made.textContent).toContain('bed of 45 C was set as 50 C')
    expect(made.textContent).toContain('It is in My presets for SV08 Max.')
    expect(sent('spool_make_preset')).toHaveLength(1)
    expect(sent('spool_make_preset')[0].args).toEqual({ printerId: 'sv08', printerName: 'SV08 Max', spoolId: 7 })
  })

  // MUTATION: draw the card when Rust says there is no Spoolman (null) -> red.
  it('is absent when the printer has no Spoolman', async () => {
    handlers.spoolman_spools = () => null
    const { container } = render(<Spools printerId="u1" printerName="Snapmaker U1" />)
    await waitFor(() => expect(sent('spoolman_spools')).toHaveLength(1))
    expect(container.textContent).toBe('')
  })
})
