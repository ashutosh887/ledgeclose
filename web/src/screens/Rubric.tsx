import { useState } from "react"
import { ArrowRight, Check, ChevronDown } from "lucide-react"
import type { Go, ScreenId } from "@/lib/nav"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { PageHeader, Panel } from "@/components/bits"

type Area = {
  id: string; title: string; weight: number; level: number
  ladder: [string, string, string, string, string]
  runs: string[]; numbers: [string, string][]; reproduce: string; open: { label: string; to: ScreenId }[]
}

/* Levels are our own reading of each area against the AI Engineer rubric. Every number below comes from a run
   that is in the repo (eval/results.md, eval/load_test.json, make demo, make test). */
const AREAS: Area[] = [
  {
    id: "p1", title: "Job-to-be-done completion", weight: 5, level: 5,
    ladder: ["Demo shell, no live run", "Under 30% on one happy path", "50 to 70% on clean data", "70 to 85% on messy workflows", "85%+ on unseen messy inputs, live"],
    runs: ["Pay, hold or ask on every invoice: three-way match, bank, GST, duplicate, price and instruction checks",
      "Cash close on an order-to-cash test pack: every order traced from sale to bank credit",
      "Intercompany eliminations, accruals, per-company trial balance, checklist and a sealed exception list",
      "One command on new data: make run DATA=<folder or .zip>"],
    numbers: [["Hard set accuracy after sign-off", "98.67%"], ["Unseen seed accuracy", "98.50%"], ["Wrong payments, every set", "0"],
      ["Orders traced (order-to-cash pack)", "194,651 in 53 s"], ["Stress tests", "53 / 53"]],
    reproduce: "make score DATA=data/hard · make demo · make run DATA=<dir>",
    open: [{ label: "Day-one close", to: "home" }, { label: "Cash close", to: "cash" }, { label: "Run on new data", to: "run" }],
  },
  {
    id: "p2", title: "Skills & context graph grounding", weight: 4, level: 5,
    ladder: ["One mega-prompt", "Flat RAG or a few session fields", "Modular skills over structured records", "Context graph across entities and handoffs", "Dynamic graph and persistent memory"],
    runs: ["Entity graph: company, vendor, PO, receipt, invoice, bank change, intercompany edges",
      "Eight code skills, each returning a typed finding; two small model skills with their own prompts",
      "Memory across runs (SQLite or DynamoDB): payments released, accounts paid to, overrides",
      "Stale state resolved: a bank-change request that conflicts with the master holds until verified"],
    numbers: [["Planted problems caught by type", "153 / 153"], ["Re-run pays twice", "0"], ["Bill paid in an earlier run", "held"], ["Cross-vendor fraud patterns", "on the graph"]],
    reproduce: "make score DATA=data/hard · make test (tests/test_memory.py)",
    open: [{ label: "Intercompany graph", to: "intercompany" }, { label: "Data flow", to: "flow" }],
  },
  {
    id: "p3", title: "Verification, evals & post-deploy loop", weight: 4, level: 5,
    ladder: ["Vibe-checked", "Raw logs, a few manual cases", "Verification gate and 15 to 25+ cases", "Independent verifier and step traces", "Closed loop: drift, fallback, failures become evals"],
    runs: ["Independent verifier re-derives every payment from raw records before the guard",
      "Severity-tiered evals on labelled sets; a wrong payment is a blocker",
      "Step-level trace per invoice: inputs, output, cost, latency, model",
      "Controller overrides become regression cases; the rule factory accepts a change only with 0 blockers",
      "Drift breaker: a run that drifts from history (hold rate, new bank accounts, amount scale) or the kill switch stops all auto-pay; payments wait for a signature",
      "CloudWatch alarm on any unguarded payment; every push runs tests and eval, result posted to GitLab"],
    numbers: [["Unit tests", "368 pass"], ["Drift: a third of accounts rewritten", "0 paid, not 1,283"], ["Guard mutants killed", "20 / 20"], ["Cash planted faults", "238 / 238, 0 false alarms"], ["Signed receipts audited", "374 / 374"]],
    reproduce: "make eval · make test · make mutate · make factory · make audit",
    open: [{ label: "Exceptions and traces", to: "exceptions" }, { label: "Close detail", to: "overview" }],
  },
  {
    id: "p4", title: "Actions, guard models & HITL", weight: 4, level: 5,
    ladder: ["Talk-only or reckless writes", "Prompt lines and regex", "Scoped tools, approval on flagged steps", "Separate guard model, sandboxed execution", "Risk-tiered autonomy, exception-only HITL"],
    runs: ["Two Cedar engines on one policy: local cedarpy and Amazon Verified Permissions; both must allow",
      "Bedrock Guardrail screens vendor text, separate from the model that reads it",
      "Pay executor pays only on a signed, single-use authorization for the exact payee, account and amount",
      "Pay when clean, ask above ₹50,00,000 or on a risk pattern, hold with a reason otherwise"],
    numbers: [["Poisoned notes held", "22 / 22"], ["Planted problems in the sign-off queue", "0"], ["Forced payment with checks faked", "denied"], ["Approve links", "signed, used once"]],
    reproduce: "make demo · make test (tests/test_guard.py) · Pay guard screen",
    open: [{ label: "Pay guard", to: "guard" }, { label: "Sign-off queue", to: "signoff" }, { label: "Guard policy", to: "policy" }],
  },
  {
    id: "p5", title: "Latency, unit economics & impact", weight: 3, level: 5,
    ladder: ["Frontier model on every step", "Basic latency, vague ROI", "Workable bounds, 5 to 10% metric math", "Routing, budgets, caching, 10 to 30%", "Exact cost per task, p95 under load, 30%+"],
    runs: ["Rules first; Haiku only on notes rules cannot read; Opus only for hold explanations",
      "Per-run budget checked in code before each call; offline the close still runs and holds what it cannot read",
      "Load test on the live link: 2,000 requests, 40 at a time"],
    numbers: [["Cost per invoice (live)", "$0.000016"], ["100,000 invoices", "21.2 s, 0 wrong"], ["Live p95 under load", "0.47 to 1.41 s; 4.1 s summary"],
      ["Errors under load", "0 / 2,000"], ["Touchless invoices", "63%, 0 wrong payments"]],
    reproduce: "uv run python eval/load_test.py · make score DATA=data/hard",
    open: [{ label: "Data flow (cost and time per step)", to: "flow" }, { label: "Close detail", to: "overview" }],
  },
]

