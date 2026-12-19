import { useEffect, useState } from "react"
import { api, type SignoffRecord } from "@/lib/api"
import { useRun } from "@/lib/store"
import { AREAS, buildChecklist, companyStatus, progressOf } from "@/lib/checklist"
import { fmtInt, fmtINRShort, shortHash } from "@/lib/format"
import type { Go } from "@/lib/nav"
import { Download } from "lucide-react"
import { buttonVariants } from "@/components/ui/button"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Empty, Meter, PageHeader, Panel, rowClass, rowKeys, Segmented, StatusPill, TONE_VAR, ScreenSkeleton } from "@/components/bits"

type Filter = "all" | "open" | "done"

export default function Checklist({ go }: { go: Go }) {
  const { summary: s, exceptions: ex, breakdown: b, cash, cashNotRun } = useRun()
  const [filter, setFilter] = useState<Filter>("all")
  const [log, setLog] = useState<SignoffRecord[]>([])
  useEffect(() => {
    api.signoffs().then(setLog, () => setLog([]))
  }, [])

  if (!s || !b) return <ScreenSkeleton figures={0} rows={10} />

  const tasks = buildChecklist(s, ex, cash, cashNotRun)
  const prog = progressOf(tasks)
  const isOpen = (t: (typeof tasks)[number]) => t.tone !== "done" && t.tone !== "neutral"
  const shown = tasks.filter((t) => filter === "all" || (filter === "open" ? isOpen(t) : t.tone === "done"))

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <PageHeader
        title="Checklist"
        meta={<span className="num">{prog.done} of {prog.total} tasks done. Status comes from the run itself; a task closes when its figures do.</span>}
        actions={
          <>
          <a className={buttonVariants({ variant: "outline", size: "sm" })} href="/api/close-pack" download title="Exception list, decisions, journals, trial balance, checklist, payment receipts and the guard policy, with a SHA-256 manifest">
            <Download />Close pack (ZIP)
          </a>
          <Segmented
            label="Show"
            value={filter}
            onChange={setFilter}
            options={[
              { value: "all", label: "All", count: tasks.length },
              { value: "open", label: "Open", count: tasks.filter(isOpen).length },
              { value: "done", label: "Done", count: tasks.filter((t) => t.tone === "done").length },
            ]}
          />
          </>
        }
      />

      <Panel bodyClassName="p-0" title="Close tasks" aside={<span>Enter opens the screen that holds the work</span>}>
        <Table className="text-[13px]">
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead className="w-[38%] min-w-[240px]">Task</TableHead>
              <TableHead>Owner</TableHead>
              <TableHead>Status</TableHead>
              <TableHead className="min-w-[160px]">Progress</TableHead>
              <TableHead className="min-w-[220px]">Detail</TableHead>
            </TableRow>
          </TableHeader>
          {AREAS.map((area) => {
            const rows = shown.filter((t) => t.area === area)
            if (!rows.length) return null
            return (
              <TableBody key={area} className="[&_tr:last-child]:border-b">
                <TableRow className="bg-muted/50 hover:bg-muted/50">
                  <TableCell colSpan={5} className="py-1.5 text-[12px] font-semibold">
                    {area} <span className="num ml-1 font-normal text-muted-foreground">{rows.filter((t) => t.tone === "done").length} of {rows.length} done</span>
                  </TableCell>
                </TableRow>
                {rows.map((t) => {
                  const pct = t.total ? (t.done / t.total) * 100 : 0
                  return (
                    <TableRow key={t.id} tabIndex={0} onClick={() => go(t.screen)} onKeyDown={rowKeys(() => go(t.screen))} className={rowClass}>
                      <TableCell className="font-medium whitespace-normal">{t.name}</TableCell>
                      <TableCell className="text-muted-foreground">{t.owner}</TableCell>
                      <TableCell><StatusPill tone={t.tone}>{t.status}</StatusPill></TableCell>
                      <TableCell>
                        {t.total ? (
                          <div className="flex items-center gap-2">
                            <Meter pct={pct} color={TONE_VAR[t.tone === "done" ? "done" : t.tone]} className="w-24" />
                            <span className="num text-[12px] text-muted-foreground">{pct >= 99.95 || pct === 0 ? pct.toFixed(0) : pct.toFixed(1)}%</span>
                          </div>
                        ) : <span className="text-muted-foreground">—</span>}
                      </TableCell>
                      <TableCell className="text-muted-foreground whitespace-normal">{t.detail}</TableCell>
                    </TableRow>
                  )
                })}
              </TableBody>
            )
          })}
        </Table>
        {!shown.length && <Empty>No task matches this filter.</Empty>}
      </Panel>

      <div className="grid grid-cols-[minmax(0,1fr)] items-start gap-6 xl:grid-cols-12">
        <Panel className="xl:col-span-7" bodyClassName="p-0" title="Companies" aside={<span className="num">{fmtInt(b.by_company.length)} entities in the group</span>}>
          <Table className="text-[13px]">
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead>Company</TableHead>
                <TableHead className="text-right">Invoices</TableHead>
                <TableHead className="text-right">Paid</TableHead>
                <TableHead className="text-right">Held</TableHead>
                <TableHead className="text-right">Sign-off</TableHead>
                <TableHead className="min-w-[120px]">Paid share</TableHead>
                <TableHead>Status</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {b.by_company.map((c) => {
                const st = companyStatus(c)
                const pct = c.invoices ? (c.pay / c.invoices) * 100 : 0
                return (
                  <TableRow key={c.company_id} tabIndex={0} onClick={() => go("exceptions")} onKeyDown={rowKeys(() => go("exceptions"))} className={rowClass}>
                    <TableCell><span className="id font-medium">{c.company_id}</span> <span className="text-muted-foreground">{c.name}</span></TableCell>
                    <TableCell className="num text-right">{fmtInt(c.invoices)}</TableCell>
                    <TableCell className="num text-right">{fmtINRShort(c.paid_amount)}</TableCell>
                    <TableCell className="num text-right">{fmtInt(c.hold)}</TableCell>
                    <TableCell className="num text-right">{fmtInt(c.ask)}</TableCell>
                    <TableCell>
                      <div className="flex items-center gap-2"><Meter pct={pct} className="w-16" /><span className="num text-[12px] text-muted-foreground">{pct.toFixed(0)}%</span></div>
                    </TableCell>
                    <TableCell><StatusPill tone={st.tone}>{st.label}</StatusPill></TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        </Panel>

        <Panel className="xl:col-span-5" bodyClassName="p-0" title="Audit trail" aside={<span>Sign-offs, newest first</span>}>
          {log.length ? (
            <ol className="divide-y">
              {[...log].reverse().slice(0, 12).map((r, i) => (
                <li key={i} className="grid grid-cols-[auto_1fr] gap-x-3 px-4 py-2.5 text-[12.5px]">
                  <span className="num text-muted-foreground">{r.at.replace("T", " ").slice(0, 16)}</span>
                  <span className="min-w-0">
                    <span className="font-medium">{r.signer}</span> signed <span className="num">{fmtInt(r.invoice_ids.length)}</span> invoices
                    {r.rejected?.length ? <>, rejected <span className="num">{fmtInt(r.rejected.length)}</span></> : null}
                    <span className="block truncate text-[11.5px] text-muted-foreground">
                      <span className="id">{r.data}</span>, run <span className="id">{r.run_id_before}</span>, policy <span className="id">{shortHash(r.policy_hash)}</span>
                    </span>
                  </span>
                </li>
              ))}
            </ol>
          ) : (
            <Empty action={<button className="text-xs text-foreground underline underline-offset-2" onClick={() => go("signoff")}>Open the sign-off queue</button>}>
              No sign-off recorded for this data yet.
            </Empty>
          )}
        </Panel>
      </div>
    </div>
  )
}
