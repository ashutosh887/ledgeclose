import { useEffect, useState } from "react"
import { api, emailOutcome, type Explain, type Trace, type TraceStep, type VendorDraft } from "@/lib/api"
import { toast } from "sonner"
import { stepLabel, splitCodes } from "@/lib/codes"
import { fmtINR, fmtMs, fmtUSD } from "@/lib/format"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Skeleton } from "@/components/ui/skeleton"
import { DecisionBadge, ReasonBadge, Verdict } from "@/components/bits"
import { Button } from "@/components/ui/button"
import { EvalScores } from "@/components/EvalScores"
import { Loader2, Mail, Sparkles } from "lucide-react"

type Tone = "pass" | "fail" | "neutral" | "warn"

function tone(s: TraceStep): Tone {
  const st = s.status
  if (s.step === "guard") return s.output.allowed ? "pass" : "fail"
  if (s.step === "verifier") return s.output.agrees ? "pass" : "warn"
  if (s.step === "detect_instruction") return s.output.instruction ? "fail" : "pass"
  if (st === "pass") return "pass"
  if (st.startsWith("fail")) return "fail"
  return "neutral"
}

const TONE_VAR: Record<Tone, string> = { pass: "var(--pay)", fail: "var(--deny)", warn: "var(--hold)", neutral: "var(--process)" }

function summarise(s: TraceStep): string {
  const o = s.output as Record<string, unknown>
  if (s.step === "explain_hold") return ""
  if (s.step === "decision") return `Reasons: ${String(o.reasons || "none")}`
  if (s.step === "verifier") return Array.isArray(o.why) && o.why.length ? `Why: ${(o.why as string[]).join(", ")}` : "Agrees with the proposed payment"
  if (s.step === "detect_instruction") return o.instruction ? `Instruction found${o.hits ? `: ${JSON.stringify(o.hits)}` : ""}` : "No instruction in the invoice text"
  if (o.detail) return String(o.detail)
  const f = o.facts as Record<string, unknown> | undefined
  if (f && Object.keys(f).length) return Object.entries(f).map(([k, v]) => `${k.replace(/_/g, " ")}: ${String(v)}`).join("; ")
  return ""
}

function StepRow({ s, last }: { s: TraceStep; last: boolean }) {
  const t = tone(s)
  const c = TONE_VAR[t]
  const isGuard = s.step === "guard"
  const text = summarise(s)
  return (
    <li className="relative grid grid-cols-[20px_1fr] gap-3">
      <div className="flex flex-col items-center">
        <span className="mt-1 size-2.5 rounded-full border-2" style={{ borderColor: c, background: t === "neutral" ? "var(--card)" : c }} />
        {!last && <span className="w-px flex-1 bg-border" />}
      </div>
      <div
        className={`mb-3 min-w-0 ${isGuard ? "rounded-md border-2 p-3" : ""}`}
        style={isGuard ? { borderColor: `color-mix(in oklab, ${c} 55%, transparent)`, background: `color-mix(in oklab, ${c} 5%, transparent)` } : undefined}
      >
        <div className="flex items-baseline justify-between gap-3">
          <div className="flex items-baseline gap-2">
            <span className="text-[13px] font-medium">{stepLabel(s.step)}</span>
            <span className="text-[12px] font-medium" style={{ color: c }}>{s.status || "done"}</span>
          </div>
          <div className="num flex shrink-0 gap-3 text-[11px] text-muted-foreground">
            <span>{fmtMs(s.latency_ms)}</span>
            <span>{fmtUSD(s.cost_usd, 5)}</span>
          </div>
        </div>
        {s.model && <div className="id mt-0.5 truncate text-[11px] text-muted-foreground" title={s.model}>{s.model}{s.cost_usd === 0 ? " (not billed: template used)" : ""}</div>}
        {text && <p className="mt-0.5 text-[12.5px] leading-5 text-muted-foreground">{text}</p>}
        {isGuard && (
          <div className="mt-2 space-y-2">
            <div className="flex items-center gap-2">
              <Verdict allowed={!!s.output.allowed}>{s.output.allowed ? "Allowed" : "Denied"}</Verdict>
              <span className="text-xs text-muted-foreground">Cedar decides from facts the checks produced. It never reads model text.</span>
            </div>
            {Array.isArray(s.output.reasons) && (s.output.reasons as string[]).length > 0 && (
              <div className="flex flex-wrap gap-1">
                {(s.output.reasons as string[]).map((r) => (
                  <span key={r} className="id rounded-sm border px-1.5 py-0.5 text-[11px]" style={{ borderColor: "color-mix(in oklab, var(--deny) 35%, transparent)", color: "var(--deny)" }}>
                    {r}
                  </span>
                ))}
              </div>
            )}
            <details className="text-[11.5px]">
              <summary className="cursor-pointer text-muted-foreground hover:text-foreground">Context the guard saw</summary>
              <dl className="mt-1.5 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5">
                {Object.entries(s.inputs).map(([k, v]) => (
                  <div key={k} className="contents">
                    <dt className="id text-muted-foreground">{k}</dt>
                    <dd className="id truncate" style={{ color: v === false ? "var(--deny)" : v === true ? "var(--pay)" : undefined }}>{String(v)}</dd>
                  </div>
                ))}
              </dl>
            </details>
          </div>
        )}
      </div>
    </li>
  )
}

