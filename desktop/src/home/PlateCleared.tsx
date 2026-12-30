// DONE, TAKE IT OFF (robustness). A finished print whose part is still on the plate is not "Ready": the next print would land
// on it. This is the button that says the plate is clear. It tells the HUB (its own bookkeeping, so a queued job may start); it
// sends nothing to the printer. The tap answers at once ("Sending…"), then ends as done or as a plain failure.
import { useState } from 'react'
import { homeApi } from './homeApi'
import { DONE_INSTRUCTION, PLATE_FAILED, PLATE_OLD_HUB } from './truth'

export function PlateCleared({ printerId, onChanged, small = true }: { printerId: string; onChanged: () => void; small?: boolean }) {
  const [state, setState] = useState<'idle' | 'sending' | 'done'>('idle')
  const [note, setNote] = useState<string | null>(null)
  const tap = async () => {
    setState('sending')
    setNote(null)
    try {
      const ok = await homeApi.plateCleared(printerId)
      if (ok) {
        setState('done')
        onChanged()
      } else {
        setState('idle')
        setNote(PLATE_OLD_HUB)
      }
    } catch {
      setState('idle')
      setNote(PLATE_FAILED)
    }
  }
  return (
    <>
      <button className={`rd-btn ${small ? 'sm' : ''}`} disabled={state !== 'idle'} onClick={() => void tap()} data-testid={`plate-cleared-${printerId}`}>
        {state === 'sending' ? 'Sending…' : 'Plate cleared'}
      </button>
      {note && (
        <div className="rd-cap selectable" role="status" style={{ marginTop: 6 }} data-testid="plate-note">
          {note}
        </div>
      )}
    </>
  )
}

export function DoneWords({ line }: { line: string | null | undefined }) {
  return (
    <>
      <div style={{ fontWeight: 700 }} data-testid="done-line">{line ?? 'Done'}</div>
      <div className="rd-cap" style={{ fontSize: 13 }} data-testid="done-instruction">{DONE_INSTRUCTION}</div>
    </>
  )
}
