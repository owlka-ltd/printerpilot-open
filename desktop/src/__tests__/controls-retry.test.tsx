// "Try the controls again" on the Mac printer page (the phone's `ControlsRetry`, `PrinterStatusSection.swift`). A Bambu that
// refused one of the hub's own commands has some controls hidden for up to 12 hours; its note carries `retry: true`. The
// button asks the hub to forget that (nothing goes to the printer). This pins what the screen does with each answer; the
// parsing and the request are pinned in Rust (`controls/tests.rs`, `overview/end_to_end.rs`).
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { RetryOutcome } from '../api'

const calls: { cmd: string; args: Record<string, unknown> }[] = []
let answer: () => Promise<RetryOutcome> = async () => ({ forgotten: true, capabilities: ['pause'], message: null })

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: Record<string, unknown>) => {
    calls.push({ cmd, args })
    if (cmd === 'controls_retry') return answer()
    throw new Error(`unexpected command ${cmd}`)
  },
}))

import { ControlNotes } from '../home/ControlSection'

const refused = { id: 'refused', text: 'This printer refused a command, so some controls are hidden.', offersRetry: true }
const plain = { id: 'fw', text: 'Firmware is a little old.', offersRetry: false }

beforeEach(() => {
  calls.length = 0
  answer = async () => ({ forgotten: true, capabilities: ['pause'], message: null })
})
afterEach(() => cleanup())

describe('Try the controls again', () => {
  // MUTATION: show the button on every note -> red.
  it('says the note in its words and offers the button only under a note that can be retried', () => {
    render(<ControlNotes printerId="a1" notes={[refused, plain]} onDone={() => {}} />)
    expect(screen.getByText(refused.text)).toBeTruthy()
    expect(screen.getByText(plain.text)).toBeTruthy()
    expect(screen.getAllByRole('button', { name: 'Try the controls again' })).toHaveLength(1)
  })

  it('draws nothing when there are no notes', () => {
    const { container } = render(<ControlNotes printerId="a1" notes={[]} onDone={() => {}} />)
    expect(container.innerHTML).toBe('')
  })

  // MUTATION: leave the note on screen after `forgotten` -> red. Drop onDone -> red.
  it('asks the hub for this printer, removes the note and reloads when the hub forgot', async () => {
    const done = vi.fn()
    render(<ControlNotes printerId="a1" notes={[refused, plain]} onDone={done} />)
    fireEvent.click(screen.getByRole('button', { name: 'Try the controls again' }))
    await waitFor(() => expect(screen.queryByText(refused.text)).toBeNull())
    expect(calls).toEqual([{ cmd: 'controls_retry', args: { printerId: 'a1' } }])
    expect(screen.getByText(plain.text)).toBeTruthy()
    expect(done).toHaveBeenCalledTimes(1)
  })

  it('is disabled while the hub is answering, so it cannot be pressed twice', async () => {
    let release: (v: RetryOutcome) => void = () => {}
    answer = () => new Promise((r) => (release = r))
    render(<ControlNotes printerId="a1" notes={[refused]} onDone={() => {}} />)
    fireEvent.click(screen.getByRole('button', { name: 'Try the controls again' }))
    const b = await screen.findByRole('button', { name: 'Trying…' })
    expect((b as HTMLButtonElement).disabled).toBe(true)
    fireEvent.click(b)
    expect(calls).toHaveLength(1)
    release({ forgotten: true, capabilities: [], message: null })
    await waitFor(() => expect(screen.queryByText(refused.text)).toBeNull())
  })

  // MUTATION: hide the note when a message came back -> red.
  it('tells an older hub, in the phone words, and keeps the note', async () => {
    const words = 'This hub cannot do that yet. The controls come back by themselves within 12 hours.'
    answer = async () => ({ forgotten: false, capabilities: [], message: words })
    render(<ControlNotes printerId="a1" notes={[refused]} onDone={() => {}} />)
    fireEvent.click(screen.getByRole('button', { name: 'Try the controls again' }))
    expect((await screen.findByTestId('controls-retry-said')).textContent).toBe(words)
    expect(screen.getByText(refused.text)).toBeTruthy()
  })

  it('says it did not work, and keeps the note, when the call fails', async () => {
    answer = async () => {
      throw 'The hub is not running.'
    }
    render(<ControlNotes printerId="a1" notes={[refused]} onDone={() => {}} />)
    fireEvent.click(screen.getByRole('button', { name: 'Try the controls again' }))
    expect((await screen.findByTestId('controls-retry-said')).textContent).toBe("Couldn't try the controls again: The hub is not running.")
    expect(screen.getByText(refused.text)).toBeTruthy()
  })

  it('keeps the note when the hub answers but did not forget', async () => {
    answer = async () => ({ forgotten: false, capabilities: [], message: null })
    render(<ControlNotes printerId="a1" notes={[refused]} onDone={() => {}} />)
    fireEvent.click(screen.getByRole('button', { name: 'Try the controls again' }))
    await waitFor(() => expect((screen.getByRole('button', { name: 'Try the controls again' }) as HTMLButtonElement).disabled).toBe(false))
    expect(screen.getByText(refused.text)).toBeTruthy()
  })
})
