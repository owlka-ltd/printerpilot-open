// A PRESS ON A PRINTER BUTTON, AS THE REDESIGN DRAWS IT. "Sending…" in the same
// frame as the tap, then exactly one ending: Done, Refused, Can't tell (Open camera · Ask the printer again), or "Not
// connected. Pause was not sent." The hub's own card, when it asks first, is shown as the hub wrote it; "Do it" resends
// the SAME request with its token. Nothing here re-sends a command by itself.
import { useCallback, useEffect, useSyncExternalStore } from 'react'
import { api, type ControlRequest } from '../api'
import { homeApi, type Delivered } from './homeApi'
import { Icon } from './icons'
import { afterAnswer, afterAskingAgain, CANT_TELL_LINE, cantTell, CONFIRM_WITHIN_MS, confirmedBy, done, type Ending, type Verb } from './sending'

/** What to send: a control request, or the restart path. */
export type Sendable = { kind: 'command'; request: ControlRequest } | { kind: 'restart' }

export interface PressState {
  verb: Verb
  what: Sendable
  ending: Ending
}

const VERIFY_EVERY_MS = 1000

async function stateOf(printerId: string): Promise<string | null> {
  try {
    const cards = await api.printers()
    return cards.find((c) => c.id === printerId)?.state_key ?? null
  } catch {
    return null
  }
}

// ONE PRESS PER PRINTER, kept outside any one card. Pausing a printing printer moves it from Printing to Needs you, which
// draws it as a different card; with the press held in the card that was tapped, its ending ("Paused. The printer
// confirmed at …") vanished with that card (Mac sweep). Held here, whichever card now draws the printer shows the ending,
// and a verify that outlives its card still lands.
const presses = new Map<string, PressState | null>()
const generations = new Map<string, number>()
const pressListeners = new Set<() => void>()
function setPressOf(printerId: string, p: PressState | null) {
  presses.set(printerId, p)
  pressListeners.forEach((l) => l())
}
function bump(printerId: string): number {
  const g = (generations.get(printerId) ?? 0) + 1
  generations.set(printerId, g)
  return g
}
const isCurrent = (printerId: string, g: number) => generations.get(printerId) === g
function usePressOf(printerId: string): PressState | null {
  return useSyncExternalStore(
    (l) => {
      pressListeners.add(l)
      return () => pressListeners.delete(l)
    },
    () => presses.get(printerId) ?? null,
  )
}

/** Tests only: forget every press. */
export function resetPresses() {
  presses.clear()
  generations.clear()
  pressListeners.forEach((l) => l())
}

/**
 * One printer's presses. `customerConfirmed` is passed for Stop (asked here first) so Rust answers the hub's card for
 * exactly that request, as the existing controls already do.
 */
export function usePress(printerId: string, expectState: string | null | undefined, onChanged?: () => void) {
  const press = usePressOf(printerId)
  const setPress = useCallback((p: PressState | null) => setPressOf(printerId, p), [printerId])

  const verify = useCallback(
    async (verb: Verb, g: number) => {
      const until = Date.now() + CONFIRM_WITHIN_MS
      for (;;) {
        const s = await stateOf(printerId)
        if (!isCurrent(printerId, g)) return null
        const c = confirmedBy(verb, s)
        if (c === null || c === true) return done(verb, Date.now())
        if (Date.now() >= until) return cantTell(verb)
        await new Promise((r) => setTimeout(r, VERIFY_EVERY_MS))
      }
    },
    [printerId],
  )

  const send = useCallback(
    async (verb: Verb, what: Sendable, opts: { token?: string | null; customerConfirmed?: boolean } = {}) => {
      const g = bump(printerId)
      // Answered in the tap itself: "Sending…" is on screen before anything leaves.
      setPress({ verb, what, ending: { kind: 'sending' } })
      if (!expectState) {
        setPress({ verb, what, ending: { kind: 'notSent', text: 'The app did not know what the printer was doing, so nothing was sent.' } })
        return
      }
      let d: Delivered
      try {
        d =
          what.kind === 'restart'
            ? await homeApi.restart(printerId, expectState, opts.token ?? null)
            : await homeApi.send(printerId, expectState, what.request, opts.token ?? null, !!opts.customerConfirmed)
      } catch (e) {
        d = { kind: 'cantTell', message: String(e) }
      }
      if (!isCurrent(printerId, g)) return
      const e = afterAnswer(verb, d)
      if (e !== 'verify') {
        setPress({ verb, what, ending: e })
        onChanged?.()
        return
      }
      const settled = await verify(verb, g)
      if (settled && isCurrent(printerId, g)) setPress({ verb, what, ending: settled })
      onChanged?.()
    },
    [printerId, expectState, verify, onChanged, setPress],
  )

  /** "Ask the printer again": ONE read of the state. Never a second command. */
  const askAgain = useCallback(async () => {
    const p = press
    if (!p) return
    const g = bump(printerId)
    setPress({ ...p, ending: { kind: 'sending' } })
    const s = await stateOf(printerId)
    if (!isCurrent(printerId, g)) return
    setPress({ ...p, ending: afterAskingAgain(p.verb, s, Date.now()) })
  }, [press, printerId, setPress])

  /** "Do it" on the hub's own card: the identical request with the hub's token. */
  const acceptHubCard = useCallback(() => {
    if (!press || press.ending.kind !== 'hubCard') return
    void send(press.verb, press.what, { token: press.ending.token, customerConfirmed: press.verb === 'stop' })
  }, [press, send])

  const clear = useCallback(() => {
    bump(printerId)
    setPress(null)
  }, [printerId, setPress])

  // A Done says so for a few seconds, then the button is itself again.
  useEffect(() => {
    if (press?.ending.kind !== 'done') return
    const t = setTimeout(() => {
      if (presses.get(printerId) === press) setPress(null)
    }, 6000)
    return () => clearTimeout(t)
  }, [press, printerId, setPress])

  return { press, send, askAgain, acceptHubCard, clear }
}

