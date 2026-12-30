// A PRINT WHOSE MODEL WE DO NOT HAVE (a print's render must never be "computer says no"). The hub keeps the G-code of
// every print. When no model is linked to it, clicking the render opens THAT file here, in Make: its picture, its
// layers, the settings it was sliced with (read-only), and a way to print it again from Files. One quiet line says the
// original is not found yet, and "Find the original" looks for it on this Mac and on MakerWorld and Printables. The hub
// only OFFERS candidates: nothing is linked until he picks one.
import { useEffect, useRef, useState } from 'react'
import { api, message, printedAt, type FoundOriginal, type GcodeSettings, type KeptPrint, type LocalCandidate, type ModelChoice } from './api'
import { Picture } from './Picture'
import { ViewButton, ViewerSheet } from './Viewer'

function sizeText(n: number | null): string | null {
  if (n == null) return null
  return n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`
}

export function FindOriginal({
  kept,
  onOpenModel,
  onClose,
}: {
  kept: KeptPrint
  onOpenModel: (m: ModelChoice, scale?: number | null) => void
  onClose: () => void
}) {
  const [found, setFound] = useState<FoundOriginal | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [searching, setSearching] = useState(true)
  const [picking, setPicking] = useState<string | null>(null)
  const [pickNote, setPickNote] = useState<string | null>(null)
  const ask = useRef(0)

  const search = () => {
    const me = ++ask.current
    setSearching(true)
    setError(null)
    api
      .findOriginal(kept.printerId, kept.file)
      .then((f) => ask.current === me && setFound(f))
      .catch((e) => ask.current === me && setError(message(e)))
      .finally(() => ask.current === me && setSearching(false))
  }
  useEffect(() => {
    search()
    return () => void (ask.current = -1)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kept.printerId, kept.file])

  const pick = (c: LocalCandidate) => {
    if (picking) return
    setPicking(c.path)
    setPickNote(null)
    api
      .linkOriginal(kept.printerId, kept.file, { path: c.path, libraryId: c.libraryId, scale: c.scale })
      .then((m) => {
        if (m.kind === 'one') onOpenModel(m.model, m.scale ?? c.scale ?? null)
        else setPickNote(m.kind === 'unsure' ? m.sentence : 'The hub linked it, but the model is not in your Library yet.')
      })
      .catch((e) => setPickNote(message(e)))
      .finally(() => setPicking(null))
  }

  return (
    <div className="card detail-card stack" data-testid="find-original-panel">
      <div className="row-between">
        <span className="pp-headline">Find the original</span>
        <button className="secondary" onClick={onClose} data-testid="find-original-close">
          Close
        </button>
      </div>
      {searching && (
        <div className="pp-body muted" role="status" data-testid="find-original-searching">
          <span className="spinner" /> Looking on your Mac and on MakerWorld and Printables…
        </div>
      )}
      {error && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="find-original-error">
          {error}
          <div style={{ marginTop: 6 }}>
            <button className="secondary" onClick={search}>
              Try again
            </button>
          </div>
        </div>
      )}
      {pickNote && (
        <div className="notice pp-body selectable" role="alert" data-testid="find-original-pick-note">
          {pickNote}
        </div>
      )}
      {found && (
        <>
          {found.local.length > 0 ? (
            <div className="file-rows" data-testid="original-candidates">
              {found.local.map((c) => (
                <div key={c.path} className="file-row" data-testid="original-candidate">
                  <Picture of={{ path: c.path }} kind="3MF" />
                  <span style={{ minWidth: 0 }}>
                    <span className="pp-body-medium file-name selectable" title={c.name}>
                      {c.name}
                    </span>
                    <br />
                    <span className="pp-caption muted selectable">{[c.where, sizeText(c.size)].filter(Boolean).join(' · ')}</span>
                    {c.why && (
                      <>
                        <br />
                        <span className="pp-caption selectable" data-testid="original-why">
                          {c.why}
                        </span>
                      </>
                    )}
                  </span>
                  <button className="primary" disabled={picking !== null} onClick={() => pick(c)} data-testid="original-pick">
                    {picking === c.path ? 'Linking…' : printedAt(c.scale) ? `This is it (${printedAt(c.scale)!.toLowerCase()})` : 'This is it'}
                  </button>
                </div>
              ))}
            </div>
          ) : (
            <div className="pp-body muted" data-testid="original-none-local">
              Nothing that looks like it on your Mac.
            </div>
          )}
          {found.shapeNote && <div className="pp-caption muted selectable">{found.shapeNote}</div>}
          {found.online.length > 0 && (
            <div className="file-rows" data-testid="online-results">
              {found.online.map((o) => (
                <div key={o.url} className="file-row" data-testid="online-result">
                  {o.pictureUrl ? (
                    <span data-testid="online-picture">
                      <Picture of={{ address: o.pictureUrl }} kind="3MF" />
                    </span>
                  ) : (
                    <span aria-hidden="true">🌐</span>
                  )}
                  <span style={{ minWidth: 0 }}>
                    <span className="pp-body-medium file-name selectable">{o.title}</span>
                    <br />
                    <span className="pp-caption muted">{[o.site, o.designer].filter(Boolean).join(' · ')}</span>
                  </span>
                  <button className="secondary" onClick={() => void api.openInBrowser(o.url).catch((e) => setPickNote(message(e)))} data-testid="online-open">
                    Open in browser
                  </button>
                </div>
              ))}
            </div>
          )}
          {found.onlineNote && (
            <div className="pp-caption muted selectable" data-testid="online-note">
              {found.onlineNote}
            </div>
          )}
        </>
      )}
    </div>
  )
}

export default function KeptPrintView({
  kept,
  onBack,
  onOpenModel,
  onPrintFromFiles,
}: {
  kept: KeptPrint
  onBack: () => void
  onOpenModel: (m: ModelChoice, scale?: number | null) => void
  /** Make's own door for a G-code that is already sliced: print it from Files. */
  onPrintFromFiles: () => void
}) {
  const [viewing, setViewing] = useState(false)
  const [finding, setFinding] = useState(false)
  const [settings, setSettings] = useState<GcodeSettings | null>(null)
  const [settingsNote, setSettingsNote] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    setSettings(null)
    setSettingsNote(null)
    api
      .gcodeSettings(kept.path)
      .then((s) => live && setSettings(s))
      .catch((e) => live && setSettingsNote(message(e)))
    return () => {
      live = false
    }
  }, [kept.path])

  return (
    <div className="stack" data-testid="kept-print-view">
      <div className="page-head">
        <button className="secondary" onClick={onBack} data-testid="kept-back">
          Back
        </button>
        <h1 className="pp-large-title selectable" style={{ margin: 0 }} data-testid="kept-name">
          {kept.name}
        </h1>
      </div>
      <div className="pp-caption muted selectable" title={kept.sourceSentence ?? undefined} data-testid="kept-original-missing">
        Original model not found yet
      </div>
      <div className="card detail-card stack">
        <Picture of={{ path: kept.path }} kind="G-code" large onOpen={() => setViewing(true)} />
        <div className="row-between">
          <ViewButton gcode onClick={() => setViewing(true)} testId="kept-see-layers" />
          <span className="row" style={{ gap: 8 }}>
            <button className="secondary" onClick={onPrintFromFiles} data-testid="kept-print">
              Print it from Files
            </button>
            <button className="primary" onClick={() => setFinding(true)} disabled={finding} data-testid="find-original">
              Find the original
            </button>
          </span>
        </div>
      </div>
      {finding && <FindOriginal kept={kept} onOpenModel={onOpenModel} onClose={() => setFinding(false)} />}
      <details className="card detail-card" data-testid="kept-settings">
        <summary className="pp-body-medium">{settings ? `Settings it was sliced with (${settings.count})` : 'Settings it was sliced with'}</summary>
        {settings && (
          <div className="stack" style={{ marginTop: 8 }}>
            {settings.rows.map(([k, v]) => (
              <div key={k} className="row-between pp-caption selectable" data-testid="kept-setting">
                <span className="muted">{k}</span>
                <span>{v}</span>
              </div>
            ))}
          </div>
        )}
        {settingsNote && (
          <div className="pp-caption muted selectable" data-testid="kept-settings-note" style={{ marginTop: 8 }}>
            {settingsNote}
          </div>
        )}
      </details>
      {viewing && <ViewerSheet source={{ kind: 'path', path: kept.path, name: kept.name }} onClose={() => setViewing(false)} />}
    </div>
  )
}
