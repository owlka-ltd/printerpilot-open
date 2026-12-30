// More > Bed mesh and More > Macros on a printer that has neither (a Bambu A1). Each opens its panel on its own, so a
// section that drew nothing left an empty dialog with only a title (found by the Mac UX sweep, SweepMacPrinterPage).
// Now each says so in a sentence, once the hub has answered.
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string) => {
    if (cmd === 'panel_get') return { ok: false, found: false, status: 404, body: null, message: null }
    throw new Error(`unexpected command ${cmd}`)
  },
}))

import { BedMeshSection, MacrosSection } from '../PrinterPanels'

afterEach(() => cleanup())

describe('More panels on a printer without them', () => {
  // MUTATION: return null when neither mesh route exists -> red.
  it('Bed mesh says the printer does not report one', async () => {
    render(<BedMeshSection printerId="a1" info={null} />)
    expect((await screen.findByTestId('bed-mesh-none')).textContent).toBe('This printer does not report a bed mesh.')
  })

  // MUTATION: return null when there are no macros to show -> red.
  it('Macros says there are none it can run', async () => {
    render(<MacrosSection printerId="a1" info={null} onOpenConsole={() => {}} />)
    expect((await screen.findByTestId('macros-none')).textContent).toBe('This printer has no macros PrinterPilot can run.')
  })
})
