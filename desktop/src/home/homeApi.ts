// The redesign's Printers home, printer page and bell talk to the hub through these, and only these. Every one is a
// Tauri command in Rust (`lib.rs`); there is no fetch here. Kept in its own file so the Make/Jobs/Chat work merging
// beside it does not collide in api.ts.
import { invoke } from '@tauri-apps/api/core'
import type { CommandOutcome, ControlRequest } from '../api'

export interface Thresholds { amberS: number; staleS: number; lostS: number }
export interface Verdict { tone: 'fine' | 'needs' | 'unknown' | 'empty' | string; headline: string; detail: string | null; firstPrinter: string | null }
export type CardAction =
  | 'pause' | 'resume' | 'stop' | 'load_filament' | 'open_camera' | 'skip_object' | 'its_fine' | 'dismiss' | 'clear'
  | 'dealt_with' | 'restart' | 'restart_and_reheat' | 'restart_anyway' | 'plan_resume' | 'see_error' | 'find_again'
  | 'check_notifications' | 'kill_switch_help'
export interface CardButton { action: CardAction; label: string; style: 'primary' | 'normal' | 'danger' | string; confirm: string | null; args: any }
export interface HubCard {
  id: string
  printerId: string | null
  printerName: string | null
  kind: string
  /** fault, lost, paused, check, idle or info. */
  severity: string
  title: string
  body: string | null
  at: string | null
  alertId: string | null
  short: string
  /** The hub's words for the printer's status pill, when it has them ("Restarted for you · bed held at 65°C"). */
  pill?: string | null
  buttons: CardButton[]
  /** `beside` (a strip under the printing card) or `replace`. Absent from an older hub. */
  placement?: string | null
  /** No button here can act from this app: the body says the real way out and is drawn prominently. */
  printerOnly?: boolean
  /** Wave 3 (c): the hub's frozen picture for the notice behind this card. */
  pictureUrl?: string | null
}
export interface OverviewPrinter {
  id: string
  name: string
  /** needs_you, check_needed, on_track, ready, done or off. */
  group: string
  heardAt: string | null
  stale: boolean
  rank: number
  short: string
  cards: HubCard[]
}
export interface Overview {
  at: string | null
  /** Device clock at receipt minus the hub's clock, ms. */
  skewMs: number
  /** Set by this app, not the hub: the newest read of the hub failed. */
  failing?: boolean
  thresholds: Thresholds
  verdict: Verdict
  printers: OverviewPrinter[]
  cards: HubCard[]
}

/** What a press came back as: the hub's answer, or which of the two failures (Rust `delivery.rs`). */
export type Delivered =
  | { kind: 'answered'; outcome: CommandOutcome }
  | { kind: 'notSent'; message: string }
  | { kind: 'cantTell'; message: string }

export const homeApi = {
  /** Read-only. GET /v1/overview, read in Rust. */
  overview: () => invoke<Overview>('printers_overview'),
  /** "Plate cleared" (POST .../plate_cleared): the hub's own bookkeeping, no printer command. false = the hub predates it. */
  plateCleared: (printerId: string) => invoke<boolean>('plate_cleared', { printerId }),
  /** One card's Dismiss / It's fine: that one alert, live scope. Not a printer command. */
  clearOne: (printerId: string, alertId: string) => invoke<void>('alert_clear_one', { printerId, alertId }),
  /** Undo of a Dismiss / It's fine: true = shown again; false = the printer no longer reports it. Not a printer command. */
  restore: (printerId: string, alertId: string) => invoke<boolean>('alert_restore', { printerId, alertId }),
  /** The existing printer_command path, with a failed press sorted into not sent / can't tell. */
  send: (printerId: string, expectState: string, request: ControlRequest, confirmToken: string | null, customerConfirmed: boolean) =>
    invoke<Delivered>('printer_send', { printerId, expectState, request, confirmToken, customerConfirmed }),
  /** The existing needs_you_act path (Resume, and FIRMWARE_RESTART which the hub always cards), sorted the same way. */
  restart: (printerId: string, expectState: string, confirmToken: string | null) =>
    invoke<Delivered>('needs_you_send', { printerId, expectState, action: 'restartAndReheat', confirmToken }),
}
