import type { ReactNode } from "react"
import { cn } from "@/lib/utils"
import { codeInfo, SEVERITY_VAR, type Severity } from "@/lib/codes"

/** A bordered section with a title row. Panels are the only container; no nested cards. */
export function Panel({
  title, aside, children, className, bodyClassName,
}: { title?: ReactNode; aside?: ReactNode; children: ReactNode; className?: string; bodyClassName?: string }) {
  return (
    <section className={cn("rounded-md border bg-card text-card-foreground", className)}>
      {(title || aside) && (
        <header className="flex min-h-10 items-center justify-between gap-3 border-b px-4 py-2">
          <h2 className="text-[13px] font-semibold tracking-tight">{title}</h2>
          {aside && <div className="flex items-center gap-2 text-xs text-muted-foreground">{aside}</div>}
        </header>
      )}
      <div className={cn("p-4", bodyClassName)}>{children}</div>
    </section>
  )
}

export function Dot({ color, className }: { color: string; className?: string }) {
  return <span aria-hidden className={cn("inline-block size-2 shrink-0 rounded-full", className)} style={{ background: color }} />
}

export function ReasonBadge({ code }: { code: string }) {
  const i = codeInfo(code)
  return <SeverityBadge severity={i.severity} title={code}>{i.label}</SeverityBadge>
}

export function SeverityBadge({ severity, children, title }: { severity: Severity; children: ReactNode; title?: string }) {
  const c = SEVERITY_VAR[severity]
  return (
    <span
      title={title}
      className="inline-flex h-5 items-center gap-1.5 rounded-sm border px-1.5 text-[11.5px] font-medium whitespace-nowrap"
      style={{ color: c, borderColor: `color-mix(in oklab, ${c} 35%, transparent)`, background: `color-mix(in oklab, ${c} 8%, transparent)` }}
    >
      {severity === "blocker" && <span aria-hidden className="size-1.5 rounded-full" style={{ background: c }} />}
      {children}
    </span>
  )
}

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
      className="inline-flex h-6 items-center gap-1.5 rounded-sm px-2 text-xs font-semibold"
      style={{ color: c, background: `color-mix(in oklab, ${c} 12%, transparent)` }}
    >
      {children ?? (allowed ? "Allow" : "Deny")}
    </span>
  )
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="px-4 py-10 text-center text-sm text-muted-foreground">{children}</div>
}
