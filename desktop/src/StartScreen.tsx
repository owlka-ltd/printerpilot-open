// THE START SCREEN: start a file that is already on a printer. The phone's StartFlow + ColourMapSheet on the desktop.
//
// This file renders and nothing else. Opening it makes reads only; the ONE write is the press of "Start printing" (and,
// if the hub asks for its card, the press of its confirm button). What the press sends, including the printer state it is
// bound to, is held in Rust (`start.rs`); this screen sends only which head the customer picked for each colour row.

import { AddTo } from './AddTo'
import { FileDetail } from './FileDetail'
import { useEffect, useState } from 'react'
import { RetryButton } from './Retry'
import {
  api,
  cardTitle,
  message,
  type PanelPrinter,
  type RecentJobs,
  type PrinterFiles as Files,
  type StartColourRow,
  type StartFrom,
  type StartOutcome,
  type StartView,
} from './api'
import { Picture } from './Picture'
import { useWriter } from './PrinterPanels'
import { FILES_PREVIEW, deleteQuestion, isPrintingFile } from './panels'
import { FILE_SORTS, visibleFiles, type FileSort } from './printerFilesView'
import { layersSource } from './liveLayers'
import { ViewerSheet } from './Viewer'
import { createPortal } from 'react-dom'

function Swatch({ hex }: { hex: string | null }) {
  return hex ? (
    <span className="swatch" style={{ background: hex, width: 18, height: 18, border: '1px solid var(--border)' }} />
  ) : (
    <span className="swatch" style={{ width: 18, height: 18, border: '1.5px dashed var(--muted)' }} />
  )
}

function toneColour(tone: string): string {
  return tone === 'good' ? 'var(--success)' : tone === 'caution' ? 'var(--warning)' : 'var(--muted)'
}

function Row({
  row,
  chosen,
  onPick,
  disabled,
}: {
  row: StartColourRow
  chosen: number | null
  onPick: (head: number) => void
  disabled: boolean
}) {
  const c = row.choices.find((x) => x.head === chosen) ?? null
  return (
    <div className="card" style={{ padding: 12, marginTop: 10 }} data-testid={`start-row-${row.tool}`}>
      <div className="row-between">
        <div>
          <div className="pp-caption muted">{row.label}</div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <Swatch hex={row.needsHex} />
            <span className="pp-body-medium">{row.needsHex ?? ''}</span>
            {row.needsType && <span className="pp-caption muted">{row.needsType}</span>}
          </div>
        </div>
        <label className="pp-caption muted" style={{ textAlign: 'right' }}>
          Prints from
          <br />
          <select
            value={chosen ?? ''}
            disabled={disabled}
            onChange={(e) => e.target.value !== '' && onPick(Number(e.target.value))}
            aria-label={`${row.label}: prints from`}
          >
            {chosen === null && <option value="">Choose a head</option>}
            {row.choices.map((h) => (
              <option key={h.head} value={h.head}>
                {h.label}
                {h.detail ? ` (${h.detail})` : ''}
              </option>
            ))}
          </select>
        </label>
      </div>
      {c && (
        <div style={{ marginTop: 6 }}>
          <div className="pp-caption" style={{ color: toneColour(c.matched.tone) }}>
            {c.matched.phrase}
          </div>
          {c.head === row.suggestedHead && row.suggestionNote && (
            <div className="pp-caption muted">{row.suggestionNote}</div>
          )}
          {c.note && (
            <div className="pp-caption" style={{ color: c.empty ? 'var(--danger)' : 'var(--warning)' }}>
              {c.note}
            </div>
          )}
        </div>
      )}
      {chosen === null && <div className="pp-caption" style={{ color: 'var(--danger)', marginTop: 6 }}>Choose a head</div>}
    </div>
  )
}

