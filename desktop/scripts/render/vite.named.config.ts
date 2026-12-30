// Builds the named-queues render harness only. Run by render-named.sh; nothing here ships.
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import { resolve } from 'node:path'

export default defineConfig({
  root: __dirname,
  plugins: [react()],
  server: { fs: { allow: [resolve(__dirname, '../..')] } },
  build: {
    outDir: process.env.PP_RENDER_DIST ?? '/tmp/pp-named-render/dist',
    emptyOutDir: true,
    rollupOptions: { input: resolve(__dirname, 'named.html') },
  },
})
