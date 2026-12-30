// A printer's own settings (rename, recolour, address, camera port, Bambu serial and access code) and Remove printer:
// the phone's PrinterSettingsView and RemovePrinterView, at the foot of the printer screen.
//
// This file renders and nothing else. What is sent is Rust's (`pairing.rs`): Apply sends ONE PATCH carrying only what
// changed; Remove shows what will be deleted and what kept BEFORE anything is sent, the customer chooses whether to
// keep the history, and Rust refuses the delete unless the confirmation's own button sent it.

import { useEffect, useState } from 'react'
import { api, message, type PrinterSettingsForm, type RemoveView } from './api'

function PlanList({ title, items, tone }: { title: string; items: { title: string; detail: string }[]; tone: 'bad' | 'ok' }) {
  if (items.length === 0) return null
  return (
    <div className="stack" style={{ gap: 6 }}>
      <div className="pp-caption-semi muted">{title}</div>
      {items.map((i) => (
        <div key={i.title}>
          <div className={`pp-body-medium ${tone === 'bad' ? 'bad-text' : 'ok-text'}`}>{i.title}</div>
          <div className="pp-caption muted">{i.detail}</div>
        </div>
      ))}
    </div>
  )
}

function RemovePrinter({ printerId, onRemoved }: { printerId: string; onRemoved: () => void }) {
  const [plan, setPlan] = useState<RemoveView | null>(null)
  const [open, setOpen] = useState(false)
  const [keepHistory, setKeepHistory] = useState(true)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)

  const start = () => {
    setOpen(true)
    setFailure(null)
    setKeepHistory(true)
    api
      .printerRemoveOpen(printerId)
      .then(setPlan)
      .catch((e) => setFailure(message(e)))
  }
  // The ONLY caller of printerRemove, and it only ever passes `confirmed: true`: it is the confirmation's own button.
  const confirmRemove = () => {
    setBusy(true)
    setFailure(null)
    api
      .printerRemove(printerId, keepHistory, true)
      .then(() => onRemoved())
      .catch((e) => setFailure(message(e)))
      .finally(() => setBusy(false))
  }

  if (!open) {
    return (
      <div>
        <button className="linklike danger" onClick={start} data-testid="printer-remove-open">
          Remove printer…
        </button>
      </div>
    )
  }
  const shown = plan ? (keepHistory ? plan.keep : plan.deleteAll) : null
  return (
    <div className="notice bad stack" role="alertdialog" aria-label={plan?.title ?? 'Remove printer'} data-testid="printer-remove">
      {plan && (
        <>
          <div className="pp-title">{plan.title}</div>
          <div className="pp-body muted">{plan.intro}</div>
          <label className="row-between">
            <span>
              <div className="pp-headline">{plan.words.keepHistory}</div>
              <div className="pp-caption muted">{plan.words.keepHistoryDetail}</div>
            </span>
            <input type="checkbox" checked={keepHistory} onChange={(e) => setKeepHistory(e.target.checked)} />
          </label>
          {shown && <PlanList title={plan.words.willDelete} items={shown.willDelete} tone="bad" />}
          {shown && <PlanList title={plan.words.willKeep} items={shown.willKeep} tone="ok" />}
        </>
      )}
      {!plan && !failure && (
        <div className="muted pp-body">
          <span className="spinner" /> Counting recordings…
        </div>
      )}
      {failure && <div className="pp-body bad-text selectable" role="alert">{failure}</div>}
      <div className="ask-actions">
        <button className="primary" disabled={!plan || busy} onClick={confirmRemove} data-testid="printer-remove-confirm">
          {busy ? plan?.words.removing : plan?.words.remove ?? 'Remove printer'}
        </button>
        <button className="secondary" disabled={busy} onClick={() => setOpen(false)}>
          {plan?.words.cancel ?? 'Cancel'}
        </button>
      </div>
    </div>
  )
}

