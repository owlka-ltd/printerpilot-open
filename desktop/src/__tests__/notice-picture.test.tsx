// WAVE 3 (c): an alert row shows the picture the hub froze for it, as a thumbnail that opens full size; a row from a hub with no
// picture address shows none and is otherwise unchanged. A camera frame IS allowed here (it is the point of the notice).
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

const row = (id: string, pictureUrl: string | null) => ({
  id, printerId: 'a1', printerName: 'A1', jobName: null, jobPictureOf: null, category: 'firstLayerDone', title: 'First layer down',
  advice: 'Have a look before you leave it.', text: 'A1: first layer down', tone: 'warning', unread: false, recovered: false,
  atText: null, whenText: 'now', canDismiss: true, pictureUrl,
})
let rows = [row('a1|n1', '/v1/notices/n1/picture'), row('a1|n2', null)]
const asked: string[] = []
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any) => {
    if (cmd === 'alerts_view') return { rows, earlier: [], unread: 0, canClear: true, emptyTitle: null, emptyMessage: null }
    if (cmd === 'alerts_mark_read') return null
    if (cmd === 'picture') {
      asked.push(args.address)
      return { dataUrl: 'data:image/jpeg;base64,AAAA', source: 'camera', reason: null, pending: false }
    }
    throw new Error(`unexpected command ${cmd}`)
  },
}))

import Alerts from '../Alerts'
afterEach(() => cleanup())

describe('a notice picture', () => {
  // MUTANT: drop the NoticePicture from the row, or run it through rowPicture (which blanks a camera frame).
  it('is drawn only on the row that has one, asked for by its address, and opens full size', async () => {
    render(<Alerts onOpenPrinter={() => {}} onUnread={() => {}} />)
    await screen.findByTestId('alert-a1|n1')
    await waitFor(() => expect(screen.getAllByTestId('notice-picture')).toHaveLength(1))
    expect(asked).toEqual(['/v1/notices/n1/picture'])
    expect(screen.getByTestId('alert-a1|n1').querySelector('[data-testid="notice-picture"]')).toBeTruthy()
    expect(screen.getByTestId('alert-a1|n2').querySelector('[data-testid="notice-picture"]')).toBeNull()
    fireEvent.click(screen.getByTestId('opens-full-size'))
    expect(await screen.findByTestId('lightbox')).toBeTruthy()
  })
})
