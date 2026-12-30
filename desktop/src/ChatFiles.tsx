// Pictures and files the assistant SHOWED in Chat (`show_file`), drawn as the iPhone draws them (ClaudeTabUI
// `ShownFiles.swift`): a picture inline, any other file a chip with its name and type. A click opens it in its own app
// (Preview for a picture or a PDF); right-click, or the "⋯" button, offers Open, Save As…, Share… and Show in Finder.
// Rust fetches the file through the conversation's own route and does the opening (`chat_file_*` in lib.rs).

import { useEffect, useState, type MouseEvent } from 'react'
import { api, message, type ShownFile } from './api'
import { IconFile } from './rdIcons'

const pictures = new Map<string, string>()

type Menu = { x: number; y: number }

function FileMenu({ file, at, onClose, onSaid }: { file: ShownFile; at: Menu; onClose: () => void; onSaid: (s: string | null, bad: boolean) => void }) {
  useEffect(() => {
    const away = () => onClose()
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('click', away)
    window.addEventListener('keydown', esc)
    return () => {
      window.removeEventListener('click', away)
      window.removeEventListener('keydown', esc)
    }
  }, [onClose])
  const run = (e: MouseEvent, what: () => Promise<string | null>) => {
    e.stopPropagation()
    onClose()
    what()
      .then((said) => onSaid(said, false))
      .catch((err) => onSaid(message(err), true))
  }
  return (
    <div
      role="menu"
      className="card chat-file-menu"
      data-testid="chat-file-menu"
      style={{ position: 'fixed', left: at.x, top: at.y, zIndex: 50, padding: 4, display: 'flex', flexDirection: 'column', minWidth: 160 }}
      onClick={(e) => e.stopPropagation()}
    >
      <button role="menuitem" className="btn ghost sm" onClick={(e) => run(e, () => api.chatFileOpen(file).then(() => null))}>
        Open
      </button>
      <button role="menuitem" className="btn ghost sm" onClick={(e) => run(e, () => api.chatFileSave(file).then((to) => (to ? `Saved to ${to}` : null)))}>
        Save As…
      </button>
      <button role="menuitem" className="btn ghost sm" onClick={(e) => run(e, () => api.chatFileShare(file, at.x, at.y).then(() => null))}>
        Share…
      </button>
      <button role="menuitem" className="btn ghost sm" onClick={(e) => run(e, () => api.chatFileReveal(file).then(() => null))}>
        Show in Finder
      </button>
    </div>
  )
}

function ShownTile({ file }: { file: ShownFile }) {
  const key = `${file.threadId}|${file.attachmentId}`
  const [src, setSrc] = useState<string | null>(pictures.get(key) ?? null)
  const [noPicture, setNoPicture] = useState(false)
  const [menu, setMenu] = useState<Menu | null>(null)
  const [said, setSaid] = useState<{ text: string; bad: boolean } | null>(null)
  const [opening, setOpening] = useState(false)

  useEffect(() => {
    if (!file.picture || pictures.has(key)) return
    let alive = true
    api
      .chatImage(file.threadId, file.attachmentId)
      .then((u) => {
        pictures.set(key, u)
        if (alive) setSrc(u)
      })
      .catch(() => alive && setNoPicture(true))
    return () => {
      alive = false
    }
  }, [key, file.picture, file.threadId, file.attachmentId])

  const open = () => {
    setSaid(null)
    setOpening(true)
    api
      .chatFileOpen(file)
      .catch((e) => setSaid({ text: message(e), bad: true }))
      .finally(() => setOpening(false))
  }
  const showMenu = (e: MouseEvent) => {
    e.preventDefault()
    e.stopPropagation()
    setMenu({ x: e.clientX, y: e.clientY })
  }
  const asPicture = file.picture && !noPicture

  return (
    <div className="chat-shown" data-testid="chat-shown" style={{ marginTop: 8 }}>
      <div className="row" style={{ alignItems: 'flex-start', gap: 6 }}>
        {asPicture ? (
          <button
            className="chat-shown-picture"
            onClick={open}
            onContextMenu={showMenu}
            title={`${file.name}: click to open, right-click to save or share`}
            data-testid="chat-shown-picture"
            style={{ padding: 0, border: 'none', background: 'none', cursor: 'zoom-in', maxWidth: '100%' }}
          >
            {src ? (
              <img src={src} alt={file.name} style={{ maxWidth: '100%', maxHeight: 420, borderRadius: 8, display: 'block' }} />
            ) : (
              <span className="pp-caption muted">
                <span className="spinner" /> Loading picture…
              </span>
            )}
          </button>
        ) : (
          <button
            className="btn sec chat-shown-file"
            onClick={open}
            onContextMenu={showMenu}
            title={`${file.name}: click to open, right-click to save or share`}
            data-testid="chat-shown-file"
            style={{ display: 'flex', alignItems: 'center', gap: 8, textAlign: 'left' }}
          >
            <IconFile />
            <span>
              <span className="selectable" style={{ display: 'block' }}>{file.name}</span>
              <span className="cap">{file.kindWords}</span>
            </span>
          </button>
        )}
        <button className="btn ghost sm" aria-label={`More for ${file.name}`} title="Open, save or share" onClick={showMenu} data-testid="chat-shown-more">
          ⋯
        </button>
      </div>
      {opening && (
        <div className="cap">
          <span className="spinner" /> Opening…
        </div>
      )}
      {said && (
        <div className={`cap selectable ${said.bad ? 'bad' : ''}`} role={said.bad ? 'alert' : 'status'} data-testid="chat-shown-said">
          {said.text}
        </div>
      )}
      {menu && <FileMenu file={file} at={menu} onClose={() => setMenu(null)} onSaid={(text, bad) => setSaid(text ? { text, bad } : null)} />}
    </div>
  )
}

export default function ShownFiles({ files }: { files: ShownFile[] }) {
  if (!files.length) return null
  return (
    <>
      {files.map((f) => (
        <ShownTile key={`${f.threadId}|${f.attachmentId}`} file={f} />
      ))}
    </>
  )
}
