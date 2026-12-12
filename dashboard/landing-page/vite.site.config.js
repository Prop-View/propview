// Landing-only build:  npm run build:site  ->  landing-page/dist/
import react from '@vitejs/plugin-react'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'

const here = (p) => fileURLToPath(new URL(p, import.meta.url))

export default defineConfig({
  root: here('./site'),
  publicDir: here('./public'),
  plugins: [react()],
  define: { 'import.meta.env.VITE_SITE_ONLY': JSON.stringify('true') },
  build: { outDir: here('./dist'), emptyOutDir: true },
})
