import { useEffect, useMemo, useState } from "react"
import { Loader2, Mail } from "lucide-react"
import { toast } from "sonner"
import { api, emailOutcome, type SignoffRecord, type SignoffResult } from "@/lib/api"
import { useRun } from "@/lib/store"
import { fmtInt, fmtINR, fmtINRShort, parseAmount, shortHash } from "@/lib/format"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Skeleton } from "@/components/ui/skeleton"
import { DecisionBadge, Empty, PageHeader, Panel, Verdict } from "@/components/bits"
import { TraceSheet } from "@/components/TraceSheet"

export default function Signoff() {
  const { exceptions: ex, reload } = useRun()
  const [sel, setSel] = useState<Set<string>>(new Set())
  const [signer, setSigner] = useState("")
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<SignoffResult | null>(null)
  const [log, setLog] = useState<SignoffRecord[]>([])
  const [open, setOpen] = useState<string | null>(null)

  useEffect(() => {
    api.signoffs().then(setLog, () => setLog([]))
  }, [result])

  const queue = useMemo(() => ex?.signoff_queue ?? [], [ex])
  const selectedTotal = queue.filter((q) => sel.has(q.invoice_id)).reduce((t, q) => t + (parseAmount(q.amount) ?? 0), 0)
  const queueTotal = queue.reduce((t, q) => t + (parseAmount(q.amount) ?? 0), 0)
  const allOn = queue.length > 0 && queue.every((q) => sel.has(q.invoice_id))

  const sign = async () => {
    if (!signer.trim() || !sel.size) return
    setBusy(true)
    try {
      const r = await api.signoff([...sel], signer.trim())
      setResult(r)
      setSel(new Set())
      const paid = r.changed.filter((c) => c.after === "pay").length
      toast.success(`Signed and released: ${paid} of ${r.changed.length} paid after the guard`)
      await reload()
    } catch (e) {
      toast.error(`Sign-off failed: ${(e as Error).message}`)
    } finally {
      setBusy(false)
    }
  }

  const [mailBusy, setMailBusy] = useState(false)
  const mailReport = async () => {
    setMailBusy(true)
    try {
      const o = emailOutcome(await api.emailCloseReport())
      if (o.ok) toast.success(`Close report: ${o.text}`)
      else toast.error(`Close report: ${o.text}`)
    } catch (e) {
      toast.error(`Close report failed: ${(e as Error).message}`)
    } finally {
      setMailBusy(false)
    }
  }

  if (!ex) return <Skeleton className="h-[600px]" />

  return (
    <>
    <PageHeader title="Sign-off queue" meta="Invoices that passed every check but sit above the auto-pay limit. A controller signs; the pay guard still decides each payment." />
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6 xl:grid-cols-12">
      <Panel
        className="xl:col-span-8"
        bodyClassName="p-0"
        title={<span className="num">{fmtInt(queue.length)} invoices above the auto-pay limit, {fmtINRShort(queueTotal)}</span>}
        aside={<span>Each passed every check; only the amount needs a controller</span>}
      >
        <div className="max-h-[calc(100vh-330px)] min-h-[240px] overflow-auto">
          <Table className="text-[13px]">
            <TableHeader className="sticky top-0 z-10 bg-card shadow-[0_1px_0_var(--border)]">
              <TableRow className="hover:bg-transparent">
                <TableHead className="w-10">
                  <Checkbox
                    checked={allOn}
                    indeterminate={sel.size > 0 && !allOn}
                    onCheckedChange={(v) => setSel(v ? new Set(queue.map((q) => q.invoice_id)) : new Set())}
                    aria-label="Select all"
                  />
                </TableHead>
                <TableHead>Invoice</TableHead>
                <TableHead>Company</TableHead>
                <TableHead>Vendor</TableHead>
                <TableHead className="text-right">Amount</TableHead>
                <TableHead>Why it waits</TableHead>
                <TableHead className="w-16" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {queue.map((q) => {
                const on = sel.has(q.invoice_id)
                return (
                  <TableRow key={q.invoice_id} data-state={on ? "selected" : undefined}>
                    <TableCell>
                      <Checkbox
                        checked={on}
                        onCheckedChange={(v) =>
                          setSel((s) => {
                            const n = new Set(s)
                            if (v) n.add(q.invoice_id)
                            else n.delete(q.invoice_id)
                            return n
                          })
                        }
                        aria-label={`Select ${q.invoice_id}`}
                      />
                    </TableCell>
                    <TableCell className="id font-medium">{q.invoice_id}</TableCell>
                    <TableCell className="id">{q.company_id}</TableCell>
                    <TableCell className="id">{q.vendor_id}</TableCell>
                    <TableCell className="num text-right">{fmtINR(q.amount, true)}</TableCell>
                    <TableCell className="min-w-[240px] whitespace-normal text-muted-foreground">{q.explanation}</TableCell>
                    <TableCell>
                      <Button variant="ghost" size="sm" className="h-6 px-2 text-xs" onClick={() => setOpen(q.invoice_id)}>Trace</Button>
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
          {!queue.length && <Empty>Nothing is waiting for sign-off in this run.</Empty>}
        </div>
      </Panel>

      <div className="grid min-w-0 content-start gap-4 xl:col-span-4">
        <Panel title="Sign and release">
          <div className="space-y-3">
            <div className="num flex justify-between text-[13px]">
              <span className="text-muted-foreground">Selected</span>
              <span>{fmtInt(sel.size)} invoices, {fmtINR(selectedTotal, true)}</span>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="signer" className="text-xs">Signer</Label>
              <Input id="signer" value={signer} onChange={(e) => setSigner(e.target.value)} placeholder="Name of the controller signing" maxLength={120} />
            </div>
            <Button className="w-full" disabled={busy || !sel.size || !signer.trim()} onClick={() => void sign()}>
              {busy && <Loader2 className="size-4 animate-spin" />}
              Sign and release
            </Button>
            <p className="text-[11.5px] leading-4 text-muted-foreground">
              Your signature is recorded, then the close re-runs with these ids as approvals. The Cedar guard still decides each payment; signing cannot override a failed check.
            </p>
          </div>
        </Panel>

        <Panel title="Close by email">
          <div className="space-y-3">
            <Button variant="outline" className="w-full" disabled={mailBusy} onClick={() => void mailReport()}>
              {mailBusy ? <Loader2 className="size-4 animate-spin" /> : <Mail className="size-4" />}
              Email the close report
            </Button>
            <p className="text-[11.5px] leading-4 text-muted-foreground">
              Sends counts, amounts, the top holds and the first 10 sign-off items to the controller's address. Each item has single-use Approve and Reject links; an approval goes through this same sign-off and the guard still decides.
            </p>
          </div>
        </Panel>

        {result && (
          <Panel title="What changed" aside={<span className="id">{result.run_id_after}</span>}>
            <div className="space-y-3">
              <table className="num w-full text-[13px]">
                <thead>
                  <tr className="text-xs text-muted-foreground"><th className="text-left font-normal" /><th className="text-right font-normal">Before</th><th className="text-right font-normal">After</th></tr>
                </thead>
                <tbody>
                  {([["paid", "Paid"], ["held", "Held"], ["asked", "Waiting sign-off"]] as const).map(([k, name]) => (
                    <tr key={k}>
                      <td className="py-0.5">{name}</td>
                      <td className="text-right">{fmtInt(result.before[k])}</td>
                      <td className="text-right font-medium">{fmtInt(result.after[k])}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <ul className="divide-y border-y">
                {result.changed.map((c) => (
                  <li key={c.invoice_id} className="flex items-center justify-between gap-2 py-1.5 text-[12.5px]">
                    <span className="id">{c.invoice_id}</span>
                    <span className="flex items-center gap-1.5"><DecisionBadge decision={c.before} /><span className="text-muted-foreground">to</span><DecisionBadge decision={c.after} /></span>
                    <Verdict allowed={c.guard_allowed}>{c.guard_allowed ? "Guard allowed" : `Denied: ${c.guard_reasons.join(", ")}`}</Verdict>
                  </li>
                ))}
              </ul>
              <p className="text-[11.5px] text-muted-foreground">
                {result.other_changes.length ? `${result.other_changes.length} other invoices changed decision: ${result.other_changes.join(", ")}` : "No other invoice changed decision."}
              </p>
            </div>
          </Panel>
        )}
      </div>

      <Panel className="xl:col-span-12" bodyClassName="p-0" title="Sign-off log" aside={<span>Append-only, one line per signature</span>}>
        {log.length ? (
          <Table className="text-[13px]">
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead>Signed at</TableHead>
                <TableHead>Signer</TableHead>
                <TableHead className="text-right">Invoices</TableHead>
                <TableHead>Ids</TableHead>
                <TableHead>Data</TableHead>
                <TableHead>Run before</TableHead>
                <TableHead>Policy</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {[...log].reverse().map((r, i) => (
                <TableRow key={i}>
                  <TableCell className="num whitespace-nowrap">{r.at.replace("T", " ").slice(0, 19)}</TableCell>
                  <TableCell>{r.signer}</TableCell>
                  <TableCell className="num text-right">{fmtInt(r.invoice_ids.length)}</TableCell>
                  <TableCell className="id max-w-[340px] truncate" title={r.invoice_ids.join(", ")}>{r.invoice_ids.join(", ")}</TableCell>
                  <TableCell className="id">{r.data}</TableCell>
                  <TableCell className="id">{r.run_id_before}</TableCell>
                  <TableCell className="id">{shortHash(r.policy_hash)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : (
          <Empty>No sign-offs yet. Select invoices above, add your name and sign.</Empty>
        )}
      </Panel>
      <TraceSheet invoiceId={open} onClose={() => setOpen(null)} />
    </div>
    </>
  )
}
