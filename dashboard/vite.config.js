import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { cpSync, createReadStream, existsSync, statSync } from 'node:fs'
import { join, normalize } from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'

// The marketing landing page lives in ./landing-page and is also mounted at
// "/" in this app, so its images (landing-page/public/landing) are served at
// /landing/* in dev and copied into dist/landing on build.
const LANDING_ASSETS = fileURLToPath(new URL('./landing-page/public/landing', import.meta.url))

function landingAssets() {
  let outDir
  return {
    name: 'landing-assets',
    configResolved(config) {
      outDir = config.build.outDir
    },
    configureServer(server) {
      server.middlewares.use('/landing', (req, res, next) => {
        const file = normalize(join(LANDING_ASSETS, decodeURIComponent(req.url.split('?')[0])))
        if (!file.startsWith(LANDING_ASSETS) || !existsSync(file) || !statSync(file).isFile()) return next()
        res.setHeader('Content-Type', file.endsWith('.webp') ? 'image/webp' : 'application/octet-stream')
        createReadStream(file).pipe(res)
      })
    },
    closeBundle() {
      cpSync(LANDING_ASSETS, join(outDir, 'landing'), { recursive: true })
    },
  }
}

export default defineConfig({
  plugins: [react(), tailwindcss(), landingAssets()],
  server: { port: 5173 },
  test: {
    environment: 'jsdom',
    include: ['src/**/*.test.jsx'],
  },
})
