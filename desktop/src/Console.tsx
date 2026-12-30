// The printer console: the phone's ConsoleView on the desktop. Reached from the printer screen, offered only for a
// printer whose driver declares `gcode_console` and that can be reached.
//
// This file renders and nothing else. Every word, what is offered, the request and how each hub answer reads are
// decided in Rust (`console.rs`); every safety rule is the hub's. Nothing is sent while typing: `send` below is the
// ONLY place a line leaves this screen, and it runs on a press (send, Enter, a quick button, or "Do it" on the hub's
// card). A Rust test holds that to one call site.

import { useCallback, useEffect, useRef, useState } from 'react'
import { api, cardTitle, message, type CommandCatalog, type ConsoleEntry, type ConsolePendingCard, type ConsoleView, type HubConsoleEntry } from './api'
import { loadHistory, pushHistory, recall, saveHistory, suggestions } from './panels'

const POLL_MS = 5000
/** The printer's own log, asked for again this often while the console is open. */
const LOG_POLL_MS = 2000

function clock(epochSeconds: number): string {
  return new Date(epochSeconds * 1000).toLocaleTimeString([], { hour12: false })
}
const MONO = 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace'

function ConsoleSession({ printerId }: { printerId: string }) {
  const [view, setView] = useState<ConsoleView | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [entries, setEntries] = useState<ConsoleEntry[]>([])
  const [text, setText] = useState('')
  const [pending, setPending] = useState<ConsolePendingCard | null>(null)
  const [busy, setBusy] = useState(false)
  // The printer's own log (null = this printer keeps none, so only what was sent from here is shown), the command
  // list for autocomplete, and the last 20 lines typed on this printer.
  const [hubLog, setHubLog] = useState<HubConsoleEntry[] | null>(null)
  const [catalog, setCatalog] = useState<CommandCatalog | null>(null)
  const [history, setHistory] = useState<string[]>(() => loadHistory(printerId))
  const [recalled, setRecalled] = useState(-1)
  // "Clear" hides the printer's log up to now as well (the phone's `clearedAt`); nothing is deleted on the printer.
  const [clearedAt, setClearedAt] = useState(0)
  const shownLog = hubLog === null ? null : hubLog.filter((e) => e.time > clearedAt)
  const mounted = useRef(true)
  const bottom = useRef<HTMLDivElement | null>(null)

  const reload = useCallback(async () => {
    try {
      const v = await api.printerConsole(printerId)
      if (!mounted.current) return
      setView(v)
      setLoadError(null)
    } catch (e) {
      if (mounted.current) setLoadError(message(e))
    }
  }, [printerId])

  useEffect(() => {
    mounted.current = true
    void reload()
    const t = setInterval(reload, POLL_MS)
    return () => {
      mounted.current = false
      clearInterval(t)
    }
  }, [reload])

  useEffect(() => {
    let live = true
    const tick = () =>
      api
        .panelGet<{ entries: HubConsoleEntry[] }>(printerId, 'console', { count: 200 })
        .then((r) => live && setHubLog(r.ok && r.body ? r.body.entries : null))
        // A missed poll keeps the last log on screen.
        .catch(() => {})
    void tick()
    const t = setInterval(tick, LOG_POLL_MS)
    return () => {
      live = false
      clearInterval(t)
    }
  }, [printerId])

  useEffect(() => {
    let live = true
    api
      .panelGet<CommandCatalog>(printerId, 'catalog')
      .then((r) => live && setCatalog(r.ok ? r.body : null))
      .catch(() => {})
    return () => {
      live = false
    }
  }, [printerId])

  useEffect(() => {
    bottom.current?.scrollIntoView?.({ block: 'end' })
  }, [entries.length, hubLog?.length])

  /** THE ONLY SEND. `expectState` is the state the line is about; `token` only from the hub's card. */
  const send = async (line: string, expectState: string, token: string | null) => {
    setBusy(true)
    try {
      const a = await api.consoleSend(printerId, expectState, line, token)
      if (!mounted.current || !a) return
      if (a.entry) setEntries((xs) => [...xs, a.entry as ConsoleEntry])
      setPending(a.card)
      if (a.reload) void reload()
    } catch (e) {
      if (mounted.current) setLoadError(message(e))
    } finally {
      if (mounted.current) setBusy(false)
    }
  }

  const submit = () => {
    if (!view) return
    const line = text
    setText('')
    setRecalled(-1)
    if (line.trim()) {
      const next = pushHistory(history, line)
      setHistory(next)
      saveHistory(printerId, next)
    }
    void send(line, view.expectState, null)
  }

  if (!view) {
    return loadError ? <div className="notice bad pp-body selectable" role="alert">{loadError}</div> : <span className="spinner" />
  }
  if (!view.offered) return <div className="pp-body muted">{view.note}</div>

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <div className="notice pp-caption">{view.safetyNote}</div>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <span className="pill">{view.stateLabel}</span>
        <button
          className="secondary"
          onClick={() => {
            setEntries([])
            setClearedAt(Date.now() / 1000)
          }}
        >
          Clear
        </button>
      </div>
      {loadError && <div className="notice bad pp-body selectable" role="alert">{loadError}</div>}

      <div style={{ maxHeight: 360, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 8 }}>
        {hubLog === null && entries.length === 0 && <div className="pp-body muted">{view.emptyNote}</div>}
        {hubLog !== null && hubLog.length === 0 && entries.length === 0 && <div className="pp-body muted">The printer has not logged anything yet.</div>}
        {shownLog !== null && shownLog.length > 0 && (
          <pre className="selectable" data-testid="printer-log" style={{ margin: 0, fontFamily: MONO, fontSize: 12, whiteSpace: 'pre-wrap' }}>
            {shownLog.map((e, i) => (
              <div key={i} style={{ fontWeight: e.type === 'command' ? 600 : undefined }}>
                <span className="muted">{clock(e.time)} </span>
                {e.type === 'command' ? `> ${e.message}` : e.message}
              </div>
            ))}
          </pre>
        )}
        {/* With the printer's log on screen, a line that went through is already in it. Only what did NOT go through is added here. */}
        {(hubLog === null ? entries : entries.filter((e) => e.isError)).map((entry, i) => (
          <div className="card" key={i} style={{ padding: 10 }}>
            <div style={{ display: 'flex', gap: 8, fontFamily: MONO }}>
              <span className="pp-micro muted">{entry.atText}</span>
              <strong style={{ fontSize: 13 }}>{`> ${entry.command}`}</strong>
              <span style={{ marginLeft: 'auto' }} className={entry.isError ? 'tone-bad' : 'tone-good'}>{entry.isError ? '✕' : '✓'}</span>
            </div>
            <pre
              className="selectable"
              style={{ margin: '4px 0 0', fontFamily: MONO, fontSize: 12, whiteSpace: 'pre-wrap', color: entry.isError ? 'var(--danger, #c0392b)' : undefined }}
            >
              {entry.response}
            </pre>
          </div>
        ))}
        <div ref={bottom} />
      </div>

      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
        {view.quick.map((q) => (
          <button
            key={q.label}
            className="secondary"
            disabled={busy}
            style={{ fontFamily: MONO, color: q.asksFirst ? 'var(--danger, #c0392b)' : undefined }}
            onClick={() => void send(q.line, view.expectState, null)}
          >
            {q.label}
          </button>
        ))}
      </div>

      <form
        style={{ display: 'flex', gap: 8 }}
        onSubmit={(e) => {
          e.preventDefault()
          submit()
        }}
      >
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return
            e.preventDefault()
            // Typing after a recall starts the walk again from the newest line.
            const from = recalled >= 0 && text === history[recalled] ? recalled : -1
            const r = recall(history, from, e.key === 'ArrowUp' ? 'up' : 'down')
            setRecalled(r.index)
            setText(r.text)
          }}
          placeholder={view.placeholder}
          autoCapitalize="characters"
          autoCorrect="off"
          spellCheck={false}
          style={{ flex: 1, fontFamily: MONO, fontSize: 15 }}
          aria-label={view.placeholder}
        />
        <button className="primary" type="submit" disabled={busy} aria-label="Send">
          Send
        </button>
      </form>

      {/* Chips only FILL the box. Nothing is sent until Send or Enter. */}
      {(() => {
        const chips = text.trim() === '' ? history : suggestions(text, catalog)
        if (chips.length === 0) return null
        return (
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }} data-testid="console-chips" aria-label={text.trim() === '' ? 'Recent commands' : 'Suggestions'}>
            {text.trim() === '' && <span className="pp-caption muted">Recent</span>}
            {chips.map((c) => (
              <button key={c} type="button" className="secondary" style={{ fontFamily: MONO, fontSize: 12 }} onClick={() => setText(text.trim() === '' ? c : `${c} `)}>
                {c}
              </button>
            ))}
          </div>
        )
      })()}

      {pending && (
        <div className="sheet-back" role="dialog" aria-modal="true" aria-label={cardTitle(pending.card)}>
          <div className="sheet">
            <div className="pp-caption-semi">Needs your OK</div>
            <div className="pp-title">{cardTitle(pending.card)}</div>
            {pending.card.whatHappens && <p className="pp-body selectable">{pending.card.whatHappens}</p>}
            {pending.card.whyRisky && (
              <p className="pp-body selectable">
                <strong>Why we are asking: </strong>
                {pending.card.whyRisky}
              </p>
            )}
            <p className="pp-caption muted">{pending.scopeNote}</p>
            <div className="ctl-buttons">
              <button
                className="primary"
                disabled={busy}
                onClick={() => {
                  const p = pending
                  setPending(null)
                  void send(p.line, p.expectState, p.token)
                }}
              >
                Do it
              </button>
              <button
                className="secondary"
                onClick={() => {
                  const p = pending
                  setPending(null)
                  void api.consoleDeclined(p.line).then((entry) => mounted.current && setEntries((xs) => [...xs, entry]))
                }}
              >
                Cancel
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

/** The console itself, with the phone's printer picker when more than one printer has one. */
function ConsolePanel({ initialId, onClose }: { initialId: string; onClose: () => void }) {
  const [id, setId] = useState(initialId)
  const [choices, setChoices] = useState<{ id: string; label: string }[]>([])
  const [title, setTitle] = useState('Console')
  useEffect(() => {
    api
      .printerConsole(id)
      .then((v) => {
        setChoices(v.choices)
        setTitle(v.title)
      })
      .catch(() => {})
  }, [id])
  return (
    <div className="card detail-card">
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <div className="pp-headline">{title}</div>
        <button className="secondary" onClick={onClose}>Close</button>
      </div>
      {choices.length > 1 && (
        <div style={{ display: 'flex', gap: 6, margin: '8px 0' }}>
          {choices.map((c) => (
            <button key={c.id} className={c.id === id ? 'primary' : 'secondary'} onClick={() => setId(c.id)}>
              {c.label}
            </button>
          ))}
        </div>
      )}
      {/* A new printer is a new session, with its own history: the phone's `.id(printerId)`. */}
      <ConsoleSession key={id} printerId={id} />
    </div>
  )
}

/** The row on the printer screen. Drawn only when the hub says this printer has a console it can reach. */
export default function ConsoleRow({ printerId, openSignal = 0 }: { printerId: string; openSignal?: number }) {
  const [row, setRow] = useState<ConsoleView | null>(null)
  const [open, setOpen] = useState(false)
  useEffect(() => {
    let live = true
    setOpen(false)
    api
      .printerConsole(printerId)
      .then((v) => live && setRow(v))
      .catch(() => live && setRow(null))
    return () => {
      live = false
    }
  }, [printerId])
  // The Macros card's "Console" link opens this panel.
  useEffect(() => {
    if (openSignal > 0) setOpen(true)
  }, [openSignal])
  if (open) return <ConsolePanel initialId={printerId} onClose={() => setOpen(false)} />
  if (!row) return null
  // The printer page's More > Console opens this on its own: a printer without a console says why (in Rust's words),
  // never an empty panel.
  if (!row.offered) return <div className="pp-body muted selectable" data-testid="console-not-offered">{row.note}</div>
  return (
    <div className="card detail-card">
      <button className="secondary" onClick={() => setOpen(true)} aria-label="Open the console">
        <div className="pp-headline">Console</div>
        <div className="pp-caption muted">{row.rowSubtitle}</div>
      </button>
    </div>
  )
}
