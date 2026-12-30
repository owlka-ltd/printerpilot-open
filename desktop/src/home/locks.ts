// WHAT WORKS WHILE A PRINT IS RUNNING. Three levels; this file holds the two that
// need rules: the bed floor, and "Unlock one command, once". Pure, pinned by home/__tests__/locks.test.ts.
//
// Neither rule bypasses the hub: an unlocked command still goes through the existing path, which may still show the
// hub's own card. They only decide how hard a dangerous button is to press BY ACCIDENT.
import type { ControlRequest } from '../api'

// ------------------------------------------------------------------------------------------------- the bed floor
/** Never print with the bed under 50°C. While printing or paused 1..49 is refused; Off asks first. */
export const BED_FLOOR_C = 50

export type BedCheck =
  | { kind: 'ok'; target: number }
  | { kind: 'askOff' }
  | { kind: 'refused'; text: string }

export function isActive(stateKey: string | null | undefined): boolean {
  return stateKey === 'printing' || stateKey === 'paused'
}

/** What a bed target typed or stepped to means. Idle: anything goes (cooling down after a print is fine). */
export function checkBed(target: number, stateKey: string | null | undefined): BedCheck {
  const t = Math.round(target)
  if (!isActive(stateKey)) return { kind: 'ok', target: Math.max(0, t) }
  if (t <= 0) return { kind: 'askOff' }
  if (t < BED_FLOOR_C) return { kind: 'refused', text: `Not under ${BED_FLOOR_C}° while printing. Off is allowed, and asks first.` }
  return { kind: 'ok', target: t }
}

/** Stepping the bed down while printing stops at 50; the next step down is Off (which asks). */
export function stepBed(current: number, delta: number, stateKey: string | null | undefined): number {
  const next = current + delta
  if (!isActive(stateKey)) return Math.max(0, next)
  if (delta < 0 && current <= BED_FLOOR_C) return 0
  if (next < BED_FLOOR_C) return BED_FLOOR_C
  return next
}

export const BED_OFF_TITLE = 'Turn the bed off while it prints?'
export function bedOffBody(): string {
  return 'As the plate cools the part can come loose, and this print may fail. You can turn the bed back on, to 50° or more.'
}
export const BED_OFF_FOOT = 'Off is always allowed. 1° to 49° is never allowed while printing.'

// ------------------------------------------------------------------------------------------ unlock one command
/** Locks again straight after the one command, or after this long unused. */
export const UNLOCK_MS = 15 * 60 * 1000

export interface LockedCommand {
  id: string
  title: string
  /** The risk, named. */
  risk: string
  /** What is sent, through the existing path. `restart` goes through the restart path (the hub always cards it). */
  send: { kind: 'command'; request: ControlRequest } | { kind: 'restart' }
}

export const LOCKED_COMMANDS: LockedCommand[] = [
  { id: 'home', title: 'Home all axes', risk: 'Moves the head across the part', send: { kind: 'command', request: { kind: 'home', axes: 'ALL' } } },
  { id: 'raise', title: 'Raise the head 10 mm', risk: 'Leaves a mark where it lifts off', send: { kind: 'command', request: { kind: 'jog', axis: 'Z', distance: 10 } } },
  { id: 'extrude', title: 'Extrude 5 mm', risk: 'Leaves a blob on the part', send: { kind: 'command', request: { kind: 'extrude', length: 5, speed: 5 } } },
  { id: 'restart', title: 'Restart the printer', risk: 'Ends this print', send: { kind: 'restart' } },
]

export interface Unlock {
  commandId: string
  untilMs: number
}

export function unlockOne(commandId: string, nowMs: number): Unlock {
  return { commandId, untilMs: nowMs + UNLOCK_MS }
}

/** Is THIS command let through now? Only the one picked, only before it runs out. */
export function isUnlocked(u: Unlock | null, commandId: string, nowMs: number): boolean {
  return !!u && u.commandId === commandId && nowMs < u.untilMs
}

/** After the one command is sent (whatever came back), or once it has run out: locked again. */
export function afterUse(_u: Unlock | null): null {
  return null
}

export function expired(u: Unlock | null, nowMs: number): boolean {
  return !!u && nowMs >= u.untilMs
}

export function unlockSentence(c: LockedCommand): string {
  return `This lets through one “${c.title}”, on this printer, once. It locks again straight after, or in 15 minutes if you do not use it.`
}
