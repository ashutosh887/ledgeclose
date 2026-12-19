import { useRun } from "@/lib/store"
import { fmtInt, fmtINR, fmtINRShort } from "@/lib/format"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Skeleton } from "@/components/ui/skeleton"
import { Dot, Empty, PageHeader, Panel } from "@/components/bits"
import { EDGE_LABEL, EDGE_VAR, IcGraph } from "@/components/IcGraph"
import type { IcEdge } from "@/lib/api"

export default function IntercompanyScreen() {
  const { ic } = useRun()
  if (!ic) return <Skeleton className="h-[600px]" />
  const statuses: IcEdge["status"][] = ["matched", "mismatch", "one_sided"]
  const diff = (ic.totals.debit_paise - ic.totals.credit_paise) / 100

  return (
    <>
    <PageHeader title="Intercompany" meta={<span className="num">{fmtInt(ic.nodes.length)} group companies, {fmtInt(ic.edges.length)} refs. Refs whose two sides agree are eliminated; the rest are held with a reason.</span>} />
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6 xl:grid-cols-12">
      <Panel
        className="xl:col-span-7"
        title="Who owes whom inside the group"
        aside={statuses.map((s) => (
          <span key={s} className="flex items-center gap-1"><Dot color={EDGE_VAR[s]} />{EDGE_LABEL[s]} <span className="num">({fmtInt(ic.counts[s] ?? 0)})</span></span>
        ))}
      >
        <div className="flex justify-center"><IcGraph data={ic} /></div>
        <p className="mt-2 text-[11.5px] text-muted-foreground">Line width follows the amount. Point at a company to isolate its refs; companies with an open ref are filled.</p>
      </Panel>

      <div className="grid min-w-0 content-start gap-4 xl:col-span-5">
        <Panel title="Elimination journal proof" aside={<span style={{ color: ic.balanced ? "var(--pay)" : "var(--deny)" }}>{ic.balanced ? "Balanced" : "Not balanced"}</span>}>
          <table className="num w-full text-[13px]">
            <tbody>
              <tr><td className="py-1 text-muted-foreground">Elimination entries</td><td className="text-right">{fmtInt(ic.eliminations)}</td></tr>
              <tr><td className="py-1 text-muted-foreground">Total debits</td><td className="text-right">{fmtINR(ic.totals.debit, true)}</td></tr>
              <tr><td className="py-1 text-muted-foreground">Total credits</td><td className="text-right">{fmtINR(ic.totals.credit, true)}</td></tr>
              <tr className="font-semibold" style={{ color: ic.balanced ? "var(--pay)" : "var(--deny)" }}>
                <td className="pt-2">Debit minus credit</td>
                <td className="pt-2 text-right"><span className="ledger-total inline-block min-w-36">{fmtINR(diff, true)}</span></td>
              </tr>
            </tbody>
          </table>
          <p className="mt-3 text-[11.5px] leading-4 text-muted-foreground">
            Totals are summed in paise ({fmtInt(ic.totals.debit_paise)} = {fmtInt(ic.totals.credit_paise)}), so rounding cannot hide a difference. Only refs whose two sides agree within ₹1 are eliminated: {fmtINRShort(ic.eliminations_total)}.
          </p>
        </Panel>

        <Panel title="Held from elimination" bodyClassName="p-0" aside={<span className="num">{fmtInt(ic.exceptions.length)} refs</span>}>
          {ic.exceptions.length ? (
            <ul className="divide-y">
              {ic.exceptions.map((x) => (
                <li key={x.ref} className="space-y-1 px-4 py-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="flex items-center gap-2">
                      <span className="id font-medium">{x.ref}</span>
                      <span className="text-xs" style={{ color: EDGE_VAR[x.status as IcEdge["status"]] ?? "var(--hold)" }}>{EDGE_LABEL[x.status as IcEdge["status"]] ?? x.status}</span>
                    </span>
                    <span className="id text-xs text-muted-foreground">{x.creditor} to {x.debtor}</span>
                  </div>
                  <p className="text-[12.5px] leading-5">{x.reason}</p>
                </li>
              ))}
            </ul>
          ) : (
            <Empty>Every intercompany ref matched and was eliminated.</Empty>
          )}
        </Panel>
      </div>

      <Panel className="xl:col-span-12" bodyClassName="p-0" title="Open refs, both sides" aside={<span>Receivable as the creditor booked it, payable as the debtor booked it</span>}>
        <Table className="text-[13px]">
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead>Ref</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Creditor</TableHead>
              <TableHead>Debtor</TableHead>
              <TableHead className="text-right">Receivable</TableHead>
              <TableHead className="text-right">Payable</TableHead>
              <TableHead className="text-right">Difference</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {ic.edges.filter((e) => e.status !== "matched").map((e) => (
              <TableRow key={e.ref}>
                <TableCell className="id">{e.ref}</TableCell>
                <TableCell><span className="flex items-center gap-1.5"><Dot color={EDGE_VAR[e.status]} />{EDGE_LABEL[e.status]}</span></TableCell>
                <TableCell className="id">{e.source}</TableCell>
                <TableCell className="id">{e.target}</TableCell>
                <TableCell className="num text-right">{fmtINR(e.receivable, true)}</TableCell>
                <TableCell className="num text-right">{e.payable === null ? <span className="text-muted-foreground">not booked</span> : fmtINR(e.payable, true)}</TableCell>
                <TableCell className="num text-right font-medium">{e.receivable !== null && e.payable !== null ? fmtINR(Math.abs(e.receivable - e.payable), true) : "—"}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Panel>
    </div>
    </>
  )
}
