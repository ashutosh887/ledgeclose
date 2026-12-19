/** Cedar policy with line numbers; blocks whose @id is in `fired` are tinted. */
export function PolicyText({ text, fired }: { text: string; fired: Set<string> }) {
  const lines = text.split("\n")
  let current: string | null = null
  return (
    <pre className="id text-[12px] leading-[19px]">
      {lines.map((l, i) => {
        const m = l.match(/@id\("([^"]+)"\)/)
        if (m) current = m[1]
        else if (!l.trim()) current = null
        const hot = current !== null && fired.has(current)
        const comment = l.trim().startsWith("//")
        return (
          <div key={i} id={m ? `rule-${m[1]}` : undefined} className="flex" style={hot ? { background: "color-mix(in oklab, var(--deny) 10%, transparent)" } : undefined}>
            <span className="w-10 shrink-0 pr-3 text-right text-muted-foreground/70 select-none">{i + 1}</span>
            <span className={comment ? "text-muted-foreground" : m ? "font-medium" : undefined} style={m && hot ? { color: "var(--deny)" } : undefined}>{l || " "}</span>
          </div>
        )
      })}
    </pre>
  )
}

export function ruleIds(text: string) {
  const out: { id: string; line: number; effect: string }[] = []
  const lines = text.split("\n")
  lines.forEach((l, i) => {
    const m = l.match(/@id\("([^"]+)"\)/)
    if (!m) return
    const next = lines.slice(i + 1, i + 4).find((x) => /^\s*(permit|forbid)/.test(x)) ?? ""
    out.push({ id: m[1], line: i + 1, effect: next.trim().startsWith("forbid") ? "forbid" : next.trim().startsWith("permit") ? "permit" : "" })
  })
  return out
}
