// The Jobs screen: every print the hub has recorded, and what it knows about each one.
//
// This is the part of PrinterPilot that exists to help achieve GOOD BUILDS. It is READ-ONLY except for ONE thing: a print
// that is running right now shows the live control panel (`LiveControls.tsx`, the same one the printer screen has).
// Everything else here, the list and the detail of a finished print, sends nothing to a printer and the commands behind
// them are all GETs (a Rust test drives them and asserts that). The one exception is the usable count
// (`PrintDetails.tsx`): a note in the hub's LEDGER about how many parts came out usable. It addresses no printer. Two
// cards talk to the hub but never to a printer: "Ask why" (`Ask.tsx`) asks the hub's AI about the print, from a click.
//
// This file renders and nothing else. Every sentence, the order, which line a row gets, what a
// missing fact is replaced by (nothing) and how the pictures are thinned are decided in Rust
// (`jobs.rs`), which is a port of the phone's JobsLogic / PrintFlags / JobDetailLogic.

import { AddTo } from './AddTo'
import { isLiveOutcome } from './jobsLogic'
import { Fragment, useCallback, useEffect, useRef, useState } from 'react'
import {
  api,
  message,
  type DetailRow,
  type HistoryRow,
  type ModelChoice,
  type History,
  type JobDetail,
  type PicturesView,
  type PrintElsewhereAnswer,
  type Tone,
} from './api'
import { AskWhyCard } from './Ask'
import StartScreen from './StartScreen'
import LiveControls from './LiveControls'
import { Picture } from './Picture'
import { OpensFullSize } from './OpensFullSize'
import { BedCard, SlicedWithCard, UsableCard } from './PrintDetails'
import { PrintLayersButton } from './LayersButton'

/** The history changes when a print ends, not every few seconds. The numbers on a running print
 *  ("Running for 1h 4m") are worth refreshing, so it is not never. */
const REFRESH_MS = 30000

const toneClass = (t: Tone) => `tone-${t}`

function OutcomePill({ label, tone }: { label: string; tone: Tone }) {
  return <span className={`pill outcome ${toneClass(tone)}`}>{label}</span>
}

function ListRow({ row, selected, onSelect }: { row: HistoryRow; selected: boolean; onSelect: () => void }) {
  return (
    <button className="job-row" aria-selected={selected} onClick={onSelect}>
      <Picture of={{ print: row.printId }} kind={row.thumb.kind} hint={{ kind: 'print', printerId: row.printerId, file: row.title }} />
      <span className="job-main">
        <span className="pp-body-medium file-name" title={row.title}>
          {row.title}
        </span>
        {row.detail && <span className="pp-caption muted file-name">{row.detail}</span>}
        <span className="pp-caption muted file-name">
          {[row.printerName, row.when, row.duration].filter(Boolean).join(' · ')}
        </span>
        {row.summary && (
          <span className={`pp-caption job-summary ${toneClass(row.summary.tone)}`}>{row.summary.sentence}</span>
        )}
      </span>
      <OutcomePill label={row.outcome} tone={row.outcomeTone} />
    </button>
  )
}

// ------------------------------------------------------------------------------ the rewind

/** The last picture the hub took is the finished plate; the slider walks back through the build
 *  from there. Pictures are kept for a few days, so an older print simply has none, and says so. */
