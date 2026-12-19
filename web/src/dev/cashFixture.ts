/**
 * DEV ONLY. Invented numbers for styling the Cash screens before the backend exists.
 * Loaded only when import.meta.env.DEV and localStorage["ledgeclose-fixture"] === "1";
 * the production build drops this module.
 */
import type { CashExceptions, CashExplain, CashOrder, CashRecon, CashSummary, ReconTab } from "@/lib/api"

let seed = 7
const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647)

const sources: CashSummary["by_source"] = ([
  { source: "Razorpay", kind: "pg", expected: 41_82_33_120, received: 41_60_12_904, matched_pct: 98.6, missing_files: 1, late_files: 3, duplicates: 2 },
  { source: "PayU", kind: "pg", expected: 12_04_55_300, received: 11_99_80_010, matched_pct: 97.9, missing_files: 0, late_files: 1, duplicates: 0 },
  { source: "Paytm", kind: "pg", expected: 6_33_10_450, received: 6_10_02_115, matched_pct: 94.1, missing_files: 2, late_files: 0, duplicates: 1 },
  { source: "Delhivery COD", kind: "cod", expected: 9_88_40_200, received: 9_12_77_830, matched_pct: 90.3, missing_files: 4, late_files: 6, duplicates: 0 },
  { source: "Blue Dart COD", kind: "cod", expected: 3_12_06_900, received: 3_05_44_100, matched_pct: 96.2, missing_files: 0, late_files: 2, duplicates: 0 },
  { source: "Store cash", kind: "store", expected: 18_45_70_000, received: 18_21_05_400, matched_pct: 97.4, missing_files: 3, late_files: 0, duplicates: 0 },
  { source: "Insurance claims", kind: "insurance", expected: 1_10_20_000, received: 92_40_000, matched_pct: 83.8, missing_files: 1, late_files: 0, duplicates: 0 },
  { source: "HDFC Bank", kind: "bank", expected: 92_76_36_000, received: 91_93_51_000, matched_pct: 99.1, missing_files: 0, late_files: 1, duplicates: 0 },
] as Omit<CashSummary["by_source"][number], "missing_dates" | "late_dates">[]).map((x) => ({ ...x, missing_dates: [], late_dates: [] }))

const days: CashSummary["by_day"] = []
for (let d = new Date("2026-07-01T00:00:00Z"); d <= new Date("2026-12-19T00:00:00Z"); d.setUTCDate(d.getUTCDate() + 1)) {
  const date = d.toISOString().slice(0, 10)
  const total = 1800 + Math.round(rnd() * 900)
  const late = d > new Date("2026-12-08T00:00:00Z")
  const wrong = rnd() < 0.12 || late ? Math.round(rnd() * 14) : 0
  const pending = late ? Math.round(rnd() * 220) + 20 : rnd() < 0.08 ? Math.round(rnd() * 30) : 0
  days.push({ date, closed: total - wrong - pending, pending, wrong, state: wrong + pending ? "open" : "closed" })
}
const sum = (k: "closed" | "pending" | "wrong") => days.reduce((t, d) => t + d[k], 0)

const summary: CashSummary = {
  period: { from: "2026-07-01", to: "2026-12-31", snapshot: "2026-12-19" },
  orders: sum("closed") + sum("pending") + sum("wrong"),
  closed: sum("closed"), pending: sum("pending"), wrong: sum("wrong"),
  amount: { closed: 88_14_20_330, pending: 2_41_88_400, wrong: 38_12_650 },
  by_channel: [
    { channel: "Web", closed: Math.round(sum("closed") * 0.46), pending: Math.round(sum("pending") * 0.52), wrong: Math.round(sum("wrong") * 0.4), amount: 41_20_00_000 },
    { channel: "COCO", closed: Math.round(sum("closed") * 0.37), pending: Math.round(sum("pending") * 0.28), wrong: Math.round(sum("wrong") * 0.35), amount: 33_80_00_000 },
    { channel: "FOFO", closed: Math.round(sum("closed") * 0.17), pending: Math.round(sum("pending") * 0.2), wrong: Math.round(sum("wrong") * 0.25), amount: 15_94_00_000 },
  ],
  by_day: days,
  by_source: sources,
  by_reason: [
    { reason: "settlement_short", count: 412, amount: 14_20_300 },
    { reason: "cod_not_remitted", count: 288, amount: 11_06_900 },
    { reason: "no_bank_credit", count: 196, amount: 7_44_100 },
    { reason: "duplicate_settlement", count: 41, amount: 2_18_200 },
    { reason: "refund_not_reversed", count: 37, amount: 1_80_150 },
    { reason: "store_cash_short", count: 22, amount: 1_43_000 },
  ],
  cost_usd: 0.4123,
  model_calls: 61,
}