export function TraceSheet({ invoiceId, onClose }: { invoiceId: string | null; onClose: () => void }) {
  const [trace, setTrace] = useState<Trace | null>(null)
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => {
    if (!invoiceId) return
    setTrace(null)
    setErr(null)
    api.trace(invoiceId).then(setTrace, (e: Error) => setErr(e.message))
  }, [invoiceId])

  const ex = trace?.exception
  const explanation = trace?.steps.find((s) => s.step === "explain_hold")?.output.text as string | undefined
  const [ai, setAi] = useState<Explain | null>(null)
  const [aiBusy, setAiBusy] = useState(false)
  const [aiErr, setAiErr] = useState<string | null>(null)
  useEffect(() => { setAi(null); setAiErr(null) }, [trace?.invoice_id])
  const askModel = async () => {
    if (!trace) return
    setAiBusy(true); setAiErr(null)
    try { setAi(await api.explain(trace.invoice_id)) } catch (e) { setAiErr((e as Error).message) } finally { setAiBusy(false) }
  }
  const isHold = trace?.decision?.decision === "hold"
  const [draft, setDraft] = useState<VendorDraft | null>(null)
  const [draftErr, setDraftErr] = useState<string | null>(null)
  const [draftBusy, setDraftBusy] = useState(false)
  const [previewBusy, setPreviewBusy] = useState(false)
  useEffect(() => { setDraft(null); setDraftErr(null) }, [trace?.invoice_id])
  const loadDraft = async () => {
    if (!trace) return
    setDraftBusy(true); setDraftErr(null)
    try { setDraft(await api.vendorDraft(trace.invoice_id)) } catch (e) { setDraftErr((e as Error).message) } finally { setDraftBusy(false) }
  }
  const sendPreview = async () => {
    if (!draft) return
    setPreviewBusy(true)
    try {
      const o = emailOutcome(await api.vendorDraftPreview(draft.invoice_id))
      if (o.ok) toast.success(`Preview to you: ${o.text}`)
      else toast.error(`Preview: ${o.text}`)
    } catch (e) {
      toast.error(`Preview failed: ${(e as Error).message}`)
    } finally {
      setPreviewBusy(false)
    }
  }
  return (
    <Sheet open={!!invoiceId} onOpenChange={(o) => !o && onClose()}>
      <SheetContent side="right" className="w-full gap-0 p-0 data-[side=right]:w-full data-[side=right]:sm:max-w-[560px]">
        <SheetHeader className="border-b px-5 py-4 sm:px-6">
          <SheetTitle className="flex flex-wrap items-center gap-3 pr-8">
            <span className="id text-[15px]">{invoiceId}</span>
            <DecisionBadge decision={trace?.decision?.decision} />
          </SheetTitle>
          <SheetDescription render={<div />} className="text-xs">
            {ex ? (
              <span className="num">
                <span className="id">{ex.company_id}</span> buying from <span className="id">{ex.vendor_id}</span>, {fmtINR(ex.amount, true)}
              </span>
            ) : trace?.decision?.pay_amount ? (
              <span className="num">Paid {fmtINR(trace.decision.pay_amount, true)} to <span className="id">{trace.decision.payee_vendor_id}</span></span>
            ) : (
              "Step-level trace of this invoice in the current run"
            )}
          </SheetDescription>
        </SheetHeader>
        <ScrollArea className="min-h-0 flex-1">
          <div className="space-y-5 px-5 py-5 sm:px-6">
            {err && <p className="text-sm text-destructive">{err}</p>}
            {!trace && !err && <div className="space-y-3"><Skeleton className="h-16" /><Skeleton className="h-64" /></div>}
            {trace && (
              <>
                {(explanation || ex?.explanation) && (
                  <div className="rounded-lg bg-muted/60 p-4">
                    <div className="mb-1 text-[12px] font-medium">Why, in plain words</div>
                    <p className="text-[13px] leading-5">{explanation || ex?.explanation}</p>
                    {ex && <div className="mt-2 flex flex-wrap gap-1">{splitCodes(ex.codes).map((c) => <ReasonBadge key={c} code={c} />)}</div>}
                  </div>
                )}
                {ex && (
                  <div className="rounded-lg border p-4">
                    <div className="flex items-center justify-between gap-3">
                      <div className="text-[13px] font-medium">Explanation from Claude Opus 5.5</div>
                      <Button variant="outline" size="sm" onClick={() => void askModel()} disabled={aiBusy || !!ai}>
                        {aiBusy ? <Loader2 className="animate-spin" /> : <Sparkles />}
                        {aiBusy ? "Asking" : ai ? "Answered" : "Ask the model"}
                      </Button>
                    </div>
                    {aiErr && <p className="mt-2 text-[12px] text-destructive">{aiErr}</p>}
                    {ai && (
                      <>
                        <p className="mt-2 text-[13px] leading-5">{ai.text}</p>
                        <div className="num mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-muted-foreground">
                          <span>{ai.source === "model" ? ai.model : `template (${ai.error ?? "model unavailable"})`}</span>
                          <span>{fmtMs(ai.latency_ms)}</span>
                          <span>{fmtUSD(ai.cost_usd, 5)}</span>
                          <span>{ai.input_tokens} in / {ai.output_tokens} out tokens</span>
                          <span>numbers checked against the facts</span>
                        </div>
                        <EvalScores evaluation={ai.evaluation} />
                      </>
                    )}
                  </div>
                )}
                {isHold && (
                  <div className="rounded-lg border p-4">
                    <div className="flex items-center justify-between gap-3">
                      <div className="text-[13px] font-medium">Vendor email draft</div>
                      {!draft ? (
                        <Button variant="outline" size="sm" onClick={() => void loadDraft()} disabled={draftBusy}>
                          {draftBusy ? <Loader2 className="animate-spin" /> : <Mail />}
                          Show draft
                        </Button>
                      ) : (
                        <Button variant="outline" size="sm" onClick={() => void sendPreview()} disabled={previewBusy}>
                          {previewBusy ? <Loader2 className="animate-spin" /> : <Mail />}
                          Send preview to me
                        </Button>
                      )}
                    </div>
                    {draftErr && <p className="mt-2 text-[12px] text-muted-foreground">{draftErr}</p>}
                    {draft && (
                      <>
                        <div className="mt-2 text-[12px] font-medium">{draft.subject}</div>
                        <pre className="mt-1 max-h-72 overflow-auto whitespace-pre-wrap rounded bg-muted/60 p-3 text-[12px] leading-5">{draft.text}</pre>
                        <p className="mt-2 text-[11px] text-muted-foreground">Filled from a template with the check facts. No model writes it. This screen never sends it to the vendor; the preview goes only to the controller's address.</p>
                      </>
                    )}
                  </div>
                )}
                <div className="num flex gap-6 text-xs text-muted-foreground">
                  <span>{trace.steps.length} steps</span>
                  <span>Total {fmtMs(trace.total_latency_ms)}</span>
                  <span>Cost {fmtUSD(trace.total_cost_usd, 5)}</span>
                  <span>Run <span className="id">{trace.run_id}</span></span>
                </div>
                <ol>
                  {trace.steps.map((s, i) => <StepRow key={i} s={s} last={i === trace.steps.length - 1} />)}
                </ol>
              </>
            )}
          </div>
        </ScrollArea>
      </SheetContent>
    </Sheet>
  )
}
