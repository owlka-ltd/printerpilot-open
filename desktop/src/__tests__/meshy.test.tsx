// "Use your Meshy account" on the desktop (`Meshy.tsx`): generate, watch, see the result. THE DESKTOP NEVER ASKS FOR A KEY, so there is
// nothing to connect or disconnect and no test of it. Rust decides every word, body and how long to keep asking (`meshy.rs`, pinned in
// `meshy/tests.rs`); this pins what the screen does with what Rust gives it.
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { MeshyForm, MeshyJob, MeshyPoll } from '../api'

type Call = { cmd: string; args: Record<string, unknown> | undefined }
let calls: Call[] = []
let startAnswer: MeshyJob
let polls: MeshyPoll[] = []
let resume: MeshyJob | null = null
let form: MeshyForm

const theForm = (printers = 1): MeshyForm => ({
  title: 'Describe what you want to make.',
  intro: 'Meshy builds the 3D shape on your own Meshy account.',
  placeholder: 'A small dragon sitting on a stack of coins',
  examples: ['A chunky robot toy', 'A garden gnome with a lantern'],
  maxChars: 800,
  submitLabel: 'Make it',
  startingText: 'Sending your description to Meshy.',
  checkAgainstLabel: 'Check it against',
  showPrinterPicker: printers > 1,
  printers: [
    { id: 'u1', name: 'Snapmaker U1' },
    { id: 'max', name: 'SV08 Max' },
  ].slice(0, printers),
  defaultPrinter: 'u1',
})

const running = (over: Partial<MeshyJob> = {}): MeshyJob => ({
  id: 'mj-1',
  phase: 'running',
  prompt: 'A small dragon',
  title: 'Making “A small dragon”',
  message: 'Meshy is building the 3D shape, 42% done.',
  progress: 42,
  elapsedS: 65,
  keepGoingNote: 'You can close this. It keeps going on your Mac.',
  done: null,
  failed: null,
  ...over,
})

const done = (): MeshyJob => ({
  ...running({ phase: 'done', title: 'It is in your Library', progress: null }),
  keepGoingNote: '',
  done: {
    title: 'It is in your Library',
    body: '“A small dragon” is saved with your other models.',
    libraryId: 'lib-7',
    picturePath: '/hub/PrinterPilot/a-small-dragon.stl',
    modelName: 'a-small-dragon.stl',
    openLabel: 'Show it in your Library',
    verdict: {
      headline: 'Nothing found that would stop it printing',
      tone: 'good',
      summary: 'I could not measure how thin the thin parts are.',
      measured: '40 x 32 x 60 mm, 900 triangles',
      bedNote: null,
      checks: [
        { check: 'watertight', label: 'Fine', tone: 'good', sentence: 'The surface is sealed.' },
        { check: 'walls', label: 'Not measured', tone: 'neutral', sentence: 'I cannot measure how thick the thin parts are.' },
      ],
    },
    credits: 'Meshy used 20 credits from your own account.',
  },
})

const failed = (): MeshyJob => ({
  ...running({ phase: 'failed', id: '', title: 'It was not made' }),
  keepGoingNote: '',
  failed: { title: 'It was not made', reason: 'Insufficient credits on your Meshy account.', fix: 'Top up on meshy.ai.', meshySaid: 'Meshy said: “Not enough credits”', againLabel: 'Change the description' },
})

const poll = (over: Partial<MeshyPoll>): MeshyPoll => ({ job: null, trouble: null, misses: 0, asks: 1, lost: null, againInMs: 20, ...over })

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args?: Record<string, unknown>) => {
    calls.push({ cmd, args })
    switch (cmd) {
      case 'meshy_form':
        return form
      case 'meshy_resume':
        return resume
      case 'meshy_start':
        return startAnswer
      case 'meshy_poll':
        return polls.shift() ?? poll({ againInMs: null })
      default:
        throw new Error(`unexpected command ${cmd}`)
    }
  },
}))
vi.mock('../Picture', () => ({
  Picture: ({ of, onOpen }: { of: { path?: string }; onOpen?: () => void }) => (
    <button data-testid="picture" data-path={of.path} onClick={onOpen}>
      picture
    </button>
  ),
}))
vi.mock('../Viewer', () => ({
  ViewButton: ({ onClick, testId }: { onClick: () => void; testId?: string }) => (
    <button data-testid={testId ?? 'open-viewer'} onClick={onClick}>
      View in 3D
    </button>
  ),
  ViewerSheet: ({ source }: { source: { kind: string; path: string; name: string } }) => (
    <div role="dialog" aria-label="3D view" data-testid="viewer" data-source={JSON.stringify(source)} />
  ),
}))

import Meshy, { clock } from '../Meshy'

const sent = (cmd: string) => calls.filter((c) => c.cmd === cmd)

beforeEach(() => {
  calls = []
  form = theForm()
  polls = []
  resume = null
  startAnswer = running()
})
afterEach(() => cleanup())

