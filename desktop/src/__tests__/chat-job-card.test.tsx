// A REQUEST HANDED TO OWLKA (redesign §7, mockup mac-12): a card with five stages and their times, one line, and Open in
// Owlka; Send again only when the hub says so, and it resends the SAME request. Tab rename. Fixtures only.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { OwlkaJobCard } from '../api'

const calls: { cmd: string; args: any }[] = []
let screenNow: any
let screenAfterDelete: any
let pickedNext: any = { files: [], refused: null }
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any) => {
    calls.push({ cmd, args })
    if (cmd === 'chat_open' || cmd === 'chat_reload' || cmd === 'chat_rename') return screenNow
    if (cmd === 'chat_delete') return screenAfterDelete
    if (cmd === 'chat_owlka_resend') return 'Sent to Owlka again.'
    if (cmd === 'chat_send') return { status: 'answered', keepText: false, failure: null, screen: screenNow }
    if (cmd === 'chat_pick_files') return pickedNext
    return null
  },
}))

import Chat from '../Chat'
import ChatJobCard from '../ChatJobCard'

const words = { title: 'Chat', empty: 'x', placeholder: 'Ask or tell it anything', send: 'Send', attach: 'Attach', removeAttachment: 'Remove', newConversation: 'New', delete: 'Delete', deleteTitle: 'd', deleteMessage: 'm', cancel: 'Cancel', attachmentPromise: 'p', notNow: 'Not now' }
const stage = (key: string, label: string, state: string, note: string | null = null) => ({ key, label, state, note })
const waiting: OwlkaJobCard = {
  id: 'task-1',
  title: 'Make speed changes work on the A1',
  stages: [stage('sent', 'Sent', 'done', '13:22'), stage('picked_up', 'Picked up', 'done', '13:23'), stage('working', 'Working', 'done', '13:24'), stage('waiting_for_you', 'Waiting for you', 'current', '6 min so far'), stage('done', 'Done', 'todo')] as any,
  line: 'The fix is built and reviewed. It needs your tap to release build 58 to your phone.',
  lead: 'Waiting for you in Owlka.',
  tone: 'waiting',
  canResend: false,
  taskId: 'task-1',
}

beforeEach(() => {
  calls.length = 0
})
afterEach(cleanup)

describe('the job card', () => {
  // MUTATION: draw every stage alike, or drop the times -> red.
  it('shows the five stages in order with their times, the line, and Open in Owlka', () => {
    render(<ChatJobCard card={waiting} />)
    const st = ['sent', 'picked_up', 'working', 'waiting_for_you', 'done'].map((k) => screen.getByTestId(`chat-job-stage-${k}`))
    expect(st.map((s) => s.className)).toEqual(['st done', 'st done', 'st done', 'st current', 'st todo'])
    expect(st[0].textContent).toContain('13:22')
    expect(st[3].textContent).toContain('Waiting for you6 min so far')
    expect(screen.getByTestId('chat-job-line').textContent).toBe('Waiting for you in Owlka. The fix is built and reviewed. It needs your tap to release build 58 to your phone.')
    expect(screen.queryByTestId('chat-job-resend')).toBeNull()
    fireEvent.click(screen.getByTestId('chat-job-open'))
    expect(calls.map((c) => c.cmd)).toEqual(['open_owlka'])
  })

  // MUTATION: offer Send again on every card, or send a new request -> red.
  it('offers Send again only when the hub says so, and it resends that request', async () => {
    render(<ChatJobCard card={{ ...waiting, tone: 'stalled', lead: 'Not picked up yet.', canResend: true }} />)
    fireEvent.click(screen.getByTestId('chat-job-collapsed-task-1'))
    fireEvent.click(screen.getByTestId('chat-job-resend'))
    await screen.findByText('Sent to Owlka again.')
    expect(calls).toEqual([{ cmd: 'chat_owlka_resend', args: { jobId: 'task-1' } }])
  })
})

