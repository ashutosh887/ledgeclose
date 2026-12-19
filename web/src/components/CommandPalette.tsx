import { useEffect, useState } from "react"
import { Banknote, FileWarning, GitFork, PenLine } from "lucide-react"
import { useRun } from "@/lib/store"
import { cashApi } from "@/lib/cash"
import type { CashExceptionRow } from "@/lib/api"
import { fmtINR } from "@/lib/format"
import type { Go } from "@/lib/nav"
import { GROUPS } from "@/lib/screens"
import {
  Command, CommandDialog, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList, CommandSeparator, CommandShortcut,
} from "@/components/ui/command"

/** Jump to any screen, held invoice, sign-off item, intercompany ref or order by id. */
export function CommandPalette({ open, onOpenChange, go }: { open: boolean; onOpenChange: (o: boolean) => void; go: Go }) {
  const { exceptions: ex } = useRun()
  const [q, setQ] = useState("")
  const [orders, setOrders] = useState<CashExceptionRow[]>([])
  useEffect(() => {
    if (!open || orders.length) return
    cashApi().then((c) => c.exceptions({ status: "wrong", limit: 30 })).then((r) => setOrders(r.rows), () => {})
  }, [open, orders.length])
  const pick = (f: () => void) => { onOpenChange(false); setQ(""); f() }
  const orderId = q.trim().replace(/\s/g, "")
  const looksLikeOrder = /^\d{6,}$/.test(orderId)

  return (
    <CommandDialog open={open} onOpenChange={onOpenChange} title="Find" description="Jump to a screen, an invoice or an order">
      <Command>
      <CommandInput placeholder="Invoice id, order id or screen" value={q} onValueChange={setQ} />
      <CommandList className="max-h-[min(420px,60vh)]">
        <CommandEmpty>Nothing matches. Order ids are the 10-digit numbers from the order file.</CommandEmpty>
        {looksLikeOrder && (
          <CommandGroup heading="Order">
            <CommandItem value={`open order ${orderId}`} onSelect={() => pick(() => go("cash", { order: orderId }))}>
              <Banknote />Open order <span className="id">{orderId}</span>
            </CommandItem>
          </CommandGroup>
        )}
        <CommandGroup heading="Screens">
          {GROUPS.flatMap((g) => g.items).map((s) => {
            const Icon = s.icon
            return (
              <CommandItem key={s.id} value={`screen ${s.label}`} onSelect={() => pick(() => go(s.id))}>
                <Icon />{s.label}
              </CommandItem>
            )
          })}
        </CommandGroup>
        {ex && (
          <>
            <CommandSeparator />
            <CommandGroup heading="Held invoices">
              {ex.holds.map((h) => (
                <CommandItem key={h.invoice_id} value={`${h.invoice_id} ${h.vendor_id} ${h.company_id}`} onSelect={() => pick(() => go("exceptions", { open: h.invoice_id }))}>
                  <FileWarning /><span className="id">{h.invoice_id}</span>
                  <span className="truncate text-muted-foreground">{h.company_id} from {h.vendor_id}</span>
                  <CommandShortcut className="num">{fmtINR(h.amount)}</CommandShortcut>
                </CommandItem>
              ))}
            </CommandGroup>
            <CommandGroup heading="Waiting for sign-off">
              {ex.signoff_queue.map((h) => (
                <CommandItem key={h.invoice_id} value={`signoff ${h.invoice_id} ${h.vendor_id}`} onSelect={() => pick(() => go("signoff"))}>
                  <PenLine /><span className="id">{h.invoice_id}</span>
                  <CommandShortcut className="num">{fmtINR(h.amount)}</CommandShortcut>
                </CommandItem>
              ))}
            </CommandGroup>
            <CommandGroup heading="Intercompany refs held">
              {ex.ic_exceptions.map((r) => (
                <CommandItem key={r.ref} value={`ic ${r.ref} ${r.creditor} ${r.debtor}`} onSelect={() => pick(() => go("intercompany"))}>
                  <GitFork /><span className="id">{r.ref}</span><span className="truncate text-muted-foreground">{r.creditor} to {r.debtor}</span>
                </CommandItem>
              ))}
            </CommandGroup>
          </>
        )}
        {orders.length > 0 && (
          <CommandGroup heading="Wrong orders">
            {orders.map((o) => (
              <CommandItem key={o.order_id} value={`order ${o.order_id} ${o.source}`} onSelect={() => pick(() => go("cash", { order: o.order_id }))}>
                <Banknote /><span className="id">{o.order_id}</span><span className="truncate text-muted-foreground">{o.source}</span>
              </CommandItem>
            ))}
          </CommandGroup>
        )}
      </CommandList>
      </Command>
    </CommandDialog>
  )
}
