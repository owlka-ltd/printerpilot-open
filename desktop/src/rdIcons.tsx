// Line icons for the redesigned screens, drawn as the mockups draw them (stroke 1.8, round caps). Decorative: every one is
// beside words that say the same thing, so each is hidden from screen readers.
import type { ReactNode } from 'react'

function Ic({ children, size = 20 }: { children: ReactNode; size?: number }) {
  return (
    <svg className="ic" viewBox="0 0 24 24" width={size} height={size} aria-hidden="true">
      {children}
    </svg>
  )
}

export const IconSearch = () => (
  <Ic>
    <circle cx="11" cy="11" r="7" />
    <path d="m20 20-3.5-3.5" />
  </Ic>
)
export const IconFile = () => (
  <Ic>
    <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
    <path d="M14 3v5h5" />
  </Ic>
)
export const IconCube = () => (
  <Ic>
    <path d="M12 3 4 7v10l8 4 8-4V7z" />
    <path d="M4 7l8 4 8-4M12 11v10" />
  </Ic>
)
export const IconPencil = () => (
  <Ic>
    <path d="M4 20h4L19 9l-4-4L4 16z" />
    <path d="m14 6 4 4" />
  </Ic>
)
export const IconSparkle = () => (
  <Ic>
    <path d="M12 4v4M12 16v4M4 12h4M16 12h4M12 8l1.5 2.5L16 12l-2.5 1.5L12 16l-1.5-2.5L8 12l2.5-1.5z" />
  </Ic>
)
export const IconHex = () => (
  <Ic>
    <path d="M12 3 4.5 7.5v9L12 21l7.5-4.5v-9z" />
  </Ic>
)
export const IconLayFlat = () => (
  <Ic>
    <path d="M4 20h16" />
    <path d="M7 20V11l5-5 5 5v9" />
  </Ic>
)
export const IconRuler = () => (
  <Ic>
    <path d="m4 16 12-12 4 4L8 20z" />
    <path d="m8 12 2 2M11 9l2 2M14 6l2 2" />
  </Ic>
)
export const IconCopies = () => (
  <Ic>
    <rect x="8" y="8" width="12" height="12" rx="2" />
    <path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2" />
  </Ic>
)
export const IconGrid = () => (
  <Ic>
    <rect x="4" y="4" width="16" height="16" rx="2" />
    <path d="M4 10h16M4 15h16M10 4v16M15 4v16" />
  </Ic>
)
export const IconExternal = () => (
  <Ic>
    <path d="M14 4h6v6M20 4l-9 9" />
    <path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" />
  </Ic>
)
export const IconPlay = () => (
  <Ic size={17}>
    <path d="M7 4v16l13-8z" />
  </Ic>
)
export const IconPlus = () => (
  <Ic size={17}>
    <path d="M12 5v14M5 12h14" />
  </Ic>
)
export const IconClock = () => (
  <Ic size={14}>
    <circle cx="12" cy="12" r="9" />
    <path d="M12 7v5l3 2" />
  </Ic>
)
export const IconCamera = () => (
  <Ic>
    <path d="M4 8h3l2-3h6l2 3h3v11H4z" />
    <circle cx="12" cy="13" r="3.5" />
  </Ic>
)
export const IconImage = () => (
  <Ic>
    <rect x="4" y="5" width="16" height="14" rx="2" />
    <circle cx="9" cy="10" r="1.5" />
    <path d="m4 17 5-5 4 4 3-3 4 4" />
  </Ic>
)
export const IconClip = () => (
  <Ic>
    <path d="M20 11.5 12.5 19a5 5 0 0 1-7-7L13 4.5a3.3 3.3 0 0 1 4.7 4.7l-7.4 7.4a1.7 1.7 0 0 1-2.4-2.4L14.5 8" />
  </Ic>
)
export const IconSend = () => (
  <Ic>
    <path d="M12 19V5M6 11l6-6 6 6" />
  </Ic>
)
