/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Port 1421, not the desktop app's 1420: both can be running on this Mac at once and a clash would
// serve one app's frontend inside the other's window.
export default defineConfig({
  plugins: [react()],
  // The screen tests (`npm test`): React in jsdom, with Tauri's `invoke` replaced by a fake hub per test.
  test: { environment: 'jsdom', include: ['src/**/*.test.{ts,tsx}'], restoreMocks: true, setupFiles: ['src/__tests__/setup.ts'] },
  clearScreen: false,
  server: {
    port: 1421,
    strictPort: true,
  },
  build: {
    // Tauri's webview on the Mac is WebKit and on Windows is Chromium-based WebView2. es2021 is
    // comfortably supported by both and by every macOS back to the 12.0 the bundle declares.
    target: 'es2021',
    sourcemap: false,
  },
})
