// THE UX SWEEP'S PAGE: the real PrinterPilot app (the same `App` and `main.tsx` start-up), with Tauri's one door to the world,
// `window.__TAURI_INTERNALS__.invoke`, forwarded to the sweep bridge (`src-tauri/src/sweep_bridge.rs`). The bridge runs the
// REAL Rust command against the made-up workshop's real hub. So a click here reaches the hub and a fake printer exactly as
// it would from the app's own window. Nothing is answered in JavaScript except Tauri's own event plumbing (below).
//
// The bridge serves this page, so `fetch('/invoke/...')` is same-origin.
//
// Channels (the live camera): the bridge queues what the Rust side sends; `pollChannel` fetches it and hands it to the
// Tauri `Channel` callback, in order, until the camera is closed or the bridge says the channel is gone.
//
// Answered here, not by the bridge (and why): `plugin:event|listen` / `unlisten` keep the page's listeners, which fire
// only when the sweep calls `window.__sweep.emit(event)`: the only event the app listens for is `outside-wake` (tray,
// dropped file, printerpilot:// link), which Rust emits to the window and a browser cannot receive. A sweep first runs
// the shell's handler on the bridge (`POST /__sweep/outside`), then emits the wake-up. `convertFileSrc` returns the path
// unchanged.
import React from 'react'
import ReactDOM from 'react-dom/client'

type Pending = { cmd: string; started: number }
const w = window as any
const inflight = new Map<number, Pending>()
let seq = 0
let nextCallback = 1
// Every invoke, for the sweep driver: `window.__sweep.calls` (name, ms, ok) and `window.__sweep.inflight()`.
w.__sweep = {
  calls: [] as { cmd: string; ms: number; ok: boolean }[],
  inflight: () => inflight.size,
  // The invokes still waiting for the bridge, with how long each has waited (for a sweep's failure message).
  pending: () => [...inflight.values()].map((p) => `${p.cmd} ${Math.round(performance.now() - p.started)} ms`),
  errors: [] as string[],
}
const listeners = new Map<number, { event: string; handler: number }>()
// Fire `event` at every listener the app registered for it, as Tauri delivers an emitted event. Returns how many.
w.__sweep.emit = (event: string, payload: unknown = null) => {
  let n = 0
  for (const [id, l] of listeners) {
    if (l.event !== event) continue
    w[`_${l.handler}`]?.({ event, id, payload })
    n += 1
  }
  return n
}

const liveChannels = new Map<number, number>() // camera_live_open's answer -> channel id
const pollChannel = async (channelId: number, isOpen: () => boolean) => {
  while (isOpen()) {
    const got = await fetch(`/channel/${channelId}`).then((r) => r.json()).catch(() => ({ closed: true }))
    if (!Array.isArray(got)) return
    for (const m of got) w[`_${channelId}`]?.(m)
    await new Promise((r) => setTimeout(r, 200))
  }
}

w.__TAURI_INTERNALS__ = {
  metadata: { currentWindow: { label: 'main' }, currentWebview: { windowLabel: 'main', label: 'main' } },
  transformCallback(callback: (r: unknown) => void, once = false) {
    const id = nextCallback++
    w[`_${id}`] = (r: unknown) => {
      if (once) delete w[`_${id}`]
      callback?.(r)
    }
    return id
  },
  unregisterCallback(id: number) {
    delete w[`_${id}`]
  },
  convertFileSrc(path: string) {
    return path
  },
  async invoke(cmd: string, args: unknown = {}) {
    if (cmd === 'plugin:event|listen') {
      const id = nextCallback++
      const a = args as { event: string; handler: number }
      listeners.set(id, { event: a.event, handler: a.handler })
      return id
    }
    if (cmd === 'plugin:event|unlisten') {
      listeners.delete(Number((args as { eventId?: number })?.eventId))
      return null
    }
    const id = ++seq
    const started = performance.now()
    inflight.set(id, { cmd, started })
    try {
      const r = await fetch(`/invoke/${encodeURIComponent(cmd)}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(args ?? {}),
      })
      const answer = await r.json()
      w.__sweep.calls.push({ cmd, ms: Math.round(performance.now() - started), ok: !!answer.ok, at: Math.round(performance.now()) })
      if (!answer.ok) throw answer.error
      if (cmd === 'camera_live_open') {
        const channelId = Number(String((args as any)?.onEvent?.toJSON?.() ?? '').replace('__CHANNEL__:', ''))
        const live = answer.value as number
        liveChannels.set(live, channelId)
        void pollChannel(channelId, () => liveChannels.get(live) === channelId)
      }
      if (cmd === 'camera_live_close') liveChannels.delete((args as any)?.id)
      return answer.value
    } finally {
      inflight.delete(id)
    }
  },
}
w.__TAURI_EVENT_PLUGIN_INTERNALS__ = { unregisterListener: () => {} }
window.addEventListener('error', (e) => w.__sweep.errors.push(String(e.message)))
window.addEventListener('unhandledrejection', (e) => w.__sweep.errors.push(`unhandled: ${String((e as PromiseRejectionEvent).reason)}`))

// The same start-up as `src/main.tsx`, imported after the door above is in place.
const { default: App } = await import('../../src/App')
const { applySavedLook } = await import('../../src/Settings')
await import('../../src/theme.css')
applySavedLook()
ReactDOM.createRoot(document.getElementById('root') as HTMLElement).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
)
