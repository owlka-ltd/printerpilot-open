// THE FILE BROWSER FOR THE HUB'S MAC. The phone's `MacFileBrowser`, as ONE reusable component: the Queue's "Add a file" uses it, and
// the Prepare flow will too, so nothing here is queue-shaped. What to do with the chosen file is the CALLER'S step: it is passed in as
// `onChoose` and called with the file once the customer has answered "Where should it live?" (or the hub said there was nothing to ask).
//
// It browses the HUB's computer. Every path in it came from the hub, every read is a hub route (through Rust), and nothing in this
// file reads this computer's disk, which may be a Windows PC. So it says "your Mac" and never "this Mac".
//
// This file renders and nothing else. The section titles, the order, which rows are dimmed, the breadcrumb, the sort, the search
// and every sentence of the "Where should it live?" question are decided in Rust (`mac_browser.rs`). Looking is reading: places and
// folders are GETs. Nothing is moved or copied until the customer picks one of the three answers.
import { useCallback, useEffect, useRef, useState } from 'react'
import { Picture } from './Picture'
import { api, message, type MacArranged, type MacFolderView, type MacPlace, type MacPlacesView, type MacQuestion, type MacRow } from './api'

/** The file the customer chose, at the place the hub says to work on it. */
export interface ChosenFile {
  path: string
  name: string
  kind: string | null
}

/** A folder can hold thousands of files; only this many ask the hub for a picture at once. The rest show their kind. */
const PICTURE_ROWS = 60

function Question({
  q,
  onDone,
  onCancel,
}: {
  q: MacQuestion
  onDone: (path: string, name: string) => void
  onCancel: () => void
}) {
  const [working, setWorking] = useState<string | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [done, setDone] = useState<{ path: string; name: string; notes: string[] } | null>(null)

  const answer = (choice: string) => {
    setWorking(choice)
    setProblem(null)
    api
      .macAnswer(q.path, q.name, choice)
      .then((a) => {
        if (a.kind === 'failed') {
          setProblem(a.message)
          return
        }
        // A name clash means the file has a different name than the customer expects: said before moving on, never swallowed.
        if (a.notes.length === 0) onDone(a.path, a.name)
        else setDone({ path: a.path, name: a.name, notes: a.notes })
      })
      .catch((e) => setProblem(message(e)))
      .finally(() => setWorking(null))
  }

  return (
    <div className="card detail-card macbrowser-question" data-testid="mac-question">
      <div className="pp-headline selectable" data-testid="mac-question-name">
        {q.name}
      </div>
      <div className="pp-caption-semi">{q.title}</div>
      {done ? (
        <>
          {done.notes.map((n, i) => (
            <div key={i} className="pp-body selectable" data-testid="mac-question-note">
              {n}
            </div>
          ))}
          <div>
            <button className="primary" data-testid="mac-question-continue" onClick={() => onDone(done.path, done.name)}>
              Continue
            </button>
          </div>
        </>
      ) : (
        <>
          <div className="pp-body">{q.intro}</div>
          {q.note && <div className="pp-caption-semi muted selectable">{q.note}</div>}
          <div className="stack">
            {q.options.map((o) => (
              <button key={o.choice} className="card macbrowser-option" disabled={working !== null} data-testid={`mac-choice-${o.choice}`} onClick={() => answer(o.choice)}>
                <span className="pp-body-medium">{o.title}</span>
                {working === o.choice && <span className="spinner" />}
                <span className="pp-caption selectable">{o.consequence}</span>
              </button>
            ))}
          </div>
          {problem && (
            <div className="notice bad pp-body selectable" role="alert" data-testid="mac-question-problem">
              {problem}
            </div>
          )}
          <div className="pp-caption muted">{q.footer}</div>
          <div>
            <button className="secondary" disabled={working !== null} data-testid="mac-question-not-now" onClick={onCancel}>
              {q.notNow}
            </button>
          </div>
        </>
      )}
    </div>
  )
}

