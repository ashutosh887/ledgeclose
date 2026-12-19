import { useMemo, useState } from "react"
import type { IcEdge, Intercompany } from "@/lib/api"
import { fmtINR } from "@/lib/format"
import { STATE_NAME } from "@/lib/india"

export const EDGE_VAR: Record<IcEdge["status"], string> = { matched: "var(--pay)", mismatch: "var(--hold)", one_sided: "var(--deny)" }
export const EDGE_LABEL: Record<IcEdge["status"], string> = { matched: "Matched, eliminated", mismatch: "Amounts differ", one_sided: "One side missing" }

const S = 540
const C = S / 2
const R = 218

/** Companies on a circle, one curve per intercompany ref (creditor to debtor). */
export function IcGraph({ data }: { data: Intercompany }) {
  const [hoverNode, setHoverNode] = useState<string | null>(null)
  const [hoverEdge, setHoverEdge] = useState<IcEdge | null>(null)
  const pos = useMemo(() => {
    const n = data.nodes.length
    return Object.fromEntries(
      data.nodes.map((nd, i) => {
        const a = (i / n) * Math.PI * 2 - Math.PI / 2
        return [nd.id, { x: C + R * Math.cos(a), y: C + R * Math.sin(a), a }]
      }),
    )
  }, [data.nodes])
  const max = Math.max(1, ...data.edges.map((e) => e.amount))
  const open = new Set(data.edges.filter((e) => e.status !== "matched").flatMap((e) => [e.source, e.target]))
  // draw matched first so exceptions sit on top
  const edges = [...data.edges].sort((a, b) => Number(a.status !== "matched") - Number(b.status !== "matched"))

  const active = (e: IcEdge) => !hoverNode || e.source === hoverNode || e.target === hoverNode

  return (
    <div className="relative w-full max-w-[580px]">
      <svg viewBox={`0 0 ${S} ${S}`} className="block h-auto w-full" role="img" aria-label="Intercompany network">
        {edges.map((e) => {
          const a = pos[e.source]
          const b = pos[e.target]
          if (!a || !b) return null
          const mx = (a.x + b.x) / 2
          const my = (a.y + b.y) / 2
          const cx = mx + (C - mx) * 0.55
          const cy = my + (C - my) * 0.55
          const w = 0.8 + 5 * Math.sqrt(e.amount / max)
          const on = active(e)
          const exc = e.status !== "matched"
          return (
            <path
              key={e.ref}
              d={`M${a.x},${a.y} Q${cx},${cy} ${b.x},${b.y}`}
              fill="none"
              stroke={EDGE_VAR[e.status]}
              strokeWidth={hoverEdge?.ref === e.ref ? w + 2 : exc ? Math.max(w, 2.2) : w}
              strokeOpacity={on ? (exc ? 0.95 : 0.32) : 0.06}
              strokeDasharray={e.status === "one_sided" ? "5 4" : undefined}
              strokeLinecap="round"
              onMouseEnter={() => setHoverEdge(e)}
              onMouseLeave={() => setHoverEdge(null)}
              style={{ cursor: "default" }}
            />
          )
        })}
        {data.nodes.map((n) => {
          const p = pos[n.id]
          const lx = C + (R + 22) * Math.cos(p.a)
          const ly = C + (R + 22) * Math.sin(p.a)
          const hot = open.has(n.id)
          const dim = hoverNode && hoverNode !== n.id && !data.edges.some((e) => (e.source === hoverNode && e.target === n.id) || (e.target === hoverNode && e.source === n.id))
          return (
            <g key={n.id} onMouseEnter={() => setHoverNode(n.id)} onMouseLeave={() => setHoverNode(null)} opacity={dim ? 0.3 : 1}>
              <circle cx={p.x} cy={p.y} r={hoverNode === n.id ? 8 : 6} fill={hot ? "var(--hold)" : "var(--card)"} stroke={hot ? "var(--hold)" : "var(--foreground)"} strokeWidth={1.4} />
              <text
                x={lx}
                y={ly + 3.5}
                textAnchor={Math.abs(Math.cos(p.a)) < 0.2 ? "middle" : Math.cos(p.a) > 0 ? "start" : "end"}
                fontSize={11}
                fontFamily="var(--font-mono)"
                fill="var(--foreground)"
                fontWeight={hot ? 600 : 400}
              >
                {n.id}
              </text>
            </g>
          )
        })}
      </svg>
      <div className="pointer-events-none absolute top-2 left-2 max-w-[250px] text-xs">
        {hoverEdge ? (
          <div className="rounded-md border bg-popover p-2.5 shadow-sm">
            <div className="flex justify-between gap-3">
              <span className="id font-medium">{hoverEdge.ref}</span>
              <span style={{ color: EDGE_VAR[hoverEdge.status] }}>{EDGE_LABEL[hoverEdge.status]}</span>
            </div>
            <div className="mt-1 text-muted-foreground"><span className="id">{hoverEdge.target}</span> owes <span className="id">{hoverEdge.source}</span></div>
            <dl className="num mt-1 grid grid-cols-2 gap-x-2">
              <dt className="text-muted-foreground">Receivable</dt><dd className="text-right">{fmtINR(hoverEdge.receivable, true)}</dd>
              <dt className="text-muted-foreground">Payable</dt><dd className="text-right">{fmtINR(hoverEdge.payable, true)}</dd>
            </dl>
          </div>
        ) : hoverNode ? (
          <div className="rounded-md border bg-popover p-2.5 shadow-sm">
            <div className="font-medium"><span className="id">{hoverNode}</span> {data.nodes.find((n) => n.id === hoverNode)?.name}</div>
            <div className="text-muted-foreground">
              {STATE_NAME[data.nodes.find((n) => n.id === hoverNode)?.state_code ?? ""] ?? ""}, {data.edges.filter((e) => e.source === hoverNode || e.target === hoverNode).length} refs
            </div>
          </div>
        ) : null}
      </div>
    </div>
  )
}
