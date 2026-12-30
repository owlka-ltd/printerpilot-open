// After a write, the controls show what the printer now says within about a second, not at the next 5 s read. The read straight
// after the hub's "sent" comes before the printer has reported its new target, so the bed row kept the OLD target and its Off
// question offered "Keep it at 60°" seconds after he set 65° (Mac sweep SweepMacControl, red 15-).
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

let printerTarget = 60
let reads: Array<(v: unknown) => void> | null = null
const view = (target: number) => ({
  printerId: 'p1',
  expectState: 'printing',
  heaters: [{ heater: 'bed', label: 'Bed', current: 60, target, max: 110 }],
  fans: [],
  notes: [],
})
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string) => {
    if (cmd !== 'printer_controls') return null
    const v = view(printerTarget)
    // Held reads: answered by the test, in whatever order it chooses.
    if (reads) return new Promise((r) => reads!.push(() => r(v)))
    return v
  },
}))

import { useControlsView } from '../ControlSection'

function Probe() {
  const c = useControlsView('p1')
  const bed = c.view?.heaters.find((h) => h.heater === 'bed')
  return (
    <>
      <span data-testid="target">{bed ? String(bed.target) : '-'}</span>
      <button onClick={c.reloadAfterWrite}>wrote</button>
    </>
  )
}

beforeEach(() => {
  printerTarget = 60
  reads = null
  vi.useFakeTimers()
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('the controls after a write', () => {
  it('show the new target within a second, long before the 5 s read (MUTATION: reloadAfterWrite reads once only)', async () => {
    render(<Probe />)
    await act(async () => {})
    expect(screen.getByTestId('target').textContent).toBe('60')
    // The write is answered "sent"; the read straight after still sees the old target, the printer reports it a moment later.
    fireEvent.click(screen.getByText('wrote'))
    await act(async () => {})
    expect(screen.getByTestId('target').textContent).toBe('60')
    printerTarget = 65
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000)
    })
    expect(screen.getByTestId('target').textContent).toBe('65')
  })

  it('an older read answering last never puts the old target back (MUTATION: drop the newest-read guard)', async () => {
    render(<Probe />)
    await act(async () => {})
    reads = []
    fireEvent.click(screen.getByText('wrote')) // read A, sees 60
    await act(async () => {})
    printerTarget = 65
    await act(async () => {
      await vi.advanceTimersByTimeAsync(800) // read B, sees 65
    })
    expect(reads.length).toBe(2)
    const [a, b] = reads
    await act(async () => {
      b(undefined)
    })
    expect(screen.getByTestId('target').textContent).toBe('65')
    await act(async () => {
      a(undefined)
    })
    expect(screen.getByTestId('target').textContent).toBe('65')
  })
})
