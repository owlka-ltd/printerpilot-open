// The pure rules of the shared printer order: no state, no hub. See printerOrder.ts for the store that uses them.

/** `items` in the order of `order`. An item `order` does not name keeps its place after the named ones; an id with no item is
 *  ignored; a repeated id is drawn once. */
export function applyOrder<T extends { id: string }>(items: T[], order: string[]): T[] {
  const byId = new Map<string, T>()
  for (const it of items) if (!byId.has(it.id)) byId.set(it.id, it)
  const out: T[] = []
  const used = new Set<string>()
  for (const id of order) {
    const it = byId.get(id)
    if (it && !used.has(id)) {
      used.add(id)
      out.push(it)
    }
  }
  for (const it of items) {
    if (!used.has(it.id)) {
      used.add(it.id)
      out.push(it)
    }
  }
  return out
}

/** The order after dropping `dragged` onto `target`: it takes the target's place and the ones between slide over. Dragging down
 *  lands after the target, up lands before it. Unknown ids change nothing. */
export function moving(ids: string[], dragged: string, target: string): string[] {
  const from = ids.indexOf(dragged)
  const to = ids.indexOf(target)
  if (dragged === target || from < 0 || to < 0) return ids
  const out = ids.slice()
  out.splice(from, 1)
  out.splice(to, 0, dragged)
  return out
}

/** What a drag carries. Prefixed so text dragged in from another app is never taken for a printer. */
export const DRAG_PREFIX = 'printerpilot-printer:'
export const payloadOf = (id: string) => DRAG_PREFIX + id
export const idFromPayload = (s: string): string | null => (s.startsWith(DRAG_PREFIX) ? s.slice(DRAG_PREFIX.length) : null)