const reasons = summary.by_reason.map((r) => r.reason)
const exRows = Array.from({ length: 240 }, (_, i) => {
  const exp = Math.round(800 + rnd() * 9000)
  const status = i % 3 === 0 ? ("wrong" as const) : ("pending" as const)
  const act = status === "wrong" ? exp - Math.round(rnd() * 600) : null
  return {
    order_id: `LK${(7_100_000 + i * 37).toString()}`,
    day: days[days.length - 1 - (i % 40)].date,
    channel: ["Web", "COCO", "FOFO"][i % 3],
    status,
    reason: reasons[i % reasons.length],
    source: sources[i % 6].source,
    expected: exp,
    actual: act,
    diff: act === null ? null : act - exp,
    explanation: status === "wrong"
      ? "Gateway settled less than the order value; the fee in the settlement file is higher than the contracted MDR."
      : "Sale and payment found; the settlement for this payment has not reached the bank statement yet.",
  }
})

export const fixtureApi = {
  summary: async () => summary,
  exceptions: async (f: { status?: string; reason?: string; source?: string; day?: string; limit?: number; offset?: number }): Promise<CashExceptions> => {
    const r = exRows.filter((x) => (!f.status || x.status === f.status) && (!f.reason || x.reason === f.reason) && (!f.source || x.source === f.source) && (!f.day || x.day === f.day))
    const o = f.offset ?? 0
    return { total: r.length, rows: r.slice(o, o + (f.limit ?? 50)) }
  },
  order: async (id: string): Promise<CashOrder> => ({
    order_id: id,
    channel: "Web",
    status: "wrong",
    reasons: ["settlement_short"],
    explanation: "Razorpay settled ₹4,212 against a ₹4,390 order. The ₹178 gap is more than the 2% MDR in the contract.",
    hops: [
      { stage: "sale", source: "POS / web sales", ref: "INV-26-118832", date: "2026-12-11", amount: 4390, status: "ok", file: "sales_2026-12-11.csv", detail: null },
      { stage: "order", source: "Order system", ref: id, date: "2026-12-11", amount: 4390, status: "ok", file: "orders_2026-12.csv", detail: null },
      { stage: "payment", source: "Razorpay", ref: "pay_N8f2xQ", date: "2026-12-11", amount: 4390, status: "ok", file: "razorpay_payments_1211.csv", detail: null },
      { stage: "settlement", source: "Razorpay", ref: "setl_Mx72", date: "2026-12-13", amount: 4212, status: "mismatch", file: "razorpay_settlements_1213.csv", detail: "Fee ₹178 against expected ₹88" },
      { stage: "bank", source: "HDFC Bank", ref: "UTR 3409912", date: "2026-12-14", amount: 4212, status: "ok", file: "hdfc_stmt_dec.csv", detail: null },
    ],
  }),
  recon: async (f: { source: string; tab: ReconTab; limit?: number; offset?: number }): Promise<CashRecon> => {
    const n = { matched: 1840, pending: 96, wrong: 31 }
    const rows = Array.from({ length: Math.min(f.limit ?? 50, n[f.tab]) }, (_, i) => {
      const e = Math.round(20000 + rnd() * 400000)
      const a = f.tab === "pending" ? null : f.tab === "wrong" ? e - Math.round(rnd() * 3000) : e
      return {
        key: `LK${7_100_000 + (f.offset ?? 0) + i * 13}`, expected_date: days[days.length - 1 - (i % 30)].date, expected: e,
        actual_date: a === null ? null : days[days.length - 1 - (i % 30) + 1]?.date ?? null, actual: a, diff: a === null ? null : a - e,
        status: f.tab, ref: a === null ? null : `UTR ${3400000 + i * 7}`,
      }
    })
    return { source: f.source, bank: "HDFC Bank", totals: n, rows }
  },
  explain: async (): Promise<CashExplain> => ({
    text: "The order was paid in full through Razorpay. Razorpay's settlement on 13 Dec deducted ₹178, double the contracted 2% fee. The bank credit matches the settlement, so the gap sits with Razorpay, not the bank.",
    model: "fixture", cost_usd: 0, latency_ms: 0, source: "template",
  }),
}
