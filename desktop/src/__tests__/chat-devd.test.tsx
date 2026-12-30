// devd's Release / Not yet buttons and pictures in Chat (slice 1c). Rust decides which line is live; these tests drive the
// real Chat screen against a fake `invoke`.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
let screenNow: any
let imageFails = false
let sendFails = false
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any) => {
    calls.push({ cmd, args })
    if (cmd === 'chat_open' || cmd === 'chat_reload') return screenNow
    if (cmd === 'chat_send') {
      if (sendFails) throw new Error('hub down')
      // As the hub does: once the customer has answered, the question is no longer live. (This used to hand back the
      // same screen with the question still answerable, so the buttons rightly came back after the send and the test
      // only passed when it looked before the send had finished.)
      return { status: 'answered', keepText: false, failure: null, screen: { ...screenNow, items: screenNow.items.map((i: any) => ({ ...i, answerable: false })) } }
    }
    if (cmd === 'chat_send_unused') return { status: 'answered', keepText: false, failure: null, screen: screenNow }
    if (cmd === 'chat_image') {
      if (imageFails) throw new Error('404')
      return 'data:image/png;base64,iVBORw0KGgo='
    }
    return null
  },
}))

import Chat from '../Chat'
import { devdButtons } from '../ChatDevd'

const words = { title: 'Chat', empty: 'x', placeholder: 'Ask', send: 'Send', attach: 'Attach', removeAttachment: 'Remove', newConversation: 'New', delete: 'Delete', deleteTitle: 'd', deleteMessage: 'm', cancel: 'Cancel', attachmentPromise: 'p', notNow: 'Not now' }
const base = { attached: null, steps: [], proposal: null, source: null, jobId: null, options: [], answerable: false, image: null }
const question = (over: any = {}) => ({ ...base, id: 't1', kind: 'assistant', tone: 'question', text: 'Release build 250?', source: 'devd', jobId: 'j1', options: ['Release', 'Not yet'], answerable: true, ...over })
const mk = (items: any[]) => ({ tabs: [], selected: 't', items, note: null, statusLine: null, unavailable: null, draft: '', words })

beforeEach(() => {
  calls.length = 0
  imageFails = false
  sendFails = false
})
afterEach(cleanup)

describe('which line shows buttons', () => {
  // MUTATION: make devdButtons ignore `source` -> red.
  it('only a devd line with options', () => {
    expect(devdButtons(question())).toEqual({ options: ['Release', 'Not yet'], live: true })
    expect(devdButtons(question({ source: null }))).toBeNull()
    expect(devdButtons(question({ options: [] }))).toBeNull()
  })
})

describe('the Chat screen', () => {
  // MUTATION: in Chat.tsx stop passing `onPick` (or have pickOption send something other than the option text) -> red.
  it('a tap sends the option text as an ordinary turn with no attachment, then the buttons are off', async () => {
    screenNow = mk([question()])
    render(<Chat onGo={() => {}} />)
    const release = await screen.findByText('Release')
    fireEvent.click(release)
    await waitFor(() => expect(calls.some((c) => c.cmd === 'chat_send')).toBe(true))
    const send = calls.find((c) => c.cmd === 'chat_send')!
    expect(send.args).toEqual({ message: 'Release', attachment: null })
    // Waited for, not read at once: the buttons go off on the render after the send, which under a loaded test run can
    // land a moment after the send is recorded.
    await waitFor(() => expect((screen.getByText('Release') as HTMLButtonElement).disabled).toBe(true))
    expect((screen.getByText('Not yet') as HTMLButtonElement).disabled).toBe(true)
  })

  // MUTATION: restore the old effect (`if (!busy && !live) setTapped(false)`) in ChatDevd.tsx -> red.
  it('after a FAILED send the buttons come back for a second try', async () => {
    sendFails = true
    screenNow = mk([question()])
    render(<Chat onGo={() => {}} />)
    fireEvent.click(await screen.findByText('Release'))
    await screen.findByText(/Not sent/)
    await waitFor(() => expect((screen.getByText('Release') as HTMLButtonElement).disabled).toBe(false))
    expect((screen.getByText('Not yet') as HTMLButtonElement).disabled).toBe(false)
  })

  // MUTATION: render DevdButtons with `live` forced true -> red.
  it('an old devd question shows its options disabled', async () => {
    screenNow = mk([question({ answerable: false })])
    render(<Chat onGo={() => {}} />)
    expect(((await screen.findByText('Release')) as HTMLButtonElement).disabled).toBe(true)
  })

  // MUTATION: render the buttons for every question, not only devd ones -> red.
  it('another question gets no buttons', async () => {
    screenNow = mk([question({ source: null, options: [], answerable: false, text: 'Which?\n• A\n• B' })])
    render(<Chat onGo={() => {}} />)
    await screen.findByText(/Which\?/)
    expect(screen.queryByTestId('devd-buttons')).toBeNull()
  })

  // MUTATION: drop the `item.image &&` render in Chat.tsx -> red.
  it('shows a picture inline, and a short line when it cannot be fetched', async () => {
    screenNow = mk([{ ...base, id: 't2', kind: 'assistant', tone: 'answer', text: 'Here', image: { threadId: 't', attachmentId: 'ok1', name: 'a.png' } }])
    const { unmount } = render(<Chat onGo={() => {}} />)
    await screen.findByTestId('chat-picture')
    expect(calls.find((c) => c.cmd === 'chat_image')!.args).toEqual({ threadId: 't', attachmentId: 'ok1' })
    unmount()
    imageFails = true
    screenNow = mk([{ ...base, id: 't3', kind: 'assistant', tone: 'answer', text: 'Here', image: { threadId: 't', attachmentId: 'bad1', name: 'b.png' } }])
    render(<Chat onGo={() => {}} />)
    expect((await screen.findByTestId('chat-picture-unavailable')).textContent).toBe('Picture unavailable.')
  })
})
