// The Alerts screen: the phone's notification centre. Every printer's alerts in one list, newest first, with what to do
// about each; unread rows are marked and clear on reading; "Earlier" holds recoveries and notes that aged out; Clear
// deletes them on the hub. This file renders and nothing else: the words, the order, the unread count and what a
// recovery looks like are all decided in Rust (`alerts.rs`).

import { useCallback, useEffect, useRef, useState } from 'react'
import { NoticePicture } from './NoticePicture'
import { Picture } from './Picture'
import { RetryButton } from './Retry'
import { api, message, type AlertRowView, type AlertsScreen } from './api'

const POLL_MS = 5000

/** C6 / C16: the advice on a row tells him to open the printer, or to clear the error there. Each gets the button for it, on the row
 *  itself, so the sentence is never a dead end. A resolved row has nothing left to do. */
function RowActions({ r, onOpen, onCleared }: { r: AlertRowView; onOpen: (printerId: string) => void; onCleared: () => void }) {
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  if (r.recovered) return null
  const clear = async () => {
    setBusy(true)
    setProblem(null)
    try {
      await api.needsYouClear(r.printerId)
      onCleared()
    } catch (e) {
      setProblem(message(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="ctl-buttons" style={{ marginTop: 8 }} onClick={(ev) => ev.stopPropagation()} onKeyDown={(ev) => ev.stopPropagation()}>
      <button className="secondary" onClick={() => onOpen(r.printerId)} data-testid={`alert-open-${r.id}`}>
        Open printer
      </button>
      {r.category === 'errorCode' && (
        <button className="secondary" disabled={busy} onClick={() => void clear()} data-testid={`alert-clear-${r.id}`}>
          Clear this error
        </button>
      )}
      {problem && (
        <span className="pp-caption bad-text selectable" role="status">
          {problem}
        </span>
      )}
    </div>
  )
}

function Row({ r, onOpen, onCleared }: { r: AlertRowView; onOpen: (printerId: string) => void; onCleared: () => void }) {
  return (
    <div
      className={`card alert-row tone-${r.tone}${r.recovered ? ' recovered' : ''} openable`}
      role="button"
      tabIndex={0}
      data-testid={`alert-${r.id}`}
      aria-label={`${r.unread ? 'Unread. ' : ''}${r.title}. ${r.printerName}. ${r.text}${r.advice ? ' ' + r.advice : ''}`}
      onClick={() => onOpen(r.printerId)}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault()
          onOpen(r.printerId)
        }
      }}
    >
      <span className="alert-dot" aria-hidden="true" />
      <div className="alert-body">
        <div className="alert-top">
          <span className="pp-headline alert-title">{r.title}</span>
          {r.unread && <span className="unread-dot" aria-label="Unread" />}
          {r.whenText && (
            <span className="pp-caption muted alert-when" title={r.atText ?? ''}>
              {r.whenText}
            </span>
          )}
        </div>
        <div className="pp-body selectable">{r.text}</div>
        {r.pictureUrl && <NoticePicture address={r.pictureUrl} label={`${r.title}, ${r.printerName}`} />}
        <div className="alert-print">
          {r.jobName && r.jobPictureOf && <Picture of={{ printerJob: r.jobPictureOf }} kind="gcode" hint={{ kind: 'print', printerId: r.jobPictureOf, file: r.jobName }} />}
          <span className="pp-micro muted alert-printer">{r.printerName.toUpperCase()}</span>
          {r.jobName && (
            <span className="pp-micro muted alert-job" title={r.jobName}>
              {r.jobName}
            </span>
          )}
        </div>
        {r.advice && <div className="pp-caption muted">{r.advice}</div>}
        <RowActions r={r} onOpen={onOpen} onCleared={onCleared} />
      </div>
    </div>
  )
}

export default function Alerts({
  onOpenPrinter,
  onUnread,
}: {
  onOpenPrinter: (printerId: string) => void
  onUnread: (n: number) => void
}) {
  const [screen, setScreen] = useState<AlertsScreen | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [clearing, setClearing] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  // A poll already in flight when Clear was pressed would put the old list back.
  const generation = useRef(0)

  const refresh = useCallback(() => {
    const g = generation.current
    return api
      .alertsView()
      .then(async (s) => {
        if (g !== generation.current) return
        setScreen(s)
        setError(null)
        onUnread(s.unread)
        // READ ON ARRIVAL, and again whenever a new one lands while the list is open. Marks exactly what is on
        // screen, so an alert that arrives a second later is still unread.
        const fresh = s.rows.filter((r) => r.unread).map((r) => r.id)
        if (fresh.length > 0) {
          await api.alertsMarkRead(fresh)
          if (g !== generation.current) return
          const after = await api.alertsView()
          if (g !== generation.current) return
          setScreen(after)
          onUnread(after.unread)
        }
      })
      // KEEP THE LAST GOOD LIST ON SCREEN, as the other screens do.
      .catch((e) => g === generation.current && setError(message(e)))
  }, [onUnread])

  useEffect(() => {
    let live = true
    const tick = () => live && void refresh()
    tick()
    const t = setInterval(tick, POLL_MS)
    return () => {
      live = false
      clearInterval(t)
    }
  }, [refresh])

  const clear = () => {
    generation.current += 1
    setClearing(true)
    setNote(null)
    api
      .alertsClear('all')
      .then((o) => {
        setNote(o.failed.length > 0 ? o.sentence : null)
      })
      .catch((e) => setError(message(e)))
      .finally(() => {
        setClearing(false)
        void refresh()
      })
  }

  if (screen === null && error === null) {
    return (
      <div className="empty muted pp-body">
        <span className="spinner" /> <div style={{ marginTop: 10 }}>Asking your hub for the alerts…</div>
      </div>
    )
  }

  return (
    <>
      <div className="page-head">
        <h1 className="pp-large-title" style={{ margin: 0 }}>
          Alerts
        </h1>
        {/* Clear means everything on the screen, "Earlier" included: it is enabled by any row at all. */}
        <button onClick={clear} disabled={!screen?.canClear || clearing} data-testid="clear-alerts">
          {clearing ? 'Clearing…' : 'Clear'}
        </button>
      </div>

      {error && (
        <div className="notice bad pp-body" style={{ marginBottom: 16 }} role="alert">
          {error}
          {screen && <div className="pp-caption muted">The list below is the last one your hub sent.</div>}
          <RetryButton onRetry={() => void refresh()} testId="alerts-retry" />
        </div>
      )}
      {note && (
        <div className="notice bad pp-body" style={{ marginBottom: 16 }} role="status">
          {note}
        </div>
      )}

      {screen && screen.emptyTitle && (
        <div className="card detail-card" data-testid="alerts-empty">
          <div className="pp-headline">{screen.emptyTitle}</div>
          <div className="pp-body muted selectable" style={{ marginTop: 6 }}>
            {screen.emptyMessage}
          </div>
        </div>
      )}

      {screen && screen.rows.length > 0 && (
        <div className="stack">
          {screen.rows.map((r) => (
            <Row key={r.id} r={r} onOpen={onOpenPrinter} onCleared={() => void refresh()} />
          ))}
        </div>
      )}

      {screen && screen.earlier.length > 0 && (
        <section>
          <h2 className="group-heading">Earlier</h2>
          <div className="stack">
            {screen.earlier.map((r) => (
              <Row key={r.id} r={r} onOpen={onOpenPrinter} onCleared={() => void refresh()} />
            ))}
          </div>
        </section>
      )}
    </>
  )
}
