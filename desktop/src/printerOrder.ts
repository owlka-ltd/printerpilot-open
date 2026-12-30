// THE ONE SHARED PRINTER ORDER (hub `GET/PUT /v1/printers/order`), as the Mac draws it. The hub keeps it, so the phone and this
// app agree. Everything that lists printers draws them in it; dragging a tile onto another changes it.
//
// The rules here are pure and tested. The store below holds an order the hub has not confirmed yet: a drag shows at once, is
// saved to the hub, and if the save fails the screen SAYS so, keeps the order, and sends it again. It is never quietly put back.
import { useSyncExternalStore } from 'react'
import { api, message } from './api'
import { moving } from './printerOrderLogic'

export { applyOrder, moving, DRAG_PREFIX, payloadOf, idFromPayload } from './printerOrderLogic'

// ---- the unconfirmed order ---------------------------------------------------------------------------------------------

const KEY = 'printerpilot.pendingPrinterOrder'

interface State {
  /** The order the customer chose that the hub has not confirmed. null = nothing waiting. */
  pending: string[] | null
  /** Plain words, set when the last save did not reach the hub. */
  problem: string | null
}

function load(): string[] | null {
  try {
    const raw = typeof localStorage?.getItem === 'function' ? localStorage.getItem(KEY) : null
    const v = raw ? JSON.parse(raw) : null
    return Array.isArray(v) && v.length && v.every((x) => typeof x === 'string') ? v : null
  } catch {
    return null
  }
}
function keep(v: string[] | null) {
  try {
    if (typeof localStorage?.setItem !== 'function') return
    if (v) localStorage.setItem(KEY, JSON.stringify(v))
    else localStorage.removeItem(KEY)
  } catch {
    /* a browser that will not store it still shows and saves the order; only a relaunch loses it */
  }
}

let state: State = { pending: load(), problem: null }
let saving = false
const listeners = new Set<() => void>()
const set = (s: Partial<State>) => {
  state = { ...state, ...s }
  listeners.forEach((l) => l())
}

/** Send the waiting order to the hub, again and again while a newer drag has landed meanwhile. */
export async function saveOrder(): Promise<void> {
  if (saving) return
  saving = true
  try {
    while (state.pending) {
      const sent = state.pending
      try {
        await api.setPrinterOrder(sent)
        if (state.pending === sent) {
          keep(null)
          set({ pending: null, problem: null })
        } else set({ problem: null })
      } catch (e) {
        set({ problem: `Couldn't save the new printer order to the hub (${message(e)}). It is kept here and will be sent again.` })
        return
      }
    }
  } finally {
    saving = false
  }
}

/** Drop `dragged` onto `target`, in the order currently on screen. Shows at once; saves in the background. */
export function movePrinter(shown: string[], dragged: string, target: string): void {
  const next = moving(shown, dragged, target)
  if (next === shown || next.join('\n') === shown.join('\n')) return
  keep(next)
  set({ pending: next })
  void saveOrder()
}

/** The hub's order, unless a drag is still waiting to be confirmed. */
export const effectiveOrder = (hubOrder: string[]): string[] => state.pending ?? hubOrder

/** For screens: re-draws when a drag lands or a save fails or succeeds. */
export function usePrinterOrder(): State & { retry: () => void } {
  const s = useSyncExternalStore(
    (l) => {
      listeners.add(l)
      return () => listeners.delete(l)
    },
    () => state,
  )
  return { ...s, retry: () => void saveOrder() }
}

/** Test seam: forget everything, as a fresh launch with nothing stored. */
export function resetPrinterOrderForTests(): void {
  keep(null)
  saving = false
  state = { pending: null, problem: null }
  listeners.forEach((l) => l())
}
