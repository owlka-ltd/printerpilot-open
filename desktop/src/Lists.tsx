// LISTS. His own named collections of models to print one day: "To print", "Christmas", "Gifts". It lives on the Models
// screen (the Library's home); there is no new tab.
//
// A LIST NEVER PRINTS. "Queue this" puts a row in one of his queues and starts nothing. Removing an item or deleting a
// list deletes no model and no file. Every sentence (an item's title and detail, a refusal such as "the default list
// cannot be deleted") is the hub's, shaped in Rust (`lists.rs`); this file draws. An older hub is told to update.

import { useCallback, useEffect, useState } from 'react'
import { AddTo } from './AddTo'
import { Picture } from './Picture'
import { api, message, type ListData, type ListItem, type ListsView } from './api'

function Tile({
  listId,
  item,
  others,
  first,
  last,
  busy,
  dragging,
  onDragStart,
  onDropOn,
  onNudge,
  onRemove,
  onMoveToList,
}: {
  listId: string
  item: ListItem
  others: ListData[]
  first: boolean
  last: boolean
  busy: boolean
  dragging: string | null
  onDragStart: (id: string) => void
  onDropOn: (target: string) => void
  onNudge: (item: string, up: boolean) => void
  onRemove: (item: string) => void
  onMoveToList: (item: string, to: string) => void
}) {
  return (
    <div
      className={`card list-tile${item.missing ? ' missing' : ''}`}
      data-testid={`list-item-${item.id}`}
      draggable={!busy}
      onDragStart={(e) => {
        e.dataTransfer?.setData('text/plain', item.id)
        onDragStart(item.id)
      }}
      onDragOver={(e) => {
        if (dragging && dragging !== item.id) e.preventDefault()
      }}
      onDrop={(e) => {
        e.preventDefault()
        onDropOn(item.id)
      }}
    >
      {item.pictureAddress ? (
        <Picture of={{ address: item.pictureAddress }} kind={item.kind === 'link' ? 'LINK' : 'MODEL'} large />
      ) : (
        <span className="thumb large kind">{item.kind === 'link' ? 'LINK' : 'MODEL'}</span>
      )}
      <div className="pp-body-medium selectable">{item.title}</div>
      <div className="pp-caption muted selectable">{item.detail}</div>
      <div className="queue-actions">
        <button className="secondary" aria-label={`Move ${item.title} earlier`} disabled={busy || first} onClick={() => onNudge(item.id, true)}>
          ←
        </button>
        <button className="secondary" aria-label={`Move ${item.title} later`} disabled={busy || last} onClick={() => onNudge(item.id, false)}>
          →
        </button>
        <button className="secondary" disabled={busy} onClick={() => onRemove(item.id)} data-testid={`list-remove-${item.id}`}>
          Remove
        </button>
      </div>
      {others.length > 0 && (
        <select
          aria-label={`Move ${item.title} to another list`}
          value=""
          disabled={busy}
          data-testid={`list-move-${item.id}`}
          onChange={(e) => e.target.value && onMoveToList(item.id, e.target.value)}
        >
          <option value="">Move to list…</option>
          {others.map((l) => (
            <option key={l.id} value={l.id}>
              {l.name}
            </option>
          ))}
        </select>
      )}
      {item.canQueue && (
        <AddTo
          testId={`list-queue-${item.id}`}
          queueLabel="Queue this"
          onQueue={(queueId) => api.listsQueueItem(listId, item.id, queueId)}
        />
      )}
      {item.kind === 'link' && item.url && (
        <button className="secondary" onClick={() => void api.openInBrowser(item.url!).catch(() => {})}>
          Open {item.site ?? 'page'}
        </button>
      )}
    </div>
  )
}

