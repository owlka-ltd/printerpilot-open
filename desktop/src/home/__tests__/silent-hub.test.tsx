// A HUB THAT TAKES THE QUESTION AND NEVER ANSWERS (a frozen hub), driven against a fake `invoke` that hangs.
// Nothing here reaches a hub or a printer. Each test names the change that turns it red.
import { act, cleanup, render, renderHook, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { overview, printerCards } from './homeFixtures'

let silent = false
let held: Array<() => void> = []

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string) => {
    if (silent) await new Promise<void>((go) => held.push(go))
    switch (cmd) {
      case 'printers_overview':
        return overview(Date.now(), { allFine: true })
      case 'printers_screen':
        return { cards: printerCards(Date.now(), { allFine: true }), needsYou: [] }
      default:
        return cmd === 'queue_next_up' || cmd === 'printers' ? [] : null
    }
  },
}))

import PrintersHome, { useHomeData } from '../PrintersHome'
import { resetHomeStore } from '../homeStore'

const home = () => render(<PrintersHome bell={<span />} onOpenModel={() => {}} onOpenMake={() => {}} onOpenJobs={() => {}} onOpenSettings={() => {}} />)
const pass = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)))
const line = () => screen.queryByTestId('verdict-headline')?.textContent ?? ''
const unreachable = () => line().startsWith("Can't reach your Mac")

beforeEach(() => {
  silent = false
  held = []
  resetHomeStore()
  vi.useFakeTimers()
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('a hub that never answers', () => {
  // MUTANT: only a failed question sets `failing` ("Updating…" for ever).
  it('is called unreachable 20 s after the first question it left unanswered, and recovers at the next answer', async () => {
    home()
    await pass(100)
    expect(line()).not.toBe('')
    expect(unreachable()).toBe(false)
    silent = true
    await pass(24_000) // asked at 5 s; 19 s unanswered
    expect(unreachable()).toBe(false)
    await pass(2_000)
    expect(unreachable()).toBe(true)
    silent = false
    held.splice(0).forEach((go) => go())
    await pass(100)
    expect(unreachable()).toBe(false)
  })

  // Asked again BEFORE the 20 s are up (a button pressed on a card does that). Try again itself is only drawn once
  // the warning is up, so the hook is driven directly. MUTANT: the wait kept in the effect, so asking again starts it afresh.
  it('is not given longer by asking again', async () => {
    const { result } = renderHook(() => useHomeData())
    await pass(100)
    expect(result.current.failing).toBe(false)
    silent = true
    await pass(19_900) // asked at 5 s; 15 s unanswered
    expect(result.current.failing).toBe(false)
    act(() => result.current.refresh())
    await pass(4_000)
    expect(result.current.failing).toBe(false)
    await pass(3_000)
    expect(result.current.failing).toBe(true)
  })

  // MUTANT: `setLoaded` left to an answer (a spinner for ever).
  it('is said when it has never answered since the window opened', async () => {
    silent = true
    home()
    await pass(19_000)
    expect(line()).toBe('')
    await pass(2_000)
    expect(unreachable()).toBe(true)
  })

  // MUTANT: the wait counted across the computer's sleep (a warning on every wake).
  it('is not blamed for this computer having been asleep', async () => {
    home()
    await pass(100)
    silent = true
    await pass(6_000)
    vi.setSystemTime(Date.now() + 3_600_000)
    await pass(6_000)
    expect(unreachable()).toBe(false)
    await pass(21_000)
    expect(unreachable()).toBe(true)
  })
})
