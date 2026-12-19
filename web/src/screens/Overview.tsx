import { useState, type ReactNode } from "react"
import { Bar, BarChart, CartesianGrid, Tooltip, XAxis, YAxis } from "recharts"
import { ChevronRight } from "lucide-react"
import { useRun } from "@/lib/store"
import { codeInfo, SEVERITY_LABEL, SEVERITY_ORDER, SEVERITY_VAR } from "@/lib/codes"
import { fmtDate, fmtInt, fmtINR, fmtINRShort, fmtMs, fmtUSD } from "@/lib/format"
import { buildChecklist, progressOf, type Task } from "@/lib/checklist"
import type { Go } from "@/lib/nav"
import { ChartContainer, type ChartConfig } from "@/components/ui/chart"
import { Skeleton } from "@/components/ui/skeleton"
import { Dot, Figure, FigureStrip, PageHeader, Panel, Segmented, StatusPill, ToneMark, TONE_VAR } from "@/components/bits"
import { IndiaTileMap } from "@/components/IndiaTileMap"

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

/** One segment per checklist task, in checklist order. The bar is the close: you can count what is left. */
function CloseBar({ tasks, go }: { tasks: Task[]; go: Go }) {
  return (
    <div className="flex gap-[3px]" role="list" aria-label="Checklist tasks">
      {tasks.map((t) => (
        <button
          key={t.id}
          role="listitem"
          onClick={() => go(t.screen)}
          title={`${t.area}: ${t.name}. ${t.status}`}
          aria-label={`${t.name}: ${t.status}`}
          className="group h-7 min-w-0 flex-1 rounded-[3px] outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1"
          style={
            t.tone === "done"
              ? { background: TONE_VAR.done }
              : t.tone === "neutral"
                ? { background: "repeating-linear-gradient(135deg, var(--muted) 0 4px, transparent 4px 7px)", boxShadow: "inset 0 0 0 1px var(--border)" }
                : { background: `color-mix(in oklab, ${TONE_VAR[t.tone]} 16%, var(--card))`, boxShadow: `inset 0 0 0 1.5px ${TONE_VAR[t.tone]}` }
          }
        />
      ))}
    </div>
  )
}

