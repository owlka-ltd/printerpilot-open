// "Ask about this printer / this file", as on the phone: the button hands its subject to App (the AskAbout context), and
// Chat shows the subject on a chip that can be removed. What the subject does to the message is pinned in Rust
// (`ask_about_a_printer_leads_the_message_and_ask_about_a_file_sends_its_hub_path_without_uploading`).
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
let chatScreen: any
const detail = {
  id: 'sv08', name: 'SV08 Max', colour: null, stateLabel: 'Ready', line: 'Ready', percent: null, jobTitle: null,
  facts: [], temps: [], tempsNote: null, alerts: [], charts: [], chartsNote: null, camera: null,
}
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any) => {
    calls.push({ cmd, args })
    if (cmd === 'printer_detail') return detail
    if (cmd === 'chat_open' || cmd === 'chat_reload') return chatScreen
    if (cmd === 'chat_clear_subject') return { ...chatScreen, subject: null }
    if (cmd === 'panel_get') return { ok: false, found: false, status: 404, body: null, message: null }
    if (cmd === 'printer_controls') return { offered: false }
    if (cmd === 'picture') return { dataUrl: null, source: null, reason: 'none' }
    return null
  },
}))

import Chat from '../Chat'
import PrinterDetail from '../PrinterDetail'
import { AskAbout } from '../askAbout'

const words = { title: 'Chat', empty: 'x', placeholder: 'Ask', send: 'Send', attach: 'Attach', removeAttachment: 'Remove', newConversation: 'New', delete: 'Delete', deleteTitle: 'd', deleteMessage: 'm', cancel: 'Cancel', attachmentPromise: 'p', notNow: 'Not now' }

beforeEach(() => {
  calls.length = 0
  chatScreen = { tabs: [], selected: null, items: [], note: null, statusLine: null, unavailable: null, draft: '', words, subject: { line: 'About SV08 Max', isFile: false } }
})
afterEach(cleanup)

describe('Ask about', () => {
  // MUTATION: drop the button from PrinterDetail, or hand it the wrong subject -> red.
  it('the printer page hands Chat the printer by name', async () => {
    const ask = vi.fn()
    render(
      <AskAbout.Provider value={ask}>
        <PrinterDetail printerId="sv08" onBack={() => {}} />
      </AskAbout.Provider>,
    )
    fireEvent.click(await screen.findByRole('button', { name: 'Ask about this printer' }))
    expect(ask).toHaveBeenCalledWith({ kind: 'printer', name: 'SV08 Max' })
  })

  it('with nowhere to send it (no App), the printer page offers no button that would do nothing', async () => {
    render(<PrinterDetail printerId="sv08" onBack={() => {}} />)
    await screen.findByText('SV08 Max')
    expect(screen.queryByRole('button', { name: 'Ask about this printer' })).toBeNull()
  })

  // MUTATION: drop the chip from Chat.tsx, or make its x call nothing -> red.
  it('Chat shows the subject on a chip, and the x removes it', async () => {
    render(<Chat onGo={() => {}} />)
    expect((await screen.findByTestId('chat-subject')).textContent).toContain('About SV08 Max')
    fireEvent.click(screen.getByRole('button', { name: 'Remove About SV08 Max' }))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'chat_clear_subject')).toBe(true))
    await waitFor(() => expect(screen.queryByTestId('chat-subject')).toBeNull())
  })
})
