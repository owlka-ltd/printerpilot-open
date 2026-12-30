// The redesign's line icons, the same paths the approved mockups were drawn with (design/printerpilot/src).
import type { CSSProperties, ReactNode } from 'react'

const PATHS: Record<string, ReactNode> = {
  printers: (
    <>
      <rect x="3" y="3" width="7.5" height="9" rx="2" />
      <rect x="13.5" y="3" width="7.5" height="5.5" rx="2" />
      <rect x="3" y="15" width="7.5" height="6" rx="2" />
      <rect x="13.5" y="11" width="7.5" height="10" rx="2" />
    </>
  ),
  make: (
    <>
      <path d="M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3z" />
      <path d="M4 7.5l8 4.5 8-4.5M12 12v9" />
    </>
  ),
  jobs: (
    <>
      <path d="M4 6h16M4 12h16M4 18h9" />
      <circle cx="19" cy="18" r="1.6" />
    </>
  ),
  chat: <path d="M4 6a3 3 0 013-3h10a3 3 0 013 3v8a3 3 0 01-3 3H10l-4 4v-4H7a3 3 0 01-3-3V6z" />,
  settings: (
    <>
      <circle cx="12" cy="12" r="3" />
      <path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M5.3 18.7l2.1-2.1M16.6 7.4l2.1-2.1" />
    </>
  ),
  plus: <path d="M12 5v14M5 12h14" />,
  bell: <path d="M6 16V11a6 6 0 0112 0v5l2 2H4l2-2zM10 21h4" />,
  warn: (
    <>
      <path d="M12 4l9 16H3L12 4zM12 10v4" />
      <circle cx="12" cy="17" r=".6" />
    </>
  ),
  load: (
    <>
      <circle cx="12" cy="12" r="9" />
      <circle cx="12" cy="12" r="3" />
    </>
  ),
  resume: <path d="M8 5l11 7-11 7V5z" />,
  stop: <rect x="6" y="6" width="12" height="12" rx="2" />,
  pause: <path d="M8 5v14M16 5v14" />,
  light: (
    <>
      <path d="M9 18h6M10 21h4" />
      <path d="M12 3a6 6 0 00-3.5 10.9c.6.5 1 1.2 1 2.1h5c0-.9.4-1.6 1-2.1A6 6 0 0012 3z" />
    </>
  ),
  chevron: <path d="M9 6l6 6-6 6" />,
  check: <path d="M5 12l5 5 9-11" />,
  cross: <path d="M6 6l12 12M18 6L6 18" />,
  nozzle: (
    <>
      <path d="M10 14.5V5a2 2 0 014 0v9.5a4 4 0 11-4 0z" />
      <path d="M12 9v7" />
    </>
  ),
  fan: (
    <>
      <circle cx="12" cy="12" r="1.6" />
      <path d="M12 10.4C12 6 14 3.5 16.5 4.5S17 9 13.4 11M13.6 12C18 12 20.5 14 19.5 16.5S15 17 13 13.4M12 13.6C12 18 10 20.5 7.5 19.5S7 15 10.6 13M10.4 12C6 12 3.5 10 4.5 7.5S9 7 11 10.6" />
    </>
  ),
  lock: (
    <>
      <rect x="5" y="11" width="14" height="10" rx="2" />
      <path d="M8 11V8a4 4 0 018 0v3" />
    </>
  ),
  file: (
    <>
      <path d="M6 3h8l4 4v14H6z" />
      <path d="M14 3v4h4" />
    </>
  ),
  grid: (
    <>
      <path d="M3 9h18M3 15h18M9 3v18M15 3v18" />
      <rect x="3" y="3" width="18" height="18" rx="2" />
    </>
  ),
  ruler: (
    <>
      <path d="M3 17L17 3l4 4L7 21z" />
      <path d="M7 13l2 2M10 10l2 2M13 7l2 2" />
    </>
  ),
  bolt: <path d="M13 3L4 14h7l-1 7 9-11h-7l1-7z" />,
  eye: (
    <>
      <path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z" />
      <circle cx="12" cy="12" r="3" />
    </>
  ),
  console: (
    <>
      <path d="M3 5h18v14H3z" />
      <path d="M7 10l3 2-3 2M13 14h4" />
    </>
  ),
  chart: <path d="M4 20V4M4 20h16M8 16l3-5 3 3 5-8" />,
  pencil: <path d="M4 20h4L20 8l-4-4L4 16v4z" />,
  trash: <path d="M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13" />,
  camera: (
    <>
      <path d="M4 8h3l2-3h6l2 3h3v11H4z" />
      <circle cx="12" cy="13" r="3.5" />
    </>
  ),
  info: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 11v6M12 7.5v.5" />
    </>
  ),
}

export type IconName = keyof typeof PATHS

export function Icon({ name, size = 20, style, strokeWidth }: { name: IconName; size?: number; style?: CSSProperties; strokeWidth?: number }) {
  return (
    <svg className="rd-ic" viewBox="0 0 24 24" width={size} height={size} style={{ ...style, strokeWidth }} aria-hidden="true">
      {PATHS[name]}
    </svg>
  )
}
