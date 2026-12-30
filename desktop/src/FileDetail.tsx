// A FILE ON A PRINTER, IN DETAIL: the phone's `FileDetailSheet` (FilesView.swift) for the desktop. Opened from a row in "Files on this
// printer" (`StartScreen.tsx`).
//
// This file renders and nothing else. The facts, every sentence, which buttons are offered and the questions asked before Print and
// Delete are decided in Rust (`filedetail.rs`). Opening the sheet makes reads only. Its actions are the shared ones, so no new way to
// reach a printer exists here: Print opens the start screen (whose own press sends the one start), Add to a queue is `AddTo`,
// Delete is the printer panels' state-bound `delete_file` with the hub's card answered by the person who has just said yes, and
// See the model is the shared model resolver.

import { useCallback, useEffect, useRef, useState } from 'react'
import { AddTo } from './AddTo'
import { api, message, type FileDetailView, type FileHistory, type FileRun, type PanelPrinter, type StartFrom, type ViewerSource } from './api'
import { Detail } from './Jobs'
import { resolveModel } from './modelResolver'
import { Picture, resolverDeps } from './Picture'
import { isPrintingFile } from './panels'
import { useWriter } from './PrinterPanels'
import { ViewerSheet } from './Viewer'

function RunCard({ run, startOpen }: { run: FileRun; startOpen: boolean }) {
  const [open, setOpen] = useState(startOpen)
  return (
    <div className="stack" data-testid={`file-run-${run.printId}`}>
      <button
        className="card"
        style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, padding: '12px 14px', textAlign: 'left' }}
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="job-main">
          <span className={`pill outcome tone-${run.outcomeTone}`}>{run.outcome}</span>
          <span className="pp-caption muted">{[run.printerName, run.when].filter(Boolean).join(' · ')}</span>
          {run.tally && <span className="pp-caption-semi">{run.tally}</span>}
        </span>
        <span className="pp-caption muted" aria-hidden="true">
          {open ? '⌄' : '›'}
        </span>
      </button>
      {open && <Detail row={run} />}
    </div>
  )
}

function History({ printerId, path }: { printerId: string; path: string }) {
  const [history, setHistory] = useState<FileHistory | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const load = useCallback(() => {
    let live = true
    setHistory(null)
    setFailed(null)
    api
      .printerFileHistory(printerId, path)
      .then((h) => live && setHistory(h))
      // The sentence arrives whole from Rust: "could not load" is never the same words as "none recorded".
      .catch((e) => live && setFailed(message(e)))
    return () => {
      live = false
    }
  }, [printerId, path])
  useEffect(load, [load])

  if (failed)
    return (
      <div className="card detail-card" data-testid="file-history-problem">
        <div className="pp-caption selectable" role="alert">
          {failed}
        </div>
        <button className="secondary" onClick={load} data-testid="file-history-retry">
          Try again
        </button>
      </div>
    )
  if (!history)
    return (
      <div className="muted pp-caption">
        <span className="spinner" /> Reading what the hub recorded…
      </div>
    )
  return (
    <div className="stack" data-testid="file-history">
      <div className="pp-headline">{history.heading}</div>
      {history.nothing && (
        <div className="pp-caption muted" data-testid="file-history-empty">
          {history.nothing}
        </div>
      )}
      {history.runs.map((r, i) => (
        <RunCard key={r.key} run={r} startOpen={i === 0} />
      ))}
    </div>
  )
}