describe('a settled card', () => {
  // MUTATION: treat every tone as unsettled -> the old card is drawn whole and the collapsed row is missing -> red.
  it('is one line until opened, opens on a click and shuts again; a live card is never collapsed', () => {
    const old = { ...waiting, tone: 'stalled', lead: 'Not picked up yet.', canResend: true } as OwlkaJobCard
    render(<ChatJobCard card={old} />)
    expect(screen.getByTestId('chat-job-collapsed-task-1').textContent).toContain('Not picked up')
    expect(screen.queryByTestId('chat-job-stage-sent')).toBeNull()
    fireEvent.click(screen.getByTestId('chat-job-collapsed-task-1'))
    expect(screen.getByTestId('chat-job-stage-sent')).toBeTruthy()
    fireEvent.click(screen.getByTestId('chat-job-collapse'))
    expect(screen.queryByTestId('chat-job-stage-sent')).toBeNull()
    cleanup()
    render(<ChatJobCard card={waiting} />)
    expect(screen.queryByTestId('chat-job-collapsed-task-1')).toBeNull()
    expect(screen.getByTestId('chat-job-stage-sent')).toBeTruthy()
  })
})

describe('the Chat screen with job cards', () => {
  const tabs = [
    { threadId: 't1', label: 'Tonight’s prints', selected: true },
    { threadId: 't2', label: 'Dragon colours', selected: false },
  ]
  it('draws the conversation’s cards and the status line’s “waiting for you” button', async () => {
    screenNow = { tabs, selected: 't1', items: [], note: null, statusLine: 'Replied 6 m ago', unavailable: null, draft: '', words, subject: null, running: false, owlkaJobs: [waiting], jobsWaiting: '1 request waiting for you' }
    render(<Chat onGo={() => {}} />)
    expect(await screen.findByTestId('chat-job-task-1')).toBeTruthy()
    expect(screen.getByTestId('chat-jobs-waiting').textContent).toBe('1 request waiting for you')
  })

  it('renames a tab: the words typed go to the hub, Escape keeps the old name', async () => {
    screenNow = { tabs, selected: 't1', items: [], note: null, statusLine: null, unavailable: null, draft: '', words, subject: null, running: false }
    render(<Chat onGo={() => {}} />)
    fireEvent.click(await screen.findByTestId('chat-rename-open'))
    const box = screen.getByTestId('chat-rename') as HTMLInputElement
    fireEvent.change(box, { target: { value: 'Christmas prints' } })
    fireEvent.keyDown(box, { key: 'Enter' })
    await waitFor(() => expect(calls.some((c) => c.cmd === 'chat_rename')).toBe(true))
    expect(calls.find((c) => c.cmd === 'chat_rename')!.args).toEqual({ threadId: 't1', title: 'Christmas prints' })
    fireEvent.click(screen.getByTestId('chat-rename-open'))
    fireEvent.keyDown(screen.getByTestId('chat-rename'), { key: 'Escape' })
    expect(calls.filter((c) => c.cmd === 'chat_rename')).toHaveLength(1)
  })
})

describe('closing a tab', () => {
  const two = [
    { threadId: 't1', label: 'Tonight’s prints', selected: true },
    { threadId: 't2', label: 'Dragon colours', selected: false },
  ]
  const base = { items: [], note: null, statusLine: null, unavailable: null, draft: '', words, subject: null, running: false }
  // MUTATION: draw the × only on the open tab (the old behaviour) -> no close on the other tab -> red.
  it('has a visible × on every tab that asks first, and deletes nothing until confirmed', async () => {
    screenNow = { ...base, tabs: two, selected: 't1' }
    render(<Chat onGo={() => {}} />)
    fireEvent.click(await screen.findByTestId('chat-close-t2'))
    expect(screen.getByTestId('chat-delete-confirm')).toBeTruthy()
    expect(calls.some((c) => c.cmd === 'chat_delete')).toBe(false)
    fireEvent.click(screen.getByText('Cancel'))
    expect(screen.queryByTestId('chat-delete-confirm')).toBeNull()
    expect(calls.some((c) => c.cmd === 'chat_delete')).toBe(false)
  })

  // MUTATION: draw ✎ and × on the new conversation's tab -> a rename or delete of "" is offered -> red.
  it('the open new conversation has a tab with no rename and no close (nothing on the hub to name or delete)', async () => {
    screenNow = { ...base, tabs: [{ threadId: '', label: 'New', selected: true }, two[1]], selected: null }
    render(<Chat onGo={() => {}} />)
    const tab = await screen.findByRole('tab', { name: 'New' })
    expect(tab.getAttribute('aria-selected')).toBe('true')
    expect(screen.queryByTestId('chat-rename-open')).toBeNull()
    expect(screen.queryByTestId('chat-close-')).toBeNull()
    expect(screen.getByTestId('chat-close-t2')).toBeTruthy()
  })

  // MUTATION: drop the + button or the composer when no tab is left -> a dead screen -> red.
  it('closing the last tab leaves a usable empty chat: the + and the composer', async () => {
    screenNow = { ...base, tabs: [two[0]], selected: 't1' }
    screenAfterDelete = { ...base, tabs: [], selected: null }
    render(<Chat onGo={() => {}} />)
    fireEvent.click(await screen.findByTestId('chat-close-t1'))
    fireEvent.click(screen.getByText('Delete'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'chat_delete')).toBe(true))
    await waitFor(() => expect(screen.queryByTestId('chat-close-t1')).toBeNull())
    expect(screen.getByTestId('chat-new')).toBeTruthy()
    expect(screen.getByLabelText('Ask or tell it anything')).toBeTruthy()
  })
})