function Rewind({ printerId, printId, state }: { printerId: string; printId: string; state: string }) {
  const [view, setView] = useState<PicturesView | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const [index, setIndex] = useState(0)
  const [src, setSrc] = useState<string | null>(null)
  const [sharp, setSharp] = useState(false)
  const cache = useRef(new Map<string, string | null>())

  const load = useCallback(() => {
    let live = true
    setView(null)
    setFailed(null)
    cache.current.clear()
    api
      .jobPictures(printerId, printId)
      .then((v) => {
        if (!live) return
        setView(v)
        // The last picture IS the finished plate, so that is where the slider starts.
        setIndex(Math.max(0, v.entries.length - 1))
      })
      .catch((e) => live && setFailed(message(e)))
    return () => {
      live = false
    }
  }, [printerId, printId])

  useEffect(load, [load])

  // The small picture answers at once while the handle is moving; the sharp one follows when it
  // stops. A slower answer for an earlier position is ignored rather than allowed to overwrite.
  useEffect(() => {
    const e = view?.entries[index]
    if (!e) {
      setSrc(null)
      return
    }
    let live = true
    const fetchOne = async (thumb: boolean) => {
      const k = `${e.jobId}|${e.at}|${thumb}`
      if (cache.current.has(k)) return cache.current.get(k) ?? null
      const url = await api.jobPicture(e.jobId, e.at, thumb)
      cache.current.set(k, url)
      return url
    }
    setSharp(false)
    fetchOne(true)
      .then((u) => live && u && setSrc(u))
      .catch(() => {})
    const t = setTimeout(() => {
      fetchOne(false)
        .then((u) => {
          if (live && u) {
            setSrc(u)
            setSharp(true)
          }
        })
        .catch(() => {})
    }, 250)
    return () => {
      live = false
      clearTimeout(t)
    }
  }, [view, index])

  if (failed) {
    return (
      <div className="notice bad pp-caption" role="alert">
        This print's pictures couldn't be loaded. {failed}
        <div style={{ marginTop: 8 }}>
          <button className="secondary" onClick={load}>
            Try again
          </button>
        </div>
      </div>
    )
  }
  if (!view) {
    return (
      <div className="muted pp-caption">
        <span className="spinner" /> Loading the pictures…
      </div>
    )
  }
  if (view.problem) {
    return (
      <div className="notice pp-caption">
        {view.problem.text}
        {view.problem.canRetry && (
          <div style={{ marginTop: 8 }}>
            <button className="secondary" onClick={load}>
              Try again
            </button>
          </div>
        )}
      </div>
    )
  }

  const last = view.entries.length - 1
  const entry = view.entries[index]
  const caption =
    index === last
      ? state === 'Finished'
        ? 'The finished plate'
        : isLiveOutcome(state)
          ? 'The plate right now'
          : state === 'Failed' || state === 'Cancelled'
            ? 'The last picture before it stopped'
            : 'The last picture the hub took'
      : 'Part way through'
  const firstProblem = view.marks.length > 0 ? view.marks[0] : null

  return (
    <div className="rewind">
      {view.note && <div className="notice pp-caption" style={{ marginBottom: 10 }}>{view.note}</div>}
      <div className="rewind-frame">
        {src ? <OpensFullSize src={src} alt={caption} style={{ opacity: sharp ? 1 : 0.85 }} /> : <span className="spinner" />}
      </div>
      <div className="row-between" style={{ marginTop: 8 }}>
        <span className="pp-caption-semi">{caption}</span>
        <span className="pp-caption muted">
          {[entry?.timeText, entry?.layer != null ? `layer ${entry.layer}` : null].filter(Boolean).join(' · ')}
        </span>
      </div>
      {last > 0 && (
        <>
          <div className="slider-wrap">
            <input
              type="range"
              min={0}
              max={last}
              step={1}
              value={index}
              aria-label="Rewind through the build"
              onChange={(e) => setIndex(Number(e.target.value))}
            />
            {/* Red ticks where the recorder flagged something, so the slider says where to look. */}
            <div className="ticks" aria-hidden="true">
              {view.marks.map((m) => (
                <span key={m} className="tick" style={{ left: `calc(8px + (100% - 16px) * ${m / last})` }} />
              ))}
            </div>
          </div>
          <div className="row-between pp-caption muted">
            <span>Start</span>
            {firstProblem !== null && (
              <button className="linklike danger" onClick={() => setIndex(firstProblem)}>
                First problem
              </button>
            )}
            <span>End</span>
          </div>
        </>
      )}
    </div>
  )
}

// ----------------------------------------------------------------------------- the detail

function Swatch({ hex }: { hex: string }) {
  return <span className="swatch" style={{ background: hex }} aria-hidden="true" />
}