export function MacBrowser({
  title = 'Choose a file',
  accepts = [],
  onChoose,
  onClose,
  closeLabel = 'Close',
}: {
  /** The heading at the list of places. */
  title?: string
  /** The kinds of file the caller can use (`gcode`, `3mf`, `stl`). Empty = any model. Other files stay in the list, dimmed. */
  accepts?: string[]
  /** What to do with the chosen file. Called once, after "Where should it live?" is settled. */
  onChoose: (file: ChosenFile) => void
  onClose: () => void
  closeLabel?: string
}) {
  const [places, setPlaces] = useState<MacPlacesView | null>(null)
  const [unavailable, setUnavailable] = useState<string | null>(null)
  const [folder, setFolder] = useState<MacFolderView | null>(null)
  const [shown, setShown] = useState<MacArranged | null>(null)
  const [sort, setSort] = useState('name')
  const [query, setQuery] = useState('')
  const [loading, setLoading] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [question, setQuestion] = useState<MacQuestion | null>(null)
  const [choosing, setChoosing] = useState<string | null>(null)
  // A slow listing must not land on top of a newer one.
  const opened = useRef(0)

  const loadPlaces = useCallback(() => {
    setUnavailable(null)
    api
      .macPlaces()
      .then(setPlaces)
      .catch((e) => setUnavailable(message(e)))
  }, [])
  useEffect(() => loadPlaces(), [loadPlaces])

  const open = (path: string) => {
    if (!places) return
    const mine = ++opened.current
    setLoading(true)
    api
      .macFolder(path, places.places, accepts)
      .then((f) => {
        if (mine !== opened.current) return
        setFolder(f)
        setShown({ rows: f.rows, empty: f.empty })
        setQuery('')
        setProblem(null)
      })
      // The previous folder stays on screen under the hub's reason.
      .catch((e) => mine === opened.current && setProblem(message(e)))
      .finally(() => mine === opened.current && setLoading(false))
  }

  // The order and the search are Rust's too: the rows go there and come back arranged. The hub is not asked again.
  useEffect(() => {
    if (!folder) return
    let live = true
    api
      .macArrange(folder.rows, sort, query)
      .then((a) => live && setShown(a))
      .catch(() => {})
    return () => {
      live = false
    }
  }, [folder, sort, query])

  const home = () => {
    opened.current += 1
    setFolder(null)
    setShown(null)
    setProblem(null)
    setQuery('')
  }

  const choose = (row: MacRow) => {
    setChoosing(row.path)
    setProblem(null)
    api
      .macResolve(row.path, row.name)
      .then((r) => {
        if (r.kind === 'use') onChoose({ path: r.path, name: r.name, kind: row.kind })
        else if (r.kind === 'ask') setQuestion(r.question)
        else setProblem(r.message)
      })
      .catch((e) => setProblem(message(e)))
      .finally(() => setChoosing(null))
  }

  if (question) {
    return (
      <div data-testid="mac-browser">
        <Question
          q={question}
          onDone={(path, name) => {
            const kind = folder?.rows.find((r) => r.path === question.path)?.kind ?? null
            setQuestion(null)
            onChoose({ path, name, kind })
          }}
          onCancel={() => setQuestion(null)}
        />
      </div>
    )
  }

  return (
    <div className="macbrowser" data-testid="mac-browser">
      <div className="row-between">
        <h2 className="group-heading" style={{ margin: 0 }}>
          {folder ? folder.name : title}
        </h2>
        <span style={{ display: 'flex', gap: 8 }}>
          {folder && (
            <button className="secondary" data-testid="mac-back" onClick={() => (folder.up ? open(folder.up) : home())}>
              ‹ Back
            </button>
          )}
          <button className="secondary" data-testid="mac-close" onClick={onClose}>
            {closeLabel}
          </button>
        </span>
      </div>

      {problem && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="mac-problem">
          {problem}
        </div>
      )}

      {!folder && unavailable && (
        <div className="notice bad" role="alert" data-testid="mac-unavailable">
          <div className="pp-headline">Your Mac's files aren't available</div>
          <div className="pp-body selectable" style={{ marginTop: 6 }}>
            {unavailable}
          </div>
          <div style={{ marginTop: 10 }}>
            <button className="primary" onClick={loadPlaces}>
              Try again
            </button>
          </div>
        </div>
      )}
      {!folder && !unavailable && !places && (
        <div className="empty muted pp-body">
          <span className="spinner" /> Asking your hub for the places on your Mac…
        </div>
      )}

      {!folder &&
        places?.sections.map((s) => (
          <section key={s.title} data-testid={`mac-section-${s.title}`}>
            <div className="pp-caption-semi muted">{s.title}</div>
            <div className="stack">
              {s.places.map((p: MacPlace) => (
                <button key={p.id} className="card macbrowser-place" data-testid={`mac-place-${p.id}`} onClick={() => open(p.path)}>
                  <span className="pp-body-medium">{p.name}</span>
                  <span aria-hidden="true">›</span>
                </button>
              ))}
            </div>
            {s.note && <div className="pp-caption muted selectable">{s.note}</div>}
          </section>
        ))}

      {folder && (
        <div className="stack" data-testid="mac-folder">
          <nav className="macbrowser-crumbs" aria-label="Where you are" data-testid="mac-crumbs">
            <button className="link" data-testid="mac-crumb-places" onClick={home}>
              Places
            </button>
            {folder.crumbs.map((c) => (
              <span key={c.path}>
                <span aria-hidden="true"> › </span>
                <button className="link" disabled={c.path === folder.path} onClick={() => open(c.path)}>
                  {c.name}
                </button>
              </span>
            ))}
          </nav>
          <div className="macbrowser-tools">
            <input type="search" aria-label={places?.searchPrompt ?? 'Search this folder'} placeholder={places?.searchPrompt} value={query} onChange={(e) => setQuery(e.target.value)} data-testid="mac-search" />
            <select aria-label="Sort by" value={sort} onChange={(e) => setSort(e.target.value)} data-testid="mac-sort">
              {folder.sorts.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.label}
                </option>
              ))}
            </select>
          </div>
          {loading && <span className="spinner" />}
          {shown?.empty && (
            <div className="pp-caption muted" data-testid="mac-empty">
              {shown.empty}
            </div>
          )}
          {(shown?.rows ?? []).map((r, i) => (
            <button
              key={r.path}
              className="file-row"
              style={r.dimmed ? { opacity: 0.4 } : undefined}
              disabled={!r.tappable || choosing !== null}
              data-testid={`mac-row-${r.name}`}
              data-dimmed={r.dimmed ? 'true' : 'false'}
              onClick={() => (r.isDir ? open(r.path) : choose(r))}
            >
              {r.wantsPicture && i < PICTURE_ROWS ? (
                <Picture of={{ path: r.path }} kind={r.kind} hint={null} />
              ) : (
                <span className="thumb kind" aria-hidden="true">
                  {r.isDir ? 'folder' : (r.kind ?? 'file')}
                </span>
              )}
              <span style={{ minWidth: 0 }}>
                <span className="pp-body-medium file-name" title={r.name}>
                  {r.name}
                </span>
                {r.detail && (
                  <>
                    <br />
                    <span className="pp-caption muted">{r.detail}</span>
                  </>
                )}
              </span>
              <span className="pp-caption muted" aria-hidden="true">
                {r.tappable ? '›' : ''}
              </span>
            </button>
          ))}
          {folder.truncated && <div className="pp-caption muted">{folder.truncated}</div>}
        </div>
      )}
    </div>
  )
}
