// JOBS, grouped per printer (redesign, mockup mac-11 Jobs). Pure, so the tests pin it.
//
// One group per printer, in the order the Printers screen gives them: what it is doing NOW (with the way to its fix), then
// NEXT, its own queue in print order, each job saying when it can start or why it cannot, with the fix on the row. decision
// 3b: a STUCK job carries its fix button and Remove, and nothing skips past it.
import type { NeedsYouItem, PrinterCard, QueueEntry, QueueView } from './api'

export type Tone = 'ok' | 'warn' | 'bad' | 'grey'

/** A history row that is the printer's live print: "Printing now", or "Paused now" for a paused printer (real-maker
 * check: a paused print used to read "Printing now"). */
export const isLiveOutcome = (outcome: string | null | undefined): boolean => outcome === 'Printing now' || outcome === 'Paused now'

export interface NowRow {
  title: string
  /** "62% · 1 h 48 m left" or the printer's own words about why it stopped. */
  line: string
  tone: 'now' | 'warn' | 'bad'
  /** The printer needs him: its page holds the fix (Load filament, Resume, Restart). */
  needsYou: boolean
}

export interface NextRow {
  entry: QueueEntry
  /** What leads the second line: "Next" for the first, then nothing. */
  lead: string | null
  /** "available after the trees, about 23:30", "can't start: …", "ready to start". */
  line: string
  tone: 'muted' | 'bad' | 'good'
  /** The fix button on a stuck row (decision 3b): "Prepare again at 50° or more". null: none, Remove alone fixes it. */
  fix: { action: string; label: string } | null
  stuck: boolean
  /** The hub offered it to this printer now: Start. */
  startable: boolean
  canRemove: boolean
}

export interface JobsGroup {
  /** null: the jobs in a queue that prints on several printers ("Any printer"). */
  printerId: string | null
  name: string
  photoKey: string | null
  pill: { text: string; tone: Tone }
  now: NowRow | null
  next: NextRow[]
}

const EMPTY_PILL = { text: 'Off', tone: 'grey' as Tone }

export function pillFor(card: PrinterCard): { text: string; tone: Tone } {
  switch (card.group) {
    case 'needsYou':
      return { text: card.state_label, tone: card.state_label === 'Paused' ? 'warn' : 'bad' }
    case 'onTrack':
      return { text: 'On track', tone: 'ok' }
    case 'ready':
      return { text: 'Ready', tone: 'ok' }
    default:
      return EMPTY_PILL
  }
}

export function nowFor(card: PrinterCard, needs: NeedsYouItem | null): NowRow | null {
  if (needs) {
    // "paused at" only when the printer IS paused. A notice on a printer that is still printing (an alert, such as
    // "Print notifications are not reaching your phone") must not read as a stopped print (found by the Mac UX sweep:
    // the SV08 Max printing at 42% showed "paused at 42%").
    const paused = needs.kind === 'paused' || card.state_label === 'Paused'
    const pct = card.percent !== null && card.running ? `${paused ? 'paused at ' : ''}${Math.round(card.percent)}%` : null
    return {
      title: card.print_name ?? card.job_title ?? needs.printerName,
      line: [pct, needs.message].filter(Boolean).join(' · '),
      tone: needs.kind === 'paused' ? 'warn' : 'bad',
      needsYou: true,
    }
  }
  if (!card.running) return null
  const bits = [card.percent !== null ? `${Math.round(card.percent)}%` : null, card.eta_text].filter(Boolean)
  return { title: card.print_name ?? card.job_title ?? 'Printing', line: bits.join(' · '), tone: 'now', needsYou: false }
}