const typePrompt = async (v = 'A small dragon') => fireEvent.change(await screen.findByTestId('meshy-prompt'), { target: { value: v } })

describe('no key, ever', () => {
  // MUTATION: add a key box, an Account button or any call other than meshy_form/start/resume/poll to Meshy.tsx -> red.
  it('the screen has no key box, no Account button and no connect or disconnect, and calls only the generate commands', async () => {
    render(<Meshy onBack={() => {}} />)
    await screen.findByTestId('meshy-form')
    expect(screen.queryByTestId('meshy-key-field')).toBeNull()
    expect(screen.queryByTestId('meshy-account')).toBeNull()
    expect(document.querySelector('input[type="password"]')).toBeNull()
    expect(document.body.textContent?.toLowerCase()).not.toMatch(/api key|connection code|connect your meshy|disconnect/)
    await typePrompt()
    fireEvent.click(screen.getByTestId('meshy-submit'))
    await screen.findByTestId('meshy-running')
    const names = new Set(calls.map((c) => c.cmd))
    for (const n of names) expect(['meshy_form', 'meshy_resume', 'meshy_start', 'meshy_poll']).toContain(n)
  })

  it('Back goes to Make', async () => {
    let back = 0
    render(<Meshy onBack={() => back++} />)
    fireEvent.click(await screen.findByTestId('meshy-back'))
    expect(back).toBe(1)
  })
})

