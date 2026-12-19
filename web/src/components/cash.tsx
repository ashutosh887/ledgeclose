import { useEffect, useState } from "react"
import { Loader2, Sparkles } from "lucide-react"
import type { CashExplain, CashOrder, CashStatus, HopStatus } from "@/lib/api"
import { cashApi, CASH_STATUS_LABEL, HOP_LABEL, reasonLabel, STAGE_LABEL } from "@/lib/cash"
import { fmtDate, fmtINR, fmtMs, fmtUSD } from "@/lib/format"
import type { Go } from "@/lib/nav"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Skeleton } from "@/components/ui/skeleton"
import { Button } from "@/components/ui/button"
import { StatusPill, ToneMark, type Tone } from "@/components/bits"
import { EvalScores } from "@/components/EvalScores"

export const CASH_TONE: Record<CashStatus, Tone> = { closed: "done", pending: "open", wrong: "blocked" }
const HOP_TONE: Record<HopStatus, Tone> = { ok: "done", missing: "blocked", mismatch: "blocked", pending: "open", duplicate: "open" }

export function CashStatusPill({ status }: { status: CashStatus | string }) {
  const s = status as CashStatus
  return <StatusPill tone={CASH_TONE[s] ?? "neutral"}>{CASH_STATUS_LABEL[s] ?? status}</StatusPill>
}

/** Shown when /api/cash/* answers 404. No numbers are made up to fill the space. */
export function CashNotRun({ go, what = "Cash close" }: { go: Go; what?: string }) {
  return (
    <section className="rounded-md border border-dashed bg-card px-6 py-12 text-center">
      <div className="mx-auto max-w-md space-y-2">
        <h2 className="text-[15px] font-semibold">{what === "Cash close" ? "Cash close has not run yet" : `${what}: cash close has not run yet`}</h2>
        <p className="text-[13px] leading-5 text-muted-foreground">
          This screen fills in once the order-to-cash pass has matched each order to its payment, settlement and bank credit.
          Run the close on a folder that holds the order, gateway, courier, store cash and bank files, then reload.
        </p>
        <div className="pt-2"><Button size="sm" variant="outline" onClick={() => go("run")}>Run on new data</Button></div>
      </div>
    </section>
  )
}

export function CashError({ error, retry }: { error: string; retry: () => void }) {
  return (
    <div className="rounded-md border border-destructive/40 bg-destructive/5 px-4 py-3 text-sm text-destructive">
      Could not read the cash close: {error}. <button className="underline underline-offset-2" onClick={retry}>Try again</button>
    </div>
  )
}

