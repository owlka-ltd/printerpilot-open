// The redesign's rules that need no screen: freshness and the verdict, what each hub button does, how a press ends,
// the bed floor, unlock-one-command. Each test fails if its rule is reverted.
import { describe, expect, it } from 'vitest'
import { actionable, intentOf } from '../cardIntents'
import { ageSeconds, ageWords, freshnessOf, printerFresh, shownVerdict } from '../freshness'
import type { HubCard, Overview } from '../homeApi'
import { pillFor } from '../PrintersHome'
import { afterUse, checkBed, expired, isUnlocked, stepBed, unlockOne, UNLOCK_MS } from '../locks'
import { afterAnswer, afterAskingAgain, confirmedBy } from '../sending'

const T = { amberS: 10, staleS: 30, lostS: 120 }
const NOW = Date.parse('2025-10-26T21:42:07Z')
const ago = (s: number) => new Date(NOW - s * 1000).toISOString()

function ov(over: Partial<Overview> = {}): Overview {
  return {
    at: new Date(NOW).toISOString(),
    skewMs: 0,
    thresholds: T,
    verdict: { tone: 'fine', headline: 'All 3 printers are fine', detail: null, firstPrinter: null },
    printers: [
      { id: 'h3c', name: 'Bambu H3C', group: 'ready', heardAt: ago(3), stale: false, rank: 9, short: '', cards: [] },
      { id: 'sv08', name: 'SV08 Max', group: 'on_track', heardAt: ago(3), stale: false, rank: 9, short: '', cards: [] },
      { id: 'u1', name: 'Snapmaker U1', group: 'ready', heardAt: ago(2), stale: false, rank: 9, short: '', cards: [] },
    ],
    cards: [],
    ...over,
  }
}

describe('freshness: the app counts the age itself', () => {
  it('counts from heard_at, corrected by the clock skew, and keeps ticking', () => {
    expect(ageSeconds(ago(3), 0, NOW)).toBe(3)
    expect(ageSeconds(ago(3), 0, NOW + 5000)).toBe(8)
    // The Mac's clock is 5 s ahead of the hub's: the same news is still 3 s old.
    expect(ageSeconds(ago(3), 5000, NOW + 5000)).toBe(3)
    expect(ageSeconds(null, 0, NOW)).toBeNull()
  })
  it('has one line at 20 s, whatever the hub sends', () => {
    expect(freshnessOf(20)).toBe('live')
    expect(freshnessOf(20.5)).toBe('stale')
    expect(printerFresh(ago(19), ov(), NOW).words).toBe('Updated just now')
    expect(printerFresh(ago(35), ov(), NOW).words).toBe('Not connecting · last heard 35 s ago')
  })
  it('says the age in the hub’s own words', () => {
    expect(ageWords(48)).toBe('48 s')
    expect(ageWords(240)).toBe('4 min')
    expect(ageWords(7300)).toBe('2 h')
  })
})

