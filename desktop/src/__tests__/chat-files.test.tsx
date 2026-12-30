// FILES BOTH WAYS in the Mac app's Chat (mission), matching the iPhone (ClaudeTabUI ShownFiles): a picture the assistant
// showed is drawn inline, any other file is a chip; a click opens it; right-click or "⋯" gives Open, Save As…, Share… and Show
// in Finder. Sending: the attach button and the photo button open the system Open panel (any kind of file), a drop on the
// window while Chat is open is staged here, and files go by PATH (Rust reads them from disk in pieces, up to 4 GB). These
// drive the real Chat screen against a fake `invoke`.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { act } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
let screenNow: any
let pickedNext: any = { files: [], refused: null }
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any) => {
    calls.push({ cmd, args })
    if (cmd === 'chat_open' || cmd === 'chat_reload') return screenNow
    if (cmd === 'chat_image') return 'data:image/png;base64,iVBORw0KGgo='
    if (cmd === 'chat_pick_files') return pickedNext
    if (cmd === 'chat_file_save') return '/Users/x/Desktop/report.pdf'
    if (cmd === 'chat_send') return { status: 'answered', keepText: false, failure: null, screen: screenNow }
    return null
  },
}))

import Chat from '../Chat'
import { CHAT_FILES_EVENT } from '../outside'

const words = { title: 'Chat', empty: 'x', placeholder: 'Ask', send: 'Send', attach: 'Attach', removeAttachment: 'Remove', newConversation: 'New', delete: 'Delete', deleteTitle: 'd', deleteMessage: 'm', cancel: 'Cancel', attachmentPromise: 'p', notNow: 'Not now' }
const base = { attached: null, steps: [], proposal: null, source: null, jobId: null, options: [], answerable: false, image: null, retryText: null }
const pic = { threadId: 't1', attachmentId: 'a1', name: 'plate.png', picture: true, kindWords: 'PNG · 2 KB' }
const pdf = { threadId: 't1', attachmentId: 'a2', name: 'report.pdf', picture: false, kindWords: 'PDF · 1.4 MB' }
const mk = (items: any[]) => ({ tabs: [], selected: 't1', items, note: null, statusLine: null, unavailable: null, draft: '', words, subject: null, running: false })
const shownLine = { ...base, id: 't3', kind: 'assistant', tone: 'answer', text: 'The plate, sliced', shown: [pic, pdf] }
const sent = (cmd: string) => calls.filter((c) => c.cmd === cmd).map((c) => c.args)

beforeEach(() => {
  calls.length = 0
  pickedNext = { files: [], refused: null }
})
afterEach(cleanup)

