// WHAT EACH HUB BUTTON DOES IN THIS APP (docs/HUB-API-CONTRACT.md, the action table). Every one goes through a path the app
// already had: nothing here adds a printer command. Pure, so the mapping is pinned by a test without a screen.
import type { ControlRequest } from '../api'
import type { CardButton, HubCard } from './homeApi'
import { shapeButtons } from './truth'

export type Intent =
  /** A printer command through `printer_send` (the existing printer_command route). `confirm` is asked first. */
  | { kind: 'command'; verb: 'pause' | 'resume' | 'stop'; request: ControlRequest; confirm: string | null }
  /** FIRMWARE_RESTART through `needs_you_send` (the hub always cards it). `confirm` is asked first when present. */
  | { kind: 'restart'; confirm: string | null }
  | { kind: 'openFilament' }
  | { kind: 'openCamera' }
  | { kind: 'openSkip' }
  /** DELETE .../alerts?scope=live&id=. "It's fine" keeps an Undo for a moment before it is sent. */
  | { kind: 'clearOne'; alertId: string; itsFine: boolean }
  /** DELETE .../alerts?scope=live. */
  | { kind: 'clearLive' }
  /** Sends nothing: hidden on this device until the printer leaves the state. */
  | { kind: 'dealtWith' }
  | { kind: 'planResume' }
  | { kind: 'seeError' }
  | { kind: 'findAgain' }
  | { kind: 'notifications' }
  | { kind: 'killSwitchHelp' }

const STOP_FALLBACK = (name: string | null) => `Stop the print on ${name || 'this printer'}? It cannot be resumed.`

/** null = this app cannot carry it out, so the button is not drawn (never a button that does nothing). */
export function intentOf(b: CardButton, card: Pick<HubCard, 'alertId' | 'printerName' | 'printerId'>): Intent | null {
  switch (b.action) {
    case 'pause':
      return card.printerId ? { kind: 'command', verb: 'pause', request: { kind: 'pause' }, confirm: null } : null
    case 'resume':
      return card.printerId ? { kind: 'command', verb: 'resume', request: { kind: 'resume' }, confirm: null } : null
    case 'stop':
      // Stop ALWAYS asks, naming what is lost, whatever the hub sent.
      return card.printerId
        ? { kind: 'command', verb: 'stop', request: { kind: 'stop' }, confirm: b.confirm?.trim() || STOP_FALLBACK(card.printerName) }
        : null
    case 'restart':
    case 'restart_and_reheat':
      return card.printerId ? { kind: 'restart', confirm: b.confirm?.trim() || null } : null
    case 'restart_anyway':
      return card.printerId
        ? { kind: 'restart', confirm: b.confirm?.trim() || `Restart ${card.printerName || 'this printer'} after a heater fault? The nozzle is left cold.` }
        : null
    case 'load_filament':
      return { kind: 'openFilament' }
    case 'open_camera':
      return { kind: 'openCamera' }
    case 'skip_object':
      return { kind: 'openSkip' }
    case 'its_fine':
    case 'dismiss': {
      const id = (b.args && typeof b.args === 'object' && typeof b.args.alert_id === 'string' && b.args.alert_id) || card.alertId
      return id && card.printerId ? { kind: 'clearOne', alertId: id, itsFine: b.action === 'its_fine' } : null
    }
    case 'clear':
      return card.printerId ? { kind: 'clearLive' } : null
    case 'dealt_with':
      return { kind: 'dealtWith' }
    case 'plan_resume':
      return { kind: 'planResume' }
    case 'see_error':
      return { kind: 'seeError' }
    case 'find_again':
      return { kind: 'findAgain' }
    case 'check_notifications':
      return { kind: 'notifications' }
    case 'kill_switch_help':
      return { kind: 'killSwitchHelp' }
    default:
      return null
  }
}

/** The buttons of a card this app can act on, in the hub's order. */
export function actionable(card: HubCard, printer?: Parameters<typeof shapeButtons>[1]): { button: CardButton; intent: Intent }[] {
  const buttons = printer === undefined ? card.buttons : shapeButtons(card, printer)
  return buttons.flatMap((button) => {
    const intent = intentOf(button, card)
    return intent ? [{ button, intent }] : []
  })
}

export const KILL_SWITCH_HELP =
  'The kill switch is yours to switch, not the app’s. On the Mac that runs your hub, delete the files kill_switch_printerpilot and kill_switch in the hidden .claude folder in your home folder. Commands are sent again as soon as both are gone.'
