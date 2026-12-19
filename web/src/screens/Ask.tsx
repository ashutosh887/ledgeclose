import { useEffect, useRef, useState } from "react"
import { ChevronRight, CornerDownLeft, Lock, ShieldAlert, ShieldCheck, Wrench } from "lucide-react"
import type { Go, ScreenId } from "@/lib/nav"
import { hashFor } from "@/lib/nav"
import { cn } from "@/lib/utils"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Skeleton } from "@/components/ui/skeleton"
import { Textarea } from "@/components/ui/textarea"
import { PageHeader } from "@/components/bits"

type Citation = { type: "invoice" | "order" | "day"; id: string; screen: ScreenId; params: Record<string, string> }
type ToolCall = { tool: string; args: Record<string, unknown>; latency_ms: number; rows: number | null; error: string | null }
type Answer = {
  id: string
  question: string
  answer: string
  grounded: boolean
  ungrounded_numbers: string[]
  citations: Citation[]
  tool_calls: ToolCall[]
  model: string | null
  mode: "model" | "offline" | "fallback"
  cost_usd: number
  latency_ms: number
  rounds: number
  error: string | null
}
type Turn = { q: string; a?: Answer; err?: string }

const SUGGESTED = [
  "Why is INV01533 held?",
  "What is still pending for 30 Dec 2026 and why?",
  "Which vendors had bank details changed?",
  "How much cash came in short from couriers?",
]

async function ask(question: string): Promise<Answer> {
  const r = await fetch("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question }) })
  if (!r.ok) {
    let msg = `${r.status}`
    try { msg = (await r.json()).detail ?? msg } catch { /* not json */ }
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg))
  }
  return r.json()
}

const label = (c: Citation) => (c.type === "invoice" ? `Invoice ${c.id}` : c.type === "order" ? `Order ${c.id}` : `Day ${c.id}`)

function AnswerCard({ a, go }: { a: Answer; go: Go }) {
  return (
    <div className="grid gap-3">
      <div className="flex flex-wrap items-center gap-2">
        {a.grounded ? (
          <Badge variant="secondary" className="gap-1"><ShieldCheck className="size-3" />Grounded</Badge>
        ) : (
          <Badge variant="destructive" className="gap-1" title={`Numbers not in any tool result: ${a.ungrounded_numbers.join(", ")}`}>
            <ShieldAlert className="size-3" />Ungrounded: replaced by tool facts
          </Badge>
        )}
        <Badge variant="outline" className="id">{a.mode === "model" ? a.model : a.mode === "offline" ? "offline router" : "router (model fallback)"}</Badge>
        <span className="num text-[11.5px] text-muted-foreground">
          ${a.cost_usd.toFixed(4)} · {(a.latency_ms / 1000).toFixed(1)} s{a.rounds ? ` · ${a.rounds} model rounds` : ""}
        </span>
      </div>
      <p className="whitespace-pre-wrap text-[14px] leading-relaxed">{a.answer}</p>
      {a.citations.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {a.citations.map((c) => (
            <a
              key={c.id}
              href={hashFor(c.screen, c.params)}
              onClick={(e) => { e.preventDefault(); go(c.screen, c.params) }}
              className="id rounded-md border px-2 py-0.5 text-[12px] text-primary hover:bg-muted"
            >
              {label(c)}
            </a>
          ))}
        </div>
      )}
      <Collapsible>
        <CollapsibleTrigger className="group flex items-center gap-1.5 text-[12px] text-muted-foreground hover:text-foreground">
          <ChevronRight className="size-3.5 transition-transform group-data-[panel-open]:rotate-90" />
          <Wrench className="size-3.5" />{a.tool_calls.length} read-only tool call{a.tool_calls.length === 1 ? "" : "s"}
        </CollapsibleTrigger>
        <CollapsibleContent>
          <ul className="mt-2 divide-y rounded-md border text-[12px]">
            {a.tool_calls.map((t, i) => (
              <li key={i} className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 px-3 py-1.5">
                <span className="id font-medium">{t.tool}</span>
                <span className="id min-w-0 flex-1 truncate text-muted-foreground">{JSON.stringify(t.args)}</span>
                {t.rows !== null && <span className="num text-muted-foreground">{t.rows} rows</span>}
                <span className="num text-muted-foreground">{t.latency_ms.toFixed(0)} ms</span>
                {t.error && <span className="text-destructive">{t.error}</span>}
              </li>
            ))}
          </ul>
        </CollapsibleContent>
      </Collapsible>
    </div>
  )
}

