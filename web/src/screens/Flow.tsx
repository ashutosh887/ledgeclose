import { useEffect, useMemo, useState, type ReactNode } from "react"
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Sankey, Tooltip, XAxis, YAxis } from "recharts"
import type { LinkProps, NodeProps } from "recharts/types/chart/Sankey"
import { useRun } from "@/lib/store"
import { codeInfo, SEVERITY_VAR, splitCodes, stepLabel } from "@/lib/codes"
import { fmtInt, fmtMs, fmtUSD } from "@/lib/format"
import { hashFor, type Go, type ScreenId } from "@/lib/nav"
import { Dot, PageHeader, Panel } from "@/components/bits"
import { Skeleton } from "@/components/ui/skeleton"
import { Button } from "@/components/ui/button"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"

type StepAgg = {
  step: string; invoices: number; flagged: number; cost_usd: number; model_calls: number
  latency_ms_total: number; latency_ms_mean: number; latency_ms_p95: number
}

/* ---------------------------------------------------------------- pipeline diagram */

type PNode = { key: string; x: number; y: number; title: string; count: string; sub: string; to: ScreenId; tone?: string }

const W = 140, H = 70

function Pipeline({ nodes, go }: { nodes: PNode[]; go: Go }) {
  const at = (k: string) => nodes.find((n) => n.key === k)!
  const main = ["ingest", "skills", "verifier", "guard", "exec", "receipt", "journal"]
  const edges: { d: string; tone: string; id: string }[] = []
  for (let i = 0; i < main.length - 1; i++) {
    const a = at(main[i]), b = at(main[i + 1])
    edges.push({ id: `${a.key}-${b.key}`, d: `M${a.x + W} ${a.y + H / 2} L${b.x} ${b.y + H / 2}`, tone: "var(--pay)" })
  }
  const held = at("held"), ask = at("ask"), skills = at("skills"), guard = at("guard"), verifier = at("verifier")
  edges.push({ id: "skills-held", d: `M${skills.x + W / 2} ${skills.y + H} L${skills.x + W / 2} ${held.y + H / 2} L${held.x} ${held.y + H / 2}`, tone: "var(--hold)" })
  edges.push({ id: "verifier-held", d: `M${verifier.x + W / 2} ${verifier.y + H} L${verifier.x + W / 2} ${held.y + H / 2} L${held.x + W} ${held.y + H / 2}`, tone: "var(--hold)" })
  edges.push({ id: "guard-ask", d: `M${guard.x + W / 2} ${guard.y + H} L${guard.x + W / 2} ${ask.y}`, tone: "var(--ask)" })

  return (
    <div className="-mx-1 overflow-x-auto px-1">
      <style>{`
        .lc-flow-edge { stroke-dasharray: 5 7; animation: lc-dash 1.4s linear infinite; }
        .lc-flow-dot { animation: lc-move 2.8s linear infinite; offset-rotate: 0deg; }
        @keyframes lc-dash { to { stroke-dashoffset: -24; } }
        @keyframes lc-move { from { offset-distance: 0%; opacity: 0 } 10% { opacity: 1 } 90% { opacity: 1 } to { offset-distance: 100%; opacity: 0 } }
        @media (prefers-reduced-motion: reduce) { .lc-flow-edge { animation: none; } .lc-flow-dot { display: none; } }
      `}</style>
      <svg viewBox="0 0 1270 250" className="h-auto w-full min-w-[920px]" role="img" aria-labelledby="pipe-t pipe-d">
        <title id="pipe-t">The close pipeline with this run's counts</title>
        <desc id="pipe-d">{nodes.map((n) => `${n.title}: ${n.count} ${n.sub}`).join(". ")}</desc>
        {edges.map((e, i) => (
          <g key={e.id}>
            <path d={e.d} fill="none" stroke="var(--border)" strokeWidth={2} />
            <path d={e.d} fill="none" stroke={e.tone} strokeWidth={2} className="lc-flow-edge" opacity={0.85} />
            <circle r={3.5} fill={e.tone} className="lc-flow-dot" style={{ offsetPath: `path("${e.d}")`, animationDelay: `${(i % 4) * 0.7}s` }} />
          </g>
        ))}
        {nodes.map((n) => (
          <a
            key={n.key}
            href={hashFor(n.to)}
            onClick={(e) => { e.preventDefault(); go(n.to) }}
            aria-label={`${n.title}: ${n.count} ${n.sub}. Open ${n.to}`}
            className="group outline-none [&:focus-visible_rect]:stroke-[var(--ring)] [&:focus-visible_rect]:stroke-[3]"
          >
            <rect x={n.x} y={n.y} width={W} height={H} rx={8} fill="var(--card)" stroke={n.tone ?? "var(--border)"} strokeWidth={n.tone ? 1.5 : 1}
              className="transition-[stroke] group-hover:stroke-[var(--foreground)]" />
            <text x={n.x + 12} y={n.y + 20} fontSize={11.5} fill="var(--muted-foreground)">{n.title}</text>
            <text x={n.x + 12} y={n.y + 44} fontSize={20} fontWeight={600} fill="var(--foreground)" style={{ fontVariantNumeric: "tabular-nums" }}>{n.count}</text>
            <text x={n.x + 12} y={n.y + 60} fontSize={10.5} fill="var(--muted-foreground)">{n.sub}</text>
          </a>
        ))}
      </svg>
    </div>
  )
}

