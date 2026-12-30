// "WHICH TRAY PRINTS WHICH COLOUR": the queue's Start on a printer whose start needs a tray mapping (the Bambu H3C).
// The Mac mirror of the iPhone's tray-mode colour picker. Opening it sent reads only (`queue_tray_plan`); the one write is
// its Start button, which sends `mapping_confirmed`, `trays` and `allow_colour_mismatch` beside the plain start.
// The rules for each click are in `trayPick.ts`; the hub checks every pairing again before anything reaches the printer.

import { useState } from 'react'
import { Picture } from './Picture'
import type { QueueStartProblem, TrayChoice, TrayPlan, TrayStart } from './api'
import { bandOf, colourMismatch, everyRowChosen, initialChoice, mismatchQuestion, mismatches, optionState, trayLine, trayStart } from './trayPick'

export function TraySwatch({ hex }: { hex: string | null }) {
  return hex ? (
    <span className="swatch" style={{ background: hex, width: 18, height: 18, border: '1px solid var(--border)', flex: 'none' }} />
  ) : (
    <span className="swatch" style={{ width: 18, height: 18, border: '1.5px dashed var(--muted)', flex: 'none' }} />
  )
}

/** One tray as a pickable option. A tray that cannot print this colour is shown, greyed, with the reason. */
export function TrayOptionButton({
  tray,
  chosen,
  reason,
  note,
  disabled,
  onPick,
  testId,
}: {
  tray: TrayChoice
  chosen: boolean
  reason: string | null
  note?: string | null
  disabled: boolean
  onPick: () => void
  testId: string
}) {
  return (
    <button
      type="button"
      className={`secondary tray-option${chosen ? ' chosen' : ''}`}
      aria-pressed={chosen}
      disabled={disabled || reason !== null}
      onClick={onPick}
      data-testid={testId}
      title={reason ?? undefined}
    >
      <span style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
        <TraySwatch hex={tray.colourHex} />
        <span className="pp-caption">{trayLine(tray)}</span>
      </span>
      {reason && <span className="pp-micro muted tray-reason">{reason}</span>}
      {!reason && note && <span className="pp-micro tray-note">{note}</span>}
    </button>
  )
}

export default function TrayPicker({
  entryId,
  plan,
  busy,
  problem,
  onStart,
  onClose,
}: {
  /** The queued job being started, so its picture sits beside its name (every file has its picture). */
  entryId: string
  plan: TrayPlan
  busy: boolean
  /** The hub's refusal of the last press, shown here in its own words; the picker stays open. */
  problem: QueueStartProblem | null
  onStart: (t: TrayStart) => void
  onClose: () => void
}) {
  const [chosen, setChosen] = useState<(number | null)[]>(() => initialChoice(plan))
  // The colour question: asked before a mismatched choice is sent, or after the hub refused one for colour.
  const [asking, setAsking] = useState(false)
  const ready = everyRowChosen(plan, chosen)
  const ms = mismatches(plan, chosen)
  const refusedForColour = !!problem?.colourMismatch

  // The use-anyway question shows for a mismatch the customer is about to send, or one the hub refused.
  const showAsk = ready && (asking || refusedForColour)

  const press = () => {
    if (!ready) return
    if (ms.length > 0) {
      setAsking(true)
      return
    }
    const t = trayStart(plan, chosen, false)
    if (t) onStart(t)
  }

  return (
    <div className="sheet-back" role="dialog" aria-modal="true" aria-label="Which tray prints which colour" data-testid="tray-picker">
      <div className="sheet">
        <div className="row-between">
          <h2 className="pp-title" style={{ margin: 0 }}>
            Which tray prints which colour
          </h2>
          <button className="secondary" onClick={onClose} disabled={busy}>
            Cancel
          </button>
        </div>
        {plan.file && (
          <div className="row" style={{ gap: 10, alignItems: 'center', marginTop: 6 }}>
            <Picture of={{ queued: entryId }} kind="gcode" />
            <div className="pp-caption muted selectable">{plan.file}</div>
          </div>
        )}
        {plan.labelsMissing && <div className="pp-caption muted">The tray names could not be read, so trays are shown by number.</div>}
        {plan.rows.length === 0 ? (
          <div className="pp-body selectable" style={{ marginTop: 10 }} data-testid="tray-picker-note">
            {plan.note ?? 'The hub did not say which colours this file uses.'}
          </div>
        ) : (
          plan.rows.map((r, i) => (
            <div className="card" style={{ padding: 12, marginTop: 10 }} key={`${r.filament}-${i}`} data-testid={`tray-row-${r.filament}`}>
              <div className="pp-caption muted">{r.label}</div>
              <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                <TraySwatch hex={r.needsHex} />
                <span className="pp-body-medium">{r.needsHex ?? ''}</span>
                {r.needsType && <span className="pp-caption muted">{r.needsType}</span>}
              </div>
              <div className="tray-options">
                {plan.trays.map((t) => {
                  const st = optionState(r, t)
                  const off = colourMismatch(bandOf(r, t.slot))
                  return (
                    <TrayOptionButton
                      key={t.slot}
                      tray={t}
                      chosen={chosen[i] === t.slot}
                      reason={st.reason}
                      note={off ? 'Different colour' : null}
                      disabled={busy}
                      testId={`tray-option-${r.filament}-${t.slot}`}
                      onPick={() => {
                        setAsking(false)
                        setChosen((c) => c.map((x, j) => (j === i ? t.slot : x)))
                      }}
                    />
                  )
                })}
              </div>
              {chosen[i] === null && <div className="pp-caption" style={{ color: 'var(--danger)', marginTop: 6 }}>Choose a tray</div>}
            </div>
          ))
        )}
        {problem && (
          <div className="notice bad pp-body selectable" role="alert" style={{ marginTop: 12 }} data-testid="tray-picker-problem">
            {problem.text}
          </div>
        )}
        {showAsk && (
          <div className="notice pp-body selectable" style={{ marginTop: 12 }} data-testid="tray-picker-mismatch">
            {ms.length > 0 ? mismatchQuestion(ms) : 'Print with the trays chosen anyway?'}
          </div>
        )}
        {plan.rows.length > 0 && (
          <div style={{ display: 'flex', gap: 8, marginTop: 12 }}>
            {showAsk ? (
              <button
                className="primary"
                disabled={!ready || busy}
                data-testid="tray-picker-use-anyway"
                onClick={() => {
                  const t = trayStart(plan, chosen, true)
                  if (t) onStart(t)
                }}
              >
                Use these colours anyway
              </button>
            ) : (
              <button className="primary" disabled={!ready || busy} data-testid="tray-picker-start" onClick={press}>
                {busy ? 'Starting…' : 'Start'}
              </button>
            )}
            {!ready && <span className="pp-caption muted">Choose a tray for every colour to start.</span>}
          </div>
        )}
      </div>
    </div>
  )
}
