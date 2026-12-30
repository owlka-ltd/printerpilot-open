// SEVERAL AI-WRITTEN DESIGNS TO CHOOSE FROM (`DesignOptions.tsx`, the twin of the phone's `CadDesignOptionsView`). Rust decides what the
// sentences are and which numbers can be chosen (`design_options.rs`); this pins what the screen does with the views it is given: one
// ask per press, a picture asked for each option, ONE choose however often the button is pressed, a refusal in the hub's words,
// and a set nobody chose thrown away on "none of these" and on leaving.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { AskOptionChosen, AskOptions, AskOptionsWords } from '../api'

type Call = { cmd: string; args: Record<string, unknown> }
const calls: Call[] = []
const of = (cmd: string) => calls.filter((c) => c.cmd === cmd)

const words: AskOptionsWords = {
  title: 'A few designs to choose from',
  intro: 'Describe the part.',
  placeholder: 'A desk tidy for pens and sticky notes',
  examples: ['A stand for my phone'],
  askLabel: 'Show me designs',
  askingLabel: 'Designing…',
  doorLabel: 'Show me a few to choose from',
  working: 'Your Mac is writing several designs. This takes a few minutes.',
  refusedTitle: 'No designs this time',
  differentLabel: 'What should be different? (optional)',
  differentPlaceholder: 'Taller, with a slot for a phone',
  noneLabel: 'None of these',
  chooseLabel: 'Start from this one',
  choosingLabel: 'Starting…',
  pictureFailed: 'The picture could not be drawn.',
  noStepsNote: 'The AI wrote this design as a program, so it has no steps to change one at a time.',
}
const offer: AskOptions = {
  offered: true,
  message: 'Built and checked 3 different designs for that.',
  optionSet: 'os-1',
  options: [
    { n: 1, title: 'Flat tray', size: '60 × 40 × 6 mm', approach: 'One way.', summary: 'It should print well.' },
    { n: 2, title: 'Upright tower', size: '20 × 20 × 70 mm', approach: null, summary: null },
    { n: 3, title: 'Round pot', size: '50 × 50 × 40 mm', approach: null, summary: null },
  ],
  notes: [],
  questions: ['How thick are the sticky notes?'],
  question: 'Is any of these close enough to start from?',
  otherwise: 'If none of them is close, what should I do differently?',
}
const chosen: AskOptionChosen = { design: 'upright-tower-dcfc3f', name: 'Upright tower', message: 'Started from option 2: Upright tower.', hasSteps: false, note: words.noStepsNote }

let caps: unknown = { aiReady: true, aiNote: null, designCan: null, designCannot: [] }
let askAnswer: () => Promise<AskOptions> = async () => offer
let printers: unknown[] = []
let chooseAnswer: () => Promise<AskOptionChosen> = async () => chosen
let pictureAnswer: (n: number) => Promise<unknown> = async (n) => ({ id: String(n), part: {}, frame: {} })

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: Record<string, unknown>) => {
    calls.push({ cmd, args })
    if (cmd === 'ask_options_words') return words
    if (cmd === 'printers') return printers
    if (cmd === 'ask_design') return { made: false, message: 'no', design: null }
    if (cmd === 'ask_capabilities') return caps
    if (cmd === 'ask_options') return askAnswer()
    if (cmd === 'ask_option_picture') return pictureAnswer(args.n as number)
    if (cmd === 'ask_option_choose') return chooseAnswer()
    if (cmd === 'ask_options_discard') return undefined
    throw new Error(`unexpected command ${cmd}`)
  },
}))
vi.mock('../shapeThumbs', () => ({ drawPicture: async (p: { id: string }) => `data:image/png;base64,option-${p.id}` }))
// The workbench has its own tests (workbench.test.tsx); here it only has to be handed the design the choice made.
vi.mock('../Workbench', () => ({ WorkbenchDoor: ({ open }: { open: { id: string } }) => <div data-testid="workbench-stub">{open.id}</div> }))

import DesignOptions from '../DesignOptions'
import { DescribeIt } from '../Ask'