export default function AskScreen({ go }: { go: Go }) {
  const [turns, setTurns] = useState<Turn[]>([])
  const [q, setQ] = useState("")
  const [busy, setBusy] = useState(false)
  const end = useRef<HTMLDivElement>(null)

  useEffect(() => { end.current?.scrollIntoView({ block: "end", behavior: "smooth" }) }, [turns])

  const send = async (question: string) => {
    const text = question.trim()
    if (!text || busy) return
    setQ("")
    setBusy(true)
    setTurns((t) => [...t, { q: text }])
    try {
      const a = await ask(text)
      setTurns((t) => t.map((x, i) => (i === t.length - 1 ? { ...x, a } : x)))
    } catch (e) {
      setTurns((t) => t.map((x, i) => (i === t.length - 1 ? { ...x, err: (e as Error).message } : x)))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <PageHeader
        title="Ask the close"
        meta={<>Questions answered from this run's outputs by read-only tools. Every number is checked against what the tools returned. <Lock className="inline size-3.5 align-[-2px]" /> No tool here can pay, release or sign anything.</>}
      />
      <Card>
        <CardContent className="grid gap-4 p-0">
          <ScrollArea className="h-[min(60vh,620px)]">
            <div className="grid gap-5 p-4 sm:p-6">
              {turns.length === 0 && (
                <div className="grid gap-3">
                  <p className="text-[13px] text-muted-foreground">Try one of these:</p>
                  <div className="flex flex-wrap gap-2">
                    {SUGGESTED.map((s) => (
                      <Button key={s} variant="outline" size="sm" className="h-auto whitespace-normal py-1.5 text-left" onClick={() => void send(s)}>{s}</Button>
                    ))}
                  </div>
                </div>
              )}
              {turns.map((t, i) => (
                <div key={i} className="grid gap-3">
                  <div className="ml-auto max-w-[85%] rounded-lg bg-muted px-3 py-2 text-[14px]">{t.q}</div>
                  <div className={cn("max-w-[95%] rounded-lg border px-4 py-3", t.err && "border-destructive/40")}>
                    {t.a ? <AnswerCard a={t.a} go={go} /> : t.err ? (
                      <p className="text-sm text-destructive">Could not answer: {t.err}</p>
                    ) : (
                      <div className="grid gap-2"><Skeleton className="h-4 w-40" /><Skeleton className="h-4 w-full" /><Skeleton className="h-4 w-3/4" /></div>
                    )}
                  </div>
                </div>
              ))}
              <div ref={end} />
            </div>
          </ScrollArea>
          <form
            className="flex items-end gap-2 border-t p-3 sm:p-4"
            onSubmit={(e) => { e.preventDefault(); void send(q) }}
          >
            <Textarea
              value={q}
              onChange={(e) => setQ(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void send(q) } }}
              placeholder="Ask about holds, the sign-off queue, intercompany or the cash close"
              rows={2}
              maxLength={600}
              className="min-h-0 resize-none"
              aria-label="Question"
            />
            <Button type="submit" disabled={busy || q.trim().length < 2}>
              Ask<CornerDownLeft />
            </Button>
          </form>
          {turns.length > 0 && (
            <div className="flex flex-wrap gap-2 px-4 pb-4">
              {SUGGESTED.map((s) => (
                <Badge key={s} variant="outline" className="cursor-pointer font-normal" onClick={() => void send(s)}>{s}</Badge>
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