function DetailLine({ row }: { row: DetailRow }) {
  switch (row.kind) {
    case 'fact':
      return (
        <div className="fact">
          <span className="pp-body muted">{row.label}</span>
          <span className="pp-body-medium selectable">{row.value}</span>
        </div>
      )
    case 'filament':
      return (
        <div className="fact">
          <span className="pp-body muted">{row.slot != null ? `Slot ${row.slot}` : 'Filament'}</span>
          <span className="pp-body-medium selectable filament">
            {row.colourHex && <Swatch hex={row.colourHex} />}
            {[row.colourWord, row.brand, row.material].filter(Boolean).join(' · ')}
            {row.spool && <span className="muted"> ({row.spool})</span>}
          </span>
        </div>
      )
    case 'event':
      return (
        <div className={`event ${toneClass(row.tone)}`}>
          <span className="pp-caption muted">{row.atText}</span>
          <span className="pp-body selectable">{row.text}</span>
        </div>
      )
    case 'note':
      return <p className="pp-body muted selectable" style={{ margin: 0 }}>{row.text}</p>
  }
}

/** "Open the model" and "Optimise for this printer" open THE model page; `printerId` opens it on that printer. */
export type OpenPage = (path: string, name: string, printerId?: string) => void

/** PRINT AGAIN IS THE SAME PRINTER, IN ONE CLICK; ANOTHER PRINTER IS A SECOND, QUIETER DOOR: a repeat
 * print is usually on the same machine, and swapping machines must stay easy to find without getting in the way.
 *
 * Print again: the printer it was printed on. When that printer still has the file, its start sheet (free: Start after the
 * plate check; busy: its queue). When it does not but the model is known, the model page on THAT printer, which prepares it
 * again. Never a choice of printer first.
 *
 * Print on a different printer: the hub's list (`print_elsewhere`), each printer with what it reports loaded and, when it
 * cannot take the model, why. "Optimise for this printer" opens the model page on it, which re-slices the model, checks the
 * colours against its heads and the 50° bed floor, and starts nothing until Print is pressed there. A file made for one
 * printer is never sent to another.
 */
function PrintAgain({ row, file, startedAt, onOpenPage }: { row: HistoryRow; file: string | null; startedAt: string | null; onOpenPage?: OpenPage }) {
  const [model, setModel] = useState<ModelChoice | null>(null)
  const [elsewhere, setElsewhere] = useState(false)
  // The hub keeps a print's files (and the model they were linked to) by the print's FILE name. The row's title is the
  // display name ("Borealis dragon SV08Max 0.2mm"), which matches nothing the hub keeps, so Print again never showed for
  // a print whose model is known (found by the Mac UX sweep). The title is only the fallback.
  const asked = file ?? row.title
  useEffect(() => {
    let live = true
    api
      .modelForPrint(row.printerId, asked)
      .then((m) => live && setModel(m.kind === 'one' ? m.model : null))
      .catch(() => live && setModel(null))
    return () => {
      live = false
    }
  }, [row.printerId, asked])
  const modelName = model ? model.name.replace(/\.(3mf|stl|step|stp|obj)$/i, '') : ''
  const prepareHere = model?.path && onOpenPage ? () => onOpenPage(model.path!, modelName, row.printerId) : null
  return (
    <div className="stack" style={{ gap: 10 }} data-testid="job-print-again-box">
      <div className="row" style={{ gap: 10, display: 'flex', alignItems: 'center', flexWrap: 'wrap' }}>
        <PrintAgainSame printerId={row.printerId} file={file} prepareHere={prepareHere} />
        {file && onOpenPage && (
          <button className="btn sec" onClick={() => setElsewhere((v) => !v)} aria-expanded={elsewhere} data-testid="job-print-elsewhere">
            Print on a different printer
          </button>
        )}
        {model?.path && onOpenPage && (
          <button className="btn sec" onClick={() => onOpenPage(model.path!, modelName)} data-testid="job-open-model">
            Open the model
          </button>
        )}
      </div>
      {!onOpenPage && model && <AddTo testId="job-addto" queueLabel="Add to queue" queue={{ libraryId: model.id }} list={{ libraryId: model.id }} />}
      {elsewhere && file && onOpenPage && (
        <PrintElsewhere printerId={row.printerId} file={file} startedAt={startedAt} onChoose={(m, pid) => onOpenPage(m.path, m.name, pid)} />
      )}
    </div>
  )
}

