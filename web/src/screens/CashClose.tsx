import { useMemo, useState } from "react"
import { ChevronLeft, ChevronRight, X } from "lucide-react"
import type { CashSummary } from "@/lib/api"
import { useRun } from "@/lib/store"
import { useCash, CASH_STATUS_VAR, KIND_LABEL, reasonLabel } from "@/lib/cash"
import { fmtDate, fmtDay, fmtDiff, fmtInt, fmtINR, fmtINRShort, fmtPct, fmtUSD } from "@/lib/format"
import type { Go } from "@/lib/nav"
import { cn } from "@/lib/utils"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Skeleton } from "@/components/ui/skeleton"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Dot, Empty, Figure, FigureStrip, Meter, PageHeader, Panel, rowClass, rowKeys, Segmented, StackBar, ScreenSkeleton } from "@/components/bits"
import { CashError, CashNotRun, OrderSheet } from "@/components/cash"
import { Ring } from "@/components/viz/Ring"
import { DailyOpen } from "@/components/viz/DailyOpen"

const PAGE = 25
const WEEKDAYS = ["M", "T", "W", "T", "F", "S", "S"]

/** Open-share bins for open days: one hue (amber), light to dark. Closed days are green. */
const OPEN_BINS = [
  { max: 0.01, mix: 36, label: "under 1%" },
  { max: 0.05, mix: 55, label: "1–5%" },
  { max: 0.15, mix: 76, label: "5–15%" },
  { max: Infinity, mix: 100, label: "15% and over" },
]
const openFill = (share: number) => `color-mix(in oklab, var(--hold) ${OPEN_BINS.find((b) => share < b.max)!.mix}%, var(--card))`

function Calendar({ days, selected, onPick }: { days: CashSummary["by_day"]; selected: string | null; onPick: (d: string | null) => void }) {
  const [hover, setHover] = useState<CashSummary["by_day"][number] | null>(null)
  const months = useMemo(() => {
    const byDate = new Map(days.map((d) => [d.date, d]))
    if (!days.length) return []
    const first = new Date(`${days[0].date.slice(0, 7)}-01T00:00:00Z`)
    const last = new Date(`${days[days.length - 1].date}T00:00:00Z`)
    const out: { key: string; label: string; cells: (CashSummary["by_day"][number] | { date: string; empty: true } | null)[] }[] = []
    for (let m = new Date(first); m <= last; m.setUTCMonth(m.getUTCMonth() + 1)) {
      const y = m.getUTCFullYear(), mo = m.getUTCMonth()
      const n = new Date(Date.UTC(y, mo + 1, 0)).getUTCDate()
      const lead = (new Date(Date.UTC(y, mo, 1)).getUTCDay() + 6) % 7
      const cells: (typeof out)[number]["cells"] = Array.from({ length: lead }, () => null)
      for (let d = 1; d <= n; d++) {
        const iso = `${y}-${String(mo + 1).padStart(2, "0")}-${String(d).padStart(2, "0")}`
        cells.push(byDate.get(iso) ?? { date: iso, empty: true })
      }
      out.push({ key: `${y}-${mo}`, label: new Intl.DateTimeFormat("en-IN", { month: "short", year: "numeric", timeZone: "UTC" }).format(m), cells })
    }
    return out
  }, [days])
  const closedDays = days.filter((d) => d.state === "closed").length

  return (
    <div className="space-y-3">
      <div className="grid grid-cols-2 gap-x-5 gap-y-4 sm:grid-cols-3 xl:grid-cols-6 xl:gap-x-4">
        {months.map((m) => (
          <div key={m.key} className="min-w-0">
            <div className="mb-1.5 text-[12px] font-medium">{m.label}</div>
            <div className="grid grid-cols-7 gap-[3px]">
              {WEEKDAYS.map((w, i) => <div key={i} className="text-center text-[9.5px] text-muted-foreground">{w}</div>)}
              {m.cells.map((c, i) => {
                if (!c) return <div key={i} />
                if ("empty" in c) return <div key={i} className="aspect-square rounded-[2px] border border-dashed border-border" title={`${fmtDate(c.date)}: no orders in this snapshot`} />
                const total = c.closed + c.pending + c.wrong
                const share = total ? (c.pending + c.wrong) / total : 0
                const sel = selected === c.date
                return (
                  <button
                    key={i}
                    onClick={() => onPick(sel ? null : c.date)}
                    onMouseEnter={() => setHover(c)}
                    onMouseLeave={() => setHover(null)}
                    onFocus={() => setHover(c)}
                    onBlur={() => setHover(null)}
                    aria-pressed={sel}
                    aria-label={`${fmtDate(c.date)}: ${c.state}, ${c.pending} pending, ${c.wrong} wrong`}
                    className={cn("aspect-square rounded-[2px] outline-none focus-visible:ring-2 focus-visible:ring-ring", sel && "ring-2 ring-foreground ring-offset-1 ring-offset-card")}
                    style={{ background: c.state === "closed" ? "var(--pay)" : openFill(share) }}
                  >
                    {c.wrong > 0 && <span className="mx-auto block size-1 rounded-full bg-card" aria-hidden />}
                  </button>
                )
              })}
            </div>
          </div>
        ))}
      </div>
      <div className="flex min-h-9 flex-wrap items-center justify-between gap-x-4 gap-y-2 border-t pt-2.5 text-[11.5px] text-muted-foreground">
        {hover ? (
          <span className="num text-foreground">
            <span className="font-medium">{fmtDate(hover.date)}</span>{" "}
            <span className="text-muted-foreground">{hover.state === "closed" ? "closed" : "open"}:</span> {fmtInt(hover.closed)} closed, {fmtInt(hover.pending)} pending, {fmtInt(hover.wrong)} wrong
          </span>
        ) : (
          <span className="num"><span className="text-foreground">{fmtInt(closedDays)}</span> of {fmtInt(days.length)} business days closed. Click a day to list its open orders.</span>
        )}
        <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="flex items-center gap-1"><span className="size-2.5 rounded-[2px]" style={{ background: "var(--pay)" }} />Closed</span>
          <span className="flex items-center gap-1">Open, share not closed
            {OPEN_BINS.map((b) => <span key={b.label} className="size-2.5 rounded-[2px]" style={{ background: `color-mix(in oklab, var(--hold) ${b.mix}%, var(--card))` }} title={b.label} />)}
          </span>
          <span className="flex items-center gap-1"><span className="flex size-2.5 items-center justify-center rounded-[2px] bg-[var(--hold)]"><span className="size-1 rounded-full bg-card" /></span>Has a wrong order</span>
        </span>
      </div>
    </div>
  )
}

