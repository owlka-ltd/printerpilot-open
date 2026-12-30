// Settings > Notifications: which alerts reach THIS computer (Rust `notify.rs`, its rules tested there). This pins what the
// screen does: draws the switches Rust gave it, and a change goes to Rust and nowhere else.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
const view = (completeOn: boolean) => ({
  intro: 'These switches say which alerts reach this computer.',
  detail: 'Your phone has its own switches.',
  rows: [
    { event: 'print_started', title: 'Print started', detail: 'When a print begins.', on: false },
    { event: 'print_complete', title: 'Print complete', detail: 'When a print finishes.', on: completeOn },
  ],
  elsewhere: 'Whether the camera checks a print is set per printer under Camera check, below.',
})
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any) => {
    calls.push({ cmd, args })
    if (cmd === 'notify_prefs') return view(true)
    if (cmd === 'notify_set') return view(args.on)
    if (cmd === 'settings_page') throw new Error('not in this test')
    return null
  },
}))

import Settings from '../Settings'

beforeEach(() => {
  calls.length = 0
})
afterEach(cleanup)

describe('Settings: notifications on this computer', () => {
  // MUTATION: drop <Notifications /> from Settings, or send the switch the wrong way round -> red.
  it('shows the switches and a change is saved on this computer', async () => {
    render(<Settings />)
    expect(await screen.findByText('These switches say which alerts reach this computer.')).toBeTruthy()
    const complete = screen.getByLabelText('Print complete') as HTMLInputElement
    expect(complete.checked).toBe(true)
    expect((screen.getByLabelText('Print started') as HTMLInputElement).checked).toBe(false)
    fireEvent.click(complete)
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'notify_set')).toEqual([{ cmd: 'notify_set', args: { event: 'print_complete', on: false } }]))
    await waitFor(() => expect((screen.getByLabelText('Print complete') as HTMLInputElement).checked).toBe(false))
    expect(screen.getByText(/Camera check, below/)).toBeTruthy()
    // The only write is this computer's own switch: nothing reaches the hub's (the phone's) notification settings.
    expect(calls.filter((c) => /notif/.test(c.cmd)).map((c) => c.cmd)).toEqual(['notify_prefs', 'notify_set'])
  })
})