/** * PRINT AGAIN ON THE SAME PRINTER. The printer still has the file: its start sheet when it is free (the sheet checks the plate,
 * the colours and the bed, and starts only on Start), its queue when it is busy. It does not, and the model is known: the model
 * page on that printer (`prepareHere`). Neither: no button, and the different-printer door beside it still says why.
 * Real-maker check: last week's newt had no Print again at all, because the button was only drawn when a
 * Library model was known. Reads the printer's file list (a read); nothing is started until he says so on the sheet.
 */
function PrintAgainSame({ printerId, file, prepareHere }: { printerId: string; file: string | null; prepareHere: (() => void) | null }) {
  // 'start': the printer is free, so the start sheet. 'queue': it is busy, so its queue (it waits for the printer).
  const [can, setCan] = useState<{ path: string; how: 'start' | 'queue'; note: string | null } | null>(null)
  const [asked, setAsked] = useState(false)
  const [open, setOpen] = useState(false)
  useEffect(() => {
    let live = true
    setCan(null)
    setAsked(false)
    if (!file) {
      setAsked(true)
      return
    }
    api
      .printerFiles(printerId)
      .then((f) => {
        if (!live) return
        const row = f.rows.find((r) => r.path === file || r.name === file)
        setCan(!row ? null : f.canStart ? { path: row.path, how: 'start', note: null } : f.canQueue ? { path: row.path, how: 'queue', note: f.note } : null)
      })
      .catch(() => live && setCan(null))
      .finally(() => live && setAsked(true))
    return () => {
      live = false
    }
  }, [printerId, file])
  if (!asked) return null
  if (!can)
    return prepareHere ? (
      <button className="btn" onClick={prepareHere} data-testid="job-print-again">
        ▷ Print again
      </button>
    ) : null
  if (can.how === 'queue')
    return (
      <div data-testid="job-print-again-file">
        {can.note && <p className="pp-body muted">{can.note}</p>}
        <AddTo testId="job-print-again-queue" queueLabel="Print again" queue={{ printerFile: { printer: printerId, path: can.path } }} />
      </div>
    )
  return (
    <>
      <button className="btn" onClick={() => setOpen(true)} data-testid="job-print-again-file">
        ▷ Print again
      </button>
      {open && <StartScreen from={{ from: 'file', printerId, path: can.path }} onClose={() => setOpen(false)} />}
    </>
  )
}

/** "Print on a different printer": the hub's list, read when opened (so Print again is never slowed by it). */
function PrintElsewhere({ printerId, file, startedAt, onChoose }: {
  printerId: string
  file: string
  startedAt: string | null
  onChoose: (model: { path: string; name: string }, printerId: string) => void
}) {
  const [answer, setAnswer] = useState<PrintElsewhereAnswer | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let live = true
    setAnswer(null)
    setProblem(null)
    api
      .printElsewhere(printerId, file, startedAt)
      .then((a) => live && setAnswer(a))
      .catch((e) => live && setProblem(message(e)))
    return () => {
      live = false
    }
  }, [printerId, file, startedAt, attempt])
  return (
    <div className="card detail-card stack" style={{ gap: 8 }} data-testid="job-elsewhere">
      <div className="pp-headline">On a different printer</div>
      <div className="pp-caption muted">The model is prepared again for the printer you choose. Nothing starts until you press Print.</div>
      {!answer && !problem && (
        <div className="pp-caption muted" data-testid="job-elsewhere-loading">
          <span className="spinner" /> Asking your printers…
        </div>
      )}
      {problem && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="job-elsewhere-problem">
          {problem}{' '}
          <button className="btn sec sm" onClick={() => setAttempt((n) => n + 1)} data-testid="job-elsewhere-retry">
            Try again
          </button>
        </div>
      )}
      {answer && !answer.model && (
        <p className="pp-body muted selectable" style={{ margin: 0 }} data-testid="job-elsewhere-no-model">
          {answer.no_model}
        </p>
      )}
      {answer?.model &&
        answer.printers.map((p) => (
          <div key={p.id} className="row-between" style={{ gap: 12, alignItems: 'center' }} data-testid={`job-elsewhere-${p.id}`}>
            <div className="grow">
              <div className="pp-body-medium">{p.name}</div>
              <div className="pp-caption muted" style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                {p.colours.map((c, i) => (
                  <span key={i} aria-hidden="true" style={{ width: 12, height: 12, borderRadius: 6, display: 'inline-block', background: c.hex ?? 'transparent', border: '1px solid var(--border, #ccc)' }} />
                ))}
                {p.colours_text && <span data-testid={`job-elsewhere-colours-${p.id}`}>{p.colours_text}</span>}
              </div>
              {p.note && <div className="pp-caption muted">{p.note}</div>}
              {!p.can && p.why && (
                <div className="pp-caption muted" data-testid={`job-elsewhere-why-${p.id}`}>
                  {p.why}
                </div>
              )}
            </div>
            {p.can && (
              <button className="btn sm" onClick={() => answer.model && onChoose(answer.model, p.id)} data-testid={`job-elsewhere-optimise-${p.id}`}>
                Optimise for this printer
              </button>
            )}
          </div>
        ))}
      {answer?.model && answer.printers.length === 0 && <p className="pp-body muted">You have no other printers.</p>}
    </div>
  )
}

