// HOW OLD IS THE NEWS. The hub sends when it last
// heard from each printer; THIS APP counts the age itself, every second, so a printer goes "not connecting" by itself
// if the hub falls silent too. Age = device now - skew - heard_at.
//
// Rules kept here, each pinned by home/__tests__/logic.test.ts:
// * ONE line, 20 s, the app's own whatever a hub sends: within it "Updated just now", over it the
//   card goes grey (numbers "at 21:41") and the printer is NOT CONNECTING.
// * Not connecting wins over fine: the line names who is out and who is up to date. When the hub says "needs you" its
//   headline stands and the detail also names who is out.
// * A printer is judged at the hub's NEWEST ANSWER (at - heard_at), never by this computer's own delay. An answer over
//   20 s old says "Updating…" and keeps the hub's words.
// * The hub unreachable: "Can't reach your Mac. Showing 21:38." with the time of the last answer.
import type { Overview, OverviewPrinter } from './homeApi'

export type Fresh = 'live' | 'stale' | 'updating' | 'unreachable' | 'never'

export const LIMIT_S = 20

export function parseMs(iso: string | null | undefined): number | null {
  if (!iso) return null
  const t = Date.parse(iso)
  return Number.isNaN(t) ? null : t
}

/** Seconds since the hub last heard from it, by THIS device's count. null = never heard. */
export function ageSeconds(heardAt: string | null | undefined, skewMs: number, nowMs: number): number | null {
  const h = parseMs(heardAt)
  if (h === null) return null
  return Math.max(0, (nowMs - skewMs - h) / 1000)
}

export function freshnessOf(age: number | null): Fresh {
  if (age === null) return 'never'
  return age <= LIMIT_S ? 'live' : 'stale'
}

/** "3 s", "4 min", "2 h": the hub's own `age_words`, so the two apps say the same. */
export function ageWords(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds))
  if (s < 60) return `${s} s`
  if (s < 3600) return `${Math.floor(s / 60)} min`
  return `${Math.floor(s / 3600)} h`
}