export default function StartScreen({
  from,
  onClose,
  onDone,
}: {
  from: StartFrom
  onClose: () => void
  /** Told when the screen can send nothing more (started, or the printer changed). */
  onDone?: () => void
}) {
  const [view, setView] = useState<StartView | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [chosen, setChosen] = useState<(number | null)[]>([])
  const [working, setWorking] = useState(false)
  const [outcome, setOutcome] = useState<StartOutcome | null>(null)
  // "Try again" under a failed open: bumping it opens the screen again (C13: a message that says try again has the button).
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    setFailure(null)
    let live = true
    let opened: number | null = null
    api
      .startOpen(from)
      .then((v) => {
        opened = v.session
        if (!live) {
          void api.startClose(v.session)
          return
        }
        setView(v)
        // Pre-filled with the hub's suggestion; a row with none is a gap the customer must fill.
        setChosen(v.rows.map((r) => r.suggestedHead))
      })
      .catch((e) => live && setFailure(message(e)))
    return () => {
      live = false
      if (opened !== null) void api.startClose(opened)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(from), attempt])

  const ready = view !== null && (!view.colourScreen || chosen.every((c) => c !== null))
  const finished = outcome?.finished === true
  const card = outcome?.kind === 'needsConfirm' ? outcome.card : null

  const press = () => {
    if (!view || !ready || working || finished) return
    setWorking(true)
    api
      .startConfirm(view.session, chosen)
      .then((o) => {
        setOutcome(o)
        if (o.finished) onDone?.()
      })
      .catch((e) => setOutcome({ kind: 'notSent', words: message(e), card: null, confirmButton: null, finished: false }))
      .finally(() => setWorking(false))
  }

  const answerCard = (confirm: boolean) => {
    if (!view || working) return
    setWorking(true)
    api
      .startCard(view.session, confirm)
      .then((o) => {
        setOutcome(o)
        if (o.finished) onDone?.()
      })
      .catch((e) => setOutcome({ kind: 'notSent', words: message(e), card: null, confirmButton: null, finished: false }))
      .finally(() => setWorking(false))
  }

  const good = outcome?.kind === 'started'
  return (
    <div className="sheet-back" role="dialog" aria-modal="true" aria-label="Start a print" data-testid="start-screen">
      <div className="sheet">
        <div className="row-between">
          <h2 className="pp-title" style={{ margin: 0 }}>
            Start a print
          </h2>
          <button className="secondary" onClick={onClose}>
            {finished ? 'Done' : 'Cancel'}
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
            <RetryButton onRetry={() => setAttempt((n) => n + 1)} testId="start-retry" />
          </div>
        )}

        {view && (
          <>
            <div style={{ display: 'flex', gap: 14, marginTop: 14, alignItems: 'center' }}>
              <Picture of={{ printerFile: { printerId: view.printerId, path: view.filePath } }} kind="gcode" large />
              <div>
                <div className="pp-headline selectable" data-testid="start-file">
                  {view.fileName}
                </div>
                <div className="pp-caption muted selectable">On {view.printerName}</div>
              </div>
            </div>
            <p className="pp-body" data-testid="start-state">
              {view.stateLine}
            </p>

            {view.colourScreen && (
              <>
                <div className="pp-body muted" style={{ marginTop: 10 }}>
                  Which head prints which colour
                </div>
                {view.sharesAHead && <div className="pp-caption muted">{view.sharesAHead}</div>}
                {view.rows.map((r, i) => (
                  <Row
                    key={r.tool}
                    row={r}
                    chosen={chosen[i] ?? null}
                    disabled={working || finished || card !== null}
                    onPick={(h) => setChosen((cur) => cur.map((x, j) => (j === i ? h : x)))}
                  />
                ))}
              </>
            )}

            {card && (
              <div className="notice" role="alertdialog" style={{ marginTop: 14 }} data-testid="start-card">
                <div className="pp-headline">{cardTitle(card)}</div>
                {card.whatHappens && <p className="pp-body selectable">{card.whatHappens}</p>}
                {card.whyRisky && <p className="pp-caption muted selectable">{card.whyRisky}</p>}
                <div className="toolbar">
                  <button onClick={() => answerCard(false)} disabled={working}>
                    Not now
                  </button>
                  <button className="primary" onClick={() => answerCard(true)} disabled={working}>
                    {outcome?.confirmButton}
                  </button>
                </div>
              </div>
            )}

            {outcome && outcome.kind !== 'needsConfirm' && (
              <div className={`notice pp-body selectable ${good ? 'good' : 'bad'}`} role="status" style={{ marginTop: 14 }} data-testid="start-outcome">
                {outcome.words}
              </div>
            )}

            {!finished && !card && (
              <div style={{ marginTop: 16 }}>
                <button className="primary" onClick={press} disabled={!ready || working} data-testid="start-press">
                  {working ? 'Starting…' : view.button}
                </button>
                <div className="pp-caption muted" style={{ marginTop: 6 }}>
                  {view.colourScreen && !ready ? view.pickEveryHead : view.nothingYet}
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  )
}

/** The files on a printer: the newest five (all of them on "All files"), each with its picture, size and date, a Print button
 *  that opens the start screen, and a Delete button when the printer allows it. Reads only until a press. */
export function PrinterFiles({
  printerId,
  stateKey,
  info,
  onStart,
}: {
  printerId: string
  /** The printer's state as the screen shows it: the list is asked again when it changes, so Print appears or goes. */
  stateKey?: string
  /** What the panels know about the printer (for the state a delete is bound to). */
  info?: PanelPrinter | null
  onStart: (from: StartFrom) => void
}) {
  const [files, setFiles] = useState<Files | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [all, setAll] = useState(false)
  const [reload, setReload] = useState(0)
  /** The file whose detail sheet is open (its path on the printer). */
  const [detail, setDetail] = useState<string | null>(null)
  /** What the detail sheet's delete said, shown here once the sheet has closed. */
  const [deleted, setDeleted] = useState<string | null>(null)
  const [recent, setRecent] = useState<RecentJobs | null>(null)
  // Search and sort (the phone's: name contains the words; Newest first, Oldest first, Name, Largest first).
  const [search, setSearch] = useState('')
  const [sort, setSort] = useState<FileSort>('newest')
  /** The file whose layers are open, and whether it is the one printing now (then the view follows the printer). */
  const [layers, setLayers] = useState<{ path: string; name: string; file: string; live: boolean } | null>(null)
  useEffect(() => {
    let live = true
    api
      .printerFiles(printerId)
      .then((f) => live && setFiles(f))
      .catch((e) => live && setFailure(message(e)))
    // Recent prints are optional, as on the phone: a failure here must not hide the files.
    api
      .printerRecentJobs(printerId)
      .then((r) => live && setRecent(r))
      .catch(() => live && setRecent(null))
    return () => {
      live = false
    }
  }, [printerId, stateKey, reload])
  const w = useWriter(printerId, info?.expectState, () => setReload((n) => n + 1))
  const shown = files ? visibleFiles(files.rows, search, sort) : []
  // Searching shows every match; the short list is only for the whole, unsearched list.
  const rows = all || search.trim() ? shown : shown.slice(0, FILES_PREVIEW)
  const printerName = info?.name ?? 'this printer'
  return (
    <div className="card detail-card" data-testid="printer-files">
      <div className="pp-headline">Files on this printer</div>
      {failure && <div className="pp-body selectable" role="alert">{failure}</div>}
      {!files && !failure && <div className="pp-body muted">Asking the printer for its files…</div>}
      {files?.note && <div className="pp-caption muted" style={{ marginTop: 6 }}>{files.note}</div>}
      {files && files.rows.length > 0 && (
        <div className="row-between" style={{ gap: 8, marginTop: 8 }} data-testid="printer-files-tools">
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search files"
            aria-label="Search files"
            style={{ flex: 1, minWidth: 0 }}
            data-testid="printer-files-search"
          />
          <select value={sort} onChange={(e) => setSort(e.target.value as FileSort)} aria-label="Sort files" data-testid="printer-files-sort">
            {FILE_SORTS.map((o) => (
              <option key={o.id} value={o.id}>
                {o.label}
              </option>
            ))}
          </select>
        </div>
      )}
      {files && search.trim() && shown.length === 0 && (
        <div className="pp-body muted" style={{ marginTop: 8 }} data-testid="printer-files-nomatch">
          No file on this printer has “{search.trim()}” in its name.{' '}
          <button className="linklike" onClick={() => setSearch('')}>
            Clear the search
          </button>
        </div>
      )}
      {files && (
        <div className="lines" style={{ marginTop: 8 }}>
          {rows.map((r) => (
            <div key={r.path} className="row-between" style={{ gap: 10 }}>
              <Picture of={{ printerFile: { printerId, path: r.path } }} kind="gcode" />
              <div style={{ flex: 1, minWidth: 0 }}>
                <button className="linklike pp-body" style={{ textAlign: 'left' }} onClick={() => setDetail(r.path)} data-testid={`printer-file-open-${r.path}`}>
                  {r.name}
                </button>
                <div className="pp-caption muted">{[r.detail, r.modifiedText].filter(Boolean).join(' · ')}</div>
              </div>
              {r.layers && (
                <button
                  className="secondary"
                  onClick={() => setLayers({ ...r.layers!, file: r.path, live: isPrintingFile(r.path, info) })}
                  data-testid={`printer-file-layers-${r.path}`}
                >
                  Layers
                </button>
              )}
              {files.canStart && (
                <button onClick={() => onStart({ from: 'file', printerId, path: r.path })}>Print…</button>
              )}
              {/* Queue a file that is already on the printer: it is started where it is, never uploaded again. */}
              {files.canQueue && <AddTo testId={`printer-file-addto-${r.path}`} queue={{ printerFile: { printer: printerId, path: r.path } }} />}
              {files.canDelete && !isPrintingFile(r.path, info) && (
                <button
                  className="secondary"
                  disabled={w.busy || !info}
                  onClick={() => {
                    const q = deleteQuestion(r.name, printerName)
                    w.ask({
                      ...q,
                      yes: 'Delete it',
                      no: 'Keep it',
                      // The person has just said yes here, so the hub's own card is answered at once: one decision, asked once.
                      then: () => void w.run('delete_file', { path: r.path }, `${r.name} was deleted from ${printerName}.`, { confirmed: true }),
                    })
                  }}
                >
                  Delete
                </button>
              )}
            </div>
          ))}
          {!search.trim() && files.rows.length > FILES_PREVIEW && (
            <div>
              <button className="linklike" onClick={() => setAll((a) => !a)}>
                {all ? 'Show fewer' : `All files (${files.rows.length})`}
              </button>
            </div>
          )}
        </div>
      )}
      {recent && recent.rows.length > 0 && (
        <div className="lines" style={{ marginTop: 16 }} data-testid="recent-prints">
          <div className="pp-headline">{recent.heading}</div>
          {recent.rows.map((j) => (
            <div key={j.jobId} className="row-between" style={{ gap: 10 }} data-testid={`recent-print-${j.jobId}`}>
              <Picture of={{ printerFile: { printerId, path: j.file } }} kind="gcode" />
              <div style={{ flex: 1, minWidth: 0 }}>
                <div className="pp-body selectable">{j.title}</div>
                {j.detail && <div className="pp-caption muted">{j.detail}</div>}
                <div className="pp-caption" style={{ color: j.tone === 'good' ? 'var(--success)' : j.tone === 'bad' ? 'var(--danger)' : 'var(--muted)' }}>
                  {[j.status, j.duration, j.ended].filter(Boolean).join(' · ')}
                </div>
              </div>
              {recent.canReprint && (
                <button
                  className="secondary"
                  disabled={w.busy}
                  data-testid={`reprint-${j.jobId}`}
                  onClick={() => onStart({ from: 'file', printerId, path: j.file })}
                >
                  {recent.reprintButton}
                </button>
              )}
            </div>
          ))}
        </div>
      )}
      {deleted && (
        <div className="notice good pp-body selectable" role="status" style={{ marginTop: 8 }} data-testid="file-deleted">
          {deleted}
        </div>
      )}
      {w.ui}
      {layers &&
        createPortal(
          <ViewerSheet
            source={layersSource(layers)}
            printerId={printerId}
            live={layers.live ? { printerId, file: layers.file } : null}
            firstScheme="filament"
            onClose={() => setLayers(null)}
          />,
          document.body,
        )}
      {detail && (
        <FileDetail
          printerId={printerId}
          path={detail}
          info={info}
          onStart={(from) => {
            setDetail(null)
            onStart(from)
          }}
          onClose={() => setDetail(null)}
          onDeleted={(said) => {
            setDeleted(said)
            setReload((n) => n + 1)
          }}
        />
      )}
    </div>
  )
}
