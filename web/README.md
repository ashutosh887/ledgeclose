# LedgeClose controller UI

React + TypeScript + Tailwind + shadcn/ui, charts with Recharts. The FastAPI app serves the built
files from `web/dist` at `/`; `dist/` is committed so the server needs no node.

```
npm install
npm run dev     # http://localhost:5173, proxies /api to http://localhost:8100
npm run build   # writes web/dist
```

Fonts (IBM Plex Sans and Mono) are bundled; the page makes no request outside the server.

Cash screens read `/api/cash/*`; a 404 shows "Cash close has not run yet". To style them before the
backend exists, run `npm run dev` and set `localStorage["ledgeclose-fixture"] = "1"` in the browser:
`src/dev/cashFixture.ts` supplies invented numbers in dev only and is not part of the production build.
`LEDGECLOSE_API=http://localhost:8111 npm run dev` points the dev proxy at another server port.