const TOTAL = AREAS.reduce((s, a) => s + a.level * a.weight, 0)

function Ladder({ level, ladder }: { level: number; ladder: Area["ladder"] }) {
  return (
    <ol className="grid gap-1.5 sm:grid-cols-5">
      {ladder.map((t, i) => {
        const reached = i + 1 <= level
        return (
          <li key={i} className={cn("rounded-md border px-2.5 py-2 text-[12px] leading-4", reached ? "border-[color:var(--pay)] bg-[color-mix(in_oklab,var(--pay)_8%,transparent)]" : "text-muted-foreground")}>
            <div className="mb-1 flex items-center gap-1 font-semibold">{reached && <Check className="size-3" style={{ color: "var(--pay)" }} />}L{i + 1}</div>
            {t}
          </li>
        )
      })}
    </ol>
  )
}

export default function Rubric({ go }: { go: Go }) {
  const [open, setOpen] = useState<string | null>("p1")
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <PageHeader
        title="Rubric, L1 to L5"
        meta={<span>Each AI Engineer area, the level we rate it at, what runs for it and where to see it live. Every number comes from a run in the repo.</span>}
        actions={<Badge variant="outline" className="num text-[13px]">{TOTAL} / 100</Badge>}
      />
      <div className="grid gap-3">
        {AREAS.map((a, idx) => {
          const isOpen = open === a.id
          return (
            <Panel key={a.id} id={a.id} className="enter">
              <button
                className="flex w-full items-center gap-4 px-5 py-4 text-left outline-none hover:bg-muted/40 focus-visible:bg-muted"
                aria-expanded={isOpen} onClick={() => setOpen(isOpen ? null : a.id)}
              >
                <span className="id w-7 text-[12px] text-muted-foreground">P{idx + 1}</span>
                <span className="min-w-0 flex-1">
                  <span className="block text-[15.5px] font-semibold">{a.title}</span>
                  <span className="text-[12px] text-muted-foreground">weight {a.weight}x · {a.level * a.weight} of {a.weight * 5} points</span>
                </span>
                <span className="hidden gap-1 sm:flex" aria-label={`Level ${a.level} of 5`}>
                  {[1, 2, 3, 4, 5].map((l) => <span key={l} className="h-2 w-6 rounded-full" style={{ background: l <= a.level ? "var(--pay)" : "var(--muted)" }} />)}
                </span>
                <Badge className="num">L{a.level}</Badge>
                <ChevronDown className={cn("size-4 text-muted-foreground transition-transform", isOpen && "rotate-180")} />
              </button>
              {isOpen && (
                <div className="grid gap-5 border-t px-5 py-5">
                  <Ladder level={a.level} ladder={a.ladder} />
                  <div className="grid gap-5 lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
                    <div>
                      <h3 className="mb-2 text-[13px] font-semibold">What runs</h3>
                      <ul className="grid gap-1.5 text-[13px] leading-5">
                        {a.runs.map((r) => <li key={r} className="flex gap-2"><Check className="mt-0.5 size-3.5 shrink-0" style={{ color: "var(--pay)" }} />{r}</li>)}
                      </ul>
                    </div>
                    <div>
                      <h3 className="mb-2 text-[13px] font-semibold">Measured</h3>
                      <dl className="grid gap-1 text-[13px]">
                        {a.numbers.map(([k, v]) => (
                          <div key={k} className="flex justify-between gap-3 border-b border-dashed py-1 last:border-0"><dt className="text-muted-foreground">{k}</dt><dd className="num font-medium">{v}</dd></div>
                        ))}
                      </dl>
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <code className="id text-[12px] text-muted-foreground">{a.reproduce}</code>
                    <div className="flex flex-wrap gap-2">
                      {a.open.map((o) => <Button key={o.label} variant="outline" size="sm" onClick={() => go(o.to)}>{o.label}<ArrowRight /></Button>)}
                    </div>
                  </div>
                </div>
              )}
            </Panel>
          )
        })}
      </div>
    </div>
  )
}
