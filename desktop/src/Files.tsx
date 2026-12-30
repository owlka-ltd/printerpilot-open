// The files screen: his PrinterPilot folder, with the same five sorts the phone has, and the
// route from a file to a started print.
//
// The ordering, the detail line under each name and the count sentence all come from Rust
// (`sort.rs`), which is a port of the phone's `PilotFolderLogic`. Nothing is re-sorted here.

import { Picture } from './Picture'
import { useCallback, useContext, useEffect, useRef, useState } from 'react'
import { AskAbout } from './askAbout'
import {
  api,
  DEFAULT_SORT,
  distinctPrinters,
  message,
  SORTS,
  type Edited,
  type FileList,
  type FileRow,
  type RenameSheet,
  type TrashQuestion,
  type PrinterCard,
  type Sort,
  type StartResult,
} from './api'
import Slice from './Slice'
import { FitsLine, isFitsModel } from './Fits'
import { ViewButton, ViewerSheet, type GoTo } from './Viewer'
import { AddTo } from './AddTo'

/** Below this many files, finding one by eye is quicker than typing, and a search box on a folder
 *  of three is clutter. `PilotFolderLogic.searchWorthwhileAbove` on the phone. */
const SEARCH_WORTHWHILE_ABOVE = 8

/** The rename form and the Trash question, for one file in the PrinterPilot folder (`folderedit.rs` decides every word and every
 *  body). Nothing is sent until the press of Save, or of "Move to Trash" on the question. */