/** The job's line, in the hub's words. A stuck job says why and is red; a ready one says so; otherwise when it can start. */
export function nextLine(e: QueueEntry, ready: boolean): Pick<NextRow, 'line' | 'tone' | 'fix' | 'stuck'> {
  if (e.stuck) return { line: lowerFirst(e.stuck.reason), tone: 'bad', fix: e.stuck.fixButton, stuck: true }
  if (e.problem) return { line: lowerFirst(e.problem), tone: 'bad', fix: null, stuck: false }
  if (ready) return { line: 'ready to start', tone: 'good', fix: null, stuck: false }
  if (!e.startable) return { line: lowerFirst(e.needs ?? 'not prepared yet'), tone: 'muted', fix: null, stuck: false }
  if (e.blockedReason) return { line: lowerFirst(e.blockedReason), tone: 'muted', fix: null, stuck: false }
  if (e.plan?.doneText) return { line: lowerFirst(e.plan.doneText), tone: 'muted', fix: null, stuck: false }
  return { line: 'waiting its turn', tone: 'muted', fix: null, stuck: false }
}

function lowerFirst(s: string): string {
  // "Can't start: …" reads as one line after "Next ·", as the mockup has it. A name (the "SV08 Max") keeps its capital.
  return /^(Can't|Cannot|Waiting|Ready|Not|Starts|Available|Done|Everything)\b/.test(s) ? s.charAt(0).toLowerCase() + s.slice(1) : s
}

/** The entries in print order: his queues in his order, each queue's own order. */
export function inPrintOrder(q: QueueView): QueueEntry[] {
  const byId = new Map(q.entries.map((e) => [e.id, e]))
  const seen = new Set<string>()
  const out: QueueEntry[] = []
  for (const s of q.queues) {
    for (const id of s.entryIds) {
      const e = byId.get(id)
      if (e && !seen.has(id)) {
        out.push(e)
        seen.add(id)
      }
    }
  }
  for (const e of q.entries) if (!seen.has(e.id)) out.push(e)
  return out
}

export function groupJobs(cards: PrinterCard[], needsYou: NeedsYouItem[], queue: QueueView | null): JobsGroup[] {
  const entries = queue ? inPrintOrder(queue) : []
  const readyFor = new Map((queue?.ready ?? []).map((r) => [r.entryId, r.printerId]))
  const known = new Set(cards.map((c) => c.id))
  const rows = (list: QueueEntry[], printerId: string | null): NextRow[] =>
    list.map((e, i) => {
      const ready = printerId !== null ? readyFor.get(e.id) === printerId : readyFor.has(e.id)
      const l = nextLine(e, ready)
      return { entry: e, lead: i === 0 ? 'Next' : null, ...l, startable: ready && !l.stuck, canRemove: e.canRemove }
    })
  const groups: JobsGroup[] = cards.map((c) => ({
    printerId: c.id,
    name: c.name,
    photoKey: c.photo_key,
    pill: pillFor(c),
    now: nowFor(c, needsYou.find((n) => n.printerId === c.id) ?? null),
    next: rows(
      entries.filter((e) => e.targetPrinterId === c.id),
      c.id,
    ),
  }))
  const loose = entries.filter((e) => !e.targetPrinterId || !known.has(e.targetPrinterId))
  if (loose.length) groups.push({ printerId: null, name: 'Any printer', photoKey: null, pill: { text: `${loose.length} waiting`, tone: 'grey' }, now: null, next: rows(loose, null) })
  return groups
}

/** May `dragged` be dropped on `target`? Only inside one printer's group and one queue: moving a job to another printer
 *  is "Prepare again for …", because it has to be sliced for that printer. */
export function canDrop(group: JobsGroup, dragged: string, target: string): boolean {
  if (dragged === target) return false
  const a = group.next.find((r) => r.entry.id === dragged)
  const b = group.next.find((r) => r.entry.id === target)
  return !!a && !!b && a.entry.queueId === b.entry.queueId
}

/** "Show all 212 prints". */
export function showAllText(countText: string, shown: number, total: number): string | null {
  if (total <= shown) return null
  const n = /\d[\d,]*/.exec(countText)?.[0] ?? String(total)
  return `Show all ${n} prints`
}
