import type { Evaluation } from "@/lib/api"
import { fmtMs } from "@/lib/format"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"

const ROWS = [
  ["Builtin.Faithfulness", "Faithfulness", "Does the sentence say only what the trace facts support"],
  ["Builtin.Correctness", "Correctness", "Is the sentence right about the decision and the reasons"],
] as const

/** AgentCore Evaluations scores for one model explanation. Shows nothing invented when there are no scores. */
export function EvalScores({ evaluation }: { evaluation: Evaluation | undefined }) {
  if (evaluation === undefined) return null
  if (evaluation === null) {
    return <p className="mt-3 text-[12px] text-muted-foreground">AgentCore evaluation not run for this answer (offline, or the evaluators did not answer).</p>
  }
  return (
    <div className="mt-3 rounded-lg border p-3">
      <div className="mb-2 flex items-baseline justify-between gap-3 text-[12px]">
        <span className="font-medium">Scored by AgentCore Evaluations</span>
        {evaluation.latency_ms !== undefined && <span className="num text-muted-foreground">{fmtMs(evaluation.latency_ms)}</span>}
      </div>
      <dl className="grid gap-2">
        {ROWS.map(([k, label, help]) => {
          const v = evaluation[k]
          const why = evaluation.explanations?.[k]
          const tag = evaluation.labels?.[k]
          const err = evaluation.errors?.[k]
          const pct = typeof v === "number" ? Math.max(0, Math.min(1, v)) * 100 : null
          const color = pct === null ? "var(--process)" : pct >= 80 ? "var(--pay)" : pct >= 50 ? "var(--hold)" : "var(--deny)"
          return (
            <div key={k} className="grid grid-cols-[7rem_1fr_auto] items-center gap-3 text-[12.5px]">
              <Tooltip>
                <TooltipTrigger render={<dt className="cursor-help text-muted-foreground underline decoration-dotted underline-offset-2" />}>{label}</TooltipTrigger>
                <TooltipContent className="max-w-72">{why || help}</TooltipContent>
              </Tooltip>
              <span className="h-1.5 overflow-hidden rounded-full bg-muted" aria-hidden>
                {pct !== null && <span className="block h-full rounded-full" style={{ width: `${pct}%`, background: color }} />}
              </span>
              <dd className="num text-right font-medium">{pct === null ? <span className="text-muted-foreground" title={err}>no score</span> : <>{v!.toFixed(2)}{tag ? <span className="ml-1.5 font-normal text-muted-foreground">{tag}</span> : null}</>}</dd>
            </div>
          )
        })}
      </dl>
    </div>
  )
}