/** "21:41" in this computer's clock. */
export function clock(ms: number | null): string {
  if (ms === null) return ''
  const d = new Date(ms)
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

/** "21:42:33". */
export function clockSeconds(ms: number): string {
  const d = new Date(ms)
  return `${clock(ms)}:${String(d.getSeconds()).padStart(2, '0')}`
}

export interface PrinterFresh {
  age: number | null
  fresh: Fresh
  /** "Updated just now", "Not connecting · last heard 35 s ago", "Updating…", "Can't reach your Mac", or "Not heard from yet". */
  words: string
  /** The device-clock time the news is from, for "at 21:41". */
  heardMs: number | null
}

/** Seconds since the hub's newest answer arrived here. 0 when there is no answer to count from. */
function sinceAnswer(o: Pick<Overview, 'skewMs' | 'at'>, nowMs: number): number {
  return ageSeconds(o.at, o.skewMs, nowMs) ?? 0
}

/** Grey with its time: the printer is not connecting, or what is on screen is not the hub's current answer. */
export const greyed = (f: PrinterFresh | null | undefined) => !!f && (f.fresh === 'stale' || f.fresh === 'updating' || f.fresh === 'unreachable')

/** `age` is the printer's at the hub's newest answer (both times on the hub's clock): what "not connecting" is judged from. */
export function printerFresh(heardAt: string | null | undefined, o: Pick<Overview, 'skewMs' | 'at' | 'failing'>, nowMs: number): PrinterFresh {
  const h = parseMs(heardAt)
  const at = parseMs(o.at)
  const age = h === null ? null : at === null ? ageSeconds(heardAt, o.skewMs, nowMs) : Math.max(0, (at - h) / 1000)
  const since = sinceAnswer(o, nowMs)
  const heardMs = h === null ? null : h + o.skewMs
  const own = freshnessOf(age)
  const fresh: Fresh = own !== 'live' ? own : o.failing ? 'unreachable' : since > LIMIT_S ? 'updating' : 'live'
  const words = {
    never: 'Not heard from yet',
    stale: `Not connecting · last heard ${ageWords((age ?? 0) + since)} ago`,
    updating: 'Updating…',
    unreachable: "Can't reach your Mac",
    live: 'Updated just now',
  }[fresh]
  return { age, fresh, words, heardMs }
}

export type ShownTone = 'fine' | 'needs' | 'unknown' | 'empty' | 'offline'

export interface ShownVerdict {
  tone: ShownTone
  headline: string
  detail: string | null
  /** The newest news among the printers that count; drives "Updated just now". null when the line says who is out. */
  fresh: PrinterFresh | null
  firstPrinter: string | null
  /** Printers whose news is stale by this device's count. */
  staleIds: string[]
}

const NEEDS_GROUPS = ['needs_you', 'check_needed', 'done']
const MAKERS = ['Sovol ', 'Bambu Lab ', 'Bambu ', 'Snapmaker ', 'Prusa ', 'Creality ', 'Elegoo ', 'Anycubic ']

/** "Sovol SV08 Max" -> "SV08 Max" (the iPhone's and the hub's list). */
export function shortName(name: string): string {
  const m = MAKERS.find((x) => name.startsWith(x) && name.length >= x.length + 2)
  return m ? name.slice(m.length) : name
}

/** "A", "A and B", "A, B and C". */
const listed = (names: string[]) => (names.length < 2 ? (names[0] ?? '') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`)
const notConnecting = (ps: OverviewPrinter[]) => `${listed(ps.map((p) => shortName(p.name)))} ${ps.length === 1 ? "isn't" : "aren't"} connecting`

/**
 * The verdict line as it should be drawn NOW. The hub's sentence, unless this device's own count differs about who is
 * connecting, or the hub itself cannot be reached.
 */
export function shownVerdict(o: Overview, nowMs: number, hub: { failing: boolean; lastOkMs: number | null }): ShownVerdict {
  const counted = o.printers.filter((p) => p.group !== 'off')
  const freshOf = (p: OverviewPrinter) => printerFresh(p.heardAt, o, nowMs)
  // Over the 20 s line by this device's count, or, with no time at all, the hub's own flag.
  const out = counted.filter((p) => {
    const f = freshOf(p)
    return f.age === null ? p.stale : f.fresh === 'stale'
  })
  const staleIds = out.map((p) => p.id)
  const up = counted.filter((p) => !staleIds.includes(p.id))
  const ages = counted.map(freshOf).filter((f) => f.age !== null)
  const newest = ages.length ? ages.reduce((a, b) => ((a.age ?? 1e12) <= (b.age ?? 1e12) ? a : b)) : null
  const base = { fresh: out.length ? null : newest, firstPrinter: o.verdict.firstPrinter, staleIds }
  const offLines = o.printers.filter((p) => p.group === 'off').map((p) => `${p.name} is off.`)

  if (hub.failing) {
    return { ...base, tone: 'offline', headline: `Can't reach your Mac.${hub.lastOkMs ? ` Showing ${clock(hub.lastOkMs)}.` : ''}`, detail: null }
  }
  const tone = o.verdict.tone
  if (tone === 'empty') return { ...base, tone: 'empty', headline: o.verdict.headline || 'No printers yet', detail: null }
  // Our own link is behind (the window was asleep, a slow read): the hub's words, and no printer is judged by it.
  const since = sinceAnswer(o, nowMs)
  if (since > LIMIT_S) {
    const fresh: PrinterFresh = { age: null, fresh: 'updating', words: 'Updating…', heardMs: null }
    return { ...base, fresh, tone: tone === 'needs' || tone === 'fine' ? tone : 'unknown', headline: o.verdict.headline, detail: o.verdict.detail }
  }

  if (tone === 'needs') {
    let detail = o.verdict.detail
    if (out.length || counted.some((p) => p.stale)) {
      const fine = up.filter((p) => !NEEDS_GROUPS.includes(p.group)).length
      const parts = [
        ...(fine ? [fine === 1 ? 'The other one is fine.' : `The other ${fine} are fine.`] : []),
        ...(out.length ? [`${notConnecting(out)}.`] : []),
        ...offLines,
      ]
      detail = parts.join(' ') || null
    }
    return { ...base, tone: 'needs', headline: o.verdict.headline, detail }
  }

  // Not connecting wins over fine.
  if (out.length) {
    const oldest = out.map((p) => freshOf(p).age).filter((a): a is number => a !== null)
    const parts = [
      ...(oldest.length ? [`Last heard ${ageWords(Math.max(...oldest) + since)} ago.`] : []),
      ...(up.length ? [`${listed(up.map((p) => shortName(p.name)))} ${up.length === 1 ? 'is' : 'are'} up to date.`] : []),
    ]
    return {
      ...base,
      tone: 'unknown',
      // The only printer there is gets its whole name.
      headline: counted.length === 1 ? `${out[0].name} isn't connecting` : up.length ? notConnecting(out) : 'None of your printers are connecting',
      detail: parts.join(' ') || null,
      firstPrinter: out[0].id,
    }
  }
  if (tone === 'unknown') {
    // The hub's answer had one out; this device has heard from it since.
    const n = counted.length
    const headline = n === 0 ? 'Nothing is switched on' : n === 1 ? 'Your printer is fine' : n === 2 ? 'Both printers are fine' : `All ${n} printers are fine`
    return { ...base, tone: 'fine', headline, detail: offLines.join(' ') || null }
  }
  return { ...base, tone: 'fine', headline: o.verdict.headline, detail: o.verdict.detail }
}
