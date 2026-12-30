// Settings > Connection: the phone's "Test connection" and "Forget this Mac", in this app's terms (Rust `connection.rs`).
// Forget is offered only through the relay, asks first, and hands App the code screen's connection.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: string[] = []
let viaRelay = true
const view = () => ({
  how: viaRelay ? 'Connected to your Mac through PrinterPilot, with the code from your phone.' : 'Paired with the PrinterPilot hub on this computer.',
  testLabel: 'Test connection',
  canForget: viaRelay,
  forgetLabel: 'Forget your Mac',
  forgetQuestion: 'Forget your Mac on this computer?',
  forgetDetail: 'This computer stops connecting to your Mac. Your Mac, your phone and your printers are not changed.',
  forgetYes: 'Forget it',
  forgetNo: 'Keep it',
})
const codeScreen = { paired: false, base: 'wss://relay', problem: null, needsACode: true, viaRelay: false }
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string) => {
    calls.push(cmd)
    if (cmd === 'connection_view') return view()
    if (cmd === 'connection_test') return { ok: true, line: 'Your Mac answered. Its PrinterPilot hub is version 2.4.1.' }
    if (cmd === 'connection_forget') return codeScreen
    if (cmd === 'notify_prefs') return { intro: '', detail: '', rows: [], elsewhere: '' }
    throw new Error(`not in this test: ${cmd}`)
  },
}))

import Settings from '../Settings'

beforeEach(() => {
  calls.length = 0
  viaRelay = true
})
afterEach(cleanup)

describe('Settings: connection', () => {
  it('Test connection asks the hub and says what it found', async () => {
    render(<Settings />)
    fireEvent.click(await screen.findByRole('button', { name: 'Test connection' }))
    await screen.findByText('Your Mac answered. Its PrinterPilot hub is version 2.4.1.')
  })

  // MUTATION: forget straight from the button, without the question -> red.
  it('Forget asks first, Keep it sends nothing, Forget it hands App the code screen', async () => {
    const onForgotten = vi.fn()
    render(<Settings onForgotten={onForgotten} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Forget your Mac' }))
    await screen.findByText('Forget your Mac on this computer?')
    expect(calls).not.toContain('connection_forget')
    fireEvent.click(screen.getByRole('button', { name: 'Keep it' }))
    expect(calls).not.toContain('connection_forget')
    fireEvent.click(screen.getByRole('button', { name: 'Forget your Mac' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Forget it' }))
    await waitFor(() => expect(onForgotten).toHaveBeenCalledWith(codeScreen))
  })

  it('on the hub’s own computer there is nothing to forget', async () => {
    viaRelay = false
    render(<Settings />)
    await screen.findByText('Paired with the PrinterPilot hub on this computer.')
    expect(screen.queryByRole('button', { name: 'Forget your Mac' })).toBeNull()
  })
})
