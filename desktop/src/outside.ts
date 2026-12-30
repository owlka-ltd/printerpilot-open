import { useEffect, useRef } from 'react'
import { listen } from '@tauri-apps/api/event'
import { api, type OutsideAction } from './api'

/** Rust says `outside-wake` when something is waiting (`desktop_shell.rs` `WAKE_EVENT`). */
export const WAKE_EVENT = 'outside-wake'

/** Files dropped while Chat is open: App hands them to the Chat screen as this window event (detail: `StagedFiles`). */
export const CHAT_FILES_EVENT = 'pp-chat-files'

/**
 * Take whatever happened outside the window: once when the window is ready (a link that LAUNCHED the app arrived before
 * anything here was listening, so Rust kept it), and again at every wake-up. Rust has already decided each action; this
 * only hands it to the screen. Outside the app (a plain browser, a test with no event bridge) there is nothing to listen
 * to and the hook quietly does nothing.
 */
export function useOutsideActions(ready: boolean, apply: (a: OutsideAction) => void) {
  const latest = useRef(apply)
  latest.current = apply
  useEffect(() => {
    if (!ready) return
    let live = true
    const take = () =>
      api
        .outsideTake()
        .then((list) => {
          if (live && Array.isArray(list)) list.forEach((a) => latest.current(a))
        })
        .catch(() => {})
    take()
    let stop: (() => void) | null = null
    try {
      listen(WAKE_EVENT, take)
        .then((un) => {
          if (live) stop = un
          else un()
        })
        .catch(() => {})
    } catch {
      // No event bridge: nothing outside this window can reach it either.
    }
    return () => {
      live = false
      stop?.()
    }
  }, [ready])
}
