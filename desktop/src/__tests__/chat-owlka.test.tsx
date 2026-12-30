// Cards now go to the user through Owlka. An Owlka "approved but not run" note shows as ordinary
// assistant text; its Retry button sends retryText as an ordinary message through the normal send path.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
let screenNow: any
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any) => {
    calls.push({ cmd, args })
    if (cmd === 'chat_open' || cmd === 'chat_reload') return screenNow
    if (cmd === 'chat_send') return { status: 'answered', keepText: false, failure: null, screen: screenNow }
    return null
  },
}))

import Chat from '../Chat'

const words = { title: 'Chat', empty: 'x', placeholder: 'Ask', send: 'Send', attach: 'Attach', removeAttachment: 'Remove', newConversation: 'New', delete: 'Delete', deleteTitle: 'd', deleteMessage: 'm', cancel: 'Cancel', attachmentPromise: 'p', notNow: 'Not now' }
const note = (retryText: string | null) => ({ id: 't3', kind: 'assistant', text: 'Approved, but it did not run.', attached: null, tone: 'answer', steps: [], proposal: null, source: null, jobId: null, options: [], answerable: false, image: null, retryText })
const mk = (items: any[]) => ({ tabs: [], selected: 't', items, note: null, statusLine: null, unavailable: null, draft: '', words })

beforeEach(() => { calls.length = 0 })
afterEach(cleanup)

describe('an Owlka note', () => {
  it('shows as ordinary text with no Retry when there is no retry text', async () => {
    screenNow = mk([note(null)])
    render(<Chat onGo={() => {}} />)
    expect(await screen.findByText('Approved, but it did not run.')).toBeTruthy()
    expect(screen.queryByTestId('chat-owlka-retry')).toBeNull()
  })

  // MUTATION: change the Retry onClick to send something other than item.retryText.
  it('Retry sends retryText as an ordinary message and nothing else', async () => {
    screenNow = mk([note('Please run the slice again.')])
    render(<Chat onGo={() => {}} />)
    fireEvent.click(await screen.findByTestId('chat-owlka-retry'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'chat_send')).toBe(true))
    expect(calls.find((c) => c.cmd === 'chat_send')!.args).toEqual({ message: 'Please run the slice again.', attachment: null })
    expect(calls.some((c) => c.cmd === 'chat_proposal' || c.cmd === 'printer_command')).toBe(false)
  })
})
