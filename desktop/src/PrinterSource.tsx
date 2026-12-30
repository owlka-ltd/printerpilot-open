// "Macros and settings": what this printer's own settings say it did. The Mac mirror of the phone's `PrinterSourceScreen`,
// `MacroDetailView` and `ConfigFileScreen` (`PrinterSourceView.swift`).
//
// READ-ONLY. Every request but one is a GET, and the one is "Download this file", which makes the hub fetch ONE named file
// from the maker's public firmware repository. Nothing here reaches a printer.
//
// SECRETS: hidden by the hub by default, by option name, and the hub's own sentence about what it hid is always shown.
// "Show passwords and keys too" only shows them on this screen. "Let the assistant see them too" is a SEPARATE choice, only
// offered while the first is on, and switching the first off withdraws the second (Rust enforces both: `printer_source.rs`).
// The second reaches the assistant through the "Ask why it did something" card: the hub gets `include_secrets` only while both
// are on, and only that flag, never a value.
//
// This file draws and nothing else. Every sentence, heading and button label is decided in Rust.

import { useCallback, useEffect, useRef, useState } from 'react'
import { WhyAsk } from './Ask'
import { api, message, type ConfigFileView, type MacroRow, type SourceFileView, type SourceScreen, type SourceSecrets } from './api'

type Open = { kind: 'macro'; row: MacroRow } | { kind: 'config'; path: string } | { kind: 'source'; repo: string; path: string }

