import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"
import type { CashSummary } from "@/lib/api"
import { fmtDate, fmtDay, fmtInt } from "@/lib/format"
import { prefersReducedMotion } from "./motion"

/** Orders not closed, per order day: pending and wrong stacked, from the cash summary's by_day. */
export function DailyOpen({ days, height = 220 }: { days: CashSummary["by_day"]; height?: number }) {
  const data = [...days].sort((a, b) => a.date.localeCompare(b.date))
  if (!data.length) return <p className="text-sm text-muted-foreground">No order days in this snapshot.</p>
  const anim = !prefersReducedMotion()
  return (
    <div style={{ height }} className="w-full" role="img" aria-label={`Orders not closed per day, ${fmtDate(data[0].date)} to ${fmtDate(data[data.length - 1].date)}`}>
      <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 320, height: 200 }}>
        <AreaChart data={data} margin={{ left: 0, right: 8, top: 6, bottom: 0 }}>
          <defs>
            <linearGradient id="viz-pend" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--hold)" stopOpacity={0.45} />
              <stop offset="100%" stopColor="var(--hold)" stopOpacity={0.05} />
            </linearGradient>
            <linearGradient id="viz-wrong" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--deny)" stopOpacity={0.55} />
              <stop offset="100%" stopColor="var(--deny)" stopOpacity={0.1} />
            </linearGradient>
          </defs>
          <CartesianGrid vertical={false} strokeDasharray="2 3" stroke="var(--border)" />
          <XAxis dataKey="date" tickLine={false} axisLine={false} minTickGap={40} tick={{ fontSize: 11, fill: "var(--muted-foreground)" }} tickFormatter={(d: string) => fmtDay(d)} />
          <YAxis tickLine={false} axisLine={false} width={36} tick={{ fontSize: 11, fill: "var(--muted-foreground)" }} allowDecimals={false} />
          <Tooltip
            cursor={{ stroke: "var(--muted-foreground)", strokeDasharray: "3 3" }}
            content={({ active, payload }) => {
              if (!active || !payload?.length) return null
              const d = payload[0].payload as (typeof data)[number]
              return (
                <div className="min-w-44 rounded-md border bg-popover px-3 py-2 text-xs text-popover-foreground shadow-md">
                  <div className="mb-1 font-medium">{fmtDate(d.date)}</div>
                  {([["Closed", d.closed, "var(--pay)"], ["Pending", d.pending, "var(--hold)"], ["Wrong", d.wrong, "var(--deny)"]] as const).map(([k, v, c]) => (
                    <div key={k} className="flex items-center justify-between gap-4">
                      <span className="flex items-center gap-1.5 text-muted-foreground"><span className="inline-block size-2 rounded-full" style={{ background: c }} />{k}</span>
                      <span className="num">{fmtInt(v)}</span>
                    </div>
                  ))}
                </div>
              )
            }}
          />
          <Area type="monotone" dataKey="wrong" stackId="o" stroke="var(--deny)" strokeWidth={1.5} fill="url(#viz-wrong)" isAnimationActive={anim} animationDuration={900} name="Wrong" />
          <Area type="monotone" dataKey="pending" stackId="o" stroke="var(--hold)" strokeWidth={1.5} fill="url(#viz-pend)" isAnimationActive={anim} animationDuration={900} name="Pending" />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  )
}
