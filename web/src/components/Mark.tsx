import { cn } from "@/lib/utils"

/** Ledger mark: a tick over three ruled lines. */
export function Mark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={cn("size-6 shrink-0", className)} aria-hidden>
      <rect width="32" height="32" rx="7" fill="var(--primary)" />
      <path d="M8 19h16M8 23h16M8 25.5h16" stroke="var(--primary-foreground)" strokeWidth="1.6" />
      <path d="M10 8v8h7" stroke="var(--primary-foreground)" strokeWidth="2.4" fill="none" />
    </svg>
  )
}