/** Evidence drawer: the order's journey from sale to bank, one hop per source file. */
export function OrderSheet({ orderId, onClose }: { orderId: string | null; onClose: () => void }) {
  const [order, setOrder] = useState<CashOrder | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [ai, setAi] = useState<CashExplain | null>(null)
  const [aiBusy, setAiBusy] = useState(false)
  const [aiErr, setAiErr] = useState<string | null>(null)

  useEffect(() => {
    if (!orderId) return
    setOrder(null); setErr(null); setAi(null); setAiErr(null)
    cashApi().then((c) => c.order(orderId)).then(setOrder, (e: Error) => setErr(e.name === "NotRunError" ? `No journey found for ${orderId}.` : e.message))
  }, [orderId])

  const ask = async () => {
    if (!order) return
    setAiBusy(true); setAiErr(null)
    try { setAi(await (await cashApi()).explain(order.order_id)) } catch (e) { setAiErr((e as Error).message) } finally { setAiBusy(false) }
  }

  return (
    <Sheet open={!!orderId} onOpenChange={(o) => !o && onClose()}>
      <SheetContent side="right" className="w-full gap-0 p-0 data-[side=right]:w-full data-[side=right]:sm:max-w-[600px]">
        <SheetHeader className="border-b px-5 py-4">
          <SheetTitle className="flex flex-wrap items-center gap-3 pr-8">
            <span className="id text-[15px]">{orderId}</span>
            {order && <CashStatusPill status={order.status} />}
          </SheetTitle>
          <SheetDescription render={<div />} className="text-xs">
            {order ? <>{order.channel} order, {order.hops.length} hops from sale to bank</> : "Order journey"}
          </SheetDescription>
        </SheetHeader>
        <ScrollArea className="min-h-0 flex-1">
          <div className="space-y-5 px-5 py-5 sm:px-6">
            {err && <p className="text-sm text-destructive">{err}</p>}
            {!order && !err && <div className="space-y-3"><Skeleton className="h-16" /><Skeleton className="h-72" /></div>}
            {order && (
              <>
                <div className="rounded-lg bg-muted/60 p-4">
                  <div className="mb-1 text-[12px] font-medium">Why, in plain words</div>
                  <p className="text-[13px] leading-5">{order.explanation || "No exception on this order."}</p>
                  {order.reasons.length > 0 && (
                    <div className="mt-2 flex flex-wrap gap-1">
                      {order.reasons.map((r) => <StatusPill key={r} tone={order.status === "wrong" ? "blocked" : "open"} title={r}>{reasonLabel(r)}</StatusPill>)}
                    </div>
                  )}
                </div>

                <div className="rounded-lg border p-4">
                  <div className="flex items-center justify-between gap-3">
                    <div className="text-[12px] font-medium">Explanation from the model</div>
                    <Button variant="outline" size="sm" onClick={() => void ask()} disabled={aiBusy || !!ai}>
                      {aiBusy ? <Loader2 className="animate-spin" /> : <Sparkles />}
                      {aiBusy ? "Asking" : ai ? "Answered" : "Ask the model"}
                    </Button>
                  </div>
                  {aiErr && <p className="mt-2 text-[12px] text-destructive">{aiErr}</p>}
                  {ai && (
                    <>
                      <p className="mt-2 text-[13px] leading-5">{ai.text}</p>
                      <div className="num mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-muted-foreground">
                        <span>{ai.source === "model" ? ai.model : "template (model unavailable)"}</span>
                        <span>{fmtMs(ai.latency_ms)}</span>
                        <span>{fmtUSD(ai.cost_usd, 5)}</span>
                      </div>
                      <EvalScores evaluation={ai.evaluation} />
                    </>
                  )}
                </div>

                <ol aria-label="Journey">
                  {order.hops.map((h, i) => {
                    const tone = HOP_TONE[h.status] ?? "neutral"
                    const last = i === order.hops.length - 1
                    return (
                      <li key={i} className="grid grid-cols-[18px_1fr] gap-3">
                        <div className="flex flex-col items-center pt-1">
                          <ToneMark tone={tone} size={10} />
                          {!last && <span className="mt-1 w-px flex-1 bg-border" />}
                        </div>
                        <div className="mb-4 min-w-0">
                          <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                            <span className="text-[13px] font-medium">{STAGE_LABEL[h.stage] ?? h.stage} <span className="font-normal text-muted-foreground">{h.source}</span></span>
                            <StatusPill tone={tone}>{HOP_LABEL[h.status] ?? h.status}</StatusPill>
                          </div>
                          <dl className="mt-1.5 grid grid-cols-[5.5rem_1fr] gap-x-3 gap-y-0.5 text-[12px]">
                            <dt className="text-muted-foreground">Reference</dt><dd className="id truncate">{h.ref ?? "—"}</dd>
                            <dt className="text-muted-foreground">Date</dt><dd className="num">{fmtDate(h.date)}</dd>
                            <dt className="text-muted-foreground">Amount</dt><dd className="num">{h.amount === null ? "—" : fmtINR(h.amount, true)}</dd>
                            <dt className="text-muted-foreground">File</dt><dd className="id truncate" title={h.file ?? undefined}>{h.file ?? "not received"}</dd>
                          </dl>
                          {h.detail && <p className="mt-1 text-[12px] leading-5" style={{ color: tone === "blocked" ? "var(--deny)" : undefined }}>{h.detail}</p>}
                        </div>
                      </li>
                    )
                  })}
                </ol>
              </>
            )}
          </div>
        </ScrollArea>
      </SheetContent>
    </Sheet>
  )
}
