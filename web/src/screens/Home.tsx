import type { ReactNode } from "react"
import { ArrowRight, Check, ChevronRight, Download } from "lucide-react"
import { useRun } from "@/lib/store"
import { fmtDate, fmtInt, fmtINR, fmtINRShort } from "@/lib/format"
import { buildChecklist, progressOf } from "@/lib/checklist"
import type { Go, ScreenId } from "@/lib/nav"
import { cn } from "@/lib/utils"
import { Button, buttonVariants } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { CountUp, ScreenSkeleton, StatusPill, type Tone } from "@/components/bits"
import { CashSplit, DecisionSplit, HeadlineRings } from "@/components/viz/Headline"

function Kpi({ label, value, sub, tone, onClick }: { label: string; value: ReactNode; sub: ReactNode; tone?: "good" | "bad" | "attention"; onClick?: () => void }) {
  const color = tone === "good" ? "var(--pay)" : tone === "bad" ? "var(--deny)" : tone === "attention" ? "var(--hold)" : undefined
  const Comp = onClick ? "button" : "div"
  return (
    <Comp
      onClick={onClick}
      className={cn(
        "flex min-w-0 flex-col gap-1 bg-card p-4 text-left transition-colors sm:gap-1.5 sm:px-6 sm:py-5",
        onClick && "outline-none hover:bg-muted/60 focus-visible:bg-muted focus-visible:shadow-[inset_2px_0_0_var(--ring)]",
      )}
    >
      <span className="text-[12.5px] text-muted-foreground sm:text-[13px]">{label}</span>
      <span className="display num text-[26px] leading-8 font-semibold sm:text-[36px] sm:leading-10" style={{ color }}><CountUp value={value} /></span>
      <span className="text-[12px] leading-[18px] text-muted-foreground sm:text-[12.5px] sm:leading-5">{sub}</span>
    </Comp>
  )
}

type Step = { label: string; off?: string }

function Flow({ steps }: { steps: Step[] }) {
  return (
    <ol className="flex flex-wrap items-center gap-x-1 gap-y-2" aria-label="Steps">
      {steps.map((s, i) => (
        <li key={s.label} className="flex items-center gap-1">
          {s.off ? (
            <Tooltip>
              <TooltipTrigger render={<span className="text-[12.5px] text-muted-foreground line-through decoration-dotted" />}>{s.label}</TooltipTrigger>
              <TooltipContent>{s.off}</TooltipContent>
            </Tooltip>
          ) : (
            <span className="text-[12.5px] font-medium text-foreground/80">{s.label}</span>
          )}
          {i < steps.length - 1 && <ChevronRight className="size-3.5 text-muted-foreground" aria-hidden />}
        </li>
      ))}
    </ol>
  )
}

function Stage({
  n, title, steps, tone, status, facts, cta, onOpen,
}: { n: number; title: string; steps: Step[]; tone: Tone; status: string; facts: [string, ReactNode][]; cta: string; onOpen: () => void }) {
  return (
    <Card className="viz-lift min-w-0">
      <CardHeader>
        <div className="flex items-center justify-between gap-3">
          <CardTitle className="flex items-baseline gap-2 text-[18px] font-semibold">
            <span className="display num text-[15px] text-muted-foreground">{n}</span>
            {title}
          </CardTitle>
          <StatusPill tone={tone}>{status}</StatusPill>
        </div>
        <CardDescription className="pt-2"><Flow steps={steps} /></CardDescription>
      </CardHeader>
      <CardContent className="flex-1">
        <dl className="divide-y text-[13px]">
          {facts.map(([k, v]) => (
            <div key={k} className="flex items-baseline justify-between gap-4 py-2">
              <dt className="text-muted-foreground">{k}</dt>
              <dd className="num text-right font-medium">{v}</dd>
            </div>
          ))}
        </dl>
      </CardContent>
      <CardFooter className="border-t bg-transparent">
        <Button variant="ghost" size="sm" className="-ml-2" onClick={onOpen}>{cta}<ArrowRight /></Button>
      </CardFooter>
    </Card>
  )
}