describe('what the assistant showed', () => {
  // MUTATION: drop <ShownFiles> from Chat's Line -> red.
  it('draws a picture inline and a PDF as a chip with its name and type', async () => {
    screenNow = mk([shownLine])
    render(<Chat onGo={() => {}} />)
    const img = (await screen.findByAltText('plate.png')) as HTMLImageElement
    expect(img.src).toContain('data:image/png')
    const chip = screen.getByTestId('chat-shown-file')
    expect(chip.textContent).toContain('report.pdf')
    expect(chip.textContent).toContain('PDF · 1.4 MB')
    expect(sent('chat_image')).toEqual([{ threadId: 't1', attachmentId: 'a1' }])
  })

  // MUTATION: make a click do nothing, or open a different attachment -> red.
  it('a click opens the picture or the file in its own app', async () => {
    screenNow = mk([shownLine])
    render(<Chat onGo={() => {}} />)
    fireEvent.click(await screen.findByTestId('chat-shown-file'))
    fireEvent.click(screen.getByTestId('chat-shown-picture'))
    await waitFor(() => expect(sent('chat_file_open')).toHaveLength(2))
    expect(sent('chat_file_open')).toEqual([
      { threadId: 't1', attachmentId: 'a2', name: 'report.pdf' },
      { threadId: 't1', attachmentId: 'a1', name: 'plate.png' },
    ])
  })

  // MUTATION: remove any one of the four menu items, or send the wrong file from it -> red.
  it('right-click offers Open, Save As, Share and Show in Finder, each for that file', async () => {
    screenNow = mk([shownLine])
    render(<Chat onGo={() => {}} />)
    const chip = await screen.findByTestId('chat-shown-file')
    const menuFor = () => {
      fireEvent.contextMenu(chip, { clientX: 120, clientY: 340 })
      return screen.getByTestId('chat-file-menu')
    }
    fireEvent.click(menuFor().querySelector('button:nth-child(2)')!)
    await waitFor(() => expect(sent('chat_file_save')).toEqual([{ threadId: 't1', attachmentId: 'a2', name: 'report.pdf' }]))
    expect(await screen.findByText('Saved to /Users/x/Desktop/report.pdf')).toBeTruthy()
    expect(screen.queryByTestId('chat-file-menu')).toBeNull()

    fireEvent.click(menuFor().querySelector('button:nth-child(3)')!)
    await waitFor(() => expect(sent('chat_file_share')).toEqual([{ threadId: 't1', attachmentId: 'a2', name: 'report.pdf', x: 120, y: 340 }]))

    const m = menuFor()
    expect(Array.from(m.querySelectorAll('button')).map((b) => b.textContent)).toEqual(['Open', 'Save As…', 'Share…', 'Show in Finder'])
    fireEvent.click(m.querySelector('button:nth-child(4)')!)
    await waitFor(() => expect(sent('chat_file_reveal')).toEqual([{ threadId: 't1', attachmentId: 'a2', name: 'report.pdf' }]))

    // The "⋯" button opens the same menu (no right-click needed), on the picture too.
    fireEvent.click(screen.getAllByTestId('chat-shown-more')[0])
    fireEvent.click(screen.getByTestId('chat-file-menu').querySelector('button:nth-child(1)')!)
    await waitFor(() => expect(sent('chat_file_open')).toEqual([{ threadId: 't1', attachmentId: 'a1', name: 'plate.png' }]))
  })
})

describe('sending any file from this computer', () => {
  // MUTATION: go back to the webview reading the file (dataB64), or drop `path` from what is sent -> red.
  it('the attach button opens the Open panel for any kind of file and the file goes by its path', async () => {
    screenNow = mk([])
    render(<Chat onGo={() => {}} />)
    pickedNext = { files: [{ name: 'walkthrough.mov', path: '/u/walkthrough.mov', sizeBytes: 2_500_000_000 }], refused: null }
    fireEvent.click(await screen.findByTestId('chat-attach'))
    await waitFor(() => expect(screen.getByTestId('chat-picked').textContent).toContain('walkthrough.mov'))
    expect(sent('chat_pick_files')).toEqual([{ pictures: false }])
    fireEvent.change(screen.getByLabelText('Ask'), { target: { value: 'what goes wrong at 2:10?' } })
    fireEvent.click(screen.getByLabelText('Send'))
    await waitFor(() => expect(sent('chat_send')).toHaveLength(1))
    expect(sent('chat_send')[0].attachment).toEqual({ name: 'walkthrough.mov', path: '/u/walkthrough.mov' })
    fireEvent.click(screen.getByTestId('chat-add-photo'))
    await waitFor(() => expect(sent('chat_pick_files')[1]).toEqual({ pictures: true }))
  })

  // MUTATION: stop listening for CHAT_FILES_EVENT, or never tell Rust Chat takes drops -> red.
  it('takes drops while open (and gives them back on leaving), staging files and saying what was refused', async () => {
    screenNow = mk([])
    const { unmount } = render(<Chat onGo={() => {}} />)
    await screen.findByTestId('chat-attach')
    await waitFor(() => expect(sent('chat_takes_drops')).toEqual([{ on: true }]))
    act(() => {
      window.dispatchEvent(new CustomEvent(CHAT_FILES_EVENT, { detail: { files: [{ name: 'part.step', path: '/u/part.step', sizeBytes: 9 }], refused: 'Holiday is a folder. Zip it, or pick the files in it.' } }))
    })
    await waitFor(() => expect(screen.getByTestId('chat-picked').textContent).toContain('part.step'))
    expect(screen.getByTestId('chat-failure').textContent).toContain('Holiday is a folder')
    unmount()
    expect(sent('chat_takes_drops')).toEqual([{ on: true }, { on: false }])
  })
})
