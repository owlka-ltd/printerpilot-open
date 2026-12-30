// When a print will finish, in words. The cases are the table every language shares, so a change to any one version that
// words a day differently turns that version red.
import { describe, expect, it } from 'vitest'
import table from '../../../tests/fixtures/finish_time_cases.json'
import { finishWhen, isLaterDay } from '../finishWords'
import { finishShown } from '../home/truth'
import { finishText } from '../PrintSheet'

const ms = (s: string) => Date.parse(s)

describe('finishWhen', () => {
  // RED IF: the day is judged by hours rather than calendar day, the zone is ignored, an ordinal suffix is wrong, or a day
  // already gone is given "+1".
  it.each(table.cases)('$name', (c) => {
    expect(finishWhen(ms(c.at), ms(c.now), c.tz)).toBe(c.text)
    expect(isLaterDay(ms(c.at), ms(c.now), c.tz)).toBe(c.kind === 'later')
  })

  it('says nothing for a time it cannot read', () => {
    // RED IF: an unreadable time is handed to the date formatter, which throws.
    expect(finishWhen(Number.NaN, 0)).toBeNull()
  })
})

describe('the screens that use it', () => {
  const now = new Date(2026, 11, 29, 17, 45)

  it('keeps the stale words on the line of its own', () => {
    // RED IF: "if still going" is lost once the finish leaves the row.
    const at = new Date(2026, 11, 31, 21, 38).toISOString()
    expect(finishShown(at, now.getTime(), false).line).toBe('Finishes Thursday 31st at 21:38')
    expect(finishShown(at, now.getTime(), true).line).toBe('Finishes Thursday 31st at 21:38, if still going')
    expect(finishShown(new Date(2026, 11, 30, 21, 38).toISOString(), now.getTime(), true)).toEqual({ words: '21:38 +1', line: null })
  })

  it('the print sheet words the finish the same way', () => {
    // RED IF: the sheet goes back to a bare clock time for another day.
    expect(finishText('3 h 53 min', now)).toBe('21:38')
    expect(finishText('27 h 53 min', now)).toBe('21:38 +1')
    expect(finishText('51 h 53 min', now)).toBe('Thursday 31st at 21:38')
  })
})
