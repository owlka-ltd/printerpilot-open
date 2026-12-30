/**
 * WHEN A PRINT OR A QUEUE WILL FINISH, IN WORDS. A bare clock time for a finish two days off reads as tonight, so the day
 * is judged by CALENDAR DAY in the viewer's time zone, never by hours:
 *
 *  - today: "21:38"
 *  - the next day: "21:38 +1"
 *  - any later day: "Thursday 31st at 21:38"
 *
 * The same table of cases (`tests/fixtures/finish_time_cases.json`) holds the Swift, Rust and Python versions to the same
 * words. `timeZone` is for tests; leave it out to use this computer's.
 */
const WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']

function parts(ms: number, timeZone?: string) {
  const f = new Intl.DateTimeFormat('en-GB', { timeZone, year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
  const got: Record<string, string> = {}
  for (const p of f.formatToParts(new Date(ms))) got[p.type] = p.value
  // The calendar date as a count of days, so two dates subtract whatever the clocks did between them.
  const serial = Date.UTC(Number(got.year), Number(got.month) - 1, Number(got.day)) / 86_400_000
  return { serial, day: Number(got.day), time: `${got.hour}:${got.minute}` }
}

/** Whole calendar days from now's day to the finish's day. Negative for a day already gone. */
export function daysAhead(atMs: number, nowMs: number, timeZone?: string): number {
  return parts(atMs, timeZone).serial - parts(nowMs, timeZone).serial
}

/** The long form applies: too wide to be one of a row of figures. */
export const isLaterDay = (atMs: number, nowMs: number, timeZone?: string): boolean => daysAhead(atMs, nowMs, timeZone) >= 2

export function ordinal(day: number): string {
  if (day % 100 >= 11 && day % 100 <= 13) return `${day}th`
  return `${day}${['th', 'st', 'nd', 'rd'][day % 10] ?? 'th'}`
}

/** null for a day already gone (or a time that cannot be read): each screen keeps its own wording for that. */
export function finishWhen(atMs: number, nowMs: number, timeZone?: string): string | null {
  if (Number.isNaN(atMs)) return null
  const at = parts(atMs, timeZone)
  const ahead = at.serial - parts(nowMs, timeZone).serial
  if (ahead < 0) return null
  if (ahead === 0) return at.time
  if (ahead === 1) return `${at.time} +1`
  return `${WEEKDAYS[new Date(at.serial * 86_400_000).getUTCDay()]} ${ordinal(at.day)} at ${at.time}`
}
