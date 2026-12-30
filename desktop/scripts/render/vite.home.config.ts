// Builds the redesigned home render harness only. Run by render-home.sh; nothing here ships.
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import { resolve } from 'node:path'

export default defineConfig({
  root: __dirname,
  plugins: [react()],
  server: { fs: { allow: [resolve(__dirname, '../..')] } },
  build: {
    outDir: process.env.PP_RENDER_DIST ?? '/tmp/pp-home-render/dist',
    emptyOutDir: true,
    rollupOptions: { input: resolve(__dirname, 'home.html') },
  },
})