beforeEach(() => {
  calls.length = 0
  caps = { aiReady: true, aiNote: null, designCan: null, designCannot: [] }
  askAnswer = async () => offer
  printers = []
  localStorage.clear()
  chooseAnswer = async () => chosen
  pictureAnswer = async (n) => ({ id: String(n), part: {}, frame: {} })
})
afterEach(() => cleanup())

async function asked(request = 'A desk tidy') {
  render(<DesignOptions request={request} onBack={() => undefined} />)
  fireEvent.click(await screen.findByTestId('options-ask'))
  await screen.findByTestId('options-offered')
}

describe('asking for several designs', () => {
  // MUTATION: drop the `busy.current` check in ask() AND the `canAsk` disable -> two presses send two asks, red.
  it('sends one ask for the words in the box, however often the button is pressed', async () => {
    let release: (o: AskOptions) => void = () => undefined
    askAnswer = () => new Promise<AskOptions>((r) => (release = r))
    render(<DesignOptions request="  A desk tidy " onBack={() => undefined} />)
    const button = await screen.findByTestId('options-ask')
    fireEvent.click(button)
    fireEvent.click(button)
    fireEvent.click(button)
    await screen.findByTestId('options-working')
    expect(of('ask_options')).toEqual([{ cmd: 'ask_options', args: { request: '  A desk tidy ', answers: null, printerId: null } }])
    release(offer)
    await screen.findByTestId('options-offered')
    expect(of('ask_options')).toHaveLength(1)
  })

  // MUTATION: drop the `!request.trim()` in canAsk -> an empty box asks the model, red.
  it('asks nothing for an empty box', async () => {
    render(<DesignOptions request="   " onBack={() => undefined} />)
    const button = (await screen.findByTestId('options-ask')) as HTMLButtonElement
    expect(button.disabled).toBe(true)
    fireEvent.click(button)
    expect(of('ask_options')).toHaveLength(0)
  })

  // MUTATION: draw only the first option, or skip the picture call -> red.
  it('shows every option with its title, its measured size and its words, and asks for each one\'s picture', async () => {
    await asked()
    for (const o of offer.options) {
      expect(screen.getByTestId(`option-${o.n}`).textContent).toContain(o.title)
      expect(screen.getByTestId(`option-size-${o.n}`).textContent).toBe(o.size)
    }
    expect(screen.getByText('One way.')).toBeTruthy()
    expect(screen.getByText('It should print well.')).toBeTruthy()
    await waitFor(() => expect(of('ask_option_picture')).toHaveLength(3))
    expect(of('ask_option_picture').map((c) => c.args)).toEqual([1, 2, 3].map((n) => ({ optionSet: 'os-1', n })))
    await waitFor(() => expect(document.querySelectorAll('img').length).toBe(3))
  })

  it('shows the hub\'s question and its closing line, and says nothing in a bare yes or no', async () => {
    await asked()
    expect(screen.getByTestId('options-question').textContent).toBe('Is any of these close enough to start from?')
    expect(screen.getByText(/How thick are the sticky notes/)).toBeTruthy()
    expect(screen.getByText('If none of them is close, what should I do differently?')).toBeTruthy()
  })

  // MUTATION: swallow the picture error in loadPictures -> the option shows a spinner for ever, red.
  it('a picture that cannot be drawn is a sentence on that option only, and the others are still drawn', async () => {
    pictureAnswer = async (n) => {
      if (n === 2) throw new Error('The picture could not be drawn.')
      return { id: String(n), part: {}, frame: {} }
    }
    await asked()
    expect((await screen.findByTestId('option-picture-problem-2')).textContent).toBe('The picture could not be drawn.')
    await waitFor(() => expect(document.querySelectorAll('img').length).toBe(2))
    expect(of('ask_option_picture')).toHaveLength(3)
  })

  // MUTATION: show `phase.message` only when it is non-empty / replace it with a sentence of the screen's own -> red.
  it('none got through: the hub\'s own sentence under the phone\'s title, and the box asks what to do differently', async () => {
    askAnswer = async () => ({ ...offer, offered: false, optionSet: null, options: [], message: 'None of the designs I wrote would print, so I am not showing any. Nothing was made.' })
    render(<DesignOptions request="A desk tidy" onBack={() => undefined} />)
    fireEvent.click(await screen.findByTestId('options-ask'))
    const refused = await screen.findByTestId('options-refused')
    expect(refused.textContent).toContain('No designs this time')
    expect(refused.textContent).toContain('None of the designs I wrote would print, so I am not showing any. Nothing was made.')
    // asking again carries what the customer wants different
    askAnswer = async () => offer
    fireEvent.change(await screen.findByTestId('options-answers'), { target: { value: 'Taller' } })
    fireEvent.click(screen.getByTestId('options-ask'))
    await screen.findByTestId('options-offered')
    expect(of('ask_options').map((c) => c.args.answers)).toEqual([null, 'Taller'])
  })

  // MUTATION: replace `message(e)` in the ask's catch with a sentence of the screen's own -> red.
  it('a refused ask is shown in the hub\'s words, fix and rejected lines included', async () => {
    const hubs = 'No AI is set up on this hub, so I cannot write designs. Sign in to Claude on the Mac running the hub.\nThe brief is too short to design from.'
    askAnswer = async () => {
      throw hubs
    }
    render(<DesignOptions request="A desk tidy" onBack={() => undefined} />)
    fireEvent.click(await screen.findByTestId('options-ask'))
    const failed = await screen.findByTestId('options-failed')
    expect(failed.textContent).toBe(hubs)
    expect((screen.getByTestId('options-ask') as HTMLButtonElement).disabled).toBe(false)
  })

  it('never asks for an AI key', async () => {
    await asked()
    expect(document.body.textContent?.toLowerCase()).not.toMatch(/api key|paste your key|enter your key/)
    expect(document.querySelector('input[type=password]')).toBeNull()
  })

  // MUTATION: delete the `caps && !caps.aiReady` note from DesignOptions.tsx -> red; add any field for a key -> the test above is red.
  it('shows the hub\'s own note under the box when no AI is set up on the Mac, and still no field for a key', async () => {
    caps = { aiReady: false, aiNote: 'Sign in to Claude on the Mac running the hub to let it write designs.', designCan: null, designCannot: [] }
    render(<DesignOptions request="" onBack={() => undefined} />)
    expect((await screen.findByTestId('options-ai-note')).textContent).toBe('Sign in to Claude on the Mac running the hub to let it write designs.')
    expect(document.querySelectorAll('input').length).toBe(0)
  })
})

