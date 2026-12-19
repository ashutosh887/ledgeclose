import type { CashSummary, Summary } from "@/lib/api"
import { fmtInt, fmtINRShort } from "@/lib/format"
import { Ring } from "./Ring"
import { SplitBar } from "./SplitBar"

/** The run's headline rates as rings, every number straight from /api/summary and the cash summary. */
export function HeadlineRings({ s, cash, onOpen }: { s: Summary; cash: CashSummary | null; onOpen?: (to: "exceptions" | "cash" | "intercompany") => void }) {
  const icTotal = s.ic_eliminations + s.ic_exceptions
  return (
    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      {s.eval ? (
        <Ring
          label="Planted problems caught" value={s.eval.planted_caught} total={s.eval.planted_total} color="var(--pay)"
          sub={`${fmtInt(s.eval.planted_caught)} of ${fmtInt(s.eval.planted_total)}, ${fmtInt(s.eval.false_alarms)} false alarms`}
          onClick={onOpen ? () => onOpen("exceptions") : undefined}
        />
      ) : null}
      <Ring
        label="Payments with a guard allow" value={s.paid - s.payments_without_guard_allow} total={s.paid} color="var(--pay)" delay={80}
        sub={`${fmtInt(s.paid - s.payments_without_guard_allow)} of ${fmtInt(s.paid)} released payments`}
      />
      {cash ? (
        <Ring
          label="Orders closed to the bank" value={cash.closed} total={cash.orders} color="var(--chart-3)" delay={160}
          sub={`${fmtInt(cash.closed)} of ${fmtInt(cash.orders)}, ${fmtInt(cash.pending)} pending`}
          onClick={onOpen ? () => onOpen("cash") : undefined}
        />
      ) : null}
      {icTotal > 0 ? (
        <Ring
          label="Intercompany refs eliminated" value={s.ic_eliminations} total={icTotal} color="var(--chart-3)" delay={240}
          sub={`${fmtInt(s.ic_eliminations)} of ${fmtInt(icTotal)}, ${fmtINRShort(s.ic_eliminations_total)}`}
          onClick={onOpen ? () => onOpen("intercompany") : undefined}
        />
      ) : null}
    </div>
  )
}

export function DecisionSplit({ s }: { s: Summary }) {
  return (
    <SplitBar
      label="Invoice decisions"
      parts={[
        { key: "pay", label: "Paid", value: s.paid, color: "var(--pay)" },
        { key: "hold", label: "Held", value: s.held, color: "var(--hold)" },
        { key: "ask", label: "Sign-off", value: s.asked, color: "var(--ask)" },
      ]}
    />
  )
}

export function CashSplit({ cash }: { cash: CashSummary }) {
  return (
    <SplitBar
      label="Order status"
      parts={[
        { key: "closed", label: "Closed", value: cash.closed, color: "var(--pay)" },
        { key: "pending", label: "Pending", value: cash.pending, color: "var(--hold)" },
        { key: "wrong", label: "Wrong", value: cash.wrong, color: "var(--deny)" },
      ]}
    />
  )
}
