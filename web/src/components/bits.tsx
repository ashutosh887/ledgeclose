import type { KeyboardEvent, ReactNode } from "react"
import { cn } from "@/lib/utils"
import { codeInfo, SEVERITY_VAR, type Severity } from "@/lib/codes"
import { Card, CardContent, CardDescription, CardTitle } from "@/components/ui/card"

/** A titled card. Header holds the title and one line of context; the body holds the work. */
export function Panel({
  title, aside, description, children, className, bodyClassName, id,
}: { title?: ReactNode; aside?: ReactNode; description?: ReactNode; children: ReactNode; className?: string; bodyClassName?: string; id?: string }) {
  return (
    <Card id={id} className={cn("min-w-0 gap-0 py-0", className)}>
      {(title || aside) && (
        <div data-slot="card-header" className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b px-5 py-3.5 sm:px-6">
          <div className="min-w-0">
            <CardTitle className="text-[14px] font-semibold tracking-tight">{title}</CardTitle>
            {description && <CardDescription className="mt-0.5 text-[12.5px]">{description}</CardDescription>}
          </div>
          {aside && <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">{aside}</div>}
        </div>
      )}
      <CardContent className={cn("p-5 sm:p-6", bodyClassName)}>{children}</CardContent>
    </Card>
  )
}

/** Title of the screen, one line of state, and the screen's own actions. */
export function PageHeader({ title, meta, actions }: { title: string; meta?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0 max-w-3xl">
        <h1 className="text-[24px] leading-8 font-semibold tracking-tight">{title}</h1>
        {meta && <div className="mt-1 text-[13.5px] leading-6 text-muted-foreground">{meta}</div>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  )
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
  return <section className={cn("grid gap-px overflow-hidden rounded-xl bg-border ring-1 ring-foreground/10", className)}>{children}</section>
}

export function Figure({
  label, value, sub, onClick, tone, className,
}: { label: string; value: ReactNode; sub?: ReactNode; onClick?: () => void; tone?: Tone; className?: string }) {
  const Comp = onClick ? "button" : "div"
  return (
    <Comp
      onClick={onClick}
      className={cn(
        "flex min-w-0 flex-col items-start gap-1 bg-card px-5 py-4 text-left",
        onClick && "hover:bg-muted focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring",
        className,
      )}
    >
      <span className="flex items-center gap-1.5 text-[12.5px] text-muted-foreground">{tone && <ToneMark tone={tone} />}{label}</span>
      <span className="num max-w-full truncate text-[24px] leading-8 font-semibold tracking-tight">{value}</span>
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
      <div className="h-full rounded-full" style={{ width: `${p}%`, background: color }} />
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
