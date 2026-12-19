import { useEffect, useState } from "react"
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"
import { fmtInt, fmtUSD } from "@/lib/format"
import { Skeleton } from "@/components/ui/skeleton"
import { Segmented } from "@/components/bits"
import { prefersReducedMotion } from "./motion"

export type StepAgg = {
  step: string; invoices: number; flagged: number; cost_usd: number; model_calls: number
  latency_ms_total: number; latency_ms_mean: number; latency_ms_p95: number
}

const words = (s: string) => {
  const t = s.replace(/_/g, " ").replace(/\b(po|gst)\b/g, (m) => m.toUpperCase())
  return t.charAt(0).toUpperCase() + t.slice(1)
}
const fmtMsTotal = (v: number) => (v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${v.toFixed(v < 10 ? 2 : 1)} ms`)

type Measure = "flagged" | "latency" | "cost"

/** Per-step totals from /api/steps: how many invoices each skill flagged, its total time and its model cost in this run. */
export function StepBars() {
  const [steps, setSteps] = useState<StepAgg[] | null>(null)
  const [failed, setFailed] = useState(false)
  const [m, setM] = useState<Measure>("flagged")
  useEffect(() => {
    let live = true
    fetch("/api/steps")
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((j: { steps: StepAgg[] }) => live && setSteps(Array.isArray(j.steps) ? j.steps : []), () => live && setFailed(true))
    return () => { live = false }
  }, [])

  if (failed) return <p className="text-sm text-muted-foreground">Step totals are not available for this run.</p>
  if (!steps) return <div className="grid gap-2" aria-busy="true">{Array.from({ length: 8 }, (_, i) => <Skeleton key={i} className="h-5" style={{ width: `${90 - i * 8}%` }} />)}</div>

  const key = m === "flagged" ? "flagged" : m === "latency" ? "latency_ms_total" : "cost_usd"
  const data = steps.map((s) => ({ ...s, label: words(s.step), v: Number(s[key]) || 0 }))
  const allZero = data.every((d) => d.v === 0)
  const fmt = (v: number) => (m === "flagged" ? fmtInt(v) : m === "latency" ? fmtMsTotal(v) : fmtUSD(v, 4))
  const color = m === "flagged" ? "var(--hold)" : m === "latency" ? "var(--chart-3)" : "var(--chart-5)"

  return (
    <div className="grid gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-[12.5px] text-muted-foreground">
          {m === "flagged" ? "Invoices each step flagged. An invoice can be flagged by more than one step." : m === "latency" ? "Total time each step spent on the run." : "Model cost of each step in this run."}
        </p>
        <Segmented label="Measure" value={m} onChange={setM} options={[{ value: "flagged", label: "Flagged" }, { value: "latency", label: "Time" }, { value: "cost", label: "Cost" }]} />
      </div>
      {allZero ? (
        <p className="py-6 text-sm text-muted-foreground">
          {m === "cost" ? "Every step cost $0.0000 in this run: no model was called." : "Every step reads zero for this measure in this run."}
        </p>
      ) : (
        <div style={{ height: Math.max(220, data.length * 24 + 24) }} className="w-full">
          <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 320, height: 200 }}>
            <BarChart data={data} layout="vertical" margin={{ left: 0, right: 56, top: 0, bottom: 0 }} barCategoryGap={4}>
              <CartesianGrid horizontal={false} strokeDasharray="2 3" stroke="var(--border)" />
              <XAxis type="number" hide />
              <YAxis type="category" dataKey="label" width={150} tickLine={false} axisLine={false} tick={{ fontSize: 11.5, fill: "var(--muted-foreground)" }} interval={0} />
              <Tooltip
                cursor={{ fill: "var(--muted)" }}
                content={({ active, payload }) => {
                  if (!active || !payload?.length) return null
                  const d = payload[0].payload as (typeof data)[number]
                  return (
                    <div className="min-w-52 rounded-md border bg-popover px-3 py-2 text-xs text-popover-foreground shadow-md">
                      <div className="mb-1 font-medium">{d.label}</div>
                      {([
                        ["Invoices seen", fmtInt(d.invoices)], ["Flagged", fmtInt(d.flagged)], ["Total time", fmtMsTotal(d.latency_ms_total)],
                        ["p95 per invoice", `${d.latency_ms_p95.toFixed(3)} ms`], ["Model calls", fmtInt(d.model_calls)], ["Cost", fmtUSD(d.cost_usd, 4)],
                      ] as const).map(([k, v]) => (
                        <div key={k} className="flex justify-between gap-4"><span className="text-muted-foreground">{k}</span><span className="num">{v}</span></div>
                      ))}
                    </div>
                  )
                }}
              />
              <Bar
                dataKey="v" radius={[0, 4, 4, 0]} isAnimationActive={!prefersReducedMotion()} animationDuration={700}
                label={{ position: "right", fontSize: 11, fill: "var(--foreground)", formatter: (v: unknown) => (Number(v) ? fmt(Number(v)) : "") }}
              >
                {data.map((d) => <Cell key={d.step} fill={color} fillOpacity={d.v ? 1 : 0.3} />)}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>
      )}
    </div>
  )
}
