// "Add to queue" and "Add to list", from anywhere a model, a printer's file or a site link is shown (Library, Make's
// finished slice, Jobs, printer Files, search results). His own named queues and lists.
//
// WHAT THIS DOES: puts a row in one of his queues, or an item on one of his lists. WHAT IT NEVER DOES: start a print.
// A queue row is a line in the hub's list ("what to print next"); only the Ready card on the Queue tab has a Start,
// and only a press there starts anything. The queues and lists offered, and every sentence about them, come from the
// hub through Rust; a refusal (an older hub, a queue that cannot print this file) is the hub's own words.

import { useEffect, useState } from 'react'
import { api, message, type ListsView, type QueueAdded, type QueueChoice, type QueueSource, type ListSource } from './api'

type Open = null | 'queue' | 'list'

export function AddTo({
  queue,
  list,
  onQueue,
  queueLabel = 'Add to queue',
  testId = 'addto',
  initialOpen,
}: {
  /** What "Add to queue" sends (minus the queue, which he picks). Absent = no queue button. */
  queue?: QueueSource | null
  /** What "Add to list" sends. Absent = no list button. */
  list?: ListSource | null
  /** Instead of `queue`: what picking a queue does (a list item's "Queue this", which the hub looks up by id). */
  onQueue?: (queueId: string) => Promise<QueueAdded>
  queueLabel?: string
  testId?: string
  /** Open that menu straight away: the caller's own button already said which (a site model's "Add to list", once it is in
   *  the Library). */
  initialOpen?: 'queue' | 'list'
}) {
  const [open, setOpen] = useState<Open>(null)
  const [queues, setQueues] = useState<QueueChoice[] | null>(null)
  const [lists, setLists] = useState<ListsView | null>(null)
  const [newName, setNewName] = useState('')
  const [busy, setBusy] = useState(false)
  const [said, setSaid] = useState<string | null>(null)
  const [problem, setProblem] = useState<string | null>(null)

  const reset = () => {
    setSaid(null)
    setProblem(null)
  }

  const openQueue = () => {
    reset()
    if (open === 'queue') return setOpen(null)
    setOpen('queue')
    setQueues(null)
    api.queueChoices().then(setQueues).catch((e) => setProblem(message(e)))
  }
  const openList = () => {
    reset()
    if (open === 'list') return setOpen(null)
    setOpen('list')
    setLists(null)
    api.listsView().then(setLists).catch((e) => setProblem(message(e)))
  }

  useEffect(() => {
    if (initialOpen === 'queue') openQueue()
    else if (initialOpen === 'list') openList()
    // Once, on mount: a later press of either button is his own.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const run = (p: Promise<string | null>) => {
    setBusy(true)
    reset()
    p.then((t) => {
      setSaid(t)
      setOpen(null)
    })
      .catch((e) => setProblem(message(e)))
      .finally(() => setBusy(false))
  }

  // A file that already sits on a printer prints only there: offer only the queues that feed that printer, rather than
  // every queue and then a refusal for most of them. (A hub that does not say what a queue feeds: all are offered.)
  const onPrinter = queue?.printerFile?.printer ?? null
  const shownQueues = onPrinter && queues
    ? queues.filter((q) => q.feedsAll || q.feeds === undefined || q.feeds.includes(onPrinter))
    : queues
  const addToQueue = (q: QueueChoice) => run((onQueue ? onQueue(q.id) : api.queueAddItem({ ...queue!, queue: q.id })).then((a) => a.text))
  const addToList = (id: string) => run(api.listsAddItem(id, list!).then((v) => v.notice))
  const addToNewList = () => {
    const name = newName.trim()
    if (!name) return
    run(
      api.listsCreate(name).then((v) => {
        if (!v.created) return v.notice
        setNewName('')
        return api.listsAddItem(v.created, list!).then((x) => x.notice)
      }),
    )
  }

  return (
    <div className="addto" data-testid={testId}>
      <div className="addto-buttons">
        {(queue || onQueue) && (
          <button className="secondary" aria-expanded={open === 'queue'} disabled={busy} onClick={openQueue} data-testid={`${testId}-queue`}>
            {queueLabel}
          </button>
        )}
        {list && (
          <button className="secondary" aria-expanded={open === 'list'} disabled={busy} onClick={openList} data-testid={`${testId}-list`}>
            Add to list
          </button>
        )}
      </div>
      {open === 'queue' && (
        <div className="addto-pop card" role="menu" data-testid={`${testId}-queue-menu`}>
          {!queues && !problem && <span className="pp-caption muted">Asking your hub for your queues…</span>}
          {shownQueues?.map((q) => (
            <button key={q.id} className="choice" role="menuitem" disabled={busy} onClick={() => addToQueue(q)} data-testid={`${testId}-queue-${q.id}`}>
              <span>
                <span className="pp-body-medium">{q.name}</span>
                {q.feedsText && (
                  <>
                    <br />
                    <span className="pp-caption muted">{q.feedsText}</span>
                  </>
                )}
              </span>
            </button>
          ))}
        </div>
      )}
      {open === 'list' && (
        <div className="addto-pop card" role="menu" data-testid={`${testId}-list-menu`}>
          {!lists && !problem && <span className="pp-caption muted">Asking your hub for your lists…</span>}
          {lists?.lists.map((l) => (
            <button key={l.id} className="choice" role="menuitem" disabled={busy} onClick={() => addToList(l.id)} data-testid={`${testId}-list-${l.id}`}>
              <span>
                <span className="pp-body-medium">{l.name}</span>
                <br />
                <span className="pp-caption muted">{l.countText}</span>
              </span>
            </button>
          ))}
          {lists && (
            <form
              className="addto-new"
              onSubmit={(e) => {
                e.preventDefault()
                addToNewList()
              }}
            >
              <input aria-label="New list name" placeholder="New list…" value={newName} onChange={(e) => setNewName(e.target.value)} data-testid={`${testId}-new-name`} />
              <button className="secondary" type="submit" disabled={busy || !newName.trim()} data-testid={`${testId}-new`}>
                Create and add
              </button>
            </form>
          )}
        </div>
      )}
      {said && (
        <div className="pp-caption selectable" role="status" data-testid={`${testId}-said`}>
          {said}
        </div>
      )}
      {problem && (
        <div className="pp-caption queue-problem selectable" role="alert" data-testid={`${testId}-problem`}>
          {problem}
        </div>
      )}
    </div>
  )
}
