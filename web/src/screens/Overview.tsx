import { useState, type ReactNode } from "react"
import { Bar, BarChart, CartesianGrid, Cell, LabelList, Tooltip, XAxis, YAxis } from "recharts"
import { useRun } from "@/lib/store"
import { codeInfo, SEVERITY_LABEL, SEVERITY_ORDER, SEVERITY_VAR } from "@/lib/codes"
import { fmtInt, fmtINR, fmtINRShort, fmtMs, fmtUSD } from "@/lib/format"
import { ChartContainer, type ChartConfig } from "@/components/ui/chart"
import { Skeleton } from "@/components/ui/skeleton"
import { Dot, Panel } from "@/components/bits"
import { IndiaTileMap } from "@/components/IndiaTileMap"
import type { ScreenId } from "@/App"

function TipBox({ title, rows }: { title: ReactNode; rows: [ReactNode, ReactNode, string?][] }) {
  return (
    <div className="min-w-44 rounded-md border bg-popover px-3 py-2 text-xs text-popover-foreground shadow-md">
      <div className="mb-1 font-medium">{title}</div>
      {rows.map(([k, v, c], i) => (
        <div key={i} className="flex items-center justify-between gap-4">
          <span className="flex items-center gap-1.5 text-muted-foreground">{c && <Dot color={c} />}{k}</span>
          <span className="num">{v}</span>
        </div>
      ))}
    </div>
  )
}

function Cell2({ label, value, sub, onClick }: { label: string; value: ReactNode; sub?: ReactNode; onClick?: () => void }) {
  const Comp = onClick ? "button" : "div"
  return (
    <Comp onClick={onClick} className={`flex flex-col items-start gap-0.5 px-4 py-3 text-left ${onClick ? "hover:bg-muted/60 focus-visible:outline-2 focus-visible:outline-ring" : ""}`}>
      <span className="text-[12px] text-muted-foreground">{label}</span>
      <span className="num text-[22px] leading-7 font-semibold tracking-tight">{value}</span>
      {sub && <span className="num text-[11.5px] text-muted-foreground">{sub}</span>}
    </Comp>
  )
}

