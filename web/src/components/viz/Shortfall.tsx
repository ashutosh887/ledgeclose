import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"
import type { ReconSource } from "@/lib/api"
import { fmtInt, fmtINR, fmtINRShort, fmtPct } from "@/lib/format"
import { prefersReducedMotion } from "./motion"

/** Expected minus received per source, from /api/cash/recon-sources. Click a bar to reconcile that source. */
export function Shortfall({ sources, selected, onPick }: { sources: ReconSource[]; selected?: string; onPick?: (s: string) => void }) {
  const data = sources
    .filter((s) => Number.isFinite(s.expected) && Number.isFinite(s.received) && (s.expected !== 0 || s.received !== 0))
    .map((s) => ({ ...s, gap: s.expected - s.received }))
    .sort((a, b) => b.gap - a.gap)
  if (!data.length) return <p className="text-sm text-muted-foreground">No source reports an expected and a received amount.</p>
  const totalExp = data.reduce((a, s) => a + s.expected, 0)
  const totalRec = data.reduce((a, s) => a + s.received, 0)
  return (
    <div className="grid gap-3">
      <div className="num flex flex-wrap gap-x-6 gap-y-1 text-[12.5px] text-muted-foreground">
        <span>Expected <span className="font-medium text-foreground">{fmtINRShort(totalExp)}</span></span>
        <span>Received <span className="font-medium text-foreground">{fmtINRShort(totalRec)}</span></span>
        <span>Not yet received or short <span className="font-medium text-foreground">{fmtINRShort(totalExp - totalRec)}</span></span>
      </div>
      <div style={{ height: Math.max(200, data.length * 26 + 16) }} className="w-full">
        <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 320, height: 200 }}>
          <BarChart data={data} layout="vertical" margin={{ left: 0, right: 64, top: 0, bottom: 0 }} barCategoryGap={5}>
            <CartesianGrid horizontal={false} strokeDasharray="2 3" stroke="var(--border)" />
            <XAxis type="number" hide />
            <YAxis type="category" dataKey="source" width={156} tickLine={false} axisLine={false} interval={0} tick={{ fontSize: 11.5, fill: "var(--muted-foreground)", fontFamily: "var(--font-mono)" }} />
            <Tooltip
              cursor={{ fill: "var(--muted)" }}
              content={({ active, payload }) => {
                if (!active || !payload?.length) return null
                const d = payload[0].payload as (typeof data)[number]
                return (
                  <div className="min-w-52 rounded-md border bg-popover px-3 py-2 text-xs text-popover-foreground shadow-md">
                    <div className="id mb-1 font-medium">{d.source}</div>
                    {([["Orders", fmtInt(d.orders)], ["Expected", fmtINR(d.expected)], ["Received", fmtINR(d.received)], ["Difference", fmtINR(d.gap)], ["Matched", fmtPct(d.matched_pct)], ["Missing files", fmtInt(d.missing_files)]] as const).map(([k, v]) => (
                      <div key={k} className="flex justify-between gap-4"><span className="text-muted-foreground">{k}</span><span className="num">{v}</span></div>
                    ))}
                    {onPick && <div className="mt-1 text-muted-foreground">Click to reconcile</div>}
                  </div>
                )
              }}
            />
            <Bar
              dataKey="gap" radius={[0, 4, 4, 0]} isAnimationActive={!prefersReducedMotion()} animationDuration={700}
              onClick={(e: unknown) => { const s = (e as { payload?: { source?: string } })?.payload?.source; if (s && onPick) onPick(s) }}
              style={onPick ? { cursor: "pointer" } : undefined}
              label={{ position: "right", fontSize: 11, fill: "var(--foreground)", formatter: (v: unknown) => fmtINRShort(Number(v)) }}
            >
              {data.map((d) => <Cell key={d.source} fill={d.gap < 0 ? "var(--chart-3)" : "var(--hold)"} fillOpacity={!selected || selected === d.source ? 1 : 0.45} />)}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
    </div>
  )
}