/* ---------------------------------------------------------------- sankey */

type SNode = { name: string; color: string; label?: string }

function SankeyChart({ nodes, links, height, unit }: { nodes: SNode[]; links: { source: number; target: number; value: number }[]; height: number; unit: string }) {
  const total = links.filter((l) => l.source === 0).reduce((a, l) => a + l.value, 0)
  const renderNode = (p: NodeProps) => {
    const n = p.payload as unknown as SNode & { value: number; depth: number }
    const right = n.depth > 0 && p.x > 300
    const labelX = right ? p.x + p.width + 8 : p.x + p.width + 8
    return (
      <g>
        <rect x={p.x} y={p.y} width={p.width} height={Math.max(p.height, 2)} rx={2} fill={n.color} />
        <text x={labelX} y={p.y + p.height / 2} dy="0.35em" fontSize={12} style={{ fill: "var(--foreground)", stroke: "var(--card)", strokeWidth: 4, strokeLinejoin: "round", paintOrder: "stroke" }}>
          {n.label ?? n.name} <tspan style={{ fill: "var(--muted-foreground)", fontVariantNumeric: "tabular-nums" }}>{fmtInt(n.value)}</tspan>
        </text>
      </g>
    )
  }
  const renderLink = (p: LinkProps) => {
    const t = p.payload.target as unknown as SNode
    return (
      <path
        d={`M${p.sourceX},${p.sourceY} C${p.sourceControlX},${p.sourceY} ${p.targetControlX},${p.targetY} ${p.targetX},${p.targetY}`}
        fill="none" stroke={t.color} strokeOpacity={0.28} strokeWidth={Math.max(p.linkWidth, 1)}
      />
    )
  }
  return (
    <ResponsiveContainer width="100%" height={height}>
      <Sankey
        data={{ nodes, links }}
        nodeWidth={10}
        nodePadding={18}
        iterations={0}
        margin={{ top: 8, right: 190, bottom: 8, left: 8 }}
        node={renderNode}
        link={renderLink}
      >
        <Tooltip
          content={({ active, payload }) => {
            if (!active || !payload?.length) return null
            const d = payload[0].payload as { payload?: { source?: SNode; target?: SNode; value?: number; name?: string } }
            const pl = d.payload ?? {}
            const v = Number(pl.value ?? payload[0].value ?? 0)
            const name = pl.source && pl.target ? `${pl.source.label ?? pl.source.name} to ${pl.target.label ?? pl.target.name}` : String(payload[0].name)
            return (
              <div className="rounded-md border bg-popover px-3 py-2 text-[12px] shadow-sm">
                <div className="font-medium">{name}</div>
                <div className="num text-muted-foreground">{fmtInt(v)} {unit}{total ? `, ${((100 * v) / total).toFixed(1)}% of all` : ""}</div>
              </div>
            )
          }}
        />
      </Sankey>
    </ResponsiveContainer>
  )
}