export default function PrinterSource({ printerId, printerName, onClose }: { printerId: string; printerName: string; onClose: () => void }) {
  const [screen, setScreen] = useState<SourceScreen | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [show, setShow] = useState(false)
  const [share, setShare] = useState(false)
  const [open, setOpen] = useState<Open | null>(null)
  const [vendorPath, setVendorPath] = useState('')
  const [fetching, setFetching] = useState(false)
  const [fetchProblem, setFetchProblem] = useState<string | null>(null)
  const [fetched, setFetched] = useState<SourceFileView | null>(null)
  // Only the newest answer is drawn: switching the secrets on and off quickly must not leave a stale mix on screen.
  const latest = useRef(0)

  const load = useCallback(
    (showSecrets: boolean, shareWithAssistant: boolean) => {
      const n = ++latest.current
      api
        .printerSource(printerId, printerName, showSecrets, shareWithAssistant)
        .then((s) => {
          if (n !== latest.current) return
          setScreen(s)
          setFailure(null)
        })
        .catch((e) => n === latest.current && setFailure(message(e)))
    },
    [printerId, printerName],
  )

  useEffect(() => {
    setShow(false)
    setShare(false)
    setScreen(null)
    load(false, false)
    return () => {
      latest.current++
    }
  }, [load])

  const setShowSecrets = (on: boolean) => {
    setShow(on)
    // HIDING TAKES THE VALUES OFF THE SCREEN AT ONCE, not when the reload answers: a reload that fails must not leave
    // the revealed passwords drawn after he said hide.
    if (!on) setScreen(null)
    // Hiding again withdraws the assistant's permission too.
    const nextShare = on ? share : false
    setShare(nextShare)
    load(on, nextShare)
  }
  const setShareSecrets = (on: boolean) => {
    setShare(on)
    void api.printerSourceSecrets(show, on).then((s) => setScreen((cur) => (cur ? { ...cur, secrets: s } : cur)))
  }

  const download = () => {
    const vendor = screen?.vendor
    if (!vendor || fetching) return
    setFetching(true)
    setFetchProblem(null)
    api
      .printerSourceFetch(printerId, vendor.repoId, vendorPath)
      .then((r) => {
        setFetched(r.file)
        setVendorPath('')
        setScreen((cur) => (cur && r.vendor ? { ...cur, vendor: r.vendor } : cur))
      })
      .catch((e) => setFetchProblem(message(e)))
      .finally(() => setFetching(false))
  }

  if (open) return <Detail printerId={printerId} what={open} show={show} onBack={() => setOpen(null)} />

  return (
    <>
      <div className="page-head">
        <button className="secondary" onClick={onClose}>
          ‹ {printerName}
        </button>
      </div>
      <h1 className="pp-large-title" style={{ marginTop: 0 }}>
        {screen?.title ?? 'Macros and settings'}
      </h1>
      {failure && (
        <div className="notice bad pp-body selectable" role="alert" style={{ marginBottom: 14 }}>
          {failure}
        </div>
      )}
      {!screen && !failure && (
        <div className="empty muted pp-body">
          <span className="spinner" /> <div style={{ marginTop: 10 }}>Asking your hub about this printer…</div>
        </div>
      )}
      {screen?.none && (
        <div className="card detail-card" data-testid="source-none">
          <div className="pp-headline">{screen.none.title}</div>
          <div className="pp-body muted selectable" style={{ marginTop: 6 }}>
            {screen.none.message}
          </div>
        </div>
      )}
      {screen && !screen.none && (
        <div className="detail">
          {screen.ask && screen.macros && (
            // Keyed on the share switch and the downloaded count, as the phone does: a changed permission starts a fresh question.
            <WhyAsk
              key={`${screen.secrets.share}-${screen.vendor?.downloaded.length ?? 0}`}
              title={screen.ask.title}
              suggestions={screen.ask.suggestions}
              ask={(q) => api.printerAskWhy(printerId, q, show, share)}
            />
          )}
          {screen.macros && (
            <div className="card detail-card" data-testid="source-macros">
              <div className="pp-headline">{screen.macros.heading}</div>
              <div className="lines" style={{ marginTop: 8 }}>
                {screen.macros.rows.map((m) => (
                  <button key={m.name} className="choice" onClick={() => setOpen({ kind: 'macro', row: m })} aria-label={`Macro ${m.name}`}>
                    <span>
                      <span className="mono pp-body">{m.name}</span>
                      {m.subtitle && <div className="pp-caption muted">{m.subtitle}</div>}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}
          {screen.macros?.note && (
            <div className="pp-caption muted selectable" data-testid="hidden-note">
              {screen.macros.note}
            </div>
          )}
          <Switches secrets={screen.secrets} onShow={setShowSecrets} onShare={setShareSecrets} />
          {screen.files && (
            <div className="card detail-card" data-testid="source-files">
              <div className="pp-headline">{screen.files.heading}</div>
              <div className="lines" style={{ marginTop: 8 }}>
                {screen.files.paths.map((p) => (
                  <button key={p} className="choice" onClick={() => setOpen({ kind: 'config', path: p })}>
                    <span className="mono pp-body">{p}</span>
                  </button>
                ))}
              </div>
            </div>
          )}
          {screen.vendor && (
            <div className="card detail-card" data-testid="source-vendor">
              <div className="pp-headline">{screen.vendor.heading}</div>
              <div className="pp-caption muted">{screen.vendor.intro}</div>
              {screen.vendor.repos.map((r) => (
                <div key={r.id} style={{ marginTop: 8 }}>
                  <div className="mono pp-body">{r.name}</div>
                  <div className="pp-caption muted">{r.line}</div>
                </div>
              ))}
              <input
                type="text"
                aria-label={screen.vendor.placeholder}
                placeholder={screen.vendor.placeholder}
                value={vendorPath}
                onChange={(e) => setVendorPath(e.target.value)}
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                style={{ marginTop: 10, width: '100%' }}
              />
              <button className="secondary" style={{ marginTop: 8 }} disabled={fetching || vendorPath.trim() === ''} onClick={download}>
                {screen.vendor.button}
              </button>
              {fetchProblem && (
                <div className="pp-caption selectable" role="alert" style={{ color: 'var(--danger)', marginTop: 6 }}>
                  {fetchProblem}
                </div>
              )}
              {fetched && (
                <button className="linklike" style={{ marginTop: 6 }} onClick={() => setOpen({ kind: 'source', repo: screen.vendor!.repoId, path: fetched.path })}>
                  {fetched.fetchedLine} Read {fetched.path}
                </button>
              )}
              {screen.vendor.downloaded.map((d) => (
                <div key={`${d.repo}:${d.path}:${d.line}`} className="row-between" style={{ marginTop: 6 }}>
                  <span className="pp-caption muted">{d.line}</span>
                  <button className="linklike" onClick={() => setOpen({ kind: 'source', repo: d.repo, path: d.path })}>
                    Read
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </>
  )
}

function Switches({ secrets, onShow, onShare }: { secrets: SourceSecrets; onShow: (on: boolean) => void; onShare: (on: boolean) => void }) {
  return (
    <div className="card detail-card" data-testid="source-secrets">
      <label className="pp-body" style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
        <input type="checkbox" checked={secrets.show} onChange={(e) => onShow(e.target.checked)} />
        {secrets.showLabel}
      </label>
      <div className="pp-caption muted">{secrets.showNote}</div>
      {secrets.shareOffered && (
        <>
          <label className="pp-body" style={{ display: 'flex', gap: 8, alignItems: 'center', marginTop: 10 }}>
            <input type="checkbox" checked={secrets.share} onChange={(e) => onShare(e.target.checked)} />
            {secrets.shareLabel}
          </label>
          <div className="pp-caption muted">{secrets.shareNote}</div>
        </>
      )}
    </div>
  )
}

/** One macro, one config file or one downloaded firmware file, full size. */
function Detail({ printerId, what, show, onBack }: { printerId: string; what: Open; show: boolean; onBack: () => void }) {
  const [config, setConfig] = useState<ConfigFileView | null>(null)
  const [source, setSource] = useState<SourceFileView | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    if (what.kind === 'config')
      api
        .printerConfigFile(printerId, what.path, show)
        .then((c) => live && setConfig(c))
        .catch((e) => live && setProblem(message(e)))
    if (what.kind === 'source')
      api
        .printerSourceFile(printerId, what.repo, what.path)
        .then((c) => live && setSource(c))
        .catch((e) => live && setProblem(message(e)))
    return () => {
      live = false
    }
  }, [printerId, what, show])

  const title = what.kind === 'macro' ? what.row.name : what.path
  return (
    <>
      <div className="page-head">
        <button className="secondary" onClick={onBack}>
          ‹ Back
        </button>
      </div>
      <h1 className="pp-large-title mono selectable" style={{ marginTop: 0 }}>
        {title}
      </h1>
      {what.kind === 'macro' && (
        <div className="detail">
          {what.row.description && <div className="pp-body selectable">{what.row.description}</div>}
          {what.row.renamedNote && <div className="pp-caption muted selectable">{what.row.renamedNote}</div>}
          <pre className="slice-raw source-raw selectable" data-testid="macro-body">
            {what.row.gcode}
          </pre>
          {what.row.variables.length > 0 && (
            <div className="card detail-card">
              <div className="pp-caption-semi muted">{what.row.variablesHeading}</div>
              {what.row.variables.map((v) => (
                <div key={v} className="mono pp-caption selectable">
                  {v}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
      {problem && (
        <div className="notice bad pp-body selectable" role="alert">
          {problem}
        </div>
      )}
      {what.kind === 'config' && !config && !problem && <span className="spinner" />}
      {config?.problem && (
        <div className="card detail-card">
          <div className="pp-headline">Couldn't read it</div>
          <div className="pp-body muted selectable">{config.problem}</div>
        </div>
      )}
      {config && config.text !== null && (
        <div className="detail">
          {config.note && <div className="pp-caption muted selectable">{config.note}</div>}
          <pre className="slice-raw source-raw selectable" data-testid="config-body">
            {config.text}
          </pre>
        </div>
      )}
      {what.kind === 'source' && !source && !problem && <span className="spinner" />}
      {source && (
        <div className="detail">
          <div className="pp-caption muted selectable">
            {source.cite}. Licence {source.licence}. {source.fetchedLine}
          </div>
          <div className="pp-caption muted selectable">{source.url}</div>
          <pre className="slice-raw source-raw selectable" data-testid="source-body">
            {source.text}
          </pre>
        </div>
      )}
    </>
  )
}