describe('choosing one', () => {
  // MUTATION: drop the `busy.current` guard AND the `choosing !== null` check in choose() -> three presses send three, red.
  it('sends exactly one choose however often the button is pressed, then opens the design in the workbench with the hub\'s reason for no steps', async () => {
    let release: (c: AskOptionChosen) => void = () => undefined
    chooseAnswer = () => new Promise<AskOptionChosen>((r) => (release = r))
    await asked()
    const button = screen.getByTestId('option-choose-2')
    fireEvent.click(button)
    fireEvent.click(button)
    fireEvent.click(screen.getByTestId('option-choose-3'))
    await waitFor(() => expect(screen.getByTestId('option-choose-2').textContent).toBe('Starting…'))
    expect(of('ask_option_choose')).toEqual([{ cmd: 'ask_option_choose', args: { optionSet: 'os-1', n: 2 } }])
    release(chosen)
    expect((await screen.findByTestId('workbench-stub')).textContent).toBe('upright-tower-dcfc3f')
    expect(screen.getByTestId('options-chosen-message').textContent).toBe('Started from option 2: Upright tower.')
    expect(screen.getByTestId('options-no-steps-note').textContent).toBe(words.noStepsNote)
    expect(of('ask_option_choose')).toHaveLength(1)
  })

  // MUTATION: render the note whether or not Rust sent one -> a design with steps carries the "program" sentence, red.
  it('a design made of steps opens with no note', async () => {
    chooseAnswer = async () => ({ ...chosen, hasSteps: true, note: null })
    await asked()
    fireEvent.click(screen.getByTestId('option-choose-1'))
    await screen.findByTestId('workbench-stub')
    expect(screen.queryByTestId('options-no-steps-note')).toBeNull()
  })

  // MUTATION: clear the offer on a failed choose -> the customer cannot try another, red.
  it('a refused choice is shown in the hub\'s words and the options stay on the screen', async () => {
    chooseAnswer = async () => {
      throw 'No such set of options.'
    }
    await asked()
    fireEvent.click(screen.getByTestId('option-choose-1'))
    expect((await screen.findByTestId('options-problem')).textContent).toBe('No such set of options.')
    expect(screen.getByTestId('option-2')).toBeTruthy()
    expect((screen.getByTestId('option-choose-2') as HTMLButtonElement).disabled).toBe(false)
  })
})

