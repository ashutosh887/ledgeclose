import { useMemo, useState } from "react"
import { ArrowDown, ArrowUp, Search } from "lucide-react"
import { useRun } from "@/lib/store"
import { codeInfo, SEVERITY_LABEL, SEVERITY_ORDER, splitCodes, worstSeverity, type Severity } from "@/lib/codes"
import { fmtInt, fmtINR, fmtINRShort, parseAmount } from "@/lib/format"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Skeleton } from "@/components/ui/skeleton"
import { Button } from "@/components/ui/button"
import { Empty, PageHeader, Panel, ReasonBadge, rowClass, rowKeys, SeverityBadge } from "@/components/bits"
import { TraceSheet } from "@/components/TraceSheet"

const ALL = "__all"
type SortKey = "invoice_id" | "amount" | "severity"

export default function ExceptionsScreen() {
  const { exceptions: ex } = useRun()
  const [code, setCode] = useState(ALL)
  const [company, setCompany] = useState(ALL)
  const [sev, setSev] = useState<Severity | typeof ALL>(ALL)
  const [q, setQ] = useState("")
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean }>({ key: "severity", desc: false })
  const [open, setOpen] = useState<string | null>(null)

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

  if (!ex) return <Skeleton className="h-[600px]" />

  const total = rows.reduce((t, r) => t + (r.amt ?? 0), 0)
  const sevCounts = Object.fromEntries(SEVERITY_ORDER.map((s) => [s, ex.holds.filter((h) => worstSeverity(splitCodes(h.codes)) === s).length]))
  const filtered = code !== ALL || company !== ALL || sev !== ALL || q
  const codeItems = [{ value: ALL, label: "All reasons" }, ...ex.codes.map((c) => ({ value: c, label: codeInfo(c).label }))]
  const coItems = [{ value: ALL, label: "All companies" }, ...ex.companies.map((c) => ({ value: c, label: c }))]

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
    <div className="grid gap-4">
      <PageHeader title="Exceptions" meta={<span className="num">{fmtInt(ex.holds.length)} invoices held from payment, each with its reasons and a full trace. Arrow keys move, Enter opens the trace.</span>} />
      <div className="flex flex-wrap items-center gap-2">
        {SEVERITY_ORDER.map((s) => (
          <button
            key={s}
            onClick={() => setSev(sev === s ? ALL : s)}
            aria-pressed={sev === s}
            className={`rounded-md border bg-card px-3 py-1.5 text-left ${sev === s ? "ring-2 ring-ring" : "hover:bg-muted/50"}`}
          >
            <SeverityBadge severity={s}>{SEVERITY_LABEL[s]}</SeverityBadge>
            <span className="num ml-2 text-[15px] font-semibold">{fmtInt(sevCounts[s])}</span>
          </button>
        ))}
        <p className="max-w-md text-xs text-muted-foreground sm:ml-2">
          Blocker: paying would send money to the wrong party or twice. Review: right party, wrong amount or tax. Paperwork: a document is missing.
        </p>
      </div>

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
                <TableHead>Company</TableHead>
                <TableHead>Vendor</TableHead>
                <SortHead k="amount" right>Amount</SortHead>
                <SortHead k="severity">Reasons</SortHead>
                <TableHead className="w-[38%] min-w-[280px]">Explanation</TableHead>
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
                  <TableCell className="id font-medium">{h.invoice_id}</TableCell>
                  <TableCell className="id">{h.company_id || "—"}</TableCell>
                  <TableCell className="id">{h.vendor_id || "—"}</TableCell>
                  <TableCell className="num text-right whitespace-nowrap">
                    {h.amt === null ? <span className="text-muted-foreground" title={h.amount}>unreadable</span> : fmtINR(h.amt, true)}
                  </TableCell>
                  <TableCell>
                    <div className="flex max-w-[260px] flex-wrap gap-1">{h.codeList.map((c) => <ReasonBadge key={c} code={c} />)}</div>
                  </TableCell>
                  <TableCell className="max-w-0 text-muted-foreground">
                    <p className="line-clamp-2 text-[12.5px] leading-[18px] whitespace-normal">{h.explanation}</p>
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
