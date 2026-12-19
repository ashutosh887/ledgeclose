# LedgeClose controller UI

React + TypeScript + Tailwind + shadcn/ui, charts with Recharts. The FastAPI app serves the built
files from `web/dist` at `/`; `dist/` is committed so the server needs no node.

```
npm install
npm run dev     # http://localhost:5173, proxies /api to http://localhost:8100
npm run build   # writes web/dist
```

Fonts (IBM Plex Sans and Mono) are bundled; the page makes no request outside the server.
