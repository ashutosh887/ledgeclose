import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

/**
 * Vendor groups split from the entry so the first paint loads only React, the UI kit and the shell.
 * Higher priority captures first: a group also pulls in its dependencies, so React must be claimed
 * before the charts group, or recharts drags React (and the whole chart library) onto every page.
 */
const groups = [
  { name: 'react', priority: 40, test: /node_modules[\\/](react|react-dom|scheduler|use-sync-external-store)[\\/]/ },
  { name: 'icons', priority: 30, test: /node_modules[\\/]lucide-react[\\/]/ },
  { name: 'ui', priority: 20, test: /node_modules[\\/](@base-ui|@floating-ui|cmdk|@radix-ui|tabbable|clsx|tailwind-merge|class-variance-authority)[\\/]/ },
  {
    name: 'charts', priority: 10,
    test: /node_modules[\\/](recharts|d3-[^\\/]+|victory-vendor|internmap|decimal\.js-light|es-toolkit|immer|reselect|redux|@reduxjs|react-redux|eventemitter3|tiny-invariant)[\\/]/,
  },
]

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': path.resolve(import.meta.dirname, './src') } },
  server: { proxy: { '/api': process.env.LEDGECLOSE_API ?? 'http://localhost:8100' } },
  build: {
    outDir: 'dist',
    chunkSizeWarningLimit: 600,
    rolldownOptions: { output: { codeSplitting: { groups } } },
  },
})