export default function Overview({ go }: { go: Go }) {
  const { summary: s, breakdown: b, exceptions: ex, cash, cashNotRun } = useRun()
  const [byAmount, setByAmount] = useState<"count" | "amount">("count")

  if (!s || !b) return <div className="grid gap-4"><Skeleton className="h-10 w-64" /><Skeleton className="h-40" /><Skeleton className="h-20" /><Skeleton className="h-80" /></div>

  const tasks = buildChecklist(s, ex, cash, cashNotRun)
  const prog = progressOf(tasks)
  const open = tasks.filter((t) => t.tone !== "done" && t.tone !== "neutral")
  const rank: Record<string, number> = { blocked: 0, open: 1, waiting: 2 }
  open.sort((x, y) => rank[x.tone] - rank[y.tone])

  const verdictOk = s.wrong_payments === 0 && s.payments_without_guard_allow === 0
  const reasons = b.holds_by_reason
    .map((r) => ({ ...r, label: codeInfo(r.code).label, sev: codeInfo(r.code).severity }))
    .sort((x, y) => SEVERITY_ORDER.indexOf(x.sev) - SEVERITY_ORDER.indexOf(y.sev) || y.count - x.count)
  const maxReason = Math.max(1, ...reasons.map((r) => r.count))
  const amt = byAmount === "amount"
  const companies = b.by_company.map((c) => ({
    ...c,
    payV: amt ? c.paid_amount : c.pay,
    holdV: amt ? c.held_amount : c.hold,
    askV: amt ? c.ask_amount : c.ask,
  }))
  const decisionCfg: ChartConfig = {
    payV: { label: "Paid", color: "var(--pay)" },
    holdV: { label: "Held", color: "var(--hold)" },
    askV: { label: "Sign-off", color: "var(--ask)" },
  }
  const debit = s.ic_totals ? s.ic_totals.debit_paise / 100 : 0
  const credit = s.ic_totals ? s.ic_totals.credit_paise / 100 : 0
  const period = cash ? `${fmtDate(cash.period.from)} to ${fmtDate(cash.period.to)}` : "1 Jul 2026 to 31 Dec 2026"

  return (
    <div className="grid gap-4">
      <PageHeader
        title="Close overview"
        meta={<>Period {period}{cash ? <>, cash snapshot {fmtDate(cash.period.snapshot)}</> : null}. Data <span className="id">{s.data}</span>, run <span className="id">{s.run_id}</span>.</>}
      />

      {/* Period header: progress of the close checklist and what stands in the way. */}
      <section className="grid rounded-md border bg-card lg:grid-cols-[1.4fr_1fr]" aria-label="Close progress">
        <div className="space-y-3 p-4 sm:p-5 lg:border-r">
          <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
            <span className="num text-[34px] leading-none font-semibold tracking-tight">{prog.done}<span className="text-muted-foreground"> of {prog.total}</span></span>
            <span className="text-[13px] text-muted-foreground">checklist tasks done{tasks.length > prog.total ? `, ${tasks.length - prog.total} not run` : ""}</span>
            <span className="num ml-auto text-[13px] font-medium">{prog.pct.toFixed(0)}%</span>
          </div>
          <CloseBar tasks={tasks} go={go} />
          <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11.5px] text-muted-foreground">
            {(["done", "blocked", "open", "waiting", "neutral"] as const).map((k) => {
              const n = tasks.filter((t) => t.tone === k).length
              if (!n) return null
              return <span key={k} className="flex items-center gap-1.5"><ToneMark tone={k} />{{ done: "Done", blocked: "Blocked", open: "Open", waiting: "Waiting on a controller", neutral: "Not run" }[k]} <span className="num text-foreground">{n}</span></span>
            })}
            <button onClick={() => go("checklist")} className="ml-auto inline-flex items-center gap-0.5 text-foreground underline-offset-2 hover:underline">Open checklist<ChevronRight className="size-3" /></button>
          </div>
        </div>
        <div className="border-t lg:border-t-0">
          <div className="flex h-10 items-center justify-between border-b px-4 text-[13px] font-semibold">
            Blockers and open items <span className="num text-xs font-normal text-muted-foreground">{open.length}</span>
          </div>
          {open.length ? (
            <ul className="divide-y">
              {open.slice(0, 5).map((t) => (
                <li key={t.id}>
                  <button onClick={() => go(t.screen)} className="flex w-full items-center gap-3 px-4 py-2 text-left hover:bg-muted/60 focus-visible:bg-muted focus-visible:outline-none">
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[13px]">{t.name}</span>
                      <span className="block truncate text-[11.5px] text-muted-foreground">{t.area}, {t.owner.toLowerCase()}: {t.detail}</span>
                    </span>
                    <StatusPill tone={t.tone}>{t.status}</StatusPill>
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="px-4 py-6 text-sm text-muted-foreground">Nothing open. Every task that ran is done.</p>
          )}
        </div>
      </section>

      {/* The close certificate: the three facts a controller must be able to sign. */}
      <section className="grid rounded-md border bg-card md:grid-cols-2 xl:grid-cols-[1.05fr_1.35fr_1fr]" aria-label="Close certificate">
        <div className="flex gap-5 border-b p-4 sm:p-5 md:border-r xl:border-b-0">
          <div className="num text-[56px] leading-[0.9] font-semibold tracking-tighter" style={{ color: verdictOk ? "var(--pay)" : "var(--deny)" }}>
            {s.wrong_payments ?? "—"}
          </div>
          <div className="min-w-0 space-y-1.5 pt-1">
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

        <div className="border-b p-4 sm:p-5 xl:border-r xl:border-b-0">
          <div className="mb-2 flex flex-wrap items-baseline justify-between gap-x-3">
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
                <td className="pt-1.5 text-right"><span className="ledger-total inline-block min-w-28">{fmtINR(debit - credit, true)}</span></td>
              </tr>
            </tbody>
          </table>
          <div className="mt-1.5 text-[11.5px] text-muted-foreground">Eliminated <span className="num text-foreground">{fmtINRShort(s.ic_eliminations_total)}</span> between group companies</div>
        </div>

        <div className="space-y-2 p-4 sm:p-5 md:col-span-2 xl:col-span-1">
          <div className="text-[15px] font-semibold">{s.payments_without_guard_allow ? "Payments without a guard allow" : "Every payment passed the guard"}</div>
          <div className="num text-[13px]">
            <div className="flex justify-between"><span className="text-muted-foreground">Payments released</span><span>{fmtInt(s.paid)}</span></div>
            <div className="flex justify-between"><span className="text-muted-foreground">With a Cedar allow in the trace</span><span>{fmtInt(s.paid - s.payments_without_guard_allow)}</span></div>
            <div className="flex justify-between font-semibold" style={{ color: s.payments_without_guard_allow ? "var(--deny)" : "var(--pay)" }}>
              <span>Without an allow</span><span>{fmtInt(s.payments_without_guard_allow)}</span>
            </div>
          </div>
          <button onClick={() => go("guard")} className="text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline">Try to force a payment past the guard</button>
        </div>
      </section>

      <FigureStrip className="grid-cols-2 sm:grid-cols-4 xl:grid-cols-7">
        <Figure label="Invoices" value={fmtInt(s.invoices)} sub={s.data} />
        <Figure label="Paid" value={fmtINRShort(s.paid_amount)} sub={`${fmtInt(s.paid)} invoices`} tone="done" />
        <Figure label="Held" value={fmtInt(s.held)} sub="with a reason each" onClick={() => go("exceptions")} tone="open" />
        <Figure label="Waiting sign-off" value={fmtInt(s.asked)} sub={`${fmtInt(s.signed_off)} signed so far`} onClick={() => go("signoff")} tone="waiting" />
        <Figure label="Cost per invoice" value={fmtUSD(s.cost_usd_per_invoice, 4)} sub={`${fmtUSD(s.cost_usd_total, 4)} run total`} />
        <Figure label="Time per invoice" value={fmtMs(s.ms_per_invoice)} sub={s.wall_seconds !== null ? `${s.wall_seconds.toFixed(2)} s run` : undefined} />
        <Figure label="Model calls" value={fmtInt(s.model_calls)} sub={s.offline ? "rules and templates" : "billed Bedrock calls"} className="col-span-2 sm:col-span-1" />
      </FigureStrip>

      <div className="grid gap-4 xl:grid-cols-12">
        <Panel
          className="xl:col-span-5"
          title="Holds by reason"
          aside={SEVERITY_ORDER.map((sv) => (
            <span key={sv} className="flex items-center gap-1"><Dot color={SEVERITY_VAR[sv]} />{SEVERITY_LABEL[sv]}</span>
          ))}
        >
          <ul className="space-y-1.5">
            {reasons.map((r) => (
              <li key={r.code} className="grid grid-cols-[minmax(0,10.5rem)_1fr_auto] items-center gap-3 text-[12.5px]" title={`${r.label}: ${fmtInt(r.count)} invoices, ${fmtINR(r.amount)} held`}>
                <span className="truncate">{r.label}</span>
                <span className="h-3.5 min-w-0">
                  <span className="block h-full rounded-r-[4px]" style={{ width: `${Math.max(2, (r.count / maxReason) * 100)}%`, background: SEVERITY_VAR[r.sev] }} />
                </span>
                <span className="num w-[7.5rem] text-right whitespace-nowrap">{fmtInt(r.count)} <span className="text-muted-foreground">{fmtINRShort(r.amount)}</span></span>
              </li>
            ))}
          </ul>
          {!reasons.length && <p className="text-sm text-muted-foreground">No invoice is held in this run.</p>}
          <p className="mt-3 text-[11.5px] text-muted-foreground">An invoice held for two reasons counts under both.</p>
        </Panel>

        <Panel className="xl:col-span-7" title="Where the exceptions sit" aside={<span>GST state of the buying company</span>}>
          <IndiaTileMap states={b.by_state} companies={b.by_company} />
        </Panel>

        <Panel
          className="xl:col-span-12"
          title="Decisions by company"
          aside={
            <>
              {(["payV", "holdV", "askV"] as const).map((k) => (
                <span key={k} className="flex items-center gap-1"><Dot color={decisionCfg[k].color as string} />{decisionCfg[k].label}</span>
              ))}
              <Segmented label="Measure" value={byAmount} onChange={setByAmount} options={[{ value: "count", label: "Invoices" }, { value: "amount", label: "Amount ₹" }]} />
            </>
          }
        >
          <div className="-mx-4 overflow-x-auto px-4">
            <ChartContainer config={decisionCfg} className="aspect-auto h-[260px] w-full min-w-[640px]">
              <BarChart data={companies} margin={{ left: 4, right: 4, top: 4, bottom: 0 }} barCategoryGap="22%">
                <CartesianGrid vertical={false} strokeDasharray="2 3" />
                <XAxis dataKey="company_id" tickLine={false} axisLine={false} tick={{ fontSize: 11, fontFamily: "var(--font-mono)" }} interval={0} />
                <YAxis tickLine={false} axisLine={false} width={amt ? 64 : 32} tick={{ fontSize: 11 }} tickFormatter={(v: number) => (amt ? fmtINRShort(v) : fmtInt(v))} />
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
                <Bar dataKey="payV" stackId="d" fill="var(--color-payV)" stroke="var(--card)" strokeWidth={1} isAnimationActive={false} />
                <Bar dataKey="holdV" stackId="d" fill="var(--color-holdV)" stroke="var(--card)" strokeWidth={1} isAnimationActive={false} />
                <Bar dataKey="askV" stackId="d" fill="var(--color-askV)" stroke="var(--card)" strokeWidth={1} radius={[3, 3, 0, 0]} isAnimationActive={false} />
              </BarChart>
            </ChartContainer>
          </div>
        </Panel>
      </div>
    </div>
  )
}