function Legend({ items }: { items: [string, string][] }) {
  return <>{items.map(([c, l]) => <span key={l} className="flex items-center gap-1"><Dot color={c} />{l}</span>)}</>
}

function SrTable({ caption, rows }: { caption: string; rows: [string, ReactNode][] }) {
  return (
    <Collapsible className="mt-3 text-[12.5px]">
      <CollapsibleTrigger render={<Button variant="ghost" size="sm" className="h-7 px-2 text-muted-foreground" />}>Show as a table</CollapsibleTrigger>
      <CollapsibleContent>
        <Table className="mt-2 text-[12.5px]">
          <caption className="sr-only">{caption}</caption>
          <TableBody>
            {rows.map(([k, v]) => (
              <TableRow key={k}><TableHead scope="row" className="h-8 font-normal text-muted-foreground">{k}</TableHead><TableCell className="num py-1 text-right">{v}</TableCell></TableRow>
            ))}
          </TableBody>
        </Table>
      </CollapsibleContent>
    </Collapsible>
  )
}

/* ---------------------------------------------------------------- screen */

export default function Flow({ go }: { go: Go }) {
  const { summary: s, exceptions: ex, cash, breakdown } = useRun()
  const [steps, setSteps] = useState<StepAgg[] | null>(null)
  const [stepsMissing, setStepsMissing] = useState(false)

  useEffect(() => {
    fetch("/api/steps").then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((j: { steps: StepAgg[] }) => setSteps(j.steps), () => setStepsMissing(true))
  }, [s?.run_id])

  const step = (k: string) => steps?.find((x) => x.step === k)

  const pipeline: PNode[] | null = useMemo(() => {
    if (!s) return null
    const v = steps?.find((x) => x.step === "verifier")
    const g = steps?.find((x) => x.step === "guard")
    const x = (i: number) => 10 + i * 180
    return [
      { key: "ingest", x: x(0), y: 20, title: "Ingest", count: fmtInt(s.invoices), sub: "invoices read", to: "run" },
      { key: "skills", x: x(1), y: 20, title: "Skills over the graph", count: fmtInt(s.invoices - s.held), sub: "passed every check", to: "exceptions" },
      { key: "verifier", x: x(2), y: 20, title: "Verifier", count: v ? fmtInt(v.invoices - v.flagged) : "—", sub: "re-derived, agrees", to: "exceptions" },
      { key: "guard", x: x(3), y: 20, title: "Cedar + Verified Perm.", count: g ? fmtInt(g.invoices - g.flagged) : fmtInt(s.paid), sub: "allowed by both", to: "guard", tone: "var(--pay)" },
      { key: "exec", x: x(4), y: 20, title: "Pay executor", count: fmtInt(s.paid), sub: "paid on a signed allow", to: "policy", tone: "var(--pay)" },
      { key: "receipt", x: x(5), y: 20, title: "Signed receipt", count: fmtInt(s.paid), sub: `${fmtInt(s.payments_without_guard_allow)} without an allow`, to: "guard" },
      { key: "journal", x: x(6), y: 20, title: "Journal", count: fmtInt(s.ic_eliminations), sub: s.ic_balanced ? "eliminations, nets to 0" : "eliminations, not balanced", to: "intercompany" },
      { key: "held", x: x(2) - 90 + 0, y: 165, title: "Held with a reason", count: fmtInt(s.held), sub: "denied, reason shown", to: "exceptions", tone: "var(--hold)" },
      { key: "ask", x: x(3), y: 165, title: "Sign-off queue", count: fmtInt(s.asked), sub: "controller signs", to: "signoff", tone: "var(--ask)" },
    ]
  }, [s, steps])

  const invoiceSankey = useMemo(() => {
    if (!s || !ex) return null
    const first = new Map<string, number>()
    for (const h of ex.holds) {
      const c = splitCodes(h.codes)[0] ?? "other"
      first.set(c, (first.get(c) ?? 0) + 1)
    }
    const reasons = [...first.entries()].sort((a, b) => b[1] - a[1])
    const passed = s.paid + s.asked
    const nodes: SNode[] = [
      { name: "Invoices", color: "var(--chart-5)" },
      { name: "All checks pass", color: "var(--pay)" },
      { name: "A check failed", color: "var(--hold)" },
      { name: "Paid", color: "var(--pay)" },
      { name: "Sign-off", color: "var(--ask)" },
      ...reasons.map(([c]) => ({ name: c, label: codeInfo(c).label, color: SEVERITY_VAR[codeInfo(c).severity] })),
    ]
    const links = [
      { source: 0, target: 1, value: passed },
      { source: 0, target: 2, value: ex.holds.length },
      { source: 1, target: 3, value: s.paid },
      { source: 1, target: 4, value: s.asked },
      ...reasons.map(([, n], i) => ({ source: 2, target: 5 + i, value: n })),
    ].filter((l) => l.value > 0)
    return { nodes, links, reasons }
  }, [s, ex])

  const cashSankey = useMemo(() => {
    if (!cash) return null
    const ch = cash.by_channel
    const nodes: SNode[] = [
      { name: "Orders", color: "var(--chart-5)" },
      ...ch.map((c) => ({ name: c.channel, color: "var(--chart-5)" })),
      { name: "Closed", color: "var(--pay)" },
      { name: "Pending", color: "var(--hold)" },
      { name: "Wrong", color: "var(--deny)" },
    ]
    const base = 1 + ch.length
    const links = [
      ...ch.map((c, i) => ({ source: 0, target: 1 + i, value: c.closed + c.pending + c.wrong })),
      ...ch.flatMap((c, i) => [
        { source: 1 + i, target: base, value: c.closed },
        { source: 1 + i, target: base + 1, value: c.pending },
        { source: 1 + i, target: base + 2, value: c.wrong },
      ]),
    ].filter((l) => l.value > 0)
    return { nodes, links }
  }, [cash])

  const notClosed = useMemo(() => {
    if (!cash) return null
    const rows = (cash.by_reason as (typeof cash.by_reason[number] & { status?: string })[])
    const max = Math.max(1, ...rows.map((r) => r.count))
    return { rows, max }
  }, [cash])

  const stepBars = useMemo(() => (steps ?? []).map((x) => ({ ...x, label: stepLabel(x.step) })), [steps])

  return (
    <>
      <PageHeader
        title="Data flow"
        meta={<>How this run moved through the close, with live counts. Click any box to open its screen.{s && <> Run <span className="id">{s.run_id}</span> on <span className="id">{s.data}</span>.</>}</>}
      />
      <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
        <Panel
          title="The pipeline"
          description="Every invoice goes left to right. Only invoices that pass every check, agree with the verifier and are allowed by both policy engines reach the pay executor."
          aside={<Legend items={[["var(--pay)", "towards payment"], ["var(--hold)", "held"], ["var(--ask)", "to the controller"]]} />}
        >
          {pipeline ? <Pipeline nodes={pipeline} go={go} /> : <Skeleton className="h-56" />}
        </Panel>

        <div className="grid grid-cols-[minmax(0,1fr)] gap-6 xl:grid-cols-2">
          <Panel
            title="Invoices: checks to outcome"
            description="Held invoices are grouped by their first reason; one invoice can carry more than one."
            aside={<Legend items={[["var(--pay)", "paid"], ["var(--ask)", "sign-off"], ["var(--deny)", "blocker"], ["var(--hold)", "review"], ["var(--process)", "paperwork"]]} />}
          >
            {invoiceSankey && s ? (
              <>
                <div className="overflow-x-auto"><div className="min-w-[560px]">
                  <SankeyChart nodes={invoiceSankey.nodes} links={invoiceSankey.links} height={380} unit="invoices" />
                </div></div>
                <SrTable caption="Invoices by outcome" rows={[
                  ["Invoices", fmtInt(s.invoices)], ["Paid", fmtInt(s.paid)], ["Sign-off", fmtInt(s.asked)], ["Held", fmtInt(s.held)],
                  ...invoiceSankey.reasons.map(([c, n]) => [`Held: ${codeInfo(c).label}`, fmtInt(n)] as [string, string]),
                ]} />
              </>
            ) : <Skeleton className="h-[380px]" />}
          </Panel>

          <Panel
            title="Customer orders: channel to cash"
            description="Each order traced from sale to bank credit. Wrong means the money broke at a named step."
            aside={<Legend items={[["var(--pay)", "closed"], ["var(--hold)", "pending"], ["var(--deny)", "wrong"]]} />}
          >
            {cashSankey && cash ? (
              <>
                <div className="overflow-x-auto"><div className="min-w-[560px]">
                  <SankeyChart nodes={cashSankey.nodes} links={cashSankey.links} height={300} unit="orders" />
                </div></div>
                <SrTable caption="Orders by channel and status" rows={[
                  ["Orders", fmtInt(cash.orders)], ["Closed", fmtInt(cash.closed)], ["Pending", fmtInt(cash.pending)], ["Wrong", fmtInt(cash.wrong)],
                  ...cash.by_channel.map((c) => [c.channel, `${fmtInt(c.closed)} closed, ${fmtInt(c.pending)} pending, ${fmtInt(c.wrong)} wrong`] as [string, string]),
                ]} />
              </>
            ) : <p className="py-10 text-sm text-muted-foreground">The cash close has not run for this data, so there are no orders to show.</p>}
          </Panel>
        </div>

        <div className="grid grid-cols-[minmax(0,1fr)] gap-6 xl:grid-cols-2">
          <Panel title="Held invoices, every reason" description="An invoice with two problems counts under both.">
            {breakdown ? (
              <ul className="grid gap-1.5">
                {breakdown.holds_by_reason.map((r) => {
                  const max = Math.max(1, ...breakdown.holds_by_reason.map((x) => x.count))
                  const info = codeInfo(r.code)
                  return (
                    <li key={r.code}>
                      <a href={hashFor("exceptions", { code: r.code })}
                        onClick={(e) => { e.preventDefault(); go("exceptions", { code: r.code }) }}
                        className="grid grid-cols-[minmax(0,13rem)_minmax(0,1fr)_4rem] items-center gap-3 rounded px-1 py-0.5 text-[12px] outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring">
                        <span className="truncate">{info.label}</span>
                        <span className="h-2 rounded-full bg-muted"><span className="block h-2 rounded-full" style={{ width: `${(100 * r.count) / max}%`, background: SEVERITY_VAR[info.severity] }} /></span>
                        <span className="num text-right">{fmtInt(r.count)}</span>
                      </a>
                    </li>
                  )
                })}
              </ul>
            ) : <Skeleton className="h-60" />}
          </Panel>
          <Panel title="Orders not closed, by reason" description="Pending waits for evidence or a due date; wrong names the step where money broke." aside={<Legend items={[["var(--hold)", "pending"], ["var(--deny)", "wrong"]]} />}>
            {notClosed ? (
              <div className="grid gap-2">
                <ul className="grid gap-1.5">
                  {notClosed.rows.map((r) => {
                    const wrong = r.status === "wrong"
                    return (
                      <li key={r.reason}>
                        <a href={hashFor("cash", { status: wrong ? "wrong" : "pending", reason: r.reason })}
                          onClick={(e) => { e.preventDefault(); go("cash", { status: wrong ? "wrong" : "pending", reason: r.reason }) }}
                          className="grid grid-cols-[minmax(0,13rem)_minmax(0,1fr)_4rem] items-center gap-3 rounded px-1 py-0.5 text-[12px] outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring">
                          <span className="truncate">{r.reason.replace(/_/g, " ")}</span>
                          <span className="h-2 rounded-full bg-muted"><span className="block h-2 rounded-full" style={{ width: `${(100 * r.count) / notClosed.max}%`, background: wrong ? "var(--deny)" : "var(--hold)" }} /></span>
                          <span className="num text-right">{fmtInt(r.count)}</span>
                        </a>
                      </li>
                    )
                  })}
                </ul>
              </div>
            ) : <Skeleton className="h-60" />}
          </Panel>
        </div>

        <Panel
          title="Time and cost per step"
          description="Summed over every invoice's trace in this run. Flagged means the step stopped the invoice."
          aside={s && <span className="num">{fmtMs(s.ms_per_invoice)} per invoice, {fmtUSD(s.cost_usd_per_invoice, 6)} per invoice, {fmtInt(s.model_calls)} model calls</span>}
        >
          {stepsMissing ? (
            <p className="text-sm text-muted-foreground">This server does not expose per-step totals yet (GET /api/steps). Restart it on the current code to see them.</p>
          ) : !steps ? <Skeleton className="h-72" /> : (
            <div className="grid grid-cols-[minmax(0,1fr)] gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
              <div>
                <p className="mb-2 text-[12px] text-muted-foreground">Total time per step, all invoices</p>
                <ResponsiveContainer width="100%" height={Math.max(220, stepBars.length * 26)}>
                  <BarChart data={stepBars} layout="vertical" margin={{ left: 4, right: 16, top: 0, bottom: 0 }} barCategoryGap="28%">
                    <CartesianGrid horizontal={false} strokeDasharray="2 3" stroke="var(--border)" />
                    <XAxis type="number" tickLine={false} axisLine={false} tick={{ fontSize: 11, fill: "var(--muted-foreground)" }} tickFormatter={(v: number) => `${fmtInt(Math.round(v))} ms`} />
                    <YAxis type="category" dataKey="label" width={150} tickLine={false} axisLine={false} tick={{ fontSize: 11.5, fill: "var(--foreground)" }} />
                    <Tooltip
                      cursor={{ fill: "var(--muted)" }}
                      content={({ active, payload }) => {
                        if (!active || !payload?.length) return null
                        const d = payload[0].payload as StepAgg & { label: string }
                        return (
                          <div className="rounded-md border bg-popover px-3 py-2 text-[12px] shadow-sm">
                            <div className="font-medium">{d.label}</div>
                            <div className="num text-muted-foreground">{fmtMs(d.latency_ms_total)} total, {fmtMs(d.latency_ms_mean)} mean, p95 {fmtMs(d.latency_ms_p95)}</div>
                            <div className="num text-muted-foreground">{fmtInt(d.flagged)} of {fmtInt(d.invoices)} flagged, {fmtUSD(d.cost_usd, 6)}</div>
                          </div>
                        )
                      }}
                    />
                    <Bar dataKey="latency_ms_total" fill="var(--chart-5)" radius={[0, 4, 4, 0]} isAnimationActive={false} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
              <div className="overflow-x-auto">
                <Table className="text-[12.5px]">
                  <TableHeader>
                    <TableRow className="hover:bg-transparent">
                      <TableHead>Step</TableHead>
                      <TableHead className="text-right">Flagged</TableHead>
                      <TableHead className="text-right">Mean</TableHead>
                      <TableHead className="text-right">p95</TableHead>
                      <TableHead className="text-right">Cost</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {steps.map((x) => (
                      <TableRow key={x.step}>
                        <TableCell>{stepLabel(x.step)}</TableCell>
                        <TableCell className="num text-right">{fmtInt(x.flagged)}</TableCell>
                        <TableCell className="num text-right">{fmtMs(x.latency_ms_mean)}</TableCell>
                        <TableCell className="num text-right">{fmtMs(x.latency_ms_p95)}</TableCell>
                        <TableCell className="num text-right">{fmtUSD(x.cost_usd, 4)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
                {step("guard") && <p className="mt-2 text-[11.5px] text-muted-foreground">The guard step includes both policy engines; it runs on every invoice so a deny lists every reason that fired.</p>}
              </div>
            </div>
          )}
        </Panel>
      </div>
    </>
  )
}