export default function CashClose({ go, params }: { go: Go; params: Record<string, string> }) {
  const { cash: c, cashNotRun, cashError, reload } = useRun()
  const [status, setStatus] = useState<"wrong" | "pending">(params.status === "pending" ? "pending" : "wrong")
  const [day, setDay] = useState<string | null>(params.day ?? null)
  const [source, setSource] = useState<string | null>(params.source ?? null)
  const [reason, setReason] = useState<string | null>(params.reason ?? null)
  const [page, setPage] = useState(0)
  const [open, setOpen] = useState<string | null>(params.order ?? null)
  const [tab, setTab] = useState<string>(params.order || params.day || params.reason || params.status ? "orders" : "days")

  const ex = useCash(
    (api) => api.exceptions({ status, day: day ?? undefined, source: source ?? undefined, reason: reason ?? undefined, limit: PAGE, offset: page * PAGE }),
    [status, day, source, reason, page, c],
  )

  if (!c) {
    if (cashNotRun) return <><PageHeader title="Cash close" /><CashNotRun go={go} /></>
    if (cashError) return <><PageHeader title="Cash close" /><CashError error={cashError} retry={() => void reload()} /></>
    return <ScreenSkeleton figures={4} />
  }

  const setF = (f: () => void) => { f(); setPage(0); setTab("orders") }
  const filters = [
    day && { k: "day", label: `Day ${fmtDay(day)}`, clear: () => setF(() => setDay(null)) },
    source && { k: "source", label: source, clear: () => setF(() => setSource(null)) },
    reason && { k: "reason", label: reasonLabel(reason), clear: () => setF(() => setReason(null)) },
  ].filter(Boolean) as { k: string; label: string; clear: () => void }[]

  const closedPct = c.orders ? (c.closed / c.orders) * 100 : 0
  const maxReason = Math.max(1, ...c.by_reason.map((r) => r.count))
  const maxOpen = Math.max(1, ...c.by_channel.map((ch) => ch.pending + ch.wrong))
  const sources = [...c.by_source].sort((a, b) => Number(a.kind === "bank") - Number(b.kind === "bank") || b.expected - a.expected)
  const totalPages = ex.data ? Math.max(1, Math.ceil(ex.data.total / PAGE)) : 1

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <PageHeader
        title="Cash close"
        meta={<span className="num">Orders from {fmtDate(c.period.from)} to {fmtDate(c.period.to)}, snapshot {fmtDate(c.period.snapshot)}. Each order is followed from sale to bank credit. {fmtInt(c.model_calls)} model calls, {fmtUSD(c.cost_usd, 4)}.</span>}
        actions={<Button size="sm" variant="outline" onClick={() => go("recon")}>Open reconciliations</Button>}
      />

      <FigureStrip className="grid-cols-2 lg:grid-cols-4">
        <Figure label="Orders" value={fmtInt(c.orders)} sub={`${closedPct.toFixed(1)}% closed`} />
        <Figure label="Closed" value={fmtInt(c.closed)} sub={fmtINRShort(c.amount.closed)} tone="done" />
        <Figure label="Pending" value={fmtInt(c.pending)} sub={`${fmtINRShort(c.amount.pending)} not yet in bank`} tone="open" onClick={() => setF(() => setStatus("pending"))} />
        <Figure label="Wrong" value={fmtInt(c.wrong)} sub={`${fmtINRShort(c.amount.wrong)} received differs`} tone="blocked" onClick={() => setF(() => setStatus("wrong"))} />
      </FigureStrip>

      <div className="grid grid-cols-[minmax(0,1fr)] gap-4 xl:grid-cols-12">
        <div className="grid gap-3 sm:grid-cols-2 xl:col-span-4 xl:grid-cols-1">
          <Ring label="Orders closed" value={c.closed} total={c.orders} color="var(--pay)" sub={`${fmtInt(c.closed)} of ${fmtInt(c.orders)} orders`} />
          <Ring
            label="Order value closed" value={c.amount.closed} total={c.amount.closed + c.amount.pending + c.amount.wrong} color="var(--chart-3)" delay={100}
            sub={`${fmtINRShort(c.amount.closed)} of ${fmtINRShort(c.amount.closed + c.amount.pending + c.amount.wrong)}`}
          />
        </div>
        <Panel
          className="viz-lift xl:col-span-8"
          title="Orders not closed, by order day"
          aside={(["pending", "wrong"] as const).map((k) => <span key={k} className="flex items-center gap-1"><Dot color={CASH_STATUS_VAR[k]} />{k[0].toUpperCase() + k.slice(1)}</span>)}
        >
          <DailyOpen days={c.by_day} height={200} />
        </Panel>
      </div>

      <Tabs value={tab} onValueChange={(v) => setTab(v as string)} className="gap-4">
        <div className="-mx-4 min-w-0 overflow-x-auto px-4 sm:mx-0 sm:px-0">
          <TabsList>
            <TabsTrigger value="days">Days and channels</TabsTrigger>
            <TabsTrigger value="sources">Sources<Badge variant="secondary" className="num ml-1">{c.by_source.length}</Badge></TabsTrigger>
            <TabsTrigger value="orders">Orders not closed<Badge variant="secondary" className="num ml-1">{fmtInt(c.pending + c.wrong)}</Badge></TabsTrigger>
          </TabsList>
        </div>
      <TabsContent value="days">
      <div className="grid grid-cols-[minmax(0,1fr)] items-start gap-6 xl:grid-cols-12">
        <Panel className="xl:col-span-8" title="Business days" aside={<span>Closed when every order of the day reached the bank with the right amount</span>}>
          <Calendar days={c.by_day} selected={day} onPick={(d) => setF(() => setDay(d))} />
        </Panel>

        <Panel
          className="xl:col-span-4"
          title="By channel"
          aside={(["pending", "wrong"] as const).map((k) => <span key={k} className="flex items-center gap-1"><Dot color={CASH_STATUS_VAR[k]} />{k[0].toUpperCase() + k.slice(1)}</span>)}
        >
          <ul className="space-y-4">
            {c.by_channel.map((ch) => {
              const n = ch.closed + ch.pending + ch.wrong
              const openN = ch.pending + ch.wrong
              return (
                <li key={ch.channel} className="space-y-1.5">
                  <div className="flex items-baseline justify-between gap-3">
                    <span className="text-[13px] font-medium">{ch.channel}</span>
                    <span className="num text-[12px] text-muted-foreground"><span className="text-foreground">{fmtINRShort(ch.amount)}</span>, {fmtInt(n)} orders, {n ? ((ch.closed / n) * 100).toFixed(1) : "0"}% closed</span>
                  </div>
                  <div className="h-2.5">
                    <StackBar
                      height={10}
                      className="h-full"
                      parts={[
                        { value: ch.pending, color: CASH_STATUS_VAR.pending, label: "Pending" },
                        { value: ch.wrong, color: CASH_STATUS_VAR.wrong, label: "Wrong" },
                      ]}
                      widthPct={(openN / maxOpen) * 100}
                    />
                  </div>
                  <div className="num flex gap-3 text-[11.5px] text-muted-foreground">
                    <span>{fmtInt(ch.pending)} pending</span><span>{fmtInt(ch.wrong)} wrong</span>
                  </div>
                </li>
              )
            })}
          </ul>
          <p className="mt-4 text-[11.5px] leading-4 text-muted-foreground">Bars show orders not closed, scaled to the channel with the most. Web is the online store; COCO stores are company owned, FOFO stores franchise owned.</p>
        </Panel>
      </div>
      </TabsContent>

      <TabsContent value="sources">
      <Panel bodyClassName="p-0" title="By source" description="Expected from the orders against what each source reports received. Open a source to reconcile it.">
        <Table className="text-[13px]">
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead className="pl-5 sm:pl-6">Source</TableHead>
              <TableHead className="text-right">Expected</TableHead>
              <TableHead className="text-right">Received</TableHead>
              <TableHead className="min-w-[140px]">Matched</TableHead>
              <TableHead className="pr-5 sm:pr-6">File issues</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {sources.map((x) => {
              const diff = x.received - x.expected
              const goRecon = () => go("recon", { source: x.source })
              return (
                <TableRow key={x.source} tabIndex={0} onClick={goRecon} onKeyDown={rowKeys(goRecon)} className={rowClass}>
                  <TableCell className="py-3 pl-5 sm:pl-6"><span className="block font-medium">{x.source}</span><span className="block text-[11.5px] text-muted-foreground">{KIND_LABEL[x.kind] ?? x.kind}</span></TableCell>
                  <TableCell className="num text-right">{fmtINR(x.expected)}</TableCell>
                  <TableCell className="num text-right">{fmtINR(x.received)}{Math.abs(diff) >= 1 && <span className="block text-[11.5px] text-[var(--deny)]">{fmtDiff(diff)}</span>}</TableCell>
                  <TableCell>
                    <div className="flex items-center gap-2">
                      <Meter pct={x.matched_pct} color={x.matched_pct >= 99 ? "var(--pay)" : x.matched_pct >= 95 ? "var(--hold)" : "var(--deny)"} className="w-20" />
                      <span className="num text-[12px]">{fmtPct(x.matched_pct)}</span>
                    </div>
                  </TableCell>
                  <TableCell className="num pr-5 text-[12.5px] whitespace-nowrap sm:pr-6">
                    {!x.missing_files && !x.late_files && !x.duplicates ? <span className="text-muted-foreground">None</span> : (
                      <span className="flex flex-wrap gap-x-2">
                        {x.missing_files > 0 && <span className="font-medium text-[var(--deny)]">{fmtInt(x.missing_files)} missing</span>}
                        {x.late_files > 0 && <span className="text-[var(--hold)]">{fmtInt(x.late_files)} late</span>}
                        {x.duplicates > 0 && <span className="text-[var(--hold)]">{fmtInt(x.duplicates)} duplicate</span>}
                      </span>
                    )}
                  </TableCell>
                </TableRow>
              )
            })}
          </TableBody>
        </Table>
      </Panel>
      </TabsContent>

      <TabsContent value="orders">
      <div className="grid grid-cols-[minmax(0,1fr)] items-start gap-6 xl:grid-cols-12">
        <Panel className="xl:col-span-4" title="Why orders are not closed" aside={<span>Click to filter</span>}>
          <ul className="space-y-1">
            {c.by_reason.map((r) => {
              const on = reason === r.reason
              return (
                <li key={r.reason}>
                  <button
                    onClick={() => setF(() => setReason(on ? null : r.reason))}
                    aria-pressed={on}
                    className={cn("grid w-full grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 rounded-[4px] px-2 py-1.5 text-left text-[12.5px] outline-none hover:bg-muted/60 focus-visible:ring-2 focus-visible:ring-ring", on && "bg-muted")}
                  >
                    <span className="truncate">{reasonLabel(r.reason)}</span>
                    <span className="num text-right whitespace-nowrap">{fmtInt(r.count)} <span className="text-muted-foreground">{fmtINRShort(r.amount)}</span></span>
                    <span className="col-span-2 h-1.5">
                      <span className="block h-full rounded-r-[3px]" style={{ width: `${Math.max(2, (r.count / maxReason) * 100)}%`, background: "var(--process)" }} />
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
          {!c.by_reason.length && <p className="text-sm text-muted-foreground">Every order closed.</p>}
        </Panel>

        <Panel
          className="xl:col-span-8"
          bodyClassName="p-0"
          title={<span className="num">{ex.data ? fmtInt(ex.data.total) : "…"} {status} orders</span>}
          aside={
            <>
              {filters.map((f) => (
                <button key={f.k} onClick={f.clear} className="inline-flex h-6 items-center gap-1 rounded-sm border bg-muted/50 px-1.5 text-[11.5px] text-foreground hover:bg-muted" aria-label={`Remove filter ${f.label}`}>
                  {f.label}<X className="size-3" />
                </button>
              ))}
              <Segmented label="Status" value={status} onChange={(v) => setF(() => setStatus(v))} options={[{ value: "wrong", label: "Wrong" }, { value: "pending", label: "Pending" }]} />
            </>
          }
        >
          {ex.error && <div className="p-4"><CashError error={ex.error} retry={ex.reload} /></div>}
          {ex.notRun && <Empty>The exceptions list is not available yet.</Empty>}
          {ex.data && (
            <>
              <div className="max-h-[560px] overflow-auto">
                <Table className="text-[13px]">
                  <TableHeader className="sticky top-0 z-10 bg-card shadow-[0_1px_0_var(--border)]">
                    <TableRow className="hover:bg-transparent">
                      <TableHead className="pl-5 sm:pl-6">Order</TableHead>
                      <TableHead>Day</TableHead>
                      <TableHead>Reason</TableHead>
                      <TableHead className="pr-5 text-right sm:pr-6">Difference</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {ex.data.rows.map((r) => (
                      <TableRow key={r.order_id} tabIndex={0} onClick={() => setOpen(r.order_id)} onKeyDown={rowKeys(() => setOpen(r.order_id))} className={cn(rowClass, "align-top")}>
                        <TableCell className="py-3 pl-5 sm:pl-6"><span className="id block font-medium">{r.order_id}</span><span className="block text-[11.5px] text-muted-foreground">{r.source}, {r.channel}</span></TableCell>
                        <TableCell className="num whitespace-nowrap">{fmtDay(r.day)}</TableCell>
                        <TableCell className="min-w-[120px] whitespace-normal">{reasonLabel(r.reason)}</TableCell>
                        <TableCell className="num pr-5 text-right font-medium whitespace-nowrap sm:pr-6" style={{ color: r.diff && Math.abs(r.diff) >= 0.005 ? "var(--deny)" : undefined }}>{r.actual === null ? <span className="font-normal text-muted-foreground">not received</span> : fmtDiff(r.diff)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
                {!ex.data.rows.length && <Empty>No {status} order matches these filters.</Empty>}
              </div>
              <div className="num flex items-center justify-between gap-3 border-t px-4 py-2 text-[12px] text-muted-foreground">
                <span>{ex.data.total ? `${fmtInt(page * PAGE + 1)}–${fmtInt(Math.min(ex.data.total, (page + 1) * PAGE))} of ${fmtInt(ex.data.total)}` : "0 rows"}</span>
                <span className="flex items-center gap-1">
                  <Button variant="ghost" size="icon-xs" aria-label="Previous page" disabled={page === 0} onClick={() => setPage((p) => p - 1)}><ChevronLeft /></Button>
                  <span>Page {page + 1} of {totalPages}</span>
                  <Button variant="ghost" size="icon-xs" aria-label="Next page" disabled={page + 1 >= totalPages} onClick={() => setPage((p) => p + 1)}><ChevronRight /></Button>
                </span>
              </div>
            </>
          )}
          {ex.loading && !ex.data && <Skeleton className="m-4 h-64" />}
        </Panel>
      </div>
      </TabsContent>
      </Tabs>
      <OrderSheet orderId={open} onClose={() => setOpen(null)} />
    </div>
  )
}