export function FileDetail({
  printerId,
  path,
  info,
  onStart,
  onClose,
  onDeleted,
}: {
  printerId: string
  path: string
  info?: PanelPrinter | null
  onStart: (from: StartFrom) => void
  onClose: () => void
  /** Told when the delete went through, with the sentence to show on the list, so the list is read again. */
  onDeleted: (said: string) => void
}) {
  const [view, setView] = useState<FileDetailView | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [model, setModel] = useState<{ source: ViewerSource; printerId: string | null } | null>(null)
  const [viewing, setViewing] = useState(false)
  const said = useRef('')
  const w = useWriter(printerId, info?.expectState, () => {
    onDeleted(said.current)
    onClose()
  })

  useEffect(() => {
    let live = true
    api
      .printerFileDetail(printerId, path)
      .then((v) => live && setView(v))
      .catch((e) => live && setFailure(message(e)))
    // "See the model" is offered only when a model can be found for this G-code (the hub's own link, else the one Library model of
    // that name): never a button that can only refuse.
    resolveModel({ kind: 'print', printerId, file: path }, resolverDeps)
      .then((r) => live && r.kind === 'viewer' && setModel({ source: r.source, printerId: r.printerId }))
      .catch(() => {})
    return () => {
      live = false
    }
  }, [printerId, path])

  const name = view?.name ?? path
  return (
    <div className="sheet-back" role="dialog" aria-modal="true" aria-label="File details" data-testid="file-detail">
      <div className="sheet">
        <div className="row-between">
          <h2 className="pp-title" style={{ margin: 0 }}>
            File details
          </h2>
          <button className="secondary" onClick={onClose} data-testid="file-detail-close">
            Done
          </button>
        </div>

        {!view && !failure && (
          <div className="muted pp-body" style={{ marginTop: 14 }}>
            <span className="spinner" /> Asking your hub about this file…
          </div>
        )}
        {failure && (
          <div className="notice bad pp-body selectable" role="alert" style={{ marginTop: 14 }}>
            {failure}
          </div>
        )}

        <div style={{ marginTop: 14 }}>
          <Picture of={{ printerFile: { printerId, path } }} kind="gcode" large />
        </div>
        <div className="pp-headline selectable" style={{ marginTop: 8 }} data-testid="file-detail-name">
          {name}
        </div>

        {view && (
          <>
            {model && (
              <div style={{ marginTop: 10 }}>
                <button className="secondary" onClick={() => setViewing(true)} data-testid="file-see-model">
                  {view.seeModelButton}
                </button>
              </div>
            )}
            {view.facts.length > 0 && (
              <div className="card detail-card" style={{ marginTop: 12 }} data-testid="file-facts">
                {view.facts.map((f) => (
                  <div key={f.label} className="fact">
                    <span className="pp-body muted">{f.label}</span>
                    <span className="pp-body-medium selectable">{f.value}</span>
                  </div>
                ))}
              </div>
            )}
            <div className="stack" style={{ marginTop: 14 }}>
              {view.canStart && (
                <button
                  className="primary"
                  disabled={w.busy}
                  data-testid="file-print"
                  // No question here: the start screen's own "Start printing" press is the one confirmation.
                  onClick={() => onStart({ from: 'file', printerId, path })}
                >
                  {view.printButton}
                </button>
              )}
              {/* Busy: no Print, but the reason is said and the queue is still offered (real-maker check: the detail of a
                  file on a printing printer offered only Delete). */}
              {!view.canStart && view.busyNote && (
                <p className="pp-body muted" data-testid="file-busy-note">
                  {view.busyNote}
                </p>
              )}
              {view.canQueue && <AddTo testId="file-detail-addto" queueLabel={view.queueButton} queue={{ printerFile: { printer: printerId, path } }} />}
              {view.canDelete && !isPrintingFile(path, info) && (
                <button
                  className="secondary"
                  disabled={w.busy || !info}
                  data-testid="file-delete"
                  onClick={() =>
                    w.ask({
                      ...view.deleteConfirm,
                      // The person has just said yes here, so the hub's own card is answered at once: one decision, asked once.
                      then: () => {
                        said.current = `${view.name} was deleted from ${view.printerName}.`
                        void w.run('delete_file', { path }, said.current, { confirmed: true })
                      },
                    })
                  }
                >
                  {view.deleteButton}
                </button>
              )}
            </div>
          </>
        )}
        {w.ui}

        <div style={{ marginTop: 18 }}>
          <History printerId={printerId} path={path} />
        </div>

        {viewing && model && <ViewerSheet source={model.source} printerId={model.printerId} onClose={() => setViewing(false)} />}
      </div>
    </div>
  )
}