export default function PrinterManage({ printerId, onRemoved }: { printerId: string; onRemoved: () => void }) {
  const [form, setForm] = useState<PrinterSettingsForm | null>(null)
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const [colour, setColour] = useState('')
  const [host, setHost] = useState('')
  const [cameraPort, setCameraPort] = useState('')
  const [serial, setSerial] = useState('')
  const [accessCode, setAccessCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null)

  const seed = (f: PrinterSettingsForm) => {
    setForm(f)
    setName(f.name)
    setColour(f.colour)
    setHost(f.host)
    setCameraPort('')
    setSerial('')
    setAccessCode('')
  }

  useEffect(() => {
    if (!open) return
    setNote(null)
    api
      .printerSettingsOpen(printerId)
      .then(seed)
      .catch((e) => setNote({ ok: false, text: message(e) }))
  }, [open, printerId])

  const apply = () => {
    setBusy(true)
    setNote(null)
    api
      .printerSettingsApply(printerId, name, colour, host, cameraPort, serial, accessCode)
      .then((f) => {
        seed(f)
        setNote({ ok: true, text: f.words.saved })
      })
      .catch((e) => setNote({ ok: false, text: message(e) }))
      .finally(() => setBusy(false))
  }

  return (
    <div className="card detail-card stack" data-testid="printer-manage">
      <div className="row-between">
        <div className="pp-headline">{form?.words.title ?? 'Printer settings'}</div>
        <button className="secondary" onClick={() => setOpen(!open)} data-testid="printer-settings-toggle">
          {open ? form?.words.cancel ?? 'Cancel' : 'Change…'}
        </button>
      </div>
      {open && form && (
        <>
          <div className="pp-caption muted">{form.connectedText}</div>
          <label className="field-label">
            <span className="pp-caption-semi">{form.words.name}</span>
            <input className="pp-field" value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          <div className="pp-caption-semi">{form.words.colour}</div>
          <div className="swatches">
            {form.colourChoices.map((hex) => (
              <button
                type="button"
                key={hex}
                className="swatch-pick"
                aria-label={`Colour ${hex}`}
                aria-pressed={colour.toLowerCase() === hex.toLowerCase()}
                style={{ background: hex }}
                onClick={() => setColour(hex)}
              />
            ))}
          </div>
          <div className="pp-caption-semi muted">{form.words.connection}</div>
          <label className="field-label">
            <span className="pp-caption-semi">{form.words.address}</span>
            <input className="pp-field" value={host} spellCheck={false} onChange={(e) => setHost(e.target.value)} />
          </label>
          <label className="field-label">
            <span className="pp-caption-semi">{form.words.cameraPort}</span>
            <input className="pp-field" value={cameraPort} inputMode="numeric" onChange={(e) => setCameraPort(e.target.value)} />
          </label>
          {form.bambu && (
            <>
              <label className="field-label">
                <span className="pp-caption-semi">{form.words.serial}</span>
                <input className="pp-field" value={serial} placeholder={form.words.leaveBlank} onChange={(e) => setSerial(e.target.value)} />
              </label>
              <label className="field-label">
                <span className="pp-caption-semi">{form.words.accessCode}</span>
                <input
                  className="pp-field"
                  type="password"
                  value={accessCode}
                  placeholder={form.words.leaveBlank}
                  autoComplete="off"
                  onChange={(e) => setAccessCode(e.target.value)}
                />
              </label>
            </>
          )}
          <div className="pp-caption muted">{form.words.secretsNote}</div>
          <div>
            <button className="primary" disabled={busy} onClick={apply}>
              {busy ? form.words.applying : form.words.apply}
            </button>
          </div>
        </>
      )}
      {note && <div className={`pp-caption-semi ${note.ok ? 'ok-text' : 'bad-text'} selectable`}>{note.text}</div>}
      <RemovePrinter printerId={printerId} onRemoved={onRemoved} />
    </div>
  )
}
