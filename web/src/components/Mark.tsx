import { cn } from "@/lib/utils"

/** Ledger mark: three ruled lines in ink, with the tick of a cleared payment. */
export function Mark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={cn("size-6 shrink-0", className)} aria-hidden>
      <rect x="0.5" y="0.5" width="31" height="31" rx="5" fill="var(--ink)" stroke="var(--ink-muted)" strokeOpacity="0.35" />
      <path d="M7 20.5h18M7 24h18" stroke="var(--ink-foreground)" strokeOpacity="0.55" strokeWidth="1.4" />
      <path d="M7 26.6h18" stroke="var(--ink-foreground)" strokeOpacity="0.55" strokeWidth="1.4" />
      <path d="M9.5 11.5l3.6 3.6 9-8.6" stroke="var(--pay)" strokeWidth="2.6" fill="none" strokeLinecap="square" />
    </svg>
  )
}