describe('several old cards in one tab', () => {
  // MUTATION: draw settled cards whole -> no collapsed rows, the composer is still there but the cards fill the page -> red.
  it('four old cards are four one-line rows and the conversation and composer are still reachable', async () => {
    const old = (n: number, tone: string) => ({ ...waiting, id: `task-${n}`, tone, lead: null, canResend: tone === 'stalled' }) as OwlkaJobCard
    const line = { id: 'l1', role: 'you', text: 'Is the first layer ok?' } as any
    screenNow = { tabs: [{ threadId: 't1', label: 'Tonight’s prints', selected: true }], selected: 't1', items: [line], note: null, statusLine: null, unavailable: null, draft: '', words, subject: null, running: false, owlkaJobs: [old(1, 'done'), old(2, 'done'), old(3, 'stalled'), old(4, 'stalled')] }
    render(<Chat onGo={() => {}} />)
    await screen.findByTestId('chat-job-collapsed-task-1')
    expect(screen.getAllByTestId(/^chat-job-collapsed-/)).toHaveLength(4)
    expect(screen.queryByTestId('chat-job-stage-sent')).toBeNull()
    expect(screen.getByLabelText('Ask or tell it anything')).toBeTruthy()
    expect(screen.getByText('Is the first layer ok?')).toBeTruthy()
  })
})

describe('several files on one message', () => {
  // MUTATION: send only the first picked file -> red. One file keeps the old body exactly (no `attachments` key).
  it('stages several files and sends them as one message, and one file is the old one-file send', async () => {
    screenNow = { tabs: [], selected: 't1', items: [], note: null, statusLine: null, unavailable: null, draft: '', words, subject: null, running: false }
    render(<Chat onGo={() => {}} />)
    const attach = await screen.findByTestId('chat-attach')
    const a = { name: 'front.jpg', path: '/u/front.jpg', sizeBytes: 3 }
    const b = { name: 'side.jpg', path: '/u/side.jpg', sizeBytes: 4 }
    pickedNext = { files: [a, b], refused: null }
    fireEvent.click(attach)
    await waitFor(() => expect(screen.getByTestId('chat-picked').textContent).toContain('side.jpg'))
    fireEvent.change(screen.getByLabelText('Ask or tell it anything'), { target: { value: 'which is better?' } })
    fireEvent.click(screen.getByLabelText('Send'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'chat_send')).toBe(true))
    const sent = calls.find((c) => c.cmd === 'chat_send')!.args
    expect(sent.message).toBe('which is better?')
    expect(sent.attachment.name).toBe('front.jpg')
    expect(sent.attachments.map((x: any) => x.name)).toEqual(['side.jpg'])

    calls.length = 0
    pickedNext = { files: [a], refused: null }
    fireEvent.click(attach)
    await waitFor(() => expect(screen.getByTestId('chat-picked')).toBeTruthy())
    fireEvent.change(screen.getByLabelText('Ask or tell it anything'), { target: { value: 'and this?' } })
    fireEvent.click(screen.getByLabelText('Send'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'chat_send')).toBe(true))
    expect(Object.keys(calls.find((c) => c.cmd === 'chat_send')!.args).sort()).toEqual(['attachment', 'message'])
  })
})
