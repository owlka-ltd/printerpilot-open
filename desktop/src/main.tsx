import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App'
import { applySavedLook } from './Settings'
import './theme.css'

// Light or dark and text size, as chosen in Settings, before the first paint.
applySavedLook()

ReactDOM.createRoot(document.getElementById('root') as HTMLElement).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
)