describe('generate, watch, and the result', () => {
  // MUTATION: pass the typed text untrimmed, or drop the printer, in Meshy.tsx's submit -> red.
  it('Make it sends the description and the chosen printer, once, from the click', async () => {
    form = theForm(2)
    render(<Meshy onBack={() => {}} />)
    const submit = (await screen.findByTestId('meshy-submit')) as HTMLButtonElement
    expect(submit.disabled).toBe(true)
    await typePrompt('A small dragon')
    expect(submit.disabled).toBe(false)
    fireEvent.change(screen.getByTestId('meshy-printer'), { target: { value: 'max' } })
    expect(sent('meshy_start')).toHaveLength(0)
    fireEvent.click(submit)
    await screen.findByTestId('meshy-running')
    expect(sent('meshy_start')).toEqual([{ cmd: 'meshy_start', args: { prompt: 'A small dragon', printerId: 'max' } }])
  })

  it('an example only fills the box, and a description over the limit cannot be sent', async () => {
    render(<Meshy onBack={() => {}} />)
    await screen.findByTestId('meshy-form')
    fireEvent.click(screen.getByText('A chunky robot toy'))
    expect((screen.getByTestId('meshy-prompt') as HTMLTextAreaElement).value).toBe('A chunky robot toy')
    expect(sent('meshy_start')).toHaveLength(0)
    await typePrompt('x'.repeat(801))
    expect(screen.getByTestId('meshy-count').textContent).toBe('801 of 800 characters')
    expect((screen.getByTestId('meshy-submit') as HTMLButtonElement).disabled).toBe(true)
  })

  // MUTATION: drop the progress bar, or show it whatever Rust says -> red.
  it('shows the progress and the message Rust gives, follows againInMs, and stops when the model is done', async () => {
    polls = [poll({ job: running(), asks: 1, againInMs: 40 }), poll({ job: running({ progress: 55, message: 'Meshy is building the 3D shape, 55% done.' }), asks: 2, againInMs: 40 }), poll({ job: done(), asks: 3, againInMs: null })]
    render(<Meshy onBack={() => {}} />)
    await typePrompt()
    fireEvent.click(await screen.findByTestId('meshy-submit'))
    await screen.findByTestId('meshy-running')
    expect(screen.getByTestId('meshy-elapsed').textContent).toMatch(/^Running for /)
    await waitFor(() => expect(screen.getByTestId('meshy-message').textContent).toBe('Meshy is building the 3D shape, 55% done.'))
    expect((screen.getByTestId('meshy-progress') as HTMLProgressElement).value).toBe(55)
    expect((await screen.findByTestId('meshy-done')).textContent).toContain('It is in your Library')
    // Each ask hands back what Rust last said, and asking stops at once when Rust says againInMs is null.
    expect(sent('meshy_poll').map((c) => c.args)).toEqual([
      { jobId: 'mj-1', prompt: 'A small dragon', misses: 0, asks: 0 },
      { jobId: 'mj-1', prompt: 'A small dragon', misses: 0, asks: 1 },
      { jobId: 'mj-1', prompt: 'A small dragon', misses: 0, asks: 2 },
    ])
    await act(async () => {
      await new Promise((r) => setTimeout(r, 120))
    })
    expect(sent('meshy_poll')).toHaveLength(3)
  })

  // MUTATION: remove the <Picture> from Done, or open the viewer on the wrong path -> red.
  it('the result shows the model picture first, opens the existing 3D viewer on that file, and says what was and was not checked', async () => {
    startAnswer = done()
    const opened: (string | undefined)[] = []
    render(<Meshy onBack={() => {}} onOpenLibrary={(id) => opened.push(id)} />)
    await typePrompt()
    fireEvent.click(await screen.findByTestId('meshy-submit'))
    await screen.findByTestId('meshy-done')
    expect(screen.getByTestId('picture').getAttribute('data-path')).toBe('/hub/PrinterPilot/a-small-dragon.stl')
    expect(screen.getByTestId('meshy-verdict').textContent).toBe('Nothing found that would stop it printing')
    expect(document.body.textContent?.toLowerCase()).not.toContain('ready to print')
    expect(screen.getByTestId('meshy-check-walls').textContent).toContain('Not measured')
    expect(screen.getByTestId('meshy-credits').textContent).toBe('Meshy used 20 credits from your own account.')
    expect(screen.queryByTestId('viewer')).toBeNull()
    fireEvent.click(screen.getByTestId('meshy-view'))
    expect(JSON.parse(screen.getByTestId('viewer').getAttribute('data-source')!)).toEqual({ kind: 'path', path: '/hub/PrinterPilot/a-small-dragon.stl', name: 'a-small-dragon.stl' })
    fireEvent.click(screen.getByTestId('meshy-open-library'))
    expect(opened).toEqual(['lib-7'])
    expect(sent('meshy_poll')).toHaveLength(0)
  })

  // MUTATION: render nothing when Rust gives no picture path -> red.
  it('a finished model whose file the Library list did not show still says it is there, with no picture', async () => {
    const j = done()
    j.done!.picturePath = null
    startAnswer = j
    render(<Meshy onBack={() => {}} />)
    await typePrompt()
    fireEvent.click(await screen.findByTestId('meshy-submit'))
    await screen.findByTestId('meshy-done')
    expect(screen.queryByTestId('picture')).toBeNull()
  })

  // MUTATION: drop meshySaid from the failed card -> red.
  it('a refusal shows the hub words and Meshy’s in quotes, and Change the description goes back to the form with the text kept', async () => {
    startAnswer = failed()
    render(<Meshy onBack={() => {}} />)
    await typePrompt('A small dragon')
    fireEvent.click(await screen.findByTestId('meshy-submit'))
    expect((await screen.findByTestId('meshy-fail-reason')).textContent).toBe('Insufficient credits on your Meshy account.')
    expect(screen.getByTestId('meshy-said').textContent).toBe('Meshy said: “Not enough credits”')
    expect((screen.getByTestId('meshy-prompt') as HTMLTextAreaElement).value).toBe('A small dragon')
    fireEvent.click(screen.getByTestId('meshy-again'))
    expect(screen.queryByTestId('meshy-failed')).toBeNull()
    expect((screen.getByTestId('meshy-prompt') as HTMLTextAreaElement).value).toBe('A small dragon')
  })

  // MUTATION: keep asking after Rust sets `lost`, or ignore `trouble` -> red.
  it('a passing trouble is shown while the job goes on, and lost touch stops the asking', async () => {
    polls = [poll({ trouble: 'Having trouble reaching your Mac. The model is still being made.', misses: 1, againInMs: 20 }), poll({ job: null, misses: 8, lost: { title: 'Lost touch with your Mac', message: '“A small dragon” is still being made on your Mac.' }, againInMs: null })]
    render(<Meshy onBack={() => {}} />)
    await typePrompt()
    fireEvent.click(await screen.findByTestId('meshy-submit'))
    expect((await screen.findByTestId('meshy-trouble')).textContent).toBe('Having trouble reaching your Mac. The model is still being made.')
    expect(screen.getByTestId('meshy-message')).toBeTruthy()
    expect((await screen.findByTestId('meshy-lost')).textContent).toContain('Lost touch with your Mac')
    await act(async () => {
      await new Promise((r) => setTimeout(r, 100))
    })
    expect(sent('meshy_poll')).toHaveLength(2)
    expect(sent('meshy_poll')[1].args).toMatchObject({ misses: 1, asks: 1 })
  })

  // MUTATION: drop the resume effect -> red (a customer who left finds a blank form).
  it('a job already running on the hub is picked up on opening', async () => {
    resume = running({ prompt: 'A garden gnome', title: 'Making \u201CA garden gnome\u201D' })
    render(<Meshy onBack={() => {}} />)
    expect((await screen.findByTestId('meshy-running')).textContent).toContain('A garden gnome')
    await waitFor(() => expect(sent('meshy_poll')[0].args).toMatchObject({ jobId: 'mj-1', prompt: 'A garden gnome' }))
    expect(sent('meshy_start')).toHaveLength(0)
  })
})

describe('the clock', () => {
  it('says seconds under a minute and minutes after', () => {
    expect(clock(45)).toBe('45 seconds')
    expect(clock(60)).toBe('1 min 0 s')
    expect(clock(190)).toBe('3 min 10 s')
  })
})