export default function Overview({ go }: { go: (s: ScreenId) => void }) {
  const { summary: s, breakdown: b, ic } = useRun()
  const [byAmount, setByAmount] = useState(false)

  if (!s || !b) return <div className="grid gap-4"><Skeleton className="h-40" /><Skeleton className="h-20" /><Skeleton className="h-80" /></div>

  const verdictOk = s.wrong_payments === 0 && s.payments_without_guard_allow === 0
  const reasons = b.holds_by_reason
    .map((r) => ({ ...r, label: codeInfo(r.code).label, sev: codeInfo(r.code).severity }))
    .sort((x, y) => SEVERITY_ORDER.indexOf(x.sev) - SEVERITY_ORDER.indexOf(y.sev) || y.count - x.count)
  const companies = b.by_company.map((c) => ({
    ...c,
    payV: byAmount ? c.paid_amount : c.pay,
    holdV: byAmount ? c.held_amount : c.hold,
    askV: byAmount ? c.ask_amount : c.ask,
  }))
  const decisionCfg: ChartConfig = {
    payV: { label: "Paid", color: "var(--pay)" },
    holdV: { label: "Held", color: "var(--hold)" },
    askV: { label: "Sign-off", color: "var(--ask)" },
  }
  const debit = s.ic_totals ? s.ic_totals.debit_paise / 100 : 0
  const credit = s.ic_totals ? s.ic_totals.credit_paise / 100 : 0

  return (
    <div className="grid gap-4">
      {/* The close certificate: the three facts a controller must be able to sign. */}
      <section className="grid grid-cols-[1.05fr_1.35fr_1fr] rounded-md border bg-card" aria-label="Close certificate">
        <div className="flex gap-5 border-r p-5">
          <div className="num text-[64px] leading-[0.9] font-semibold tracking-tighter" style={{ color: verdictOk ? "var(--pay)" : "var(--deny)" }}>
            {s.wrong_payments ?? "—"}
          </div>
          <div className="space-y-1.5 pt-1">
            <div className="text-[15px] font-semibold">Wrong payments</div>
            {s.eval ? (
              <p className="text-[12.5px] leading-5 text-muted-foreground">
                Eval {s.eval.pass ? "passed" : "failed"} on the labelled set: <span className="num text-foreground">{s.eval.blockers}</span> blockers,{" "}
                <span className="num text-foreground">{s.eval.planted_caught} of {s.eval.planted_total}</span> planted problems caught,{" "}
                <span className="num text-foreground">{s.eval.false_alarms}</span> false alarms, decision accuracy after sign-off{" "}
                <span className="num text-foreground">{(s.eval.decision_accuracy_after_signoff * 100).toFixed(1)}%</span>.
              </p>
            ) : (
              <p className="text-[12.5px] text-muted-foreground">This folder has no labels.csv, so no eval score. Every payment still passed the guard.</p>
            )}
          </div>
        </div>

        <div className="border-r p-5">
          <div className="mb-2 flex items-baseline justify-between">
            <span className="text-[15px] font-semibold">{s.ic_balanced ? "Books balance" : "Books do not balance"}</span>
            <button onClick={() => go("intercompany")} className="text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline">
              {fmtInt(s.ic_eliminations)} eliminations, {fmtInt(s.ic_exceptions)} held
            </button>
          </div>
          <table className="w-full text-[13px]">
            <tbody className="num">
              <tr><td className="py-0.5 text-muted-foreground">Intercompany debits</td><td className="text-right">{fmtINR(debit, true)}</td></tr>
              <tr><td className="py-0.5 text-muted-foreground">Intercompany credits</td><td className="text-right">{fmtINR(credit, true)}</td></tr>
              <tr className="font-semibold" style={{ color: s.ic_balanced ? "var(--pay)" : "var(--deny)" }}>
                <td className="pt-1.5">Difference</td>
                <td className="pt-1.5 text-right"><span className="ledger-total inline-block min-w-32">{fmtINR(debit - credit, true)}</span></td>
              </tr>
            </tbody>
          </table>
          <div className="mt-1.5 text-[11.5px] text-muted-foreground">Eliminated <span className="num text-foreground">{fmtINRShort(s.ic_eliminations_total)}</span> between group companies</div>
        </div>

        <div className="space-y-2 p-5">
          <div className="text-[15px] font-semibold">Every payment passed the guard</div>
          <div className="num text-[13px]">
            <div className="flex justify-between"><span className="text-muted-foreground">Payments released</span><span>{fmtInt(s.paid)}</span></div>
            <div className="flex justify-between"><span className="text-muted-foreground">With a Cedar allow in the trace</span><span>{fmtInt(s.paid - s.payments_without_guard_allow)}</span></div>
            <div className="flex justify-between font-semibold" style={{ color: s.payments_without_guard_allow ? "var(--deny)" : "var(--pay)" }}>
              <span>Without an allow</span><span>{fmtInt(s.payments_without_guard_allow)}</span>
            </div>
          </div>
          <button onClick={() => go("guard")} className="text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline">Read the policy and try to force a payment</button>
        </div>
      </section>

      {/* Run figures as one strip, not a row of cards. */}
      <section className="grid grid-cols-7 divide-x rounded-md border bg-card" aria-label="Run figures">
        <Cell2 label="Invoices" value={fmtInt(s.invoices)} sub={s.data} />
        <Cell2 label="Paid" value={fmtINRShort(s.paid_amount)} sub={`${fmtInt(s.paid)} invoices`} />
        <Cell2 label="Held" value={fmtInt(s.held)} sub="with a reason each" onClick={() => go("exceptions")} />
        <Cell2 label="Waiting sign-off" value={fmtInt(s.asked)} sub={`${fmtInt(s.signed_off)} signed so far`} onClick={() => go("signoff")} />
        <Cell2 label="Cost per invoice" value={fmtUSD(s.cost_usd_per_invoice, 4)} sub={`${fmtUSD(s.cost_usd_total, 4)} run total`} />
        <Cell2 label="Time per invoice" value={fmtMs(s.ms_per_invoice)} sub={s.wall_seconds !== null ? `${s.wall_seconds.toFixed(2)} s run` : undefined} />
        <Cell2 label="Model calls" value={fmtInt(s.model_calls)} sub={s.offline ? "offline: rules and templates" : "billed Bedrock calls"} />
      </section>

      <div className="grid grid-cols-12 gap-4">
        <Panel
          className="col-span-5"
          title="Holds by reason"
          aside={SEVERITY_ORDER.map((sv) => (
            <span key={sv} className="flex items-center gap-1"><Dot color={SEVERITY_VAR[sv]} />{SEVERITY_LABEL[sv]}</span>
          ))}
        >
          <ChartContainer config={{ count: { label: "Invoices" } }} className="aspect-auto w-full" style={{ height: Math.max(220, reasons.length * 30 + 20) }}>
            <BarChart data={reasons} layout="vertical" margin={{ left: 0, right: 92, top: 0, bottom: 0 }} barCategoryGap={6}>
              <XAxis type="number" hide />
              <YAxis type="category" dataKey="label" width={168} tickLine={false} axisLine={false} tick={{ fontSize: 12 }} />
              <Tooltip
                cursor={{ fill: "var(--muted)" }}
                content={({ active, payload }) => {
                  if (!active || !payload?.length) return null
                  const r = payload[0].payload as (typeof reasons)[number]
                  return <TipBox title={r.label} rows={[["Invoices", fmtInt(r.count)], ["Held amount", fmtINR(r.amount)], ["Code", <span className="id">{r.code}</span>]]} />
                }}
              />
              <Bar dataKey="count" radius={[0, 3, 3, 0]} isAnimationActive={false}>
                {reasons.map((r) => <Cell key={r.code} fill={SEVERITY_VAR[r.sev]} />)}
                <LabelList
                  dataKey="count"
                  position="right"
                  content={(p) => {
                    const { x, y, width, height, index } = p as { x: number; y: number; width: number; height: number; index: number }
                    const r = reasons[index]
                    return (
                      <text x={Number(x) + Number(width) + 6} y={Number(y) + Number(height) / 2 + 4} fontSize={11.5} className="num" fill="var(--foreground)">
                        {fmtInt(r.count)} <tspan fill="var(--muted-foreground)">{fmtINRShort(r.amount)}</tspan>
                      </text>
                    )
                  }}
                />
              </Bar>
            </BarChart>
          </ChartContainer>
          <p className="mt-2 text-[11.5px] text-muted-foreground">An invoice held for two reasons counts under both.</p>
        </Panel>

        <Panel className="col-span-7" title="Where the exceptions sit" aside={<span>GST state of the buying company</span>}>
          <IndiaTileMap states={b.by_state} companies={b.by_company} />
        </Panel>

        <Panel
          className="col-span-12"
          title="Decisions by company"
          aside={
            <>
              {(["payV", "holdV", "askV"] as const).map((k) => (
                <span key={k} className="flex items-center gap-1"><Dot color={decisionCfg[k].color as string} />{decisionCfg[k].label}</span>
              ))}
              <span className="ml-2 inline-flex rounded-[5px] border p-0.5" role="group" aria-label="Measure">
                {[false, true].map((v) => (
                  <button
                    key={String(v)}
                    onClick={() => setByAmount(v)}
                    aria-pressed={byAmount === v}
                    className={`h-5 rounded-[3px] px-2 text-[11px] ${byAmount === v ? "bg-secondary font-medium text-foreground" : "hover:text-foreground"}`}
                  >
                    {v ? "Amount ₹" : "Invoices"}
                  </button>
                ))}
              </span>
            </>
          }
        >
          <ChartContainer config={decisionCfg} className="aspect-auto h-[260px] w-full">
            <BarChart data={companies} margin={{ left: 4, right: 4, top: 4, bottom: 0 }} barCategoryGap="22%">
              <CartesianGrid vertical={false} strokeDasharray="2 3" />
              <XAxis dataKey="company_id" tickLine={false} axisLine={false} tick={{ fontSize: 11, fontFamily: "var(--font-mono)" }} interval={0} />
              <YAxis
                tickLine={false}
                axisLine={false}
                width={byAmount ? 64 : 32}
                tick={{ fontSize: 11 }}
                tickFormatter={(v: number) => (byAmount ? fmtINRShort(v) : fmtInt(v))}
              />
              <Tooltip
                cursor={{ fill: "var(--muted)" }}
                content={({ active, payload }) => {
                  if (!active || !payload?.length) return null
                  const c = payload[0].payload as (typeof companies)[number]
                  return (
                    <TipBox
                      title={<span><span className="id">{c.company_id}</span> {c.name}{c.state_code ? `, state ${c.state_code}` : ""}</span>}
                      rows={[
                        ["Paid", `${fmtInt(c.pay)} / ${fmtINRShort(c.paid_amount)}`, "var(--pay)"],
                        ["Held", `${fmtInt(c.hold)} / ${fmtINRShort(c.held_amount)}`, "var(--hold)"],
                        ["Sign-off", `${fmtInt(c.ask)} / ${fmtINRShort(c.ask_amount)}`, "var(--ask)"],
                      ]}
                    />
                  )
                }}
              />
              <Bar dataKey="payV" stackId="d" fill="var(--color-payV)" isAnimationActive={false} />
              <Bar dataKey="holdV" stackId="d" fill="var(--color-holdV)" isAnimationActive={false} />
              <Bar dataKey="askV" stackId="d" fill="var(--color-askV)" radius={[2, 2, 0, 0]} isAnimationActive={false} />
            </BarChart>
          </ChartContainer>
        </Panel>
      </div>
      {ic && !ic.balanced && <p className="text-sm text-destructive">Intercompany totals do not balance; see Intercompany.</p>}
    </div>
  )
}
