// The swatch strip at the top of the filament card (the phone's `MaterialsStrip`). Rust decides the colours, the
// words and which dot is ringed (`materials/tests.rs`); this pins what the screen does with them.
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

let filament: unknown = null
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string) => {
    if (cmd === 'printer_filament') return filament
    throw new Error(`unexpected command ${cmd}`)
  },
}))

import Filament from '../Filament'
import type { MaterialSwatch } from '../api'

afterEach(() => cleanup())
const sw = (o: Partial<MaterialSwatch>): MaterialSwatch => ({ colour: '#112233', active: false, text: null, low: null, spoken: 'PLA slot 0', ...o })

describe('the materials strip', () => {
  // MUTATION: render nothing for the strip (or drop the `materials.length > 0` guard on the card) -> red.
  it('draws the card from the printer’s materials even when the hub has no reel route', async () => {
    filament = null
    render(<Filament printerId="u1" stateKey="Idle" materials={[sw({})]} />)
    expect(await screen.findByTestId('materials-strip')).toBeTruthy()
    expect(screen.getByTestId('filament-card')).toBeTruthy()
  })

  // MUTATION: change the guard to `!view` alone -> red.
  it('is absent entirely with no materials and no reel answer', async () => {
    filament = null
    const { container } = render(<Filament printerId="u1" stateKey="Idle" />)
    await waitFor(() => expect(container.textContent).toBe(''))
  })

  it('shows a strip above the reel rows when both exist', async () => {
    filament = { rows: [{ slotLabel: null, reel: null, offer: { title: 'No reel set up', note: null, action: 'Add one' }, spoken: 'x', sheet: {} }] }
    render(<Filament printerId="u1" stateKey="Idle" materials={[sw({})]} />)
    await screen.findByText('No reel set up')
    const card = screen.getByTestId('filament-card')
    const strip = screen.getByTestId('materials-strip')
    expect(card.contains(strip)).toBe(true)
    expect(strip.compareDocumentPosition(screen.getByText('No reel set up')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  // MUTATION: use a fixed colour, or sort the swatches -> red.
  it('paints each dot with the colour Rust gave, in the order given, and rings only the active one', async () => {
    filament = null
    render(
      <Filament
        printerId="u1"
        stateKey="Idle"
        materials={[
          sw({ colour: '#FF0000', spoken: 'Red slot 0' }),
          sw({ colour: '#8A8A93', active: true, spoken: 'Filament slot 1, in use' }),
          sw({ colour: '#00FF00', spoken: 'Green slot 2' }),
        ]}
      />,
    )
    const dots = await screen.findAllByRole('img')
    expect(dots.map((d) => d.getAttribute('aria-label'))).toEqual(['Red slot 0', 'Filament slot 1, in use', 'Green slot 2'])
    expect(dots.map((d) => (d.firstElementChild as HTMLElement).style.background)).toEqual(['rgb(255, 0, 0)', 'rgb(138, 138, 147)', 'rgb(0, 255, 0)'])
    expect(dots.map((d) => d.getAttribute('data-active'))).toEqual(['false', 'true', 'false'])
  })

  // MUTATION: show `low` when null, or drop the text node -> red.
  it('writes the type beside a lone dot and a low reading beside a crowded one, and nothing otherwise', async () => {
    filament = null
    render(<Filament printerId="u1" stateKey="Idle" materials={[sw({ text: 'PLA 62%' })]} />)
    expect(await screen.findByText('PLA 62%')).toBeTruthy()
    cleanup()
    const { container } = render(<Filament printerId="u1" stateKey="Idle" materials={[sw({ low: '7%' }), sw({})]} />)
    await screen.findByText('7%')
    expect(container.querySelectorAll('.material-low').length).toBe(1)
    expect(container.querySelectorAll('.material-text').length).toBe(0)
  })
})

describe('reels the hub did not read (robustness 2026-12-13)', () => {
  // MUTATION: ignore `unconfirmed` in MaterialsStrip -> red (a typed-in colour looks as sure as a read one).
  it('draws a typed-in colour hatched and says so once; a read colour is plain', async () => {
    filament = null
    render(<Filament printerId="u1" stateKey="Idle" materials={[sw({ colour: '#CC2222', unconfirmed: true }), sw({ colour: '#2222CC' })]} />)
    const dots = (await screen.findByTestId('materials-strip')).querySelectorAll('.material-dot')
    expect(dots[0].className).toContain('hatched')
    expect(dots[1].className).not.toContain('hatched')
    expect(screen.getByTestId('materials-typed-in').textContent).toContain('colour typed in, not read')
    expect(screen.queryByTestId('materials-unverified')).toBeNull()
  })

  it('says "Not confirmed yet" for an unverified slot and nothing for an ordinary strip', async () => {
    filament = null
    const { rerender } = render(<Filament printerId="u1" stateKey="Idle" materials={[sw({ unverified: true })]} />)
    expect((await screen.findByTestId('materials-unverified')).textContent).toContain('Not confirmed yet')
    rerender(<Filament printerId="u1" stateKey="Idle" materials={[sw({})]} />)
    expect(screen.queryByTestId('materials-unverified')).toBeNull()
    expect(screen.queryByTestId('materials-typed-in')).toBeNull()
  })
})
