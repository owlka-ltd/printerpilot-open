// Settings > Camera check: the hub's plate-empty watch, Off/On per printer (Rust `ai_check.rs` picks the printers, the
// words and the older-hub answer). This pins what the screen does with them: a tap shows at once, goes to the hub as ONE
// printer's {on}, and a refusal puts the switch back and shows the hub's sentence.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
let view: any
let setImpl: (args: any) => Promise<{ on: boolean; unavailable: string | null }>
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any) => {
    calls.push({ cmd, args })
    if (cmd === 'ai_check_view') return view
    if (cmd === 'ai_check_set') return setImpl(args)
    if (cmd === 'notify_prefs') throw new Error('not in this test')
    if (cmd === 'settings_page') throw new Error('not in this test')
    return null
  },
}))

import Settings from '../Settings'

const LABEL = 'Camera check: plate looks empty'
const EXPLAIN = 'While a print runs, the hub watches the camera and tells you if the plate suddenly looks empty, for example when the print has come off. It cannot spot every failure.'
const good = () => ({
  label: LABEL,
  explain: EXPLAIN,
  unavailable: null,
  rows: [
    { printerId: 'u1', name: 'Snapmaker U1', on: true },
    { printerId: 'sv08', name: 'SV08 Max', on: false },
  ],
})
const sw = (name: string) => screen.getByLabelText(`Camera check for ${name}`) as HTMLInputElement

beforeEach(() => {
  calls.length = 0
  view = good()
  setImpl = async (a) => ({ on: a.on, unavailable: null })
})
afterEach(cleanup)

describe('Settings: camera check', () => {
  // MUTATION: drop <CameraCheck /> from Settings -> red.
  it('shows the sentence Rust gave and one switch per row, as the hub has them', async () => {
    render(<Settings />)
    expect(await screen.findByText(LABEL)).toBeTruthy()
    expect(screen.getByText(EXPLAIN)).toBeTruthy()
    expect(sw('Snapmaker U1').checked).toBe(true)
    expect(sw('SV08 Max').checked).toBe(false)
    expect(screen.queryByLabelText(/Bambu A1/)).toBeNull()
  })

  // MUTATION: wait for the hub before moving the switch -> the first assertion is red. Send {seconds} or the wrong
  // printer/way round -> the second is red.
  it('moves the switch at once, then sends that one printer and its On/Off', async () => {
    let finish: (v: { on: boolean; unavailable: string | null }) => void = () => {}
    setImpl = () => new Promise((res) => { finish = res })
    render(<Settings />)
    await screen.findByText(LABEL)
    fireEvent.click(sw('Snapmaker U1'))
    expect(sw('Snapmaker U1').checked).toBe(false) // before the hub has answered
    expect(sw('SV08 Max').checked).toBe(false)
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'ai_check_set')).toEqual([{ cmd: 'ai_check_set', args: { printerId: 'u1', on: false } }]))
    finish({ on: false, unavailable: null })
    await waitFor(() => expect(sw('Snapmaker U1').checked).toBe(false))
    fireEvent.click(sw('SV08 Max'))
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'ai_check_set').slice(-1)[0]).toEqual({ cmd: 'ai_check_set', args: { printerId: 'sv08', on: true } }))
  })

  // MUTATION: leave the optimistic value in place on failure, or show a made-up sentence -> red.
  it('puts the switch back and shows the hub\'s sentence when the hub refuses', async () => {
    setImpl = async () => {
      throw 'No such printer. Check the printer id and try again.'
    }
    render(<Settings />)
    await screen.findByText(LABEL)
    fireEvent.click(sw('Snapmaker U1'))
    expect(await screen.findByText('No such printer. Check the printer id and try again.')).toBeTruthy()
    expect(sw('Snapmaker U1').checked).toBe(true)
    expect(sw('SV08 Max').checked).toBe(false)
  })

  // MUTATION: render the rows whatever `unavailable` says -> a switch that does nothing appears and this is red.
  it('on an older hub says so and shows no switch', async () => {
    view = { ...good(), unavailable: 'The hub on your Mac is too old to switch the camera check on or off from here. Update the hub, then this will appear.', rows: [] }
    render(<Settings />)
    expect(await screen.findByTestId('camera-check-old-hub')).toBeTruthy()
    expect(screen.queryByLabelText(/Camera check for/)).toBeNull()
    expect(screen.queryByRole('switch')).toBeNull()
  })

  it('shows no section at all when no printer has a camera', async () => {
    view = { ...good(), rows: [] }
    render(<Settings />)
    await waitFor(() => expect(calls.some((c) => c.cmd === 'ai_check_view')).toBe(true))
    await new Promise((r) => setTimeout(r, 20))
    expect(screen.queryByTestId('settings-camera-check')).toBeNull()
  })

  // MUTATION: remove the in-flight guard (the ref check and `disabled`) -> a second PUT goes out, and the first one's
  // failure then reverts over the second's success; this is red.
  it('ignores a second tap on a printer while its first is still on the way, so a late failure cannot undo a later success', async () => {
    const pending: { ok: (v: { on: boolean; unavailable: null }) => void; fail: (e: string) => void }[] = []
    setImpl = () => new Promise((ok, fail) => { pending.push({ ok, fail }) })
    render(<Settings />)
    await screen.findByText(LABEL)
    fireEvent.click(sw('Snapmaker U1')) // On -> Off
    fireEvent.click(sw('Snapmaker U1')) // a second tap while the first is in flight
    expect(calls.filter((c) => c.cmd === 'ai_check_set')).toHaveLength(1)
    expect(sw('Snapmaker U1').disabled).toBe(true)
    pending[0].fail('The hub is busy. Try again.')
    expect(await screen.findByText('The hub is busy. Try again.')).toBeTruthy()
    await waitFor(() => expect(sw('Snapmaker U1').disabled).toBe(false))
    expect(sw('Snapmaker U1').checked).toBe(true) // back to what the hub holds
    // and a printer that is not in flight is not held up
    fireEvent.click(sw('SV08 Max'))
    expect(calls.filter((c) => c.cmd === 'ai_check_set')).toHaveLength(2)
  })

  // MUTATION: ignore `unavailable` in the answer to a tap -> the switches stay and this is red.
  it('drops the switches when the hub turns out, on the tap, to have no such route', async () => {
    setImpl = async () => ({ on: false, unavailable: 'The hub on your Mac is too old to switch the camera check on or off from here. Update the hub, then this will appear.' })
    render(<Settings />)
    await screen.findByText(LABEL)
    fireEvent.click(sw('Snapmaker U1'))
    expect(await screen.findByTestId('camera-check-old-hub')).toBeTruthy()
    expect(screen.queryByRole('switch')).toBeNull()
  })

  // The whole-copy write would undo the phone's event switches. The screen can only reach the two camera-check commands.
  it('reads with one command and writes with one, and no other command mentions the hub\'s notification settings', async () => {
    render(<Settings />)
    await screen.findByText(LABEL)
    fireEvent.click(sw('SV08 Max'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'ai_check_set')).toBe(true))
    const hubSide = calls.map((c) => c.cmd).filter((c) => /^ai_check/.test(c))
    expect(hubSide).toEqual(['ai_check_view', 'ai_check_set'])
    expect(calls.map((c) => c.cmd).filter((c) => /prefs|notification/.test(c) && c !== 'notify_prefs')).toEqual([])
  })
})
