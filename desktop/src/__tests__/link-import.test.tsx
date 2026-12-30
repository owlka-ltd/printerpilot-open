// IMPORT FROM A PASTED LINK (review gap 16: the Mac said "that opens on the phone"). Pins: the sheet shows Rust's words
// for the page, ONLY Add saves it (one `import_link` with the sheet's own id, the same id if pressed again), a rejected
// link says why and offers no Add, and a link pasted into the window (not into a text box) opens the sheet.
// MUTATIONS at the bottom.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
let importFails = false
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any = {}) => {
    calls.push({ cmd, args })
    if (cmd === 'link_review') {
      if (!/^https:\/\/makerworld\.com\//.test(args.url.trim())) throw "That isn't a web address PrinterPilot can save."
      return {
        url: args.url.trim(), site: 'MakerWorld',
        known: ['A link to a page on MakerWorld. No model file has been downloaded.', 'Adding it saves a bookmark.'],
        unknown: ['Which file you will download from it.'], addButton: 'Add to Library', notNowButton: 'Not now',
      }
    }
    if (cmd === 'import_link') {
      if (importFails) throw 'Cannot reach the hub right now. Try again in a moment.'
      return { addedLine: 'Saved to your Library as a link.', name: 'Dragon', path: null, flow: null }
    }
    return null
  },
}))

import { LinkImport, looksLikeLink, useLinkPaste } from '../LinkImport'
import { useState } from 'react'

beforeEach(() => {
  calls.length = 0
  importFails = false
})
afterEach(cleanup)

const imports = () => calls.filter((c) => c.cmd === 'import_link')

describe('the link sheet', () => {
  it('shows what is known about the page and saves nothing until Add', async () => {
    const arrived: unknown[] = []
    render(<LinkImport url="https://makerworld.com/en/models/1" onClose={() => {}} onArrived={(a) => arrived.push(a)} />)
    expect(await screen.findByText('A model page on MakerWorld')).toBeTruthy()
    expect(screen.getByText('A link to a page on MakerWorld. No model file has been downloaded.')).toBeTruthy()
    expect(imports()).toHaveLength(0)
    fireEvent.click(screen.getByTestId('link-import-add'))
    await waitFor(() => expect(arrived).toHaveLength(1))
    expect(imports()[0].args.url).toBe('https://makerworld.com/en/models/1')
  })

  it('a second Add after a failure sends the SAME id, so the Library gets one entry', async () => {
    importFails = true
    render(<LinkImport url="https://makerworld.com/en/models/1" onClose={() => {}} onArrived={() => {}} />)
    fireEvent.click(await screen.findByTestId('link-import-add'))
    expect((await screen.findByTestId('link-import-problem')).textContent).toContain('Cannot reach the hub')
    importFails = false
    fireEvent.click(screen.getByTestId('link-import-add'))
    await waitFor(() => expect(imports()).toHaveLength(2))
    expect(imports()[0].args.clientId).toBe(imports()[1].args.clientId)
  })

  it('a link it will not take says why, with no Add', async () => {
    render(<LinkImport url="https://192.168.50.5/x" onClose={() => {}} onArrived={() => {}} />)
    expect((await screen.findByTestId('link-import-problem')).textContent).toContain('isn’t a web address'.replace('’', "'"))
    expect(screen.queryByTestId('link-import-add')).toBeNull()
  })
})

describe('pasting a link into the window', () => {
  function Harness() {
    const [url, setUrl] = useState<string | null>(null)
    useLinkPaste(setUrl, true)
    return (
      <div>
        <input aria-label="a text box" />
        {url && <LinkImport url={url} onClose={() => setUrl(null)} onArrived={() => {}} />}
      </div>
    )
  }
  const paste = (target: EventTarget, text: string) => {
    const e = new Event('paste', { bubbles: true, cancelable: true }) as Event & { clipboardData: unknown }
    e.clipboardData = { getData: () => text }
    target.dispatchEvent(e)
  }

  it('opens the sheet for a link pasted outside a text box, and leaves a text box’s paste alone', async () => {
    render(<Harness />)
    paste(screen.getByLabelText('a text box'), 'https://makerworld.com/en/models/2')
    expect(screen.queryByTestId('link-import')).toBeNull()
    paste(document.body, '  https://makerworld.com/en/models/2  ')
    expect(await screen.findByTestId('link-import')).toBeTruthy()
    expect(screen.getByTestId('link-import-url').textContent).toBe('https://makerworld.com/en/models/2')
  })

  it('only one https address counts as a link', () => {
    expect(looksLikeLink('https://printables.com/model/1')).toBe(true)
    expect(looksLikeLink('http://printables.com/model/1')).toBe(false)
    expect(looksLikeLink('dragon https://printables.com/model/1')).toBe(false)
  })
})

// MUTATIONS (each run red, then restored): `clientId` made per press (Date.now() inside `add`); the paste listener not
// skipping INPUT targets; the Add button drawn before the review arrived.
