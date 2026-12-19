import type { ReactNode } from "react"
import { cn } from "@/lib/utils"
import { useEnterProgress } from "./motion"

/** A share of a whole as a ring that draws in. Value and total are counts from the API; the centre shows the percent. */
export function Ring({
  value, total, label, sub, color = "var(--pay)", size = 92, stroke = 9, delay = 0, className, onClick,
}: {
  value: number; total: number; label: ReactNode; sub?: ReactNode; color?: string; size?: number; stroke?: number; delay?: number
  className?: string; onClick?: () => void
}) {
  const p = useEnterProgress(1000, delay)
  const share = total > 0 ? Math.min(1, Math.max(0, value / total)) : 0
  const r = (size - stroke) / 2
  const c = 2 * Math.PI * r
  const pct = share * 100
  const shown = pct * p
  const digits = pct === 100 || pct === 0 ? 0 : 1
  const Comp = onClick ? "button" : "div"
  return (
    <Comp
      onClick={onClick}
      className={cn("viz-lift flex min-w-0 items-center gap-4 rounded-(--card-radius) border bg-card p-4 text-left", onClick && "outline-none hover:bg-muted/40 focus-visible:ring-2 focus-visible:ring-ring", className)}
      aria-label={typeof label === "string" ? `${label}: ${value.toLocaleString("en-IN")} of ${total.toLocaleString("en-IN")}, ${pct.toFixed(1)}%` : undefined}
    >
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} className="shrink-0" role="img" aria-hidden>
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--muted)" strokeWidth={stroke} />
        <circle
          cx={size / 2} cy={size / 2} r={r} fill="none" stroke={color} strokeWidth={stroke} strokeLinecap={share >= 1 ? "butt" : "round"}
          strokeDasharray={c} strokeDashoffset={c * (1 - share * p)} transform={`rotate(-90 ${size / 2} ${size / 2})`}
        >
          <title>{`${value.toLocaleString("en-IN")} of ${total.toLocaleString("en-IN")}`}</title>
        </circle>
        <text x="50%" y="50%" dominantBaseline="central" textAnchor="middle" className="display num" fill="var(--foreground)" style={{ fontSize: size * 0.22, fontWeight: 600 }}>
          {shown.toFixed(digits)}%
        </text>
      </svg>
      <span className="min-w-0">
        <span className="block text-[13.5px] leading-5 font-medium">{label}</span>
        {sub && <span className="num mt-0.5 block text-[12px] leading-[18px] text-muted-foreground">{sub}</span>}
      </span>
    </Comp>
  )
}
