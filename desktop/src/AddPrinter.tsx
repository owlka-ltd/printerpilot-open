// Add printer: the phone's flow (AddPrinterFlowView) on the desktop. The hub searches its network, the catalogue gives
// each model's pairing steps and fields, the hub checks the printer when it is added, and then it is named and coloured.
//
// This file renders and nothing else. The state machine -- which screen, what Back does, what is asked, what is sent --
// is Rust's (`pairing.rs`); every move is one `pairingStep` and the screen draws the view that comes back. The
// credentials typed here are the PRINTER's (a Bambu access code, a PrusaLink key); they go to the hub, which keeps them
// in its Keychain. No AI key is ever asked for here.

import { useEffect, useState } from 'react'
import { api, message, type PairingAction, type PairingView } from './api'

export default function AddPrinter({ onClose }: { onClose: () => void }) {
  const [v, setV] = useState<PairingView | null>(null)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const [host, setHost] = useState('')
  const [typed, setTyped] = useState<Record<string, string>>({})
  const [name, setName] = useState('')
  const [colour, setColour] = useState('')

  useEffect(() => {
    let live = true
    api
      .pairingBegin()
      .then((first) => {
        if (!live) return
        setV(first)
        return api.pairingSearch().then((found) => live && setV(found))
      })
      .catch((e) => live && setFailure(message(e)))
    return () => {
      live = false
    }
  }, [])

  // What the customer types is seeded from Rust's view whenever the screen changes (a serial from discovery, a retry
  // that keeps what was typed, the default name and colour).
  const screenKind = v?.screen.kind
  useEffect(() => {
    if (!v) return
    setTyped({ ...v.credentials })
    setName(v.name)
    setColour(v.colour)
    setHost(v.manualHost)
  }, [screenKind])

  const take = (p: Promise<PairingView>) => {
    setBusy(true)
    setFailure(null)
    p.then(setV)
      .catch((e) => setFailure(message(e)))
      .finally(() => setBusy(false))
  }
  const step = (a: PairingAction) => take(api.pairingStep(a))

  if (!v) {
    return (
      <div className="empty muted pp-body">
        {failure ? <div role="alert">{failure}</div> : <span className="spinner" />}
      </div>
    )
  }
  const w = v.words
  const s = v.screen

  return (
    <>
      <div className="page-head">
        <div className="ask-actions">
          {v.canGoBack && (
            <button className="secondary" disabled={busy} onClick={() => step({ kind: 'back' })}>
              ‹ {w.back}
            </button>
          )}
          <span className="pp-caption-semi muted">{w.addPrinter}</span>
        </div>
        {s.kind !== 'done' && (
          <button className="secondary" onClick={onClose}>
            {w.close}
          </button>
        )}
      </div>

      <div className="ask-screen stack" style={{ gap: 14 }}>
        <h1 className="pp-large-title" style={{ margin: 0 }}>
          {v.heading}
        </h1>

        {(s.kind === 'scanning' || s.kind === 'pairing') && (
          <div className="muted pp-body">
            <span className="spinner" /> {s.kind === 'scanning' ? w.lookingDetail : w.checkingDetail}
          </div>
        )}

        {s.kind === 'found' && (
          <>
            {v.loadError && <div className="pp-body muted">{v.loadError}</div>}
            {v.nothingAnswered && <div className="pp-body muted">{v.nothingAnswered}</div>}
            <div className="tile-grid">
              {v.discovered.map((d, i) => (
                <button
                  key={`${d.host}|${d.serial ?? ''}`}
                  className="tile"
                  disabled={d.alreadyPaired || busy}
                  onClick={() => step({ kind: 'select', index: i })}
                >
                  <div className="pp-headline">{d.title}</div>
                  <div className="pp-caption muted">{d.subtitle}</div>
                  <div className="pp-micro muted">{d.host}</div>
                  {d.alreadyPaired && <div className="pp-caption-semi ok-text">{w.alreadyAdded}</div>}
                </button>
              ))}
            </div>
            <div className="pp-caption-semi muted">{w.notHere}</div>
            <div className="tile-grid">
              <button className="tile" disabled={busy} onClick={() => step({ kind: 'enterIp' })}>
                <div className="pp-body-medium">{w.enterIp}</div>
                <div className="pp-caption muted">{w.enterIpDetail}</div>
              </button>
              <button className="tile" disabled={busy} onClick={() => step({ kind: 'notListed' })}>
                <div className="pp-body-medium">{w.notListed}</div>
                <div className="pp-caption muted">{w.notListedDetail}</div>
              </button>
            </div>
          </>
        )}

        {s.kind === 'enterIp' && (
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault()
              step({ kind: 'manualHost', host })
            }}
          >
            <div className="pp-body muted">{w.addressHelp}</div>
            <input
              className="pp-field"
              value={host}
              placeholder={w.addressPlaceholder}
              spellCheck={false}
              autoComplete="off"
              autoFocus
              onChange={(e) => setHost(e.target.value)}
            />
            <div>
              <button className="primary" type="submit" disabled={busy}>
                {w.next}
              </button>
            </div>
          </form>
        )}

        {s.kind === 'brandGrid' && (
          <>
            {v.noCatalogue && <div className="pp-body muted">{v.noCatalogue}</div>}
            <div className="tile-grid">
              {v.brands.map((b) => (
                <button key={b.id} className="tile" disabled={busy} onClick={() => step({ kind: 'brand', id: b.id })}>
                  <div className="pp-headline">{b.label}</div>
                  <div className="pp-caption muted">{b.countText}</div>
                </button>
              ))}
            </div>
          </>
        )}

        {s.kind === 'modelGrid' && (
          <>
            <div className="pp-body muted">{w.pickModel}</div>
            <div className="tile-grid">
              {(v.brands.find((b) => b.id === s.brandId)?.models ?? []).map((model) => (
                <button
                  key={model.id}
                  className="tile"
                  disabled={busy}
                  onClick={() => step({ kind: 'model', brandId: s.brandId, modelId: model.id })}
                >
                  <div className="pp-body-medium">{model.label}</div>
                </button>
              ))}
            </div>
          </>
        )}

        {s.kind === 'bambuChoice' && (
          <>
            <div className="pp-body">{w.bambuExplain}</div>
            <div className="tile-grid">
              <button className="tile" disabled={busy} onClick={() => step({ kind: 'bambu', mode: 'watchOnly' })}>
                <div className="pp-headline">{w.bambuWatch}</div>
                <div className="pp-body muted">{w.bambuWatchDetail}</div>
              </button>
              <button className="tile" disabled={busy} onClick={() => step({ kind: 'bambu', mode: 'fullControl' })}>
                <div className="pp-headline">{w.bambuFull}</div>
                <div className="pp-body muted">{w.bambuFullDetail}</div>
              </button>
            </div>
          </>
        )}

        {s.kind === 'steps' && (
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault()
              take(api.pairingSubmit(typed))
            }}
          >
            {v.modeLabel && <span className="pill">{v.modeLabel}</span>}
            {(v.target?.steps ?? []).map((st, i) => (
              <div className="step-row" key={i}>
                <span className="step-number">{i + 1}</span>
                <span className="pp-body">{st.text}</span>
              </div>
            ))}
            {(v.target?.steps ?? []).length === 0 && <div className="pp-body muted">{w.noSteps}</div>}
            {v.fields.map((f) => (
              <label className="field-label" key={f.key}>
                <span className="pp-caption-semi">{f.title}</span>
                <input
                  className="pp-field"
                  value={typed[f.key] ?? ''}
                  placeholder={f.title}
                  spellCheck={false}
                  autoComplete="off"
                  onChange={(e) => setTyped({ ...typed, [f.key]: e.target.value })}
                />
              </label>
            ))}
            {v.validation && (
              <div className="pp-caption bad-text" role="alert">
                {v.validation}
              </div>
            )}
            <div>
              <button className="primary" type="submit" disabled={busy}>
                {w.pair}
              </button>
            </div>
          </form>
        )}

        {s.kind === 'capability' && v.paired && (
          <>
            <div className="card settings-section">
              <div className="row-between">
                <span className="pp-headline">{v.paired.title}</span>
                <span className="pill">{v.paired.tierTitle}</span>
              </div>
              <div className="pp-body">{v.paired.tierSummary}</div>
              {v.paired.capabilities.map((c) => (
                <div className="row-between" key={c.label}>
                  <span className={`pp-body-medium${c.ok ? '' : ' muted'}`}>
                    {c.ok ? '✓' : '✕'} {c.label}
                  </span>
                  <span className="pp-caption muted">{c.text}</span>
                </div>
              ))}
            </div>
            {v.paired.bambuWatchWarning && <div className="pp-caption bad-text">{v.paired.bambuWatchWarning}</div>}
            <div>
              <button className="primary" disabled={busy} onClick={() => step({ kind: 'continue' })}>
                {w.continueLabel}
              </button>
            </div>
          </>
        )}

        {s.kind === 'naming' && (
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault()
              take(api.pairingFinish(name, colour))
            }}
          >
            <input
              className="pp-field"
              value={name}
              placeholder={w.namePlaceholder}
              autoFocus
              onChange={(e) => setName(e.target.value)}
            />
            <div className="pp-caption-semi">{w.colour}</div>
            <div className="swatches">
              {v.colourChoices.map((hex) => (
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
            {v.validation && (
              <div className="pp-caption bad-text" role="alert">
                {v.validation}
              </div>
            )}
            <div>
              <button className="primary" type="submit" disabled={busy}>
                {w.done}
              </button>
            </div>
          </form>
        )}

        {s.kind === 'done' && (
          <div>
            <button className="primary" onClick={onClose}>
              {w.backToPrinters}
            </button>
          </div>
        )}

        {s.kind === 'failed' && (
          <>
            <div className="pp-body-medium selectable">{s.reason}</div>
            {s.fix && <div className="pp-body muted selectable">{s.fix}</div>}
            <div>
              <button className="primary" disabled={busy} onClick={() => step({ kind: 'retry' })}>
                {w.tryAgain}
              </button>
            </div>
          </>
        )}

        {failure && (
          <div className="notice bad pp-body selectable" role="alert">
            {failure}
          </div>
        )}
      </div>
    </>
  )
}