export default function Lists() {
  const [view, setView] = useState<ListsView | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState<string | null>(null)
  const [newName, setNewName] = useState('')
  const [renaming, setRenaming] = useState<string | null>(null)
  const [dragging, setDragging] = useState<string | null>(null)
  // "Delete list" asks first, as every other delete on the Mac does (Trash, a printer's files, presets). The list goes;
  // no model or file is deleted.
  const [deleting, setDeleting] = useState<string | null>(null)

  const load = useCallback(() => {
    api
      .listsView()
      .then((v) => {
        setView(v)
        setError(null)
      })
      .catch((e) => setError(message(e)))
  }, [])
  // Read once when the screen opens, and again after every change the customer makes. Never on a timer.
  useEffect(load, [load])

  const change = (run: () => Promise<ListsView>, then?: (v: ListsView) => void) => {
    setBusy(true)
    setActionError(null)
    run()
      .then((v) => {
        setView(v)
        setError(null)
        then?.(v)
      })
      .catch((e) => setActionError(message(e)))
      .finally(() => setBusy(false))
  }

  const lists = view?.lists ?? []
  const current = lists.find((l) => l.id === open) ?? lists[0] ?? null

  return (
    <section className="detail" data-testid="lists">
      <div className="row-between">
        <h2 className="group-heading" style={{ margin: 0 }}>
          Lists
        </h2>
        <span className="pp-caption muted">Models and links you mean to print one day. A list never prints.</span>
      </div>
      {error && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="lists-error">
          {error}
        </div>
      )}
      {actionError && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="lists-action-error">
          {actionError}
        </div>
      )}
      {view?.notice && (
        <div className="pp-caption selectable" role="status">
          {view.notice}
        </div>
      )}
      {!view && !error && <span className="muted pp-body">Asking your hub for your lists…</span>}
      {view && (
        <>
          <div className="queue-manage-row" role="tablist" aria-label="Your lists">
            {lists.map((l) => (
              <button key={l.id} role="tab" className="secondary" aria-selected={current?.id === l.id} aria-pressed={current?.id === l.id} onClick={() => setOpen(l.id)} data-testid={`list-tab-${l.id}`}>
                {l.name} <span className="pp-caption muted">{l.countText}</span>
              </button>
            ))}
            <form
              className="addto-new"
              onSubmit={(e) => {
                e.preventDefault()
                const n = newName.trim()
                if (!n) return
                change(() => api.listsCreate(n), (v) => v.created && setOpen(v.created))
                setNewName('')
              }}
            >
              <input aria-label="New list name" placeholder="New list…" value={newName} onChange={(e) => setNewName(e.target.value)} data-testid="lists-new-name" />
              <button className="secondary" type="submit" disabled={busy || !newName.trim()} data-testid="lists-new">
                Create list
              </button>
            </form>
          </div>

          {current && (
            <div className="stack" data-testid={`list-${current.id}`}>
              <div className="queue-manage-row">
                {renaming === null ? (
                  <>
                    <span className="pp-headline selectable">{current.name}</span>
                    <span className="pp-caption muted">{current.countText}</span>
                    <button className="secondary" disabled={busy} onClick={() => setRenaming(current.name)} data-testid="list-rename">
                      Rename
                    </button>
                    <button className="secondary" aria-label={`Move list ${current.name} earlier`} disabled={busy || lists[0]?.id === current.id} onClick={() => change(() => api.listsMove(current.id, true))}>
                      ↑
                    </button>
                    <button className="secondary" aria-label={`Move list ${current.name} later`} disabled={busy || lists[lists.length - 1]?.id === current.id} onClick={() => change(() => api.listsMove(current.id, false))}>
                      ↓
                    </button>
                    {/* The default list cannot be deleted: no button is offered. A hub that refuses anyway is quoted. */}
                    {!current.isDefault && (
                      <button className="secondary" disabled={busy || deleting === current.id} onClick={() => setDeleting(current.id)} data-testid="list-delete">
                        Delete list
                      </button>
                    )}
                  </>
                ) : (
                  <form
                    className="addto-new"
                    onSubmit={(e) => {
                      e.preventDefault()
                      if (renaming.trim()) change(() => api.listsRename(current.id, renaming.trim()))
                      setRenaming(null)
                    }}
                  >
                    <input aria-label="List name" value={renaming} onChange={(e) => setRenaming(e.target.value)} data-testid="list-rename-input" autoFocus />
                    <button className="secondary" type="submit" data-testid="list-rename-save">
                      Save
                    </button>
                    <button className="secondary" type="button" onClick={() => setRenaming(null)}>
                      Cancel
                    </button>
                  </form>
                )}
              </div>
              {deleting === current.id && (
                <div className="notice pp-body" role="alertdialog" aria-label={`Delete ${current.name}?`} data-testid="list-delete-question">
                  Delete the list {current.name}? Nothing on it is deleted: its models and files stay in your Library.
                  <div className="queue-manage-row" style={{ marginTop: 8 }}>
                    <button
                      className="primary"
                      disabled={busy}
                      data-testid="list-delete-yes"
                      onClick={() => {
                        setDeleting(null)
                        change(() => api.listsDelete(current.id), () => setOpen(null))
                      }}
                    >
                      Delete {current.name}
                    </button>
                    <button className="secondary" onClick={() => setDeleting(null)} data-testid="list-delete-no">
                      Keep it
                    </button>
                  </div>
                </div>
              )}
              {current.items.length === 0 ? (
                <div className="pp-body muted" data-testid="list-empty">
                  Nothing on this list yet. Use Add to list on a model in the Library, a finished print, or a search result.
                </div>
              ) : (
                <div className="list-grid" data-testid="list-grid">
                  {current.items.map((it, i) => (
                    <Tile
                      key={it.id}
                      listId={current.id}
                      item={it}
                      others={lists.filter((l) => l.id !== current.id)}
                      first={i === 0}
                      last={i === current.items.length - 1}
                      busy={busy}
                      dragging={dragging}
                      onDragStart={setDragging}
                      onDropOn={(target) => {
                        const from = dragging
                        setDragging(null)
                        if (from && from !== target) change(() => api.listsReorderItem(current.id, from, null, target))
                      }}
                      onNudge={(item, up) => change(() => api.listsReorderItem(current.id, item, up, null))}
                      onRemove={(item) => change(() => api.listsRemoveItem(current.id, item))}
                      onMoveToList={(item, to) => change(() => api.listsMoveItemToList(current.id, item, to))}
                    />
                  ))}
                </div>
              )}
            </div>
          )}
        </>
      )}
    </section>
  )
}
