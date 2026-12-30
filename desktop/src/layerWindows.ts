/** Where to go on after one window of layers. A very dense layer arrives in parts: `next` then stays on the SAME layer and
 *  `nextPart` says which part to ask for. A new layer starts at part 0. null: the print is loaded. */
export function nextAsk(w: { next: number | null; nextPart: number | null }): { from: number; part: number } | null {
  return w.next === null ? null : { from: w.next, part: w.nextPart ?? 0 }
}