describe('the verdict line', () => {
  it('shows the hub’s sentence while the news is fresh', () => {
    const v = shownVerdict(ov(), NOW, { failing: false, lastOkMs: NOW })
    expect(v.tone).toBe('fine')
    expect(v.headline).toBe('All 3 printers are fine')
    expect(v.fresh?.words).toBe('Updated just now')
  })
  const four = (...ages: number[]) => {
    const names = ['Sovol SV08 Max', 'Snapmaker U1', 'Bambu H3C', 'Bambu A1']
    const o = ov()
    const printers = ages.map((a, i) => ({ ...o.printers[0], id: names[i], name: names[i], group: 'ready', stale: false, heardAt: ago(a) }))
    return shownVerdict({ ...o, thresholds: T, printers }, NOW, { failing: false, lastOkMs: NOW })
  }
  it('names who is not connecting and who is up to date, never "all fine"', () => {
    expect(four(19, 1, 1, 1).headline).toBe('All 3 printers are fine')
    expect(four(25, 1, 1, 1).headline).toBe("SV08 Max isn't connecting")
    expect(four(35, 1, 1, 1).detail).toBe('Last heard 35 s ago. U1, H3C and A1 are up to date.')
    expect(four(35, 1, 1, 1).fresh).toBeNull()
    expect(four(35, 1, 1, 50).headline).toBe("SV08 Max and A1 aren't connecting")
    expect(four(35, 1, 1, 50).detail).toBe('Last heard 50 s ago. U1 and H3C are up to date.')
    expect(four(35, 40, 45, 50).headline).toBe('None of your printers are connecting')
    expect(four(35, 40, 45, 50).detail).toBe('Last heard 50 s ago.')
  })
  const read = (o: Overview, nowMs: number, failing = false) => shownVerdict(o, nowMs, { failing, lastOkMs: NOW })
  it('reopened after an hour: blames no printer, keeps the hub’s words and says Updating', () => {
    const v = read(ov(), NOW + 3_600_000)
    expect(v.headline).toBe('All 3 printers are fine')
    expect(v.staleIds).toEqual([])
    expect(v.fresh?.words).toBe('Updating…')
    expect(printerFresh(ago(3), ov(), NOW + 3_600_000).words).toBe('Updating…')
    expect(read(ov(), NOW + 3_600_000, true).tone).toBe('offline')
    expect(printerFresh(ago(3), ov({ failing: true }), NOW + 3_600_000).words).toBe("Can't reach your Mac")
  })
  it('a 12 s old printer read 10 s ago stays "Updated just now"', () => {
    const o = ov()
    o.printers[0].heardAt = ago(12)
    expect(read(o, NOW + 10_000).fresh?.words).toBe('Updated just now')
    expect(read(o, NOW + 10_000).staleIds).toEqual([])
    expect(printerFresh(ago(12), o, NOW + 10_000).words).toBe('Updated just now')
  })
  it('still names one truly silent printer, adding the wait to its age', () => {
    const o = ov()
    o.printers[1].heardAt = ago(35)
    expect(read(o, NOW + 5000).headline).toBe("SV08 Max isn't connecting")
    expect(read(o, NOW + 5000).detail).toBe('Last heard 40 s ago. H3C and U1 are up to date.')
  })
  it('names the only printer there is, never "None of your printers"', () => {
    const o = ov({ printers: [{ ...ov().printers[0], name: 'Bambu H3C', heardAt: ago(35) }] })
    expect(read(o, NOW).headline).toBe("Bambu H3C isn't connecting")
  })
  it('keeps "needs you" and names the printer it cannot tell about', () => {
    const o = ov({
      verdict: { tone: 'needs', headline: '1 needs you: Bambu H3C paused, filament ran out', detail: 'The other 2 are fine', firstPrinter: 'h3c' },
    })
    o.printers[0].group = 'needs_you'
    o.printers[1].heardAt = ago(48)
    const v = shownVerdict(o, NOW, { failing: false, lastOkMs: NOW })
    expect(v.headline).toBe('1 needs you: Bambu H3C paused, filament ran out')
    // MUTATION: send the hub's detail through -> the silent SV08 goes unnamed.
    expect(v.detail).toBe("The other one is fine. SV08 Max isn't connecting.")
    expect(v.staleIds).toEqual(['sv08'])
  })
  it('a switched-off printer is not counted or flagged', () => {
    const o = ov()
    o.printers[2] = { ...o.printers[2], group: 'off', heardAt: ago(9000) }
    expect(shownVerdict(o, NOW, { failing: false, lastOkMs: NOW }).tone).toBe('fine')
  })
  it('says the hub cannot be reached, with the time of the last answer', () => {
    const v = shownVerdict(ov(), NOW, { failing: true, lastOkMs: Date.parse('2025-10-26T21:38:00') })
    expect(v.tone).toBe('offline')
    expect(v.headline).toBe("Can't reach your Mac. Showing 21:38.")
  })
})

const card = (buttons: any[], extra: Partial<HubCard> = {}): HubCard => ({
  id: 'sv08|plate_empty|plate-empty', printerId: 'sv08', printerName: 'SV08 Max', kind: 'plate_empty', severity: 'check',
  title: 'Nothing seems to be on the plate', body: null, at: null, alertId: 'plate-empty', short: 'check needed', buttons, ...extra,
})

