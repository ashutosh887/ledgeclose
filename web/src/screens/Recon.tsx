import { useState } from "react"
import { ChevronLeft, ChevronRight } from "lucide-react"
import type { ReconTab } from "@/lib/api"
import { useRun } from "@/lib/store"
import { useCash, KIND_LABEL, reasonLabel } from "@/lib/cash"
import { fmtDay, fmtDiff, fmtInt, fmtINR, fmtINRShort, fmtPct } from "@/lib/format"
import type { Go } from "@/lib/nav"
import { cn } from "@/lib/utils"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Skeleton } from "@/components/ui/skeleton"
import { Button } from "@/components/ui/button"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Empty, Figure, FigureStrip, Meter, PageHeader, Panel, rowClass, rowKeys, Segmented, StatusPill, ToneMark, ScreenSkeleton } from "@/components/bits"
import { CashError, CashNotRun, OrderSheet } from "@/components/cash"
import { Shortfall } from "@/components/viz/Shortfall"

const PAGE = 50
const TAB_TONE = { matched: "done", pending: "open", wrong: "blocked" } as const
const TAB_LABEL: Record<ReconTab, string> = { matched: "Matched", pending: "Pending", wrong: "Wrong" }

export default function Recon({ go, params }: { go: Go; params: Record<string, string> }) {
  const { cash: c, cashNotRun, cashError, reload } = useRun()
  const srcs = useCash((api) => api.reconSources(), [])
  const pickable = srcs.data?.sources ?? []
  const [chosen, setChosen] = useState<string | null>(params.source ?? null)
  const source = chosen && pickable.some((p) => p.source === chosen) ? chosen : pickable[0]?.source ?? ""
  const [tab, setTab] = useState<ReconTab>(params.tab === "matched" || params.tab === "pending" ? params.tab : "wrong")
  const [page, setPage] = useState(0)
  const [open, setOpen] = useState<string | null>(null)

  const rec = useCash((api) => (source ? api.recon({ source, tab, limit: PAGE, offset: page * PAGE }) : Promise.resolve(null)), [source, tab, page])

  if (!c || !srcs.data) {
    if (cashNotRun) return <><PageHeader title="Reconciliations" /><CashNotRun go={go} what="Reconciliations" /></>
    if (cashError) return <><PageHeader title="Reconciliations" /><CashError error={cashError} retry={() => void reload()} /></>
    return <ScreenSkeleton figures={4} />
  }

  const pick = (s: string) => { setChosen(s); setPage(0); go("recon", { source: s, tab }) }
  const info = pickable.find((p) => p.source === source)
  const r = rec.data
  const total = r ? r.totals[tab] : 0
  const pages = Math.max(1, Math.ceil(total / PAGE))
  const items = pickable.map((p) => ({ value: p.source, label: p.source }))

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <PageHeader
        title="Reconciliations"
        meta={r ? <>{r.source} against {r.bank}. Each row pairs what the orders say should arrive with what the statement shows.</> : "Pick a source to reconcile against the bank statement."}
        actions={
          <div className="lg:hidden">
            <Select items={items} value={source} onValueChange={(v) => v && pick(v as string)}>
              <SelectTrigger size="sm" className="w-56" aria-label="Source"><SelectValue /></SelectTrigger>
              <SelectContent>{items.map((i) => <SelectItem key={i.value} value={i.value}>{i.label}</SelectItem>)}</SelectContent>
            </Select>
          </div>
        }
      />

      {pickable.length > 0 && (
        <Panel title="Expected minus received, by source" aside={<span>Click a source to reconcile it</span>}>
          <Shortfall sources={pickable} selected={source} onPick={pick} />
        </Panel>
      )}

      <div className="grid grid-cols-[minmax(0,1fr)] gap-4 lg:grid-cols-[240px_minmax(0,1fr)]">
        <Panel className="hidden self-start lg:block" title="Source" bodyClassName="p-1">
          <ul role="listbox" aria-label="Source" className="space-y-px">
            {pickable.map((p) => {
              const on = p.source === source
              return (
                <li key={p.source}>
                  <button
                    role="option"
                    aria-selected={on}
                    onClick={() => pick(p.source)}
                    className={cn("w-full rounded-[4px] px-3 py-2 text-left outline-none focus-visible:ring-2 focus-visible:ring-ring", on ? "bg-muted shadow-[inset_2px_0_0_var(--primary)]" : "hover:bg-muted/60")}
                  >
                    <span className="flex items-baseline justify-between gap-2">
                      <span className="truncate text-[13px] font-medium">{p.source}</span>
                      <span className="num text-[11.5px]" style={{ color: p.matched_pct >= 99 ? "var(--pay)" : p.matched_pct >= 95 ? "var(--hold)" : "var(--deny)" }}>{fmtPct(p.matched_pct)}</span>
                    </span>
                    <span className="mt-0.5 block text-[11.5px] text-muted-foreground">{KIND_LABEL[p.kind]}{p.missing_files ? `, ${p.missing_files} missing file${p.missing_files === 1 ? "" : "s"}` : ""}</span>
                  </button>
                </li>
              )
            })}
          </ul>
        </Panel>

        <div className="grid min-w-0 content-start gap-4">
          {info && (
            <FigureStrip className="grid-cols-2 md:grid-cols-4">
              <Figure label="Expected" value={fmtINRShort(info.expected)} sub={fmtINR(info.expected)} />
              <Figure label="Received" value={fmtINRShort(info.received)} sub={fmtDiff(info.received - info.expected)} />
              <Figure
                label="Matched"
                value={fmtPct(info.matched_pct)}
                sub={<Meter pct={info.matched_pct} className="mt-1 w-28" color={info.matched_pct >= 99 ? "var(--pay)" : info.matched_pct >= 95 ? "var(--hold)" : "var(--deny)"} />}
              />
              <Figure label="Files" value={`${fmtInt(info.missing_files)} missing`} sub={`${fmtInt(info.late_files)} late, ${fmtInt(info.duplicates)} duplicates`} tone={info.missing_files ? "blocked" : "done"} />
            </FigureStrip>
          )}

          <Panel
            bodyClassName="p-0"
            title={r ? <span>{r.source} to {r.bank}</span> : source}
            aside={
              <Segmented
                label="Rows"
                value={tab}
                onChange={(v) => { setTab(v); setPage(0) }}
                options={(["matched", "pending", "wrong"] as const).map((k) => ({ value: k, label: <><ToneMark tone={TAB_TONE[k]} />{TAB_LABEL[k]}</>, count: r?.totals[k] }))}
              />
            }
          >
            {rec.error && <div className="p-4"><CashError error={rec.error} retry={rec.reload} /></div>}
            {rec.notRun && <Empty>No reconciliation for {source} yet.</Empty>}
            {rec.loading && !r && <Skeleton className="m-4 h-72" />}
            {r && (
              <>
                <div className="max-h-[calc(100vh-330px)] min-h-[240px] overflow-auto">
                  <Table className="text-[13px]">
                    <TableHeader className="sticky top-0 z-10 bg-card shadow-[0_1px_0_var(--border)]">
                      <TableRow className="hover:bg-transparent">
                        <TableHead>Order or batch</TableHead>
                        <TableHead>Bank reference</TableHead>
                        <TableHead>Expected on</TableHead>
                        <TableHead className="text-right">Expected</TableHead>
                        <TableHead>Received on</TableHead>
                        <TableHead className="text-right">Received</TableHead>
                        <TableHead className="text-right">Difference</TableHead>
                        <TableHead>Status</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {r.rows.map((x) => (
                        <TableRow key={x.key} tabIndex={0} onClick={() => setOpen(x.key)} onKeyDown={rowKeys(() => setOpen(x.key))} className={rowClass}>
                          <TableCell className="id font-medium">{x.key}</TableCell>
                          <TableCell className="id text-muted-foreground">{x.ref ?? "—"}</TableCell>
                          <TableCell className="num whitespace-nowrap">{fmtDay(x.expected_date)}</TableCell>
                          <TableCell className="num text-right">{x.expected === null ? "—" : fmtINR(x.expected, true)}</TableCell>
                          <TableCell className="num whitespace-nowrap">{fmtDay(x.actual_date)}</TableCell>
                          <TableCell className="num text-right">{x.actual === null ? <span className="text-muted-foreground">not in statement</span> : fmtINR(x.actual, true)}</TableCell>
                          <TableCell className="num text-right font-medium" style={{ color: x.diff && Math.abs(x.diff) >= 0.005 ? "var(--deny)" : undefined }}>{fmtDiff(x.diff)}</TableCell>
                          <TableCell title={x.detail ?? undefined}>
                            <span className="flex items-center gap-2 whitespace-nowrap">
                              <StatusPill tone={TAB_TONE[x.status as ReconTab] ?? "neutral"}>{TAB_LABEL[x.status as ReconTab] ?? x.status}</StatusPill>
                              {x.status !== "matched" && x.reason && <span className="text-[11.5px] text-muted-foreground">{reasonLabel(x.reason)}</span>}
                            </span>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                  {!r.rows.length && <Empty>No {TAB_LABEL[tab].toLowerCase()} rows for {r.source}.</Empty>}
                </div>
                <div className="num flex items-center justify-between gap-3 border-t px-4 py-2 text-[12px] text-muted-foreground">
                  <span>{total ? `${fmtInt(page * PAGE + 1)}–${fmtInt(Math.min(total, (page + 1) * PAGE))} of ${fmtInt(total)}` : "0 rows"}</span>
                  <span className="flex items-center gap-1">
                    <Button variant="ghost" size="icon-xs" aria-label="Previous page" disabled={page === 0} onClick={() => setPage((p) => p - 1)}><ChevronLeft /></Button>
                    <span>Page {page + 1} of {pages}</span>
                    <Button variant="ghost" size="icon-xs" aria-label="Next page" disabled={page + 1 >= pages} onClick={() => setPage((p) => p + 1)}><ChevronRight /></Button>
                  </span>
                </div>
              </>
            )}
          </Panel>
          <p className="text-[11.5px] text-muted-foreground">Arrow keys move between rows; Enter opens the order's journey from sale to bank.</p>
        </div>
      </div>
      <OrderSheet orderId={open} onClose={() => setOpen(null)} />
    </div>
  )
}
