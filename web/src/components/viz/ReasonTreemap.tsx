import { ResponsiveContainer, Tooltip, Treemap } from "recharts"
import { codeInfo, SEVERITY_LABEL, SEVERITY_VAR, type Severity } from "@/lib/codes"
import { fmtInt, fmtINR, fmtINRShort } from "@/lib/format"
import { prefersReducedMotion } from "./motion"

type Cell = { name: string; code: string; size: number; count: number; sev: Severity; color: string }

type CellProps = { selected?: string; code?: string; x?: number; y?: number; width?: number; height?: number; name?: string; color?: string; count?: number; size?: number; depth?: number }

function CellBox(props: CellProps) {
  const { x = 0, y = 0, width = 0, height = 0, name, color, count, size, depth, selected, code } = props
  const dim = !!selected && selected !== code
  if (depth !== 1 || !color || width <= 0 || height <= 0) return null
  const showText = width > 70 && height > 34
  const amtText = `${fmtINRShort(size ?? 0)} · ${fmtInt(count ?? 0)}`
  const showAmt = width > 70 && height > 52 && amtText.length * 6.4 < width - 14
  return (
    <g opacity={dim ? 0.4 : 1} style={{ transition: "opacity 200ms" }}>
      <rect x={x} y={y} width={width} height={height} rx={4} fill={`color-mix(in oklab, ${color} 24%, var(--card))`} stroke="var(--card)" strokeWidth={2} />
      <rect x={x + 1} y={y + 1} width={Math.max(0, width - 2)} height={Math.min(4, height)} rx={2} fill={color} />
      {showText && (
        <text x={x + 8} y={y + 20} fill="var(--foreground)" style={{ fontSize: 12, fontWeight: 600 }}>
          {name && name.length * 6.6 > width - 14 ? `${name.slice(0, Math.max(3, Math.floor((width - 20) / 6.6)))}…` : name}
        </text>
      )}
      {showAmt && (
        <text x={x + 8} y={y + 37} fill="var(--muted-foreground)" className="num" style={{ fontSize: 11.5 }}>
          {amtText}
        </text>
      )}
    </g>
  )
}

/** Held money by reason as a treemap: area is the rupee amount, colour is the severity tier. */
export function ReasonTreemap({ reasons, height = 260, selected, onPick }: {
  reasons: { code: string; count: number; amount: number }[]; height?: number; selected?: string; onPick?: (code: string) => void
}) {
  const data: Cell[] = reasons
    .filter((r) => r.amount > 0)
    .map((r) => {
      const info = codeInfo(r.code)
      return { name: info.label, code: r.code, size: r.amount, count: r.count, sev: info.severity, color: SEVERITY_VAR[info.severity] }
    })
    .sort((a, b) => b.size - a.size)
  if (!data.length) return <p className="text-sm text-muted-foreground">No invoice is held in this run.</p>
  return (
    <div style={{ height }} className="w-full" role="img" aria-label={`Held amount by reason: ${data.map((d) => `${d.name} ${fmtINRShort(d.size)}`).join(", ")}`}>
      <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 320, height: 200 }}>
        <Treemap data={data} dataKey="size" nameKey="name" aspectRatio={1.6} content={<CellBox selected={selected} />}
          onClick={(node: unknown) => { const c = (node as { code?: string })?.code; if (c && onPick) onPick(c) }}
          style={onPick ? { cursor: "pointer" } : undefined} isAnimationActive={!prefersReducedMotion()} animationDuration={700}>
          <Tooltip
            content={({ active, payload }) => {
              if (!active || !payload?.length) return null
              const d = payload[0].payload as Cell
              if (!d?.code) return null
              return (
                <div className="min-w-48 rounded-md border bg-popover px-3 py-2 text-xs text-popover-foreground shadow-md">
                  <div className="mb-1 font-medium">{d.name}</div>
                  <div className="flex justify-between gap-4"><span className="text-muted-foreground">Severity</span><span>{SEVERITY_LABEL[d.sev]}</span></div>
                  <div className="flex justify-between gap-4"><span className="text-muted-foreground">Invoices</span><span className="num">{fmtInt(d.count)}</span></div>
                  <div className="flex justify-between gap-4"><span className="text-muted-foreground">Held</span><span className="num">{fmtINR(d.size)}</span></div>
                  {onPick && <div className="mt-1 text-muted-foreground">Click to filter the list</div>}
                </div>
              )
            }}
          />
        </Treemap>
      </ResponsiveContainer>
    </div>
  )
}
