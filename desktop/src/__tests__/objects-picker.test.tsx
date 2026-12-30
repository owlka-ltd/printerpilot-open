// The skip picker as the customer meets it: 30 labelled objects, numbered rows, a search box, a Skip button that says what
// it will skip, and no way to skip the last one.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

const objects = Array.from({ length: 30 }, (_, i) => {
  const cx = ((i % 6) + 0.5) / 6
  const cy = (Math.floor(i / 6) + 0.5) / 5
  return {
    name: `dragon_ID_${i}_copy_0`, label: `Dragon ${i + 1}`, number: i + 1, cx, cy, skipped: i === 4, current: i === 2,
    points: [[cx - 0.03, cy - 0.03], [cx + 0.03, cy - 0.03], [cx + 0.03, cy + 0.03], [cx - 0.03, cy + 0.03]].map((p) => p.join(',')).join(' '),
  }
})
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string) => {
    if (cmd !== 'printer_objects') throw new Error(`unexpected command ${cmd}`)
    return { aspect: 1, objects, note: null }
  },
}))

import { ObjectsPicker } from '../LiveControls'

afterEach(() => cleanup())

describe('the skip picker with 30 objects', () => {
  // MUTATION: in ObjectsPicker drop the `objects.length > 20` search box -> red.
  it('numbers every row, offers a search, and filters by number or name', async () => {
    render(<ObjectsPicker printerId="p" busy={false} reloadKey={0} onSkip={() => {}} />)
    await screen.findByText('Dragon 30')
    const search = screen.getByLabelText('Find an object by number or name')
    fireEvent.change(search, { target: { value: 'dragon 12' } })
    expect(screen.queryByText('Dragon 30')).toBeNull()
    expect(screen.getByText('Dragon 12')).toBeTruthy()
    fireEvent.change(search, { target: { value: 'zebra' } })
    expect(screen.getByText(/No object matches/)).toBeTruthy()
  })

  // MUTATION: in skipPlan drop `&& !o.skipped` from the targets, or enable the button when verdict is not 'ok' -> red.
  it('the Skip button names what it will skip, hands the plan over, and skipped rows cannot be ticked', async () => {
    const onSkip = vi.fn()
    render(<ObjectsPicker printerId="p" busy={false} reloadKey={0} onSkip={onSkip} />)
    await screen.findByText('Dragon 30')
    const boxes = screen.getAllByRole('checkbox') as HTMLInputElement[]
    expect(boxes[4].disabled).toBe(true)
    fireEvent.click(boxes[6])
    expect(screen.getByRole('button', { name: 'Skip Dragon 7' })).toBeTruthy()
    fireEvent.click(boxes[7])
    fireEvent.click(screen.getByRole('button', { name: 'Skip 2 objects' }))
    expect(onSkip).toHaveBeenCalledTimes(1)
    expect(onSkip.mock.calls[0][0].targets.map((o: { number: number }) => o.number)).toEqual([7, 8])
  })

  it('refuses to skip everything that is left, and says why', async () => {
    const onSkip = vi.fn()
    render(<ObjectsPicker printerId="p" busy={false} reloadKey={0} onSkip={onSkip} />)
    await screen.findByText('Dragon 30')
    const boxes = screen.getAllByRole('checkbox') as HTMLInputElement[]
    boxes.filter((b) => !b.disabled).forEach((b) => fireEvent.click(b))
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('ends the print'))
    const button = screen.getByRole('button', { name: /Skip 29 objects/ }) as HTMLButtonElement
    expect(button.disabled).toBe(true)
    fireEvent.click(button)
    expect(onSkip).not.toHaveBeenCalled()
  })
})