describe('throwing the set away', () => {
  // MUTATION: drop the askOptionsDiscard call in none() -> nothing is thrown away, red.
  it('"none of these" discards the set and goes back to the box', async () => {
    await asked()
    fireEvent.click(screen.getByTestId('options-none'))
    await screen.findByTestId('options-ask')
    expect(of('ask_options_discard')).toHaveLength(1)
    expect(screen.queryByTestId('options-offered')).toBeNull()
  })

  // MUTATION: drop the unmount effect -> leaving without choosing leaves the set on the hub, red.
  it('leaving without choosing discards the set', async () => {
    await asked()
    cleanup()
    await waitFor(() => expect(of('ask_options_discard')).toHaveLength(1))
  })

  // MUTATION: make `generation` not move on none() -> a late picture draws over a set that was thrown away, red.
  it('a picture that arrives after "none of these" is not drawn', async () => {
    let late: (v: unknown) => void = () => undefined
    pictureAnswer = (n) => (n === 1 ? new Promise((r) => (late = r)) : Promise.resolve({ id: String(n), part: {}, frame: {} }))
    await asked()
    fireEvent.click(screen.getByTestId('options-none'))
    await screen.findByTestId('options-ask')
    late({ id: '1', part: {}, frame: {} })
    await new Promise((r) => setTimeout(r, 20))
    expect(document.querySelectorAll('img').length).toBe(0)
  })
})

describe('the way in from Describe it', () => {
  // MUTATION: delete the `onSeveral &&` button in Ask.tsx -> red.
  it('is a second button under Make it, and it carries the words typed so far', async () => {
    const seen: string[] = []
    render(<DescribeIt onSeveral={(r) => seen.push(r)} />)
    fireEvent.change(await screen.findByTestId('describe-field'), { target: { value: 'A star keyring' } })
    fireEvent.click(await screen.findByTestId('describe-several'))
    expect(seen).toEqual(['A star keyring'])
    expect(of('ask_design')).toHaveLength(0)
    expect(of('ask_options')).toHaveLength(0)
  })
})

// MUTATION: not sending the chosen printer -> red. With several printers the hub keeps no design it could not check against
// a bed, so every Describe it ended "I will not keep a part I could not finish checking" (Mac UX sweep).
describe('which printer a design is checked against', () => {
  it('offers the printers, remembers the choice, and sends it with Describe it and with several to choose from', async () => {
    printers = [{ id: 'max', name: 'SV08 Max' }, { id: 'voron', name: 'Voron 2.4' }]
    render(<DescribeIt />)
    const pick = (await screen.findByTestId('describe-printer')) as HTMLSelectElement
    await waitFor(() => expect(pick.value).toBe('max'))
    fireEvent.change(pick, { target: { value: 'voron' } })
    fireEvent.change(screen.getByTestId('describe-field'), { target: { value: 'A star keyring' } })
    fireEvent.click(screen.getByTestId('describe-submit'))
    await waitFor(() => expect(of('ask_design')[0]?.args).toEqual({ request: 'A star keyring', printerId: 'voron' }))
    cleanup()
    render(<DesignOptions request="A desk tidy" onBack={() => undefined} />)
    await waitFor(() => expect((screen.getByTestId('options-printer') as HTMLSelectElement).value).toBe('voron'))
    fireEvent.click(await screen.findByTestId('options-ask'))
    await waitFor(() => expect(of('ask_options')[0]?.args).toEqual({ request: 'A desk tidy', answers: null, printerId: 'voron' }))
  })

  it('shows no choice with one printer (the hub uses it)', async () => {
    printers = [{ id: 'max', name: 'SV08 Max' }]
    render(<DescribeIt />)
    await screen.findByTestId('describe-field')
    await waitFor(() => expect(of('printers')).toHaveLength(1))
    expect(screen.queryByTestId('describe-printer')).toBeNull()
  })
})