export default function Home({ go }: { go: Go }) {
  const { summary: s, exceptions: ex, cash, cashNotRun } = useRun()
  if (!s) return <ScreenSkeleton figures={3} rows={5} />

  const debit = s.ic_totals ? s.ic_totals.debit_paise / 100 : 0
  const credit = s.ic_totals ? s.ic_totals.credit_paise / 100 : 0
  const diff = debit - credit
  const waiting = s.held + s.asked + s.ic_exceptions + (cash?.wrong ?? 0)
  const tasks = buildChecklist(s, ex, cash, cashNotRun)
  const prog = progressOf(tasks)
  const open = tasks.filter((t) => t.tone === "blocked" || t.tone === "open" || t.tone === "waiting")
  const rank: Record<string, number> = { blocked: 0, open: 1, waiting: 2 }
  open.sort((a, b) => rank[a.tone] - rank[b.tone])
  const ok = s.wrong_payments === 0 && s.payments_without_guard_allow === 0 && s.ic_balanced
  const goTo = (id: ScreenId) => () => go(id)

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-8">
      <section className="enter max-w-4xl">
        <p className="num text-[13px] text-muted-foreground">
          Quarter ending 31 Dec 2026{cash && <>, cash snapshot {fmtDate(cash.period.snapshot)}</>}
        </p>
        <h1 className="display mt-2 text-[34px] leading-[38px] font-semibold sm:text-[44px] sm:leading-[48px]">
          {ok ? "The group's books are closed for day one." : "The close is not clean yet."}
        </h1>
        <p className="mt-3 text-[15px] leading-7 text-muted-foreground">
          {fmtInt(s.wrong_payments)} wrong payments, intercompany balanced to {fmtINR(diff, true)}, and{" "}
          <span className="num font-medium text-foreground">{fmtInt(waiting)}</span> exceptions sealed with a reason, waiting for the controller.
        </p>
      </section>

      <section aria-label="Headline numbers" className="enter-2 grid grid-cols-2 gap-px overflow-hidden rounded-md border bg-border lg:grid-cols-3">
        <Kpi label="Orders processed" value={cash ? fmtInt(cash.orders) : "—"} sub={cash ? `${fmtInt(cash.closed)} reached the bank with the right amount` : "Cash close has not run"} onClick={goTo("cash")} />
        <Kpi label="Invoices processed" value={fmtInt(s.invoices)} sub={`${fmtInt(s.paid)} paid, ${fmtInt(s.held)} held, ${fmtInt(s.asked)} for sign-off`} onClick={goTo("exceptions")} />
        <Kpi label="Paid to vendors" value={fmtINRShort(s.paid_amount)} sub={s.payments_without_guard_allow ? `${fmtInt(s.payments_without_guard_allow)} without a guard allow` : "Every payment carries a guard allow"} onClick={goTo("guard")} />
        <Kpi label="Wrong payments" value={fmtInt(s.wrong_payments)} tone={s.wrong_payments === 0 ? "good" : "bad"}
          sub={s.eval ? `${s.eval.planted_caught} of ${s.eval.planted_total} planted problems caught, ${s.eval.blockers} blockers` : "No labels in this folder"} />
        <Kpi label="Intercompany difference" value={fmtINR(diff, true)} tone={s.ic_balanced ? "good" : "bad"}
          sub={`${fmtInt(s.ic_eliminations)} eliminations, debits equal credits`} onClick={goTo("intercompany")} />
        <Kpi label="Waiting for the controller" value={fmtInt(waiting)} tone={waiting ? "attention" : "good"}
          sub={`${fmtInt(s.held)} held, ${fmtInt(s.asked)} sign-off, ${fmtInt(s.ic_exceptions)} intercompany${cash ? `, ${fmtInt(cash.wrong)} orders` : ""}`} onClick={goTo("checklist")} />
      </section>

      <section aria-label="Close rates" className="enter-3 grid gap-4">
        <HeadlineRings s={s} cash={cash} onOpen={(to) => go(to)} />
        <div className="grid gap-4 lg:grid-cols-2">
          <Card className="viz-lift gap-3 py-4">
            <CardHeader className="px-4 sm:px-5"><CardTitle className="text-[15px] font-semibold">Invoice decisions</CardTitle></CardHeader>
            <CardContent className="px-4 sm:px-5"><DecisionSplit s={s} /></CardContent>
          </Card>
          {cash && (
            <Card className="viz-lift gap-3 py-4">
              <CardHeader className="px-4 sm:px-5"><CardTitle className="text-[15px] font-semibold">Customer orders</CardTitle></CardHeader>
              <CardContent className="px-4 sm:px-5"><CashSplit cash={cash} /></CardContent>
            </Card>
          )}
        </div>
      </section>

      <section aria-label="How the close ran" className="enter-3 grid gap-4">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="text-[20px] font-semibold">How the close ran</h2>
          <span className="num text-[13px] text-muted-foreground">{prog.done} of {prog.total} checklist tasks done</span>
        </div>
        <div className="grid gap-4 lg:grid-cols-3">
          <Stage
            n={1} title="Payables" cta="Open payables exceptions" onOpen={goTo("exceptions")}
            steps={[{ label: "Invoice" }, { label: "PO" }, { label: "Receipt" }, { label: "Guard" }, { label: "Pay" }]}
            tone={s.wrong_payments === 0 ? (s.asked ? "waiting" : "done") : "blocked"}
            status={s.wrong_payments === 0 ? (s.asked ? "Sign-off waiting" : "Done") : "Wrong payment"}
            facts={[["Paid", `${fmtInt(s.paid)} invoices, ${fmtINRShort(s.paid_amount)}`], ["Held with a reason", fmtInt(s.held)], ["Waiting for sign-off", fmtInt(s.asked)]]}
          />
          <Stage
            n={2} title="Cash" cta="Open cash close" onOpen={goTo("cash")}
            steps={[{ label: "Order" }, { label: "Payment" }, { label: "Settlement" }, { label: "Bank" }]}
            tone={!cash ? "neutral" : cash.wrong ? "open" : "done"}
            status={!cash ? "Not run" : cash.wrong ? "Exceptions open" : "Done"}
            facts={cash
              ? [["Closed", `${fmtInt(cash.closed)} of ${fmtInt(cash.orders)}`], ["Pending, not yet due", fmtInt(cash.pending)], ["Wrong amount", fmtInt(cash.wrong)]]
              : [["Orders", "Cash close has not run"]]}
          />
          <Stage
            n={3} title="Close" cta="Open intercompany" onOpen={goTo("intercompany")}
            steps={[{ label: "Intercompany" }, { label: "Accruals", off: "Accruals are not built in this version" }, { label: "Sealed exception list" }]}
            tone={s.ic_balanced ? (s.ic_exceptions ? "open" : "done") : "blocked"}
            status={s.ic_balanced ? "Balanced" : "Not balanced"}
            facts={[["Eliminated", `${fmtInt(s.ic_eliminations)} refs, ${fmtINRShort(s.ic_eliminations_total)}`], ["Held from elimination", fmtInt(s.ic_exceptions)], ["Signed off so far", fmtInt(s.signed_off)]]}
          />
        </div>
      </section>

      {open.length > 0 && (
        <Card className="gap-0 py-0">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b px-5 py-3.5 sm:px-6">
            <CardTitle className="text-[16px] font-semibold">What needs you next</CardTitle>
            <div className="flex items-center gap-1">
              <a className={buttonVariants({ variant: "ghost", size: "sm" })} href="/api/close-pack" download><Download />Close pack</a>
              <Button variant="ghost" size="sm" onClick={goTo("checklist")}>Full checklist<ArrowRight /></Button>
            </div>
          </div>
          <ul className="divide-y">
            {open.slice(0, 4).map((t) => (
              <li key={t.id}>
                <button onClick={() => go(t.screen)} className="flex w-full items-center gap-4 px-5 py-3.5 text-left outline-none hover:bg-muted/50 focus-visible:bg-muted sm:px-6">
                  <span className="min-w-0 flex-1">
                    <span className="block text-[14px] font-medium">{t.name}</span>
                    <span className="block text-[12.5px] text-muted-foreground">{t.detail}</span>
                  </span>
                  <span className="hidden sm:inline-flex"><StatusPill tone={t.tone}>{t.status}</StatusPill></span>
                  <ChevronRight className="size-4 shrink-0 text-muted-foreground" />
                </button>
              </li>
            ))}
          </ul>
        </Card>
      )}
      {!open.length && (
        <p className="flex items-center gap-2 text-sm text-muted-foreground"><Check className="size-4" />Nothing waits for the controller.</p>
      )}
    </div>
  )
}