function FolderEdit({ row, onEdited }: { row: FileRow; onEdited: (kind: 'renamed' | 'trashed', e: Edited) => void }) {
  const [sheet, setSheet] = useState<RenameSheet | null>(null)
  const [typed, setTyped] = useState('')
  const [canSave, setCanSave] = useState(false)
  const [question, setQuestion] = useState<TrashQuestion | null>(null)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)

  useEffect(() => {
    if (!sheet) return
    let live = true
    api.folderCanRename(typed, row.name).then((ok) => live && setCanSave(ok)).catch(() => live && setCanSave(false))
    return () => {
      live = false
    }
  }, [sheet, typed, row.name])

  const openRename = () => {
    setProblem(null)
    api
      .folderRenameSheet(row.name)
      .then((s) => {
        setSheet(s)
        setTyped(s.start)
      })
      .catch((e) => setProblem(message(e)))
  }
  const openTrash = () => {
    setProblem(null)
    api.folderTrashQuestion(row.name).then(setQuestion).catch((e) => setProblem(message(e)))
  }
  const save = () => {
    if (busy || !canSave) return
    setBusy(true)
    setProblem(null)
    api
      .folderRenameFile(row.path, typed)
      .then((e) => {
        if (e.kind === 'done') {
          setSheet(null)
          onEdited('renamed', e)
        } else setProblem(e.words)
      })
      .catch((e) => setProblem(message(e)))
      .finally(() => setBusy(false))
  }
  const trash = () => {
    if (busy) return
    setBusy(true)
    setProblem(null)
    api
      .folderTrashFile(row.path)
      .then((e) => {
        setQuestion(null)
        if (e.kind === 'done') onEdited('trashed', e)
        else setProblem(e.words)
      })
      .catch((e) => {
        setQuestion(null)
        setProblem(message(e))
      })
      .finally(() => setBusy(false))
  }

  return (
    <div style={{ marginTop: 10 }}>
      {!sheet && (
        <div className="toolbar">
          <button className="secondary" onClick={openRename} disabled={busy} data-testid="file-rename">
            Rename
          </button>
          <button className="secondary" onClick={openTrash} disabled={busy} data-testid="file-trash">
            Move to Trash
          </button>
        </div>
      )}
      {sheet && (
        <form
          className="addto-new"
          onSubmit={(e) => {
            e.preventDefault()
            save()
          }}
        >
          <input aria-label="New name" value={typed} onChange={(e) => setTyped(e.target.value)} data-testid="file-rename-input" autoFocus />
          <button className="secondary" type="submit" disabled={busy || !canSave} data-testid="file-rename-save">
            {sheet.saveButton}
          </button>
          <button className="secondary" type="button" onClick={() => setSheet(null)} data-testid="file-rename-cancel">
            Cancel
          </button>
          <div className={`pp-caption ${typed.trim().length > sheet.maxLength ? '' : 'muted'}`} style={{ flexBasis: '100%' }}>
            {typed.trim().length > sheet.maxLength ? sheet.tooLong : sheet.note}
          </div>
        </form>
      )}
      {problem && (
        <div className="notice bad pp-body selectable" role="alert" style={{ marginTop: 8 }} data-testid="file-edit-problem">
          {problem}
        </div>
      )}
      {question && (
        <div className="sheet-back" role="dialog" aria-modal="true" aria-label={question.title} data-testid="file-trash-question">
          <div className="sheet">
            <div className="pp-title">{question.title}</div>
            <p className="pp-body selectable">{question.body}</p>
            <div className="ctl-buttons">
              <button className="primary" disabled={busy} onClick={trash} data-testid="file-trash-yes">
                {question.yes}
              </button>
              <button className="secondary" onClick={() => setQuestion(null)} data-testid="file-trash-no">
                {question.no}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

function PrintSheet({
  row,
  printers,
  onClose,
  onGo,
  onEdited,
  onOpenPage,
}: {
  row: FileRow
  printers: PrinterCard[]
  onClose: () => void
  onGo?: GoTo
  onEdited: (kind: 'renamed' | 'trashed', e: Edited) => void
  /** Prepare: the one model page (Model, Settings, Preview) on this file. It never slices by itself. */
  onOpenPage?: (path: string, name: string) => void
}) {
  const askAbout = useContext(AskAbout)
  /** The 3D view (a model) or the layer preview (G-code) of this file, over this sheet. Reads only. */
  const [viewing, setViewing] = useState(false)
  const [sending, setSending] = useState<string | null>(null)
  const [result, setResult] = useState<StartResult | null>(null)
  const [error, setError] = useState<string | null>(null)
  /**
   * WHICH PRINTER THE FILE WAS SLICED FOR — the customer's answer, not the app's guess.
   *
   * The hub refuses a G-code file sent to a printer it was not made for, because "a file on a
   * different machine is a crash waiting to happen". It needs to be TOLD what the file was made
   * for, and this app does not know. An earlier version answered with the destination, which made
   * the hub's check pass every time and switched it off.
   *
   * So the customer says. `null` means they have not said yet, and nothing can be sent until
   * they do.
   */
  const [madeFor, setMadeFor] = useState<string | null>(null)
  const [suggested, setSuggested] = useState<string[] | null>(null)

  // The filename usually names the printer, so offer that as the pre-selected answer. A single
  // confident match is pre-selected; none or several leaves the question open rather than
  // picking one, because a guess that is silently accepted is the bug this replaced.
  useEffect(() => {
    let live = true
    setMadeFor(null)
    setSuggested(null)
    if (!row.readyToPrint) return
    api
      .printPlan(row.name)
      .then((plan) => {
        if (!live) return
        setSuggested(plan.suggested)
        if (plan.suggested.length === 1) setMadeFor(plan.suggested[0])
      })
      .catch(() => {
        // No hint is a fine outcome: the question is simply asked with nothing pre-selected.
        if (live) setSuggested([])
      })
    return () => {
      live = false
    }
  }, [row.path, row.name, row.readyToPrint])

  const start = async (printerId: string) => {
    if (!madeFor) return
    setSending(printerId)
    setError(null)
    try {
      setResult(await api.startPrint(row.path, printerId, madeFor))
    } catch (e) {
      // The hub's own `reason` and `fix`, shown as it wrote them. A pre-flight refusal arrives
      // here, and it is shown rather than overridden -- this app cannot set `send_anyway`.
      setError(message(e))
    } finally {
      setSending(null)
    }
  }

  const madeForName = printers.find((p) => p.id === madeFor)?.name ?? madeFor

  return (
    <div className="sheet-back" role="dialog" aria-modal="true" aria-label={`Print ${row.name}`}>
      <div className="sheet">
        <div className="row-between">
          <h2 className="pp-title" style={{ margin: 0 }}>
            Print this file
          </h2>
          <button className="secondary" onClick={onClose}>
            Close
          </button>
        </div>

        <div style={{ marginTop: 14 }}>
          <Picture of={{ path: row.path, hasThumbnail: row.hasThumbnail }} kind={row.kind} large onOpen={() => setViewing(true)} />
        </div>
        <div className="pp-body-medium selectable" style={{ marginTop: 8 }}>
          {row.name}
        </div>
        <div className="pp-caption muted" style={{ marginTop: 3 }}>
          {row.detail}
        </div>
        <FolderEdit row={row} onEdited={onEdited} />
        <div className="ctl-buttons" style={{ marginTop: 10 }}>
          <ViewButton gcode={row.readyToPrint} onClick={() => setViewing(true)} testId="file-open-viewer" />
          {askAbout && (
            <button className="secondary" onClick={() => askAbout({ kind: 'file', path: row.path, name: row.name })}>
              Ask about this file
            </button>
          )}
        </div>
        {/* PREPARE (review gap 14): a model in the folder opens on the one model page, the same page every other door
            opens. It converts nothing and slices nothing until Slice is pressed there. */}
        {!row.readyToPrint && row.canSlice && onOpenPage && (
          <div className="ctl-buttons" style={{ marginTop: 10 }}>
            <button className="primary" onClick={() => onOpenPage(row.path, row.name)} data-testid="file-prepare">
              Prepare
            </button>
          </div>
        )}
        {/* How many fit on each printer, counts only. */}
        {!row.readyToPrint && row.canSlice && isFitsModel(row.name) && (
          <div style={{ marginTop: 10 }}>
            <FitsLine path={row.path} name={row.name} />
          </div>
        )}
        {viewing && (
          <ViewerSheet
            source={{ kind: 'path', path: row.path, name: row.name }}
            printerId={madeFor}
            onClose={() => setViewing(false)}
            onGo={onGo}
          />
        )}

        {!row.readyToPrint && (
          <div className="notice pp-body" style={{ marginTop: 18 }}>
            This is {row.kindWord ?? 'a model file'}, so it has to be sliced into G-code before a
            printer can take it.
          </div>
        )}

        {/* Slicing makes a file and touches no printer. It begins on the Slice button inside, never on its own. */}
        {!row.readyToPrint && row.canSlice && (
          <div style={{ marginTop: 18 }}>
            <Slice row={row} onGo={onGo} />
          </div>
        )}

        {row.readyToPrint && !result && (
          <>
            {/* STEP ONE, and it cannot be skipped: which printer was this sliced for? */}
            <div className="pp-caption muted" style={{ margin: '20px 0 8px' }}>
              Which printer was this file sliced for?
            </div>
            <select
              value={madeFor ?? ''}
              onChange={(e) => setMadeFor(e.target.value || null)}
              aria-label="Which printer was this file sliced for"
              style={{ width: '100%' }}
            >
              <option value="">Choose a printer…</option>
              {printers.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
            {suggested?.length === 1 && madeFor === suggested[0] && (
              <div className="pp-caption muted" style={{ marginTop: 6 }}>
                Chosen from the file's name. Change it if that is wrong.
              </div>
            )}
            {suggested !== null && suggested.length !== 1 && (
              <div className="pp-caption muted" style={{ marginTop: 6 }}>
                The file's name does not say which printer it is for, so this one is worth
                checking. G-code made for a different machine can crash a print.
              </div>
            )}

            <div className="pp-caption muted" style={{ margin: '20px 0 8px' }}>
              {madeFor ? 'Send it to' : 'Then choose where to send it'}
            </div>
            <div className="stack">
              {printers.length === 0 && (
                <div className="notice pp-body">No printers are set up on this hub yet.</div>
              )}
              {printers.map((p) => (
                <button
                  key={p.id}
                  className="choice"
                  disabled={!p.can_start_now || sending !== null || !madeFor}
                  onClick={() => void start(p.id)}
                >
                  <span>
                    <span className="pp-body-medium">{p.name}</span>
                    <br />
                    {/* WHY NOT, in the hub's terms, rather than a greyed-out button with no
                        explanation. Each printer gets its own reason: printing already, paused,
                        offline, or cannot be sent a file at all. */}
                    <span className="pp-caption muted">
                      {p.why_not_startable ??
                        (madeFor && madeFor !== p.id
                          ? `Your hub will check this file was made for ${p.name}, not ${madeForName}.`
                          : p.line)}
                    </span>
                  </span>
                  {sending === p.id ? <span className="spinner" /> : <span aria-hidden="true">›</span>}
                </button>
              ))}
            </div>
            {/* ADD TO A QUEUE (review gap 14), once he has said which printer it was sliced for: the hub checks the file
                against the queue's printer when the job starts, and refuses a mismatch in its own words. Starts nothing. */}
            {madeFor && (
              <div style={{ marginTop: 12 }}>
                <AddTo testId="file-addto" queue={{ path: row.path, preparedFor: madeFor, name: row.name }} />
              </div>
            )}
            {printers.length > 0 && printers.every((p) => !p.can_start_now) && (
              <div className="notice pp-body" style={{ marginTop: 14 }}>
                None of your printers can take a print right now. This screen will offer them as
                soon as one is free.
              </div>
            )}
          </>
        )}

        {error && (
          <div className="notice bad pp-body" style={{ marginTop: 18 }} role="alert">
            {error}
          </div>
        )}

        {result && (
          <div
            className={`notice pp-body ${result.state === 'refused' || result.state === 'failed' ? 'bad' : 'good'}`}
            style={{ marginTop: 18 }}
          >
            {result.reason ? (
              <>
                {result.reason}
                {result.fix && (
                  <div className="pp-caption muted" style={{ marginTop: 6 }}>
                    {result.fix}
                  </div>
                )}
              </>
            ) : (
              <>
                {result.fileName ?? row.name} is on its way to {result.printerName ?? 'your printer'}.
                <div className="pp-caption muted" style={{ marginTop: 6 }}>
                  Your hub says: {result.state}. The Printers screen follows it from here.
                </div>
              </>
            )}
          </div>
        )}
      </div>
    </div>
  )
}

export default function Files({ onGo, onOpenPage }: { onGo?: GoTo; onOpenPage?: (path: string, name: string) => void } = {}) {
  const [list, setList] = useState<FileList | null>(null)
  const [printers, setPrinters] = useState<PrinterCard[]>([])
  const [sort, setSort] = useState<Sort>(DEFAULT_SORT)
  const [query, setQuery] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [open, setOpen] = useState<FileRow | null>(null)
  /** What a rename or a trash just said (the hub's own sentence), shown above the list. */
  const [notice, setNotice] = useState<string | null>(null)
  /** The whole-folder size, kept so the search box does not vanish the moment a search narrows
   *  the list below the threshold -- a control that disappears while you are using it. */
  const everSeen = useRef(0)

  const load = useCallback(async () => {
    try {
      const next = await api.files(sort, query)
      setList(next)
      everSeen.current = Math.max(everSeen.current, next.rows.length)
      setError(null)
    } catch (e) {
      setError(message(e))
    }
  }, [sort, query])

  useEffect(() => {
    void load()
  }, [load])

  // The printer list is needed to answer "which of these can take this file", and it has to be
  // fresh when the sheet opens rather than from page load, because a print finishes while he is
  // looking at the folder.
  useEffect(() => {
    let live = true
    const tick = () =>
      api
        .printers()
        .then((p) => {
          // DISTINCT machines, not screen rows: `api.printers()` returns one card per group, so
          // a printing printer carrying a warning arrives twice and would be offered twice as a
          // destination.
          if (live) setPrinters(distinctPrinters(p))
        })
        .catch(() => {
          /* The folder is still usable with no printer list; the sheet says so itself. */
        })
    void tick()
    const id = setInterval(tick, 5000)
    return () => {
      live = false
      clearInterval(id)
    }
  }, [])

  const showSearch = everSeen.current > SEARCH_WORTHWHILE_ABOVE || query !== ''

  return (
    <>
      <div className="page-head">
        <div>
          <h1 className="pp-large-title" style={{ margin: 0 }}>
            Files
          </h1>
          {/* THE COUNT IS THE HEADLINE. It is the number that was wrong before -- he was shown 1
              of 24 -- so reading the real one back is how he sees at a glance that nothing has
              gone missing. It counts the folder, never the filtered view. */}
          {list && (
            <div className="pp-caption muted" style={{ marginTop: 4 }}>
              {list.countText}
            </div>
          )}
        </div>

        <div className="toolbar">
          {showSearch && (
            <input
              type="search"
              placeholder="Search this folder"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              aria-label="Search your PrinterPilot folder"
            />
          )}
          <select
            value={sort}
            onChange={(e) => setSort(e.target.value as Sort)}
            aria-label="Sort files by"
          >
            {SORTS.map((s) => (
              <option key={s.value} value={s.value}>
                {s.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      {error && (
        <div className="notice bad pp-body" style={{ marginBottom: 16 }} role="alert">
          {error}
        </div>
      )}

      {notice && (
        <div className="notice good pp-body selectable" role="status" style={{ marginBottom: 16 }} data-testid="files-notice">
          {notice}
        </div>
      )}

      {list === null && error === null && (
        <div className="empty muted pp-body">
          <span className="spinner" />
          <div style={{ marginTop: 10 }}>Reading your PrinterPilot folder…</div>
        </div>
      )}

      {list && list.truncated && (
        <div className="notice pp-body" style={{ marginBottom: 16 }}>
          This folder holds more files than one screen can list. The newest are shown.
        </div>
      )}

      {list && list.rows.length === 0 && (
        <div className="empty muted pp-body">
          {query ? (
            <>
              Nothing in your folder matches “{query}”.
              <div className="pp-caption" style={{ marginTop: 8 }}>
                All {list.countText.replace(' in your PrinterPilot folder', '')} are still there.
              </div>
            </>
          ) : (
            <>
              Your PrinterPilot folder is empty.
              <div className="pp-caption selectable" style={{ marginTop: 8 }}>
                {list.folderPath}
              </div>
            </>
          )}
        </div>
      )}

      {list && list.rows.length > 0 && (
        <div className="file-rows">
          {list.rows.map((r) => (
            <button
              key={r.path}
              className="file-row"
              onClick={() => {
                setNotice(null)
                setOpen(r)
              }}
              aria-selected={open?.path === r.path}
            >
              <Picture of={{ path: r.path, hasThumbnail: r.hasThumbnail }} kind={r.kind} />
              <span style={{ minWidth: 0 }}>
                <span className="pp-body-medium file-name" title={r.name}>
                  {r.name}
                </span>
                <br />
                <span className="pp-caption muted">{r.detail}</span>
              </span>
              <span className="pp-caption muted" aria-hidden="true">
                ›
              </span>
            </button>
          ))}
        </div>
      )}

      {open && (
        <PrintSheet
          row={open}
          printers={printers}
          onClose={() => setOpen(null)}
          onGo={onGo}
          onOpenPage={onOpenPage}
          onEdited={(kind, e) => {
            setNotice(e.words)
            // A rename carries the file's new name AND path into the open sheet: the path is what the viewer and the print
            // flow are handed, so a sheet left holding the old one would look renamed and then fail to open. A trash closes it.
            if (kind === 'renamed') setOpen((cur) => (cur ? { ...cur, name: e.name, path: e.path } : cur))
            else setOpen(null)
            void load()
          }}
        />
      )}
    </>
  )
}