/** Everything the hub recorded about one print. Also opened under a file's print history (`FileDetail.tsx`). */
export function Detail({ row, onOpenPage }: { row: HistoryRow; onOpenPage?: OpenPage }) {
  const [detail, setDetail] = useState<JobDetail | null>(null)
  const [error, setError] = useState<string | null>(null)
  // Bumped after the usable count is saved: the screen reads the print again, so "Parts" is what the hub now holds.
  const [reread, setReread] = useState(0)

  useEffect(() => {
    let live = true
    if (reread === 0) setDetail(null)
    setError(null)
    const ask = () =>
      api
        .jobDetail(row.printerId, row.printId)
        .then((d) => {
          if (live) {
            setDetail(d)
            setError(null)
          }
        })
        .catch((e) => live && setError(message(e)))
    void ask()
    // A running print's "Running for" and its flags move; an ended one does not.
    const id = isLiveOutcome(row.outcome) ? setInterval(ask, REFRESH_MS) : undefined
    return () => {
      live = false
      if (id) clearInterval(id)
    }
  }, [row.printerId, row.printId, row.outcome, reread])

  if (error && !detail) {
    return (
      <div className="notice bad pp-body" role="alert">
        {error}
      </div>
    )
  }
  if (!detail) {
    return (
      <div className="muted pp-body">
        <span className="spinner" /> Reading what the hub recorded…
      </div>
    )
  }

  return (
    <div className="detail">
      <div className="detail-head">
        <Picture of={{ print: row.printId }} kind={detail.thumb.kind} large hint={{ kind: 'print', printerId: row.printerId, file: row.title }} />
        <div style={{ minWidth: 0 }}>
          <h2 className="pp-title selectable" style={{ margin: 0, overflowWrap: 'anywhere' }}>
            {detail.title}
          </h2>
          {detail.detail && <div className="pp-caption muted selectable">{detail.detail}</div>}
          <div className="pp-caption muted">{[detail.printerName, row.when].filter(Boolean).join(' · ')}</div>
        </div>
        <OutcomePill label={detail.headline} tone={detail.headlineTone} />
      </div>
      {error && <div className="notice bad pp-caption">{error}</div>}
      {!isLiveOutcome(row.outcome) && <PrintAgain row={row} file={detail.file ?? null} startedAt={detail.startedAt ?? null} onOpenPage={onOpenPage} />}
      {detail.file && <PrintLayersButton printerId={row.printerId} file={detail.file} startedAt={detail.startedAt} running={isLiveOutcome(row.outcome)} />}

      {/* A run that is going now: the same panel as the printer screen. It shows nothing at all unless the
          printer itself is printing or paused, so a stale "Printing now" row never offers a control. */}
      {isLiveOutcome(row.outcome) && <LiveControls printerId={row.printerId} />}

      {detail.hasPictures && (
        <section className="card detail-card">
          <Rewind printerId={row.printerId} printId={row.printId} state={row.outcome} />
        </section>
      )}

      {detail.sections.map((s) => (
        <Fragment key={s.id}>
          <section className="card detail-card">
            <h3 className="pp-headline" style={{ margin: '0 0 10px' }}>
              {s.title}
            </h3>
            <div className="lines">
              {s.rows.map((r, i) => (
                <DetailLine key={i} row={r} />
              ))}
            </div>
          </section>
          {/* Right under the story of what happened, where the question comes up (the phone's placement). */}
          {detail.ask && detail.ask.afterSection === s.id && <AskWhyCard entry={detail.ask} />}
        </Fragment>
      ))}

      {detail.usable && (
        <UsableCard printerId={row.printerId} printId={row.printId} start={detail.usable} onSaved={() => setReread((n) => n + 1)} />
      )}
      {detail.hasLedgerRecord && <SlicedWithCard key={`settings-${row.printId}-${reread}`} printerId={row.printerId} printId={row.printId} />}
      {detail.bed && <BedCard key={`bed-${row.printId}-${reread}`} printerId={row.printerId} printId={row.printId} hint={detail.bed} />}

      {!detail.hasLedgerRecord && (
        <p className="pp-caption muted">
          The hub kept no detailed record of this print, so this is what the recorder noted.
        </p>
      )}
    </div>
  )
}

