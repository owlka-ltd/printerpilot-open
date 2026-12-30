// A TAP IS ANSWERED AT ONCE ("Sending…") AND ALWAYS ENDS AS ONE OF THREE PLAIN RESULTS:
//   Done:       "Paused. The printer confirmed at 21:42:33."
//   Refused:    "Not paused. The printer refused." + its reason. Nothing changed.
//   Can't tell: no answer in 10 s. Open camera · Ask the printer again (a READ: never a second Stop or a second start).
// And when the hub cannot be reached: "Not connected. Pause was not sent." Nothing is queued silently.
//
// "Done" is only said once the PRINTER's state shows it: the hub accepting a command is not the printer pausing. So
// after the hub's answer the state is read (never written) until it matches, for up to 10 s.
import type { CommandOutcome, ConfirmCard } from '../api'
import type { Delivered } from './homeApi'
import { clockSeconds } from './freshness'

export type Verb = 'pause' | 'resume' | 'stop' | 'light' | 'restart' | 'other'

export const CONFIRM_WITHIN_MS = 10_000

const WORDS: Record<Verb, { done: string; not: string; cant: string; noun: string }> = {
  pause: { done: 'Paused.', not: 'Not paused.', cant: "Can't tell if it paused.", noun: 'Pause' },
  resume: { done: 'Resumed.', not: 'Not resumed.', cant: "Can't tell if it resumed.", noun: 'Resume' },
  stop: { done: 'Stopped.', not: 'Not stopped.', cant: "Can't tell if it stopped.", noun: 'Stop' },
  light: { done: 'Done.', not: 'Not changed.', cant: "Can't tell if the light changed.", noun: 'The light' },
  restart: { done: 'Restarting.', not: 'Not restarted.', cant: "Can't tell if it restarted.", noun: 'Restart' },
  other: { done: 'Done.', not: 'Not done.', cant: "Can't tell if it worked.", noun: 'That' },
}

export function wordsOf(v: Verb) {
  return WORDS[v]
}

/** Does this state word show the command took? null = this verb is not checked against the state (Done on the answer). */
export function confirmedBy(v: Verb, state: string | undefined | null): boolean | null {
  if (!state) return v === 'light' || v === 'restart' || v === 'other' ? null : false
  switch (v) {
    case 'pause':
      return state === 'paused'
    case 'resume':
      return state === 'printing'
    case 'stop':
      return state !== 'printing' && state !== 'paused' && state !== 'offline' && state !== 'unknown'
    default:
      return null
  }
}

export type Ending =
  | { kind: 'sending' }
  | { kind: 'done'; text: string }
  | { kind: 'refused'; text: string; reason: string | null }
  | { kind: 'cantTell'; text: string; reason: string | null }
  | { kind: 'notSent'; text: string }
  /** The hub asked first: its own card, shown as it wrote it. "Do it" resends the same request with the token. */
  | { kind: 'hubCard'; card: ConfirmCard; token: string }

export const CANT_TELL_LINE = 'Asking again never sends a second command.'

export function notSent(v: Verb): Ending {
  return { kind: 'notSent', text: `Not connected. ${WORDS[v].noun} was not sent.` }
}

export function cantTell(v: Verb, reason: string | null = null): Ending {
  return { kind: 'cantTell', text: `${WORDS[v].cant} No answer in ${CONFIRM_WITHIN_MS / 1000} s.`, reason }
}

export function done(v: Verb, atMs: number): Ending {
  if (v === 'light' || v === 'restart' || v === 'other') return { kind: 'done', text: v === 'restart' ? 'Restarting. The hub sets the bed back once the printer is ready.' : 'Done.' }
  return { kind: 'done', text: `${WORDS[v].done} The printer confirmed at ${clockSeconds(atMs)}.` }
}

/**
 * What the hub's answer means for the screen. `'verify'` = the hub accepted it; read the printer's state before
 * saying Done.
 */
export function afterAnswer(v: Verb, d: Delivered): Ending | 'verify' {
  if (d.kind === 'notSent') return notSent(v)
  if (d.kind === 'cantTell') return cantTell(v, d.message)
  const o: CommandOutcome = d.outcome
  switch (o.kind) {
    case 'sent':
      return 'verify'
    case 'needsConfirm':
      return { kind: 'hubCard', card: o.card, token: o.token }
    case 'stateChanged':
      return { kind: 'refused', text: `${WORDS[v].not} The printer had moved on. Nothing changed.`, reason: o.message }
    case 'refused':
    case 'killSwitch':
      return { kind: 'refused', text: `${WORDS[v].not} The printer refused.`, reason: o.message }
  }
}

/** After "Ask the printer again": what one read of the state says. */
export function afterAskingAgain(v: Verb, state: string | null, nowMs: number): Ending {
  const c = confirmedBy(v, state)
  if (c === true || c === null) return done(v, nowMs)
  if (!state) return { kind: 'cantTell', text: "Still can't tell. The printer is not answering.", reason: null }
  return { kind: 'cantTell', text: `${WORDS[v].not.replace(/\.$/, ' yet.')} The printer says it is ${state}.`, reason: null }
}