describe('each hub button maps to an existing path', () => {
  it('Pause, Resume and Stop are printer commands; Stop always carries its confirm', () => {
    const c = card([])
    expect(intentOf({ action: 'pause', label: 'Pause', style: 'primary', confirm: null, args: null }, c)).toEqual({
      kind: 'command', verb: 'pause', request: { kind: 'pause' }, confirm: null,
    })
    const stop = intentOf({ action: 'stop', label: 'Stop', style: 'danger', confirm: null, args: null }, c)
    expect(stop).toMatchObject({ kind: 'command', verb: 'stop', request: { kind: 'stop' } })
    expect((stop as any).confirm).toBe('Stop the print on SV08 Max? It cannot be resumed.')
    const hubWords = intentOf({ action: 'stop', label: 'Stop', style: 'danger', confirm: 'Stop and lose 3 h 20 m?', args: null }, c)
    expect((hubWords as any).confirm).toBe('Stop and lose 3 h 20 m?')
  })
  it('It’s fine and Dismiss clear that ONE alert; Clear clears the live ones; Mark as dealt with sends nothing', () => {
    const c = card([])
    expect(intentOf({ action: 'its_fine', label: "It's fine", style: 'normal', confirm: null, args: { alert_id: 'plate-empty' } }, c)).toEqual({
      kind: 'clearOne', alertId: 'plate-empty', itsFine: true,
    })
    expect(intentOf({ action: 'dismiss', label: 'Dismiss', style: 'normal', confirm: null, args: null }, c)).toEqual({
      kind: 'clearOne', alertId: 'plate-empty', itsFine: false,
    })
    // No alert id anywhere: the button is hidden rather than clearing every live alert.
    expect(intentOf({ action: 'dismiss', label: 'Dismiss', style: 'normal', confirm: null, args: null }, { ...c, alertId: null })).toBeNull()
    expect(intentOf({ action: 'clear', label: 'Clear', style: 'normal', confirm: null, args: null }, c)).toEqual({ kind: 'clearLive' })
    expect(intentOf({ action: 'dealt_with', label: 'Mark', style: 'normal', confirm: null, args: null }, c)).toEqual({ kind: 'dealtWith' })
  })
  it('restarts go through the restart path, and Restart anyway always asks', () => {
    const c = card([])
    expect(intentOf({ action: 'restart_and_reheat', label: 'R', style: 'primary', confirm: null, args: null }, c)).toEqual({ kind: 'restart', confirm: null })
    expect((intentOf({ action: 'restart_anyway', label: 'R', style: 'danger', confirm: null, args: null }, c) as any).confirm).toMatch(/heater fault/)
  })
  it('Load filament opens Filament; an unknown action is not drawn', () => {
    const c = card([
      { action: 'load_filament', label: 'Load filament', style: 'primary', confirm: null, args: null },
      { action: 'rocket', label: 'Launch', style: 'normal', confirm: null, args: null },
    ])
    expect(actionable(c).map((a) => a.intent.kind)).toEqual(['openFilament'])
  })
})

