import { useEffect, useState } from "react"
import { Loader2 } from "lucide-react"
import { toast } from "sonner"
import { api, type Dataset, type Summary } from "@/lib/api"
import { useRun } from "@/lib/store"
import { fmtInt, fmtINRShort, fmtMs, fmtUSD } from "@/lib/format"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { PageHeader, Panel } from "@/components/bits"

function SummaryTable({ before, after }: { before: Summary | null; after: Summary }) {
  const rows: [string, (s: Summary) => string][] = [
    ["Data", (s) => s.data],
    ["Run", (s) => s.run_id],
    ["Invoices", (s) => fmtInt(s.invoices)],
    ["Paid", (s) => `${fmtInt(s.paid)} / ${fmtINRShort(s.paid_amount)}`],
    ["Held", (s) => fmtInt(s.held)],
    ["Waiting sign-off", (s) => fmtInt(s.asked)],
    ["Wrong payments", (s) => (s.wrong_payments === null ? "no labels" : fmtInt(s.wrong_payments))],
    ["Payments without a guard allow", (s) => fmtInt(s.payments_without_guard_allow)],
    ["Intercompany balanced", (s) => (s.ic_balanced ? "yes" : "no")],
    ["Cost per invoice", (s) => fmtUSD(s.cost_usd_per_invoice, 5)],
    ["Time per invoice", (s) => fmtMs(s.ms_per_invoice)],
    ["Model calls", (s) => fmtInt(s.model_calls)],
  ]
  return (
    <Table className="text-[13px]">
      <TableHeader>
        <TableRow className="hover:bg-transparent">
          <TableHead />
          {before && <TableHead className="text-right">Previous run</TableHead>}
          <TableHead className="text-right">This run</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map(([k, f]) => (
          <TableRow key={k}>
            <TableCell className="text-muted-foreground">{k}</TableCell>
            {before && <TableCell className="num text-right text-muted-foreground">{f(before)}</TableCell>}
            <TableCell className="num text-right font-medium">{f(after)}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

export default function RunScreen() {
  const { summary, reload } = useRun()
  const [sets, setSets] = useState<Dataset[]>([])
  const [dir, setDir] = useState("")
  const [busy, setBusy] = useState(false)
  const [elapsed, setElapsed] = useState(0)
  const [result, setResult] = useState<{ before: Summary | null; after: Summary; ms: number } | null>(null)

  useEffect(() => {
    api.datasets().then(setSets, () => setSets([]))
  }, [])
  useEffect(() => {
    if (!dir && summary) setDir(summary.data)
  }, [summary, dir])
  useEffect(() => {
    if (!busy) return
    const t0 = performance.now()
    const id = setInterval(() => setElapsed(performance.now() - t0), 100)
    return () => clearInterval(id)
  }, [busy])

  const run = async () => {
    setBusy(true)
    const before = summary
    const t0 = performance.now()
    try {
      const r = await api.run(dir.trim())
      setResult({ before, after: r.summary, ms: performance.now() - t0 })
      toast.success(`Closed ${r.summary.data}: ${fmtInt(r.summary.paid)} paid, ${fmtInt(r.summary.held)} held, ${fmtInt(r.summary.asked)} for sign-off`)
      await reload()
    } catch (e) {
      toast.error(`Run failed: ${(e as Error).message}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
    <PageHeader title="Run on new data" meta="Close any folder under data/ with the same skills, guard and trace, then compare it with the run on screen." />
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6 xl:grid-cols-12">
      <div className="grid min-w-0 content-start gap-4 xl:col-span-5">
        <Panel title="Close a folder">
          <div className="space-y-3">
            <p className="text-[12.5px] leading-5 text-muted-foreground">
              Runs the whole close on a folder under <span className="id">data/</span> with the same skills, guard and trace. Any signatures already given for that folder are applied; nothing else carries over.
            </p>
            <div className="space-y-1.5">
              <Label htmlFor="dir" className="text-xs">Folder</Label>
              <Input id="dir" value={dir} onChange={(e) => setDir(e.target.value)} placeholder="data/close" className="id" />
            </div>
            <Button className="w-full" disabled={busy || !dir.trim()} onClick={() => void run()}>
              {busy && <Loader2 className="size-4 animate-spin" />}
              {busy ? `Closing… ${(elapsed / 1000).toFixed(1)} s` : "Run the close"}
            </Button>
          </div>
        </Panel>
        <Panel title="Folders found" bodyClassName="p-0" aside={<span>Each must hold an invoices.csv</span>}>
          <Table className="text-[13px]">
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead>Folder</TableHead>
                <TableHead className="text-right">Invoices</TableHead>
                <TableHead>Labels</TableHead>
                <TableHead />
              </TableRow>
            </TableHeader>
            <TableBody>
              {sets.map((d) => (
                <TableRow key={d.data_dir} data-state={d.data_dir === dir ? "selected" : undefined}>
                  <TableCell className="id">{d.data_dir}</TableCell>
                  <TableCell className="num text-right">{fmtInt(d.invoices)}</TableCell>
                  <TableCell className="text-muted-foreground">{d.labelled ? "scored" : "none"}</TableCell>
                  <TableCell className="text-right">
                    <Button variant="ghost" size="sm" className="h-6 px-2 text-xs" onClick={() => setDir(d.data_dir)}>Choose</Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          {!sets.length && <p className="px-4 py-6 text-sm text-muted-foreground">No folder under data/ has an invoices.csv yet. Copy one in, then reload.</p>}
        </Panel>
      </div>

      <Panel
        className="xl:col-span-7"
        bodyClassName="p-0"
        title={result ? "Result" : "Current run"}
        aside={result && <span className="num">Round trip {fmtMs(result.ms)}</span>}
      >
        {result ? <SummaryTable before={result.before} after={result.after} /> : summary ? <SummaryTable before={null} after={summary} /> : null}
      </Panel>
    </div>
    </>
  )
}
