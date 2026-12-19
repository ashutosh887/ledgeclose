import { useMemo, useState } from "react"
import type { CompanyRow, StateRow } from "@/lib/api"
import { INDIA_TILES } from "@/lib/india"
import { fmtInt, fmtINRShort } from "@/lib/format"

type Metric = "held_amount" | "exceptions"

const T = 50 // tile size
const G = 4 // gap
const COLS = 8
const ROWS = 9

/** Tile cartogram of Indian states by GST state code, shaded by held amount or exception count. */
export function IndiaTileMap({ states, companies }: { states: StateRow[]; companies: CompanyRow[] }) {
  const [metric, setMetric] = useState<Metric>("held_amount")
  const [hover, setHover] = useState<string | null>(null)
  const byCode = useMemo(() => Object.fromEntries(states.map((s) => [s.state_code, s])), [states])
  const coById = useMemo(() => Object.fromEntries(companies.map((c) => [c.company_id, c])), [companies])
  const max = Math.max(1, ...states.map((s) => s[metric]))

  const fill = (code: string) => {
    const s = byCode[code]
    if (!s) return "transparent"
    const v = s[metric]
    if (v <= 0) return "color-mix(in oklab, var(--pay) 10%, var(--card))"
    const p = 18 + 72 * Math.sqrt(v / max)
    return `color-mix(in oklab, var(--hold) ${p.toFixed(0)}%, var(--card))`
  }
  const ink = (code: string) => {
    const s = byCode[code]
    if (!s) return "var(--muted-foreground)"
    return s[metric] / max > 0.45 ? "#fff" : "var(--foreground)"
  }

  const h = hover ? byCode[hover] : null
  const tile = hover ? INDIA_TILES.find((t) => t.code === hover) : null
  const W = COLS * (T + G) - G
  const H = ROWS * (T + G) - G

  return (
    <div className="flex flex-col gap-4 sm:flex-row sm:justify-between">
      <div className="relative mx-auto w-full max-w-[343px] min-w-0 sm:mx-0 sm:w-[343px] sm:shrink-0">
        <svg viewBox={`0 0 ${W} ${H}`} className="block h-auto w-full" style={{ maxWidth: W * 0.8 }} role="img" aria-label="India state tile map of exceptions">
          {INDIA_TILES.map((t) => {
            const x = t.col * (T + G)
            const y = t.row * (T + G)
            const has = !!byCode[t.code]
            return (
              <g
                key={t.code}
                transform={`translate(${x},${y})`}
                onMouseEnter={() => setHover(t.code)}
                onMouseLeave={() => setHover(null)}
                style={{ cursor: has ? "default" : undefined }}
              >
                <rect
                  width={T}
                  height={T}
                  rx={4}
                  fill={fill(t.code)}
                  stroke={hover === t.code ? "var(--foreground)" : has ? "color-mix(in oklab, var(--foreground) 14%, transparent)" : "var(--border)"}
                  strokeWidth={hover === t.code ? 1.5 : 1}
                  strokeDasharray={has ? undefined : "3 3"}
                />
                <text x={6} y={16} fontSize={12} fontWeight={600} fill={ink(t.code)} opacity={has ? 1 : 0.55}>{t.abbr}</text>
                <text x={6} y={T - 7} fontSize={9.5} fontFamily="var(--font-mono)" fill={ink(t.code)} opacity={has ? 0.8 : 0.45}>{t.code}</text>
                {has && (
                  <text x={T - 6} y={T - 7} fontSize={10} textAnchor="end" fill={ink(t.code)} className="num">
                    {byCode[t.code].companies.length}
                  </text>
                )}
              </g>
            )
          })}
        </svg>
      </div>

      <div className="flex w-full shrink-0 flex-col gap-3 text-xs sm:w-[210px]">
        <div className="inline-flex w-fit rounded-[5px] border p-0.5" role="group" aria-label="Map colour">
          {(["held_amount", "exceptions"] as Metric[]).map((m) => (
            <button
              key={m}
              onClick={() => setMetric(m)}
              aria-pressed={metric === m}
              className={`h-6 rounded-[3px] px-2 text-[11.5px] whitespace-nowrap ${metric === m ? "bg-secondary font-medium text-foreground" : "text-muted-foreground hover:text-foreground"}`}
            >
              {m === "held_amount" ? "Held ₹" : "Exceptions"}
            </button>
          ))}
        </div>
        <div>
          <div className="mb-1 flex justify-between text-[11px] text-muted-foreground"><span>Less</span><span>More</span></div>
          <div className="h-2 rounded-sm" style={{ background: "linear-gradient(90deg, color-mix(in oklab, var(--hold) 18%, var(--card)), var(--hold))" }} />
          <div className="mt-1 flex justify-between num text-[11px]">
            <span>0</span>
            <span>{metric === "held_amount" ? fmtINRShort(max) : fmtInt(max)}</span>
          </div>
        </div>
        <div className="min-h-[168px] rounded-[5px] border bg-muted/40 p-3">
          {tile ? (
            <div className="space-y-2">
              <div className="flex items-baseline justify-between gap-2">
                <span className="font-semibold">{tile.name}</span>
                <span className="id text-muted-foreground">{tile.code}</span>
              </div>
              {h ? (
                <>
                  <dl className="grid grid-cols-2 gap-x-3 gap-y-0.5 num">
                    <dt className="text-muted-foreground">Held</dt><dd className="text-right">{fmtInt(h.held)}, {fmtINRShort(h.held_amount)}</dd>
                    <dt className="text-muted-foreground">Sign-off</dt><dd className="text-right">{fmtInt(h.ask)}</dd>
                    <dt className="text-muted-foreground">Paid</dt><dd className="text-right">{fmtINRShort(h.paid_amount)}</dd>
                  </dl>
                  <ul className="space-y-0.5 border-t pt-2">
                    {h.companies.map((id) => {
                      const c = coById[id]
                      return (
                        <li key={id} className="flex justify-between gap-2">
                          <span><span className="id">{id}</span> <span className="text-muted-foreground">{c?.name}</span></span>
                          <span className="num whitespace-nowrap">{c ? `${c.hold} held` : ""}</span>
                        </li>
                      )
                    })}
                  </ul>
                </>
              ) : (
                <p className="text-muted-foreground">No group company is registered here.</p>
              )}
            </div>
          ) : (
            <div className="space-y-1.5">
              <p className="text-muted-foreground">Point at a state for its companies and holds. Tiles are placed by rough position; each carries its GST state code.</p>
              <ul className="space-y-0.5 pt-1">
                {[...states].sort((a, b) => b[metric] - a[metric]).slice(0, 4).map((s) => (
                  <li key={s.state_code} className="flex justify-between">
                    <span>{INDIA_TILES.find((t) => t.code === s.state_code)?.name ?? s.state_code}</span>
                    <span className="num">{metric === "held_amount" ? fmtINRShort(s.held_amount) : fmtInt(s.exceptions)}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
