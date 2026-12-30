// A NEW CONVERSATION OPENED WHILE THE LAST ANSWER IS STILL ARRIVING IS NOT THE BUSY ONE (Mac sweep). A send begun in a
// new conversation was remembered as "the conversation with no id" (null), and null is also what the next "New
// conversation" tab is. So pressing New while that answer was still being waited on opened an empty tab whose paperclip
// and photo buttons were disabled and which showed a Stop for a message it never had: SweepMacChat's Attach click
// landed on a disabled button and `chat-picked` never appeared. These drive the real Chat screen against a fake
// `invoke` whose `chat_send` does not answer until the test says so.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

let screenNow: any
let finishSend: (() => void) | null = null
// Whether the hub's list has caught up with the conversation the send made (`t9`).
let listed = true
const made = () => (listed ? [tab('t9', 'What is the Voron doing?')] : [])
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any) => {
    if (cmd === 'chat_open' || cmd === 'chat_reload') return screenNow
    if (cmd === 'chat_select') {
      screenNow = mk(args.threadId ?? null, made())
      return screenNow
    }
    if (cmd === 'chat_send') {
      return new Promise((resolve) => {
        finishSend = () => resolve({ status: 'answered', keepText: false, failure: null, screen: screenNow })
      })
    }
    return null
  },
}))

import Chat from '../Chat'

const words = { title: 'Chat', empty: 'x', placeholder: 'Ask', send: 'Send', attach: 'Attach', removeAttachment: 'Remove', newConversation: 'New', delete: 'Delete', deleteTitle: 'd', deleteMessage: 'm', cancel: 'Cancel', attachmentPromise: 'p', notNow: 'Not now' }
const tab = (threadId: string, label: string) => ({ threadId, label, selected: false })
const mk = (selected: string | null, tabs: any[]) => ({
  tabs: [...(selected === null ? [{ threadId: '', label: 'New conversation', selected: true }] : []), ...tabs.map((t) => ({ ...t, selected: t.threadId === selected }))],
  selected,
  items: [],
  note: null,
  statusLine: null,
  unavailable: null,
  draft: '',
  words,
  subject: null,
  running: false,
})
const attach = () => screen.getByLabelText('Attach') as HTMLButtonElement

beforeEach(() => {
  finishSend = null
  listed = true
})
afterEach(cleanup)

describe('New while the last answer is still arriving', () => {
  // MUTATION: put back `sendingOn === (screen?.selected ?? null)` (a fresh send held as null) -> red.
  it('the new empty tab can attach files and shows no Stop; the conversation being answered still counts as busy', async () => {
    screenNow = mk(null, [])
    render(<Chat onGo={() => {}} />)
    const box = (await screen.findByLabelText('Ask')) as HTMLTextAreaElement
    fireEvent.change(box, { target: { value: 'What is the Voron doing?' } })
    fireEvent.click(screen.getByLabelText('Send'))
    // While the first answer is awaited in the new conversation, that conversation is the busy one.
    await waitFor(() => expect(attach().disabled).toBe(true))
    // The hub makes the conversation; the screen (a reload) now shows it selected, still being answered.
    screenNow = mk('t9', [tab('t9', 'What is the Voron doing?')])
    window.dispatchEvent(new Event('focus'))
    await waitFor(() => expect(screen.getByText('What is the Voron doing?')).toBeTruthy())
    expect(attach().disabled).toBe(true)
    // New: an empty conversation of its own, NOT the one being answered.
    fireEvent.click(screen.getByTestId('chat-new'))
    await waitFor(() => expect(screen.getByText('New conversation')).toBeTruthy())
    await waitFor(() => expect(attach().disabled).toBe(false))
    expect(screen.queryByTestId('chat-stop')).toBeNull()
    // Going back to the conversation being answered: busy again.
    fireEvent.click(screen.getByText('What is the Voron doing?'))
    await waitFor(() => expect(attach().disabled).toBe(true))
    finishSend?.()
    await waitFor(() => expect(attach().disabled).toBe(false))
  })

  // MUTATION: drop the MADE_ELSEWHERE move in `open` -> red (New before any screen named the conversation stays busy).
  it('New pressed before the hub has named the conversation also opens a usable empty tab', async () => {
    screenNow = mk(null, [])
    render(<Chat onGo={() => {}} />)
    const box = (await screen.findByLabelText('Ask')) as HTMLTextAreaElement
    fireEvent.change(box, { target: { value: 'What is the Voron doing?' } })
    fireEvent.click(screen.getByLabelText('Send'))
    await waitFor(() => expect(attach().disabled).toBe(true))
    // New before any screen has named the conversation the send is making: the empty tab is not the busy one.
    listed = false
    fireEvent.click(screen.getByTestId('chat-new'))
    await waitFor(() => expect(attach().disabled).toBe(false))
    expect(screen.queryByTestId('chat-stop')).toBeNull()
    // The list catches up: the made conversation appears as a tab, and the empty one stays usable.
    listed = true
    screenNow = mk(null, made())
    window.dispatchEvent(new Event('focus'))
    await waitFor(() => expect(screen.getByText('What is the Voron doing?')).toBeTruthy())
    expect(attach().disabled).toBe(false)
    // The conversation that send made is still the busy one when he goes back to it.
    fireEvent.click(screen.getByText('What is the Voron doing?'))
    await waitFor(() => expect(attach().disabled).toBe(true))
    finishSend?.()
  })
})
