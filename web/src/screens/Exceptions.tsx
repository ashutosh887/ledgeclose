import { useMemo, useState } from "react"
import { ArrowDown, ArrowUp, Search } from "lucide-react"
import { useRun } from "@/lib/store"
import { codeInfo, SEVERITY_LABEL, SEVERITY_ORDER, splitCodes, worstSeverity, type Severity } from "@/lib/codes"
import { fmtInt, fmtINR, fmtINRShort, parseAmount } from "@/lib/format"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Button } from "@/components/ui/button"
import { Empty, PageHeader, Panel, ReasonBadge, rowClass, rowKeys, SeverityBadge, ScreenSkeleton } from "@/components/bits"
import { TraceSheet } from "@/components/TraceSheet"
import { ReasonTreemap } from "@/components/viz/ReasonTreemap"

const ALL = "__all"
type SortKey = "invoice_id" | "amount" | "severity"

export default function ExceptionsScreen({ params = {} }: { params?: Record<string, string> }) {
  const { exceptions: ex } = useRun()
  const [code, setCode] = useState(params.code ?? ALL)
  const [company, setCompany] = useState(params.company ?? ALL)
  const [sev, setSev] = useState<Severity | typeof ALL>(ALL)
  const [q, setQ] = useState("")
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean }>({ key: "severity", desc: false })
  const [open, setOpen] = useState<string | null>(params.open ?? null)

  const rows = useMemo(() => {
    if (!ex) return []
    const r = ex.holds.map((h) => {
      const codes = splitCodes(h.codes)
      return { ...h, codeList: codes, sev: worstSeverity(codes), amt: parseAmount(h.amount) }
    })
    const needle = q.trim().toLowerCase()
    const f = r.filter(
      (h) =>
        (code === ALL || h.codeList.includes(code)) &&
        (company === ALL || h.company_id === company) &&
        (sev === ALL || h.sev === sev) &&
        (!needle || h.invoice_id.toLowerCase().includes(needle) || h.vendor_id.toLowerCase().includes(needle)),
    )
    const dir = sort.desc ? -1 : 1
    return f.sort((a, b) => {
      if (sort.key === "amount") return dir * ((a.amt ?? -1) - (b.amt ?? -1))
      if (sort.key === "severity") {
        const d = SEVERITY_ORDER.indexOf(a.sev) - SEVERITY_ORDER.indexOf(b.sev)
        return d ? dir * d : (b.amt ?? 0) - (a.amt ?? 0)
      }
      return dir * a.invoice_id.localeCompare(b.invoice_id)
    })
  }, [ex, code, company, sev, q, sort])

  if (!ex) return <ScreenSkeleton figures={0} rows={12} />

  const total = rows.reduce((t, r) => t + (r.amt ?? 0), 0)
  const sevCounts = Object.fromEntries(SEVERITY_ORDER.map((s) => [s, ex.holds.filter((h) => worstSeverity(splitCodes(h.codes)) === s).length]))
  const filtered = code !== ALL || company !== ALL || sev !== ALL || q
  const codeItems = [{ value: ALL, label: "All reasons" }, ...ex.codes.map((c) => ({ value: c, label: codeInfo(c).label }))]
  const coItems = [{ value: ALL, label: "All companies" }, ...ex.companies.map((c) => ({ value: c, label: c }))]
  // Held amount per reason code, from the same holds as the table; an invoice with two reasons counts under both.
  const byReason = new Map<string, { code: string; count: number; amount: number }>()
  for (const h of ex.holds) {
    const amt = parseAmount(h.amount) ?? 0
    for (const c of splitCodes(h.codes)) {
      const r = byReason.get(c) ?? { code: c, count: 0, amount: 0 }
      r.count += 1
      r.amount += amt
      byReason.set(c, r)
    }
  }

  const SortHead = ({ k, children, right }: { k: SortKey; children: string; right?: boolean }) => (
    <TableHead className={right ? "text-right" : undefined}>
      <button
        className={`inline-flex items-center gap-1 hover:text-foreground ${right ? "flex-row-reverse" : ""}`}
        onClick={() => setSort((s) => ({ key: k, desc: s.key === k ? !s.desc : k === "amount" }))}
      >
        {children}
        {sort.key === k && (sort.desc ? <ArrowDown className="size-3" /> : <ArrowUp className="size-3" />)}
      </button>
    </TableHead>
  )

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <PageHeader title="Exceptions" meta={<span className="num">{fmtInt(ex.holds.length)} invoices held from payment. Open one to see why, the full trace and the guard's answer.</span>} />
      <div className="flex flex-wrap items-center gap-2">
        {SEVERITY_ORDER.map((s) => (
          <button
            key={s}
            onClick={() => setSev(sev === s ? ALL : s)}
            aria-pressed={sev === s}
            className={`rounded-lg border bg-card px-3 py-2 text-left ${sev === s ? "ring-2 ring-ring" : "hover:bg-muted/50"}`}
          >
            <SeverityBadge severity={s}>{SEVERITY_LABEL[s]}</SeverityBadge>
            <span className="num ml-2 text-[15px] font-semibold">{fmtInt(sevCounts[s])}</span>
          </button>
        ))}
        <p className="max-w-md text-xs text-muted-foreground sm:ml-2">
          Blocker: paying would send money to the wrong party or twice. Review: right party, wrong amount or tax. Paperwork: a document is missing.
        </p>
      </div>

      {byReason.size > 0 && (
        <Panel
          title="Held money by reason"
          aside={<><span>Area is the amount held; click a reason to filter</span>{code !== ALL && <button className="underline underline-offset-2 hover:text-foreground" onClick={() => setCode(ALL)}>Show all</button>}</>}
        >
          <ReasonTreemap reasons={[...byReason.values()]} height={240} selected={code !== ALL ? code : undefined} onPick={(c) => setCode(code === c ? ALL : c)} />
          <p className="mt-3 text-[11.5px] text-muted-foreground">An invoice held for two reasons counts under both, so the areas add up to more than the money held.</p>
        </Panel>
      )}

      <Panel
        bodyClassName="p-0"
        title={
          <span className="num">
            {fmtInt(rows.length)} held invoices{filtered ? ` of ${fmtInt(ex.holds.length)}` : ""}, {fmtINRShort(total)}
          </span>
        }
        aside={
          <>
            <div className="relative w-full sm:w-auto">
              <Search className="pointer-events-none absolute top-1/2 left-2 size-3.5 -translate-y-1/2 text-muted-foreground" />
              <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Invoice or vendor id" className="h-7 w-full pl-7 text-xs sm:w-48" aria-label="Search by invoice id" />
            </div>
            <Select items={codeItems} value={code} onValueChange={(v) => setCode((v as string) ?? ALL)}>
              <SelectTrigger size="sm" className="h-7 w-full text-xs sm:w-52" aria-label="Reason"><SelectValue /></SelectTrigger>
              <SelectContent>
                {codeItems.map((i) => <SelectItem key={i.value} value={i.value}>{i.label}</SelectItem>)}
              </SelectContent>
            </Select>
            <Select items={coItems} value={company} onValueChange={(v) => setCompany((v as string) ?? ALL)}>
              <SelectTrigger size="sm" className="h-7 w-full text-xs sm:w-36" aria-label="Company"><SelectValue /></SelectTrigger>
              <SelectContent>
                {coItems.map((i) => <SelectItem key={i.value} value={i.value}>{i.label}</SelectItem>)}
              </SelectContent>
            </Select>
            {filtered && (
              <Button variant="ghost" size="sm" className="h-7 text-xs" onClick={() => { setCode(ALL); setCompany(ALL); setSev(ALL); setQ("") }}>
                Clear filters
              </Button>
            )}
          </>
        }
      >
        <div className="max-h-[calc(100vh-300px)] min-h-[320px] overflow-auto">
          <Table className="text-[13px]">
            <TableHeader className="sticky top-0 z-10 bg-card shadow-[0_1px_0_var(--border)]">
              <TableRow className="hover:bg-transparent">
                <SortHead k="invoice_id">Invoice</SortHead>
                <TableHead className="hidden sm:table-cell">Company</TableHead>
                <SortHead k="amount" right>Amount</SortHead>
                <SortHead k="severity">Reasons</SortHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((h) => (
                <TableRow
                  key={h.invoice_id}
                  onClick={() => setOpen(h.invoice_id)}
                  onKeyDown={rowKeys(() => setOpen(h.invoice_id))}
                  tabIndex={0}
                  className={`${rowClass} align-top`}
                >
                  <TableCell className="py-3">
                    <span className="id block font-medium">{h.invoice_id}</span>
                    <span className="id block text-[11.5px] text-muted-foreground">from {h.vendor_id || "unknown vendor"}</span>
                  </TableCell>
                  <TableCell className="id hidden sm:table-cell">{h.company_id || "—"}</TableCell>
                  <TableCell className="num text-right whitespace-nowrap">
                    {h.amt === null ? <span className="text-muted-foreground" title={h.amount}>unreadable</span> : fmtINR(h.amt, true)}
                  </TableCell>
                  <TableCell>
                    <div className="flex min-w-[160px] max-w-[340px] flex-wrap gap-1">{h.codeList.map((c) => <ReasonBadge key={c} code={c} />)}</div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          {!rows.length && <Empty>No held invoice matches these filters. Clear them to see all {fmtInt(ex.holds.length)}.</Empty>}
        </div>
      </Panel>
      <TraceSheet invoiceId={open} onClose={() => setOpen(null)} />
    </div>
  )
}