describe('a press always ends as done, refused or can’t tell', () => {
  it('the hub accepting is not Done: the printer’s state must show it', () => {
    expect(afterAnswer('pause', { kind: 'answered', outcome: { kind: 'sent', response: null } })).toBe('verify')
    expect(confirmedBy('pause', 'printing')).toBe(false)
    expect(confirmedBy('pause', 'paused')).toBe(true)
    expect(confirmedBy('stop', 'cancelled')).toBe(true)
    expect(confirmedBy('stop', 'printing')).toBe(false)
  })
  it('a refusal says nothing changed, with the printer’s reason', () => {
    const e = afterAnswer('pause', { kind: 'answered', outcome: { kind: 'refused', message: 'It is homing.' } })
    expect(e).toEqual({ kind: 'refused', text: 'Not paused. The printer refused.', reason: 'It is homing.' })
  })
  it('a hub that cannot be reached: not sent, never queued', () => {
    expect(afterAnswer('pause', { kind: 'notSent', message: 'x' })).toEqual({ kind: 'notSent', text: 'Not connected. Pause was not sent.' })
  })
  it('no answer is can’t tell, and asking again only reads', () => {
    expect(afterAnswer('stop', { kind: 'cantTell', message: 'The hub did not answer in time.' })).toMatchObject({ kind: 'cantTell', text: "Can't tell if it stopped. No answer in 10 s." })
    expect(afterAskingAgain('pause', 'paused', NOW).kind).toBe('done')
    expect(afterAskingAgain('pause', 'printing', NOW)).toMatchObject({ kind: 'cantTell', text: 'Not paused yet. The printer says it is printing.' })
  })
  it('the hub’s own card is shown, never answered by the app', () => {
    const card = { title: 'Confirm', whatHappens: 'x', whyRisky: 'y' }
    expect(afterAnswer('stop', { kind: 'answered', outcome: { kind: 'needsConfirm', token: 't', card, expiresInS: 60 } })).toEqual({ kind: 'hubCard', card, token: 't' })
  })
})

describe('the bed never goes under 50° while a print is running', () => {
  it('refuses 1 to 49, asks before Off, allows 50 and up', () => {
    for (const s of ['printing', 'paused']) {
      expect(checkBed(49, s).kind).toBe('refused')
      expect(checkBed(1, s).kind).toBe('refused')
      expect(checkBed(0, s).kind).toBe('askOff')
      expect(checkBed(50, s)).toEqual({ kind: 'ok', target: 50 })
    }
  })
  it('anything goes while idle (cooling down is fine)', () => {
    expect(checkBed(35, 'idle')).toEqual({ kind: 'ok', target: 35 })
    expect(checkBed(0, 'complete')).toEqual({ kind: 'ok', target: 0 })
  })
  it('stepping down stops at 50, then the next step is Off', () => {
    expect(stepBed(55, -10, 'printing')).toBe(50)
    expect(stepBed(50, -5, 'printing')).toBe(0)
    expect(stepBed(50, -5, 'idle')).toBe(45)
  })
})

describe('unlock lets ONE command through ONCE', () => {
  it('only the one picked, and only for 15 minutes', () => {
    const u = unlockOne('raise', NOW)
    expect(isUnlocked(u, 'raise', NOW)).toBe(true)
    expect(isUnlocked(u, 'home', NOW)).toBe(false)
    expect(isUnlocked(u, 'raise', NOW + UNLOCK_MS - 1)).toBe(true)
    expect(isUnlocked(u, 'raise', NOW + UNLOCK_MS)).toBe(false)
    expect(expired(u, NOW + UNLOCK_MS)).toBe(true)
  })
  it('locks again straight after it is used', () => {
    expect(isUnlocked(afterUse(unlockOne('raise', NOW)), 'raise', NOW)).toBe(false)
  })
})

describe('the status pill', () => {
  const fresh = { fresh: 'fresh', words: 'Updated just now', heardMs: NOW } as any
  const card = (over: Partial<HubCard>): HubCard => ({
    id: 'sv08|auto_restarted|n', printerId: 'sv08', printerName: 'SV08 Max', kind: 'auto_restarted', severity: 'fault',
    title: 'SV08 Max shut down and was restarted for you', body: null, at: null, alertId: 'n', short: 'restarted for you',
    buttons: [], ...over,
  })
  it('says what the hub did for a restarted printer, never "Stopped · needs you"', () => {
    // MUTATION: drop the `card.pill` line in pillFor and this reads "Stopped · needs you" again.
    const got = pillFor(undefined, { state_key: 'ready' } as any, fresh, card({ pill: 'Restarted for you · bed held at 65°C' }))
    expect(got).toEqual({ tone: 'warn', text: 'Restarted for you · bed held at 65°C' })
  })
  it('keeps its own words when the hub sends none', () => {
    expect(pillFor(undefined, { state_key: 'error' } as any, fresh, card({ kind: 'printer_shutdown' })).text).toBe('Stopped · needs you')
  })
})
