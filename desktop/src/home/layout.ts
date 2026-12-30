// WHERE EACH PRINTER GOES ON THE MAC HOME (mac-01): every printer exactly once. The big left slot goes to the printer
// that needs you (worst first); if nothing needs you, to the one that is printing. The right column holds the rest:
// any other printer that needs you, then PRINTING, then READY (switched-off printers last, under Ready). Pure.
import type { PrinterCard } from '../api'
import { isAnsweredFine, isDealtWith } from './homeStore'
import type { HubCard, OverviewPrinter } from './homeApi'
import { applyOrder } from '../printerOrder'

export interface HomeLayout {
  lead: string | null
  /** The lead is there because it needs him (not merely the first printer printing). */
  leadNeedsYou: boolean
  needs: string[]
  printing: string[]
  ready: string[]
}

const NEEDS = ['needs_you', 'check_needed']

/** The cards this device still shows for a printer: not dealt with here, not answered "It's fine". */
export function openCards(p: OverviewPrinter | undefined, stateKey: string | null | undefined): HubCard[] {
  return (p?.cards ?? []).filter((c) => !isDealtWith(c.id, stateKey) && !isAnsweredFine(c.printerId ?? '', c.alertId))
}

/** `order` is the ONE shared printer order. Inside each section the printers keep it (the section still follows the state: a
 *  printer that needs you is in Needs you, wherever he has dragged it). */
export function layoutHome(overview: OverviewPrinter[], cards: PrinterCard[], order: string[] = []): HomeLayout {
  const seen: string[] = []
  for (const p of overview) if (!seen.includes(p.id)) seen.push(p.id)
  for (const c of cards) if (!seen.includes(c.id)) seen.push(c.id)
  const ids = applyOrder(seen.map((id) => ({ id })), order).map((x) => x.id)
  const ov = (id: string) => overview.find((p) => p.id === id)
  const card = (id: string) => cards.find((c) => c.id === id)

  const needs: { id: string; rank: number }[] = []
  const printing: string[] = []
  const ready: string[] = []
  const done: string[] = []
  const off: string[] = []
  for (const id of ids) {
    const p = ov(id)
    const c = card(id)
    const stillOpen = p ? openCards(p, c?.state_key).length > 0 : false
    if (p && NEEDS.includes(p.group) && stillOpen) needs.push({ id, rank: p.rank })
    else if (!p && c?.group === 'needsYou') needs.push({ id, rank: 5 })
    else if (c?.running || p?.group === 'on_track' || (p && NEEDS.includes(p.group) && c?.running)) printing.push(id)
    else if (p?.group === 'off' || c?.group === 'offline') off.push(id)
    else if (c?.done || p?.group === 'done') done.push(id)
    else ready.push(id)
  }
  // Worst first among the printers that need him; equal ranks keep his order (sort is stable).
  needs.sort((a, b) => a.rank - b.rank)
  const needIds = needs.map((n) => n.id)
  const lead = needIds[0] ?? printing[0] ?? null
  return {
    lead,
    leadNeedsYou: needIds.length > 0,
    needs: needIds.filter((i) => i !== lead),
    printing: printing.filter((i) => i !== lead),
    // A finished print with its part still on the plate is Ready's first row: it is the one that wants his hand.
    ready: [...done, ...ready, ...off],
  }
}