// ------------------------------------------------------------------------------- the screen

/** The Jobs screen before the redesign: every print, newest first, with its detail. The tab is now
 *  `JobsBoard.tsx` (one group per printer, then History); this stays as the full history behind "Show all". */
export function JobsHistory({ onOpenPage }: { onOpenPage?: OpenPage } = {}) {
  const [history, setHistory] = useState<History | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [selected, setSelected] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    const tick = async () => {
      try {
        const next = await api.history()
        if (!live) return
        setHistory(next)
        setError(null)
      } catch (e) {
        // KEEP THE LAST GOOD ANSWER ON SCREEN, as the printers screen does: a hiccup must not
        // blank a list he is reading. The error goes above it.
        if (live) setError(message(e))
      }
    }
    void tick()
    const id = setInterval(tick, REFRESH_MS)
    return () => {
      live = false
      clearInterval(id)
    }
  }, [])

  if (history === null && error === null) {
    return (
      <div className="empty muted pp-body">
        <span className="spinner" /> <div style={{ marginTop: 10 }}>Asking your hub what it has recorded…</div>
      </div>
    )
  }

  const rows = history?.rows ?? []
  // The newest print is open until another is chosen: a Mac has the room for the detail beside the
  // list, and an empty right-hand half on first sight reads as a screen that has not loaded.
  const current = rows.find((r) => r.key === selected) ?? rows[0] ?? null
  const shown = current?.key ?? null

  return (
    <>
      <div className="page-head">
        <h1 className="pp-large-title" style={{ margin: 0 }}>
          Jobs
        </h1>
        {history && <span className="pp-caption muted">{history.countText}</span>}
      </div>

      {error && (
        <div className="notice bad pp-body" style={{ marginBottom: 16 }} role="alert">
          {error}
          {rows.length > 0 && (
            <div className="pp-caption muted" style={{ marginTop: 6 }}>
              The list below is the last one your hub sent.
            </div>
          )}
        </div>
      )}
      {history?.problem && (
        <div className="notice pp-body" style={{ marginBottom: 16 }}>
          {history.problem}
        </div>
      )}

      {history && rows.length === 0 && !error && (
        <div className="empty muted pp-body">
          No finished jobs yet.
          <div className="pp-caption" style={{ marginTop: 8 }}>
            The hub records every print. Finished ones will appear here.
          </div>
        </div>
      )}

      {rows.length > 0 && (
        <div className="jobs-split">
          <div className="file-rows jobs-list" role="listbox" aria-label="Prints">
            {rows.map((r) => (
              <ListRow key={r.key} row={r} selected={r.key === shown} onSelect={() => setSelected(r.key)} />
            ))}
          </div>
          <div className="jobs-detail">
            {current ? (
              <Detail key={current.key} row={current} onOpenPage={onOpenPage} />
            ) : (
              <div className="empty muted pp-body">Choose a print to see everything the hub recorded about it.</div>
            )}
          </div>
        </div>
      )}
    </>
  )
}

// THE JOBS TAB (redesign): one group per printer, then History. `JobsBoard.tsx`.
export { default } from './JobsBoard'