export type Presser = ReturnType<typeof usePress>

/** The button's label while its press is in flight. */
export function isSending(p: Presser, verb: Verb): boolean {
  return p.press?.verb === verb && p.press.ending.kind === 'sending'
}

/** The ending of a press, under the buttons. */
export function PressEnding({ p, onOpenCamera, testId = 'press-ending' }: { p: Presser; onOpenCamera?: () => void; testId?: string }) {
  const e = p.press?.ending
  if (!e || e.kind === 'sending') return null
  if (e.kind === 'hubCard') {
    return (
      <div className="rd-notice warn" role="alertdialog" aria-label={e.card.title} data-testid="hub-card" style={{ marginTop: 10 }}>
        <div style={{ fontWeight: 700 }}>Please check this first</div>
        <div style={{ marginTop: 4 }}>{e.card.whatHappens}</div>
        {e.card.whyRisky && <div style={{ marginTop: 4 }}>{e.card.whyRisky}</div>}
        <div className="rd-acts">
          <button className="rd-btn sec" onClick={p.clear}>
            Don't
          </button>
          <button className="rd-btn" onClick={p.acceptHubCard}>
            Do it
          </button>
        </div>
      </div>
    )
  }
  const icon = e.kind === 'done' ? 'check' : e.kind === 'cantTell' ? 'warn' : 'cross'
  const tone = e.kind === 'done' ? 'rd-good' : e.kind === 'cantTell' ? 'rd-amber' : 'rd-bad'
  return (
    <div className="rd-ending" role="status" data-testid={testId} data-ending={e.kind} style={{ marginTop: 8 }}>
      <span className={tone}>
        <Icon name={icon} size={18} strokeWidth={2.6} />
      </span>
      <div className="rd-grow">
        <div className="rd-et selectable">{e.text}</div>
        {(e.kind === 'refused' || e.kind === 'cantTell') && e.reason && <div className="rd-cap selectable" style={{ marginTop: 2 }}>{e.reason}</div>}
        {e.kind === 'refused' && <div className="rd-cap">Nothing changed.</div>}
        {e.kind === 'cantTell' && (
          <>
            <div className="rd-cap" style={{ marginTop: 2 }}>{CANT_TELL_LINE}</div>
            <div className="rd-acts" style={{ marginTop: 8 }}>
              {onOpenCamera && (
                <button className="rd-btn sm sec" onClick={onOpenCamera}>
                  Open camera
                </button>
              )}
              <button className="rd-btn sm" onClick={() => void p.askAgain()} data-testid="ask-again">
                Ask the printer again
              </button>
            </div>
          </>
        )}
      </div>
      <button className="rd-x" aria-label="Close" onClick={p.clear}>
        <Icon name="cross" size={14} />
      </button>
    </div>
  )
}

/** A question asked BEFORE anything is sent. Stop always comes through here, naming what is lost. */
export function Confirm({
  title,
  body,
  yes,
  no,
  danger = true,
  foot,
  onYes,
  onNo,
}: {
  title: string
  body?: string | null
  yes: string
  no: string
  danger?: boolean
  foot?: string
  onYes: () => void
  onNo: () => void
}) {
  return (
    <div className="rd-scrim" onClick={onNo}>
      <div className="rd-dialog" role="dialog" aria-modal="true" aria-label={title} onClick={(e) => e.stopPropagation()} style={{ width: 460 }} data-testid="confirm">
        <h2>{title}</h2>
        {body && <p className="selectable" style={{ margin: '10px 0 0', color: 'var(--dark-grey)' }}>{body}</p>}
        <div className="rd-col" style={{ gap: 10, marginTop: 18 }}>
          <button className={`rd-btn big ${danger ? 'stop' : ''}`} onClick={onYes} data-testid="confirm-yes">
            {yes}
          </button>
          <button className="rd-btn big sec" onClick={onNo} autoFocus data-testid="confirm-no">
            {no}
          </button>
        </div>
        {foot && <div className="rd-cap" style={{ textAlign: 'center', marginTop: 12 }}>{foot}</div>}
      </div>
    </div>
  )
}
