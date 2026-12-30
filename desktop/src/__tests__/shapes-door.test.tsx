// The Make tab's "Start from a basic shape" is a real door now: a button that opens the shapes, not a "Coming next" card.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

const calls: string[] = []
const home = {
  title: 'Make something',
  doors: [
    {
      id: 'new',
      title: 'Build something new',
      blurb: 'Nothing to start from.',
      options: [
        { id: 'ask', title: 'Describe it and let the AI build it', blurb: 'Say it in a sentence.', comingNext: null },
        { id: 'cad', title: 'Start from a basic shape', blurb: 'A box, a cylinder or a tray to begin with.', comingNext: null },
        { id: 'designs', title: 'Your designs, or design by steps', blurb: 'Open one.', comingNext: null },
        { id: 'meshy', title: 'Use your Meshy account', blurb: 'Meshy makes a model.', comingNext: 'Meshy is on PrinterPilot for iPhone. It is coming to this computer next.' },
      ],
    },
  ],
}
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string) => {
    calls.push(cmd)
    if (cmd === 'make_home') return home
    if (cmd === 'cad_words') return new Promise(() => undefined)
    if (cmd === 'shapes_words') return new Promise(() => undefined) // the door is open; the shapes themselves are tested in shapes.test.tsx
    throw new Error(`unexpected command ${cmd}`)
  },
}))

import { MakeClassic as Make } from '../Make'

afterEach(() => cleanup())

describe('the Make tab’s basic-shape door', () => {
  // MUTATION: delete `case 'cad'` from Make.tsx's choose() -> the click does nothing and the test is red.
  it('is a button that opens the shapes, while Meshy is still honestly a "Coming next" card', async () => {
    render(<Make onGo={() => undefined} />)
    fireEvent.click(await screen.findByTestId('make-door-new'))
    expect(screen.queryByTestId('make-soon-cad')).toBeNull()
    expect(screen.getByTestId('make-soon-meshy')).toBeTruthy()
    fireEvent.click(screen.getByTestId('make-option-cad'))
    await waitFor(() => expect(calls).toContain('shapes_words'))
    expect(screen.queryByTestId('make-open-new')).toBeNull()
  })

  // MUTATION: delete `case 'designs'` from Make.tsx's choose() -> red; the workbench's door is a button, not a card.
  it('has a door to your designs and the workbench, which is a button too', async () => {
    calls.length = 0
    render(<Make onGo={() => undefined} />)
    fireEvent.click(await screen.findByTestId('make-door-new'))
    expect(screen.queryByTestId('make-soon-designs')).toBeNull()
    fireEvent.click(screen.getByTestId('make-option-designs'))
    await waitFor(() => expect(calls).toContain('cad_words'))
  })
})
