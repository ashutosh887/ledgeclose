import { useEffect, useState, type KeyboardEvent, type ReactNode } from "react"
import { Info } from "lucide-react"
import { cn } from "@/lib/utils"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { codeInfo, SEVERITY_VAR, type Severity } from "@/lib/codes"
import { Card, CardContent, CardDescription, CardTitle } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"

/** A titled card. Header holds the title and one line of context; the body holds the work. */
export function Panel({
  title, aside, description, children, className, bodyClassName, id,
}: { title?: ReactNode; aside?: ReactNode; description?: ReactNode; children: ReactNode; className?: string; bodyClassName?: string; id?: string }) {
  return (
    <Card id={id} className={cn("min-w-0 gap-0 py-0", className)}>
      {(title || aside) && (
        <div data-slot="card-header" className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b px-5 py-3">
          <div className="min-w-0">
            <CardTitle className="text-[15px] font-semibold tracking-tight">{title}</CardTitle>
            {description && <CardDescription className="mt-0.5 text-[12.5px]">{description}</CardDescription>}
          </div>
          {aside && <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">{aside}</div>}
        </div>
      )}
      <CardContent className={cn("p-5", bodyClassName)}>{children}</CardContent>
    </Card>
  )
}

/** Title of the screen, one line of state, and the screen's own actions. */
/** What each screen means, in one plain line for a finance controller. Run details (period, data, run id)
 *  sit behind the (i) next to the title. */
const ABOUT: Record<string, string> = {
  "Close detail": "Where every invoice ended up: paid, held or waiting for your signature, by company and by reason, with what the close cost and how long it took.",
  Checklist: "The close tasks for each company and whether each one is done. A task closes when the figures behind it do, not when someone ticks it.",
  "Ask the close": "Ask a question about this close in plain English. Answers come only from the run's records, and this screen cannot pay or change anything.",
  Exceptions: "Invoices that were not paid because a check failed, each with the reason. Open one to see every check it went through.",
  "Sign-off queue": "Clean invoices that still need your signature: large amounts, a risk pattern, a tax-credit gap or a run that looked unusual. Signing sends them back through the same checks.",
  "Pay guard": "The independent check in front of every payment. Try to force a payment here and see it refused.",
  "Cash close": "Every customer order followed from the sale to the money in the bank: closed, still pending, or wrong and where it broke.",
  Reconciliations: "For each payment gateway, courier, store and partner: what we expected to receive against what reached the bank.",
  Intercompany: "What the group's companies owe each other. Amounts both sides agree on cancel out; the rest are held with a reason.",
  "Run on new data": "Run the whole close on a new set of files, with the same checks, guard and audit trail.",
  Policy: "The written rules every payment must pass. Each payment records which version of these rules allowed it.",
  "Data flow": "How this run's invoices and orders moved through each check, with counts, time and cost per step.",
  Help: "What each screen does, how a run works and where the proof is.",
  "Rubric, L1 to L5": "Each judging area, the level we rate it at, what runs for it and where to see it live.",
}

export function PageHeader({ title, meta, actions }: { title: string; meta?: ReactNode; actions?: ReactNode }) {
  const about = ABOUT[title]
  return (
    <div className="enter mb-2 flex flex-wrap items-end justify-between gap-4 border-b pb-5">
      <div className="min-w-0 max-w-3xl">
        <h1 className="display flex items-center gap-2 text-[30px] leading-9 font-semibold">
          {title}
          {meta && about && (
            <Tooltip>
              <TooltipTrigger render={<button type="button" aria-label="Run details" className="inline-grid size-6 place-items-center rounded-full text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring" />}>
                <Info className="size-4" />
              </TooltipTrigger>
              <TooltipContent className="max-w-sm text-[12.5px] leading-5">{meta}</TooltipContent>
            </Tooltip>
          )}
        </h1>
        {(about || meta) && <p className="mt-1.5 text-[13.5px] leading-6 text-muted-foreground">{about ?? meta}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  )
}

/** Placeholder in the shape of a screen: header, a strip of figures, then a table. */
export function ScreenSkeleton({ figures = 4, rows = 8 }: { figures?: number; rows?: number }) {
  return (
    <div className="grid gap-6" aria-busy="true" aria-label="Loading">
      <div className="grid gap-2 border-b pb-5"><Skeleton className="h-8 w-72" /><Skeleton className="h-4 w-[28rem] max-w-full" /></div>
      {figures > 0 && (
        <div className="grid gap-px overflow-hidden rounded-md border bg-border" style={{ gridTemplateColumns: `repeat(${figures}, minmax(0, 1fr))` }}>
          {Array.from({ length: figures }, (_, i) => (
            <div key={i} className="grid gap-2 bg-card px-5 py-4"><Skeleton className="h-3 w-24" /><Skeleton className="h-7 w-28" /></div>
          ))}
        </div>
      )}
      <div className="overflow-hidden rounded-md border bg-card">
        <div className="border-b px-5 py-3"><Skeleton className="h-4 w-40" /></div>
        {Array.from({ length: rows }, (_, i) => (
          <div key={i} className="flex items-center gap-6 border-b px-5 py-3 last:border-0">
            <Skeleton className="h-3.5 w-28" /><Skeleton className="h-3.5 flex-1" /><Skeleton className="h-3.5 w-20" />
          </div>
        ))}
      </div>
    </div>
  )
}

const reduced = () => typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches

/**
 * Counts a figure up from zero once, on mount. Takes the formatted string and animates only its digits,
 * so "₹227.01 Cr", "1,93,025" and "153 / 153" keep their own format. Off under reduced motion.
 */
export function CountUp({ value, ms = 700 }: { value: ReactNode; ms?: number }) {
  const text = typeof value === "string" || typeof value === "number" ? String(value) : null
  const [t, setT] = useState(() => (text && !reduced() ? 0 : 1))
  useEffect(() => {
    if (!text || reduced()) { setT(1); return }
    let raf = 0
    const t0 = performance.now()
    const tick = (now: number) => {
      const k = Math.min(1, (now - t0) / ms)
      setT(1 - Math.pow(1 - k, 3))
      if (k < 1) raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    // A hidden tab pauses animation frames; the figure must still land on its value.
    const end = window.setTimeout(() => setT(1), ms + 80)
    return () => { cancelAnimationFrame(raf); window.clearTimeout(end); setT(1) }
  }, [text, ms])
  if (!text) return <>{value}</>
  if (t >= 1) return <>{text}</>
  return <>{text.replace(/\d[\d,]*(\.\d+)?/g, (m) => {
    const dec = m.split(".")[1]?.length ?? 0
    const n = parseFloat(m.replace(/,/g, "")) * t
    const indian = /\d,\d\d,/.test(m)
    const s = n.toLocaleString(indian ? "en-IN" : "en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec, useGrouping: m.includes(",") })
    return s
  })}</>
}

export function Dot({ color, className }: { color: string; className?: string }) {
  return <span aria-hidden className={cn("inline-block size-2 shrink-0 rounded-full", className)} style={{ background: color }} />
}

export type Tone = "done" | "open" | "blocked" | "waiting" | "neutral" | "info"
export const TONE_VAR: Record<Tone, string> = {
  done: "var(--pay)", open: "var(--hold)", blocked: "var(--deny)", waiting: "var(--ask)", neutral: "var(--process)", info: "var(--ask)",
}

/** Status pill: tinted, bordered, with a shape cue so state never rests on colour alone. */
export function StatusPill({ tone, children, title, className }: { tone: Tone; children: ReactNode; title?: string; className?: string }) {
  const c = TONE_VAR[tone]
  return (
    <span
      title={title}
      className={cn("inline-flex h-5 items-center gap-1.5 rounded-sm border px-1.5 text-[11.5px] font-medium whitespace-nowrap", className)}
      style={{ color: c, borderColor: `color-mix(in oklab, ${c} 32%, transparent)`, background: `color-mix(in oklab, ${c} 8%, transparent)` }}
    >
      <ToneMark tone={tone} />
      {children}
    </span>
  )
}

/** done: filled disc; blocked: filled square; open: ring; waiting: half disc; neutral: dash. */
export function ToneMark({ tone, size = 7 }: { tone: Tone; size?: number }) {
  const c = TONE_VAR[tone]
  const s = size
  return (
    <svg width={s} height={s} viewBox="0 0 8 8" aria-hidden className="shrink-0">
      {tone === "done" && <circle cx="4" cy="4" r="4" fill={c} />}
      {tone === "blocked" && <rect width="8" height="8" rx="1" fill={c} />}
      {tone === "open" && <circle cx="4" cy="4" r="3" fill="none" stroke={c} strokeWidth="2" />}
      {(tone === "waiting" || tone === "info") && (
        <>
          <circle cx="4" cy="4" r="3.25" fill="none" stroke={c} strokeWidth="1.5" />
          <path d="M4 0.75 A3.25 3.25 0 0 1 4 7.25 Z" fill={c} />
        </>
      )}
      {tone === "neutral" && <rect y="3" width="8" height="2" rx="1" fill={c} />}
    </svg>
  )
}

export function ReasonBadge({ code }: { code: string }) {
  const i = codeInfo(code)
  return <SeverityBadge severity={i.severity} title={code}>{i.label}</SeverityBadge>
}

const SEV_TONE: Record<Severity, Tone> = { blocker: "blocked", review: "open", process: "neutral" }
export function SeverityBadge({ severity, children, title }: { severity: Severity; children: ReactNode; title?: string }) {
  return <StatusPill tone={SEV_TONE[severity]} title={title}>{children}</StatusPill>
}
export { SEVERITY_VAR }

const DECISION_VAR: Record<string, string> = { pay: "var(--pay)", hold: "var(--hold)", ask: "var(--ask)" }
const DECISION_LABEL: Record<string, string> = { pay: "Paid", hold: "Held", ask: "Sign-off" }

export function DecisionBadge({ decision }: { decision: string | null | undefined }) {
  if (!decision) return <span className="text-muted-foreground">—</span>
  const c = DECISION_VAR[decision] ?? "var(--process)"
  return (
    <span className="inline-flex items-center gap-1.5 text-[12.5px] font-medium" style={{ color: c }}>
      <Dot color={c} />
      {DECISION_LABEL[decision] ?? decision}
    </span>
  )
}

export function Verdict({ allowed, children }: { allowed: boolean; children?: ReactNode }) {
  const c = allowed ? "var(--pay)" : "var(--deny)"
  return (
    <span
      className="inline-flex h-6 items-center gap-1.5 rounded-sm px-2 text-xs font-semibold whitespace-nowrap"
      style={{ color: c, background: `color-mix(in oklab, ${c} 12%, transparent)` }}
    >
      {children ?? (allowed ? "Allow" : "Deny")}
    </span>
  )
}

export function Empty({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div className="px-4 py-10 text-center text-sm text-muted-foreground">
      {children}
      {action && <div className="mt-3">{action}</div>}
    </div>
  )
}

/** One horizontal strip of figures, divided by rules, not boxed into cards. */
export function FigureStrip({ children, className }: { children: ReactNode; className?: string }) {
  return <section className={cn("enter-2 grid gap-px overflow-hidden rounded-(--card-radius) border bg-border shadow-(--card-shadow)", className)}>{children}</section>
}

export function Figure({
  label, value, sub, onClick, tone, className,
}: { label: string; value: ReactNode; sub?: ReactNode; onClick?: () => void; tone?: Tone; className?: string }) {
  const Comp = onClick ? "button" : "div"
  return (
    <Comp
      onClick={onClick}
      className={cn(
        "flex min-w-0 flex-col items-start gap-1 bg-card px-5 py-4 text-left transition-colors",
        onClick && "hover:bg-muted focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring",
        className,
      )}
    >
      <span className="flex items-center gap-1.5 text-[12.5px] text-muted-foreground">{tone && <ToneMark tone={tone} />}{label}</span>
      <span className="display num max-w-full truncate text-[28px] leading-8 font-semibold"><CountUp value={value} /></span>
      {sub && <span className="num max-w-full truncate text-[11.5px] text-muted-foreground">{sub}</span>}
    </Comp>
  )
}

/** Segmented control for a small, fixed set of views. */
export function Segmented<T extends string>({
  value, onChange, options, label,
}: { value: T; onChange: (v: T) => void; options: { value: T; label: ReactNode; count?: number }[]; label: string }) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex rounded-md border bg-card p-0.5">
      {options.map((o) => {
        const on = o.value === value
        return (
          <button
            key={o.value}
            role="radio"
            aria-checked={on}
            onClick={() => onChange(o.value)}
            className={cn(
              "flex h-6 items-center gap-1.5 rounded-[4px] px-2.5 text-[12px] whitespace-nowrap outline-none focus-visible:ring-2 focus-visible:ring-ring",
              on ? "bg-secondary font-medium text-foreground shadow-[inset_0_0_0_1px_var(--border)]" : "text-muted-foreground hover:text-foreground",
            )}
          >
            {o.label}
            {o.count !== undefined && <span className="num text-[11px] text-muted-foreground">{o.count.toLocaleString("en-IN")}</span>}
          </button>
        )
      })}
    </div>
  )
}

/** Thin proportion bar. Segments are separated by a 2px surface gap. */
export function StackBar({ parts, className, height = 8, widthPct = 100 }: { parts: { value: number; color: string; label: string }[]; className?: string; height?: number; widthPct?: number }) {
  const total = parts.reduce((t, p) => t + p.value, 0)
  if (!total) return <div className={cn("rounded-sm bg-muted", className)} style={{ height }} />
  return (
    <div className={cn("flex gap-[2px]", className)} style={{ height, width: `${Math.max(1, Math.min(100, widthPct))}%` }} role="img" aria-label={parts.map((p) => `${p.label} ${p.value}`).join(", ")}>
      {parts.filter((p) => p.value > 0).map((p, i) => (
        <div key={i} className="first:rounded-l-sm last:rounded-r-sm" style={{ flexGrow: p.value, flexBasis: 0, minWidth: 2, background: p.color }} title={`${p.label}: ${p.value.toLocaleString("en-IN")}`} />
      ))}
    </div>
  )
}

export function Meter({ pct, color = "var(--pay)", className }: { pct: number; color?: string; className?: string }) {
  const p = Math.max(0, Math.min(100, pct))
  return (
    <div className={cn("h-1.5 w-full overflow-hidden rounded-full bg-muted", className)} aria-hidden>
      <div className="h-full rounded-full transition-[width] duration-700 ease-out" style={{ width: `${p}%`, background: color }} />
    </div>
  )
}

/** Arrow keys move between focusable rows of a table body; Enter/Space opens the row. */
export function rowKeys(open: () => void) {
  return (e: KeyboardEvent<HTMLTableRowElement>) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault()
      open()
    } else if (e.key === "ArrowDown" || e.key === "j") {
      e.preventDefault()
      ;(e.currentTarget.nextElementSibling as HTMLElement | null)?.focus()
    } else if (e.key === "ArrowUp" || e.key === "k") {
      e.preventDefault()
      ;(e.currentTarget.previousElementSibling as HTMLElement | null)?.focus()
    }
  }
}

export const rowClass = "cursor-pointer outline-none focus-visible:bg-muted focus-visible:shadow-[inset_2px_0_0_var(--primary)]"
