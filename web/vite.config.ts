import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

/** Vendor groups split from the entry so the first paint loads only React and the shell. */
function vendorChunk(id: string): string | undefined {
  if (!id.includes('node_modules')) return
  if (/[\\/](recharts|d3-[^\\/]+|victory-vendor|internmap|decimal\.js-light|es-toolkit|immer|reselect|redux|@reduxjs|react-redux|use-sync-external-store|eventemitter3|tiny-invariant)[\\/]/.test(id)) return 'charts'
  if (/[\\/](@base-ui|@floating-ui|cmdk|@radix-ui|tabbable)[\\/]/.test(id)) return 'ui'
  if (/[\\/]lucide-react[\\/]/.test(id)) return 'icons'
  if (/[\\/](react|react-dom|scheduler)[\\/]/.test(id)) return 'react'
}

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': path.resolve(import.meta.dirname, './src') } },
  server: { proxy: { '/api': process.env.LEDGECLOSE_API ?? 'http://localhost:8100' } },
  build: {
    outDir: 'dist',
    chunkSizeWarningLimit: 600,
    rollupOptions: { output: { manualChunks: vendorChunk } },
  },
})
