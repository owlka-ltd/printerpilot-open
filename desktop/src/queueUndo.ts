// REMOVE A QUEUED JOB IN ONE TAP, WITH UNDO (every row can be dismissed in one tap, with Undo, and stays gone). The row goes
// from the screen at once and an Undo is offered for `UNDO_MS`; only when that window has passed is the hub asked to remove it.
// So Undo puts it back exactly where it was (the hub never lost it), and after the window it is gone from the hub, so it stays
// gone after a reload. If the app closes inside the window nothing was removed: the job is shown again, never lost (a record
// vanishing is always worse than one shown twice).
//
// Module-wide, so the Jobs board and the Manage queues screen see the same pending removals, and leaving the screen does
// not cancel one.
import { useSyncExternalStore } from 'react'
import type { QueueView } from './api'

export const UNDO_MS = 8000

export interface PendingRemoval {
  id: string
  name: string
}

interface Entry extends PendingRemoval {
  timer: ReturnType<typeof setTimeout>
}

let pending: Entry[] = []
let snapshot: PendingRemoval[] = []
const listeners = new Set<() => void>()
function emit() {
  snapshot = pending.map(({ id, name }) => ({ id, name }))
  listeners.forEach((l) => l())
}

/**
 * Take the job off the screen now and remove it on the hub after `UNDO_MS`. `send` is the hub call; `done` hears its
 * answer (the new list, or the hub's refusal, after which the row is shown again).
 */
export function removeWithUndo(
  job: PendingRemoval,
  send: () => Promise<QueueView>,
  done: (r: { view?: QueueView; error?: unknown }) => void,
  ms = UNDO_MS,
) {
  if (pending.some((p) => p.id === job.id)) return
  const timer = setTimeout(() => {
    send()
      .then((view) => {
        pending = pending.filter((p) => p.id !== job.id)
        emit()
        done({ view })
      })
      .catch((error) => {
        // Refused or unreachable: nothing was removed, so the row comes back with the reason.
        pending = pending.filter((p) => p.id !== job.id)
        emit()
        done({ error })
      })
  }, ms)
  pending = [...pending, { ...job, timer }]
  emit()
}

/** Undo: the hub was never asked, so the job is back where it was. False when it is too late. */
export function undoRemove(id: string): boolean {
  const p = pending.find((x) => x.id === id)
  if (!p) return false
  clearTimeout(p.timer)
  pending = pending.filter((x) => x.id !== id)
  emit()
  return true
}

export function usePendingRemovals(): PendingRemoval[] {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l)
      return () => listeners.delete(l)
    },
    () => snapshot,
  )
}

/** The list as it should be drawn: the jobs waiting to be removed are left out everywhere they appear. Pure. */
export function withoutPending(q: QueueView | null, ids: string[]): QueueView | null {
  if (!q || ids.length === 0) return q
  const gone = new Set(ids)
  return {
    ...q,
    entries: q.entries.filter((e) => !gone.has(e.id)),
    ready: q.ready.filter((r) => !gone.has(r.entryId)),
    queues: q.queues.map((s) => ({ ...s, entryIds: s.entryIds.filter((id) => !gone.has(id)) })),
  }
}

/** Tests only. */
export function resetPendingRemovals() {
  pending.forEach((p) => clearTimeout(p.timer))
  pending = []
  emit()
}
