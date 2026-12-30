// Builds the redesign render harness only (render-redesign.sh). Nothing here ships.
// ONE harness-only change: site thumbnails are drawn from data: pictures here (there is no network), so `safeImage`
// also takes a data:image URL in THIS build. The app's own build is untouched.
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import { resolve } from 'node:path'

export default defineConfig({
  root: __dirname,
  plugins: [
    react(),
    {
      name: 'harness-data-images',
      transform(code, id) {
        if (id.endsWith('sitesLogic.ts')) return code.replace('/^https:\\/\\/[^\\s]+$/i', '/^(https:\\/\\/|data:image\\/)[^\\s]+$/i')
        return null
      },
    },
  ],
  server: { fs: { allow: [resolve(__dirname, '../..')] } },
  build: {
    outDir: process.env.PP_RENDER_DIST ?? '/tmp/pp-rd-mac-make/dist',
    emptyOutDir: true,
    rollupOptions: { input: resolve(__dirname, 'redesign.html') },
  },
})
