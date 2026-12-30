// "Ask about this printer / this file" from any screen (the phone's `AskAbout.post`). App provides the function: it puts
// the subject on Chat's chip (Rust `chat_ask_about`, a NEW conversation) and switches to the Chat tab.
import { createContext } from 'react'
import type { AskSubject } from './api'

export const AskAbout = createContext<((s: AskSubject) => void) | null>(null)
