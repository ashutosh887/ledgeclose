import { useState, type ReactNode } from "react"
import { cn } from "@/lib/utils"
import { useEnterProgress } from "./motion"

export type SplitPart = { key: string; label: string; value: number; color: string; detail?: ReactNode }

/** A 100% bar whose segments grow in from the left; hover or focus a segment to read its count and share. */
export function SplitBar({ parts, format = (v) => v.toLocaleString("en-IN"), height = 18, className, label }: {
  parts: SplitPart[]; format?: (v: number) => string; height?: number; className?: string; label: string
}) {
  const p = useEnterProgress(900)
  const [hot, setHot] = useState<string | null>(null)
  const total = parts.reduce((a, x) => a + Math.max(0, x.value), 0)
  if (!total) return <p className="text-sm text-muted-foreground">Nothing to show.</p>
  return (
    <div className={cn("grid gap-2.5", className)}>
      <div className="flex w-full gap-[2px] overflow-hidden rounded-[4px]" style={{ height }} role="list" aria-label={label}>
        {parts.filter((x) => x.value > 0).map((x) => {
          const share = x.value / total
          return (
            <div
              key={x.key}
              role="listitem"
              tabIndex={0}
              aria-label={`${x.label}: ${format(x.value)}, ${(share * 100).toFixed(1)}%`}
              title={`${x.label}: ${format(x.value)} (${(share * 100).toFixed(1)}%)`}
              onMouseEnter={() => setHot(x.key)} onMouseLeave={() => setHot(null)} onFocus={() => setHot(x.key)} onBlur={() => setHot(null)}
              className="min-w-[3px] outline-none transition-[opacity,filter] duration-200 focus-visible:ring-2 focus-visible:ring-ring"
              style={{ flexGrow: 0, flexShrink: 0, flexBasis: `calc(${share * 100 * p}% - 2px)`, background: x.color, opacity: hot && hot !== x.key ? 0.45 : 1 }}
            />
          )
        })}
      </div>
      <ul className="flex flex-wrap gap-x-5 gap-y-1.5 text-[12.5px]">
        {parts.map((x) => (
          <li key={x.key} className={cn("flex items-center gap-1.5 transition-opacity", hot && hot !== x.key && "opacity-50")}>
            <span aria-hidden className="inline-block size-2.5 rounded-[2px]" style={{ background: x.color }} />
            <span className="text-muted-foreground">{x.label}</span>
            <span className="num font-medium">{format(x.value)}</span>
            <span className="num text-muted-foreground">{((x.value / total) * 100).toFixed(1)}%</span>
            {x.detail && <span className="num text-muted-foreground">{x.detail}</span>}
          </li>
        ))}
      </ul>
    </div>
  )
}
