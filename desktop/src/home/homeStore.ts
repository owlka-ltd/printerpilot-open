// What this device remembers about cards between screens, for this app session: "It's fine" and "Dismiss" answers, and
// "Mark as dealt with" (which sends nothing). Shared by the home screen, the printer page and the bell, so a card
// answered in one place is answered everywhere.
//
// It's fine / Dismiss are SENT AT ONCE (the hub clears that one alert), as on the iPhone. The bell keeps an Undo for the
// rest of the app session: Undo asks the hub to restore the alert, which it does only while the printer still reports
// it. If the hub says no, the row says "The printer no longer reports this" and keeps Look again.
import { useSyncExternalStore } from 'react'
import { homeApi } from './homeApi'

export const GONE_TEXT = 'The printer no longer reports this.'

export interface FineAnswer {
  key: string
  printerId: string
  printerName: string
  alertId: string
  title: string
  atMs: number
  /** "It's fine" or a plain Dismiss: the row words differ, the Undo is the same. */
  kind: 'fine' | 'dismissed'
  /** The clear or the restore is in flight. */
  busy: boolean
  /** Undo was asked for and the printer no longer reports it: nothing to bring back. */
  gone: boolean
  /** The hub would not clear or restore it: said on the row. */
  problem: string | null
}

interface Hidden {
  cardId: string
  /** Hidden until the printer leaves this state. */
  stateKey: string
}

let answers: FineAnswer[] = []
let hidden: Hidden[] = []
const listeners = new Set<() => void>()
let snapshot = { fine: answers, hidden }

function emit() {
  snapshot = { fine: answers, hidden }
  listeners.forEach((l) => l())
}
const patch = (key: string, p: Partial<FineAnswer>) => {
  answers = answers.map((f) => (f.key === key ? { ...f, ...p } : f))
  emit()
}

export const keyOf = (printerId: string, alertId: string) => `${printerId}|${alertId}`

/** "It's fine" or "Dismiss": hidden at once and sent at once. The bell keeps Undo for this session. */
export function answerCard(
  a: { printerId: string; printerName: string; alertId: string; title: string },
  kind: 'fine' | 'dismissed',
  nowMs = Date.now(),
): Promise<void> {
  const key = keyOf(a.printerId, a.alertId)
  answers = [{ ...a, key, kind, atMs: nowMs, busy: true, gone: false, problem: null }, ...answers.filter((f) => f.key !== key)]
  emit()
  return homeApi
    .clearOne(a.printerId, a.alertId)
    .then(() => patch(key, { busy: false }))
    .catch((e) => patch(key, { busy: false, problem: String(e) }))
}

export function sayItsFine(a: { printerId: string; printerName: string; alertId: string; title: string }, nowMs = Date.now()) {
  return answerCard(a, 'fine', nowMs)
}

/** Undo: ask the hub to show it again. Restored -> the row goes and the card comes back; not -> "no longer reports this". */
export async function undoAnswer(key: string): Promise<boolean> {
  const f = answers.find((x) => x.key === key)
  if (!f || f.busy || f.gone) return false
  patch(key, { busy: true, problem: null })
  try {
    const back = await homeApi.restore(f.printerId, f.alertId)
    if (back) {
      answers = answers.filter((x) => x.key !== key)
      emit()
    } else patch(key, { busy: false, gone: true })
    return back
  } catch (e) {
    patch(key, { busy: false, problem: String(e) })
    return false
  }
}

/** Hidden here while the answer stands (a failed clear does not hide the card). */
export function isAnsweredFine(printerId: string, alertId: string | null): boolean {
  return !!alertId && answers.some((f) => f.key === keyOf(printerId, alertId) && !f.problem)
}

export function markDealtWith(cardId: string, stateKey: string) {
  hidden = [...hidden.filter((h) => h.cardId !== cardId), { cardId, stateKey }]
  emit()
}

/** Is this card hidden here? A card stays hidden only while its printer is in the state it was dealt with in. */
export function isDealtWith(cardId: string, stateKey: string | null | undefined): boolean {
  return hidden.some((h) => h.cardId === cardId && h.stateKey === (stateKey ?? ''))
}

export function useHomeStore() {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l)
      return () => listeners.delete(l)
    },
    () => snapshot,
  )
}

/** Tests only. */
export function resetHomeStore() {
  answers = []
  hidden = []
  emit()
}
