// Builds the UX sweep's page (`sweep.html`): the real app, its `invoke` forwarded to the sweep bridge. Nothing here ships.
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import { resolve } from 'node:path'

export default defineConfig({
  root: __dirname,
  base: './',
  plugins: [react()],
  server: { fs: { allow: [resolve(__dirname, '../..')] } },
  build: {
    outDir: process.env.PP_SWEEP_DIST ?? '/tmp/pp-mac-sweep/dist',
    emptyOutDir: true,
    target: 'es2022',
    rollupOptions: { input: resolve(__dirname, 'sweep.html') },
  },
})
