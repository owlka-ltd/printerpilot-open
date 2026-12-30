// The Make tab's Meshy door: a real button when the hub says Meshy is available (Rust leaves the option out otherwise), never a
// "Coming next" card and never an "add a key" prompt.
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

const withMeshy = {
  title: 'Make something',
  doors: [
    {
      id: 'new',
      title: 'Build something new',
      blurb: 'Nothing to start from.',
      options: [
        { id: 'ask', title: 'Describe it and let the AI build it', blurb: 'x', comingNext: null },
        { id: 'meshy', title: 'Use your Meshy account', blurb: 'Meshy makes a model from a description.', comingNext: null },
      ],
    },
  ],
}
let offered = true
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string) => {
    if (cmd === 'make_home') return offered ? withMeshy : { ...withMeshy, doors: [{ ...withMeshy.doors[0], options: withMeshy.doors[0].options.filter((o) => o.id !== 'meshy') }] }
    if (cmd === 'meshy_form') return { title: 'Describe what you want to make.', intro: '', placeholder: '', examples: [], maxChars: 800, submitLabel: 'Make it', startingText: '', checkAgainstLabel: '', showPrinterPicker: false, printers: [], defaultPrinter: null, }
    if (cmd === 'meshy_resume') return null
    return null
  },
}))
import { MakeClassic as Make } from '../Make'

afterEach(cleanup)

describe('the Meshy door', () => {
  // MUTATION: delete the `case 'meshy'` branch in Make.tsx -> red; make Rust give the option a comingNext again -> the card test is red in make/tests.rs.
  it('is a button that opens the Meshy screen, with no Coming next card', async () => {
    render(<Make onGo={() => {}} />)
    fireEvent.click(await screen.findByTestId('make-door-new'))
    expect(screen.queryByTestId('make-soon-meshy')).toBeNull()
    fireEvent.click(await screen.findByTestId('make-option-meshy'))
    expect(await screen.findByTestId('meshy-screen')).toBeTruthy()
    expect((await screen.findByTestId('meshy-form')).textContent).toContain('Describe what you want to make.')
    fireEvent.click(screen.getByTestId('meshy-back'))
    // Back lands on the door it came from, where the option is still a button.
    expect(await screen.findByTestId('make-option-meshy')).toBeTruthy()
  })
})

describe('the Meshy door when the hub says it is not available', () => {
  // MUTATION: draw a card or a hint for a door Rust left out (e.g. hard-code the option in Make.tsx) -> red.
  it('is absent: no button, no card, no word about Meshy or a key', async () => {
    offered = false
    render(<Make onGo={() => {}} />)
    fireEvent.click(await screen.findByTestId('make-door-new'))
    await screen.findByTestId('make-option-ask')
    expect(screen.queryByTestId('make-option-meshy')).toBeNull()
    expect(screen.queryByTestId('make-soon-meshy')).toBeNull()
    expect(document.body.textContent?.toLowerCase()).not.toMatch(/meshy|api key/)
    offered = true
  })
})
