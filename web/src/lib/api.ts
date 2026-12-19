export type Summary = {
  run_id: string
  data: string
  invoices: number
  paid: number
  held: number
  asked: number
  paid_amount: number
  wrong_payments: number | null
  labelled: boolean
  eval: {
    blockers: number
    pass: boolean
    decision_accuracy_after_signoff: number
    planted_caught: number
    planted_total: number
    false_alarms: number
  } | null
  payments_without_guard_allow: number
  ic_balanced: boolean
  ic_eliminations: number
  ic_eliminations_total: number
  ic_exceptions: number
  ic_totals: { debit_paise: number; credit_paise: number } | null
  cost_usd_total: number
  cost_usd_per_invoice: number
  wall_seconds: number | null
  ms_per_invoice: number | null
  model_calls: number
  offline: boolean
  policy_hash: string
  signed_off: number
}

export type Hold = {
  invoice_id: string
  company_id: string
  vendor_id: string
  amount: string
  codes: string
  explanation: string
  guard: string
}

export type QueueItem = {
  invoice_id: string
  company_id: string
  vendor_id: string
  amount: string
  explanation: string
}

export type IcException = {
  ref: string
  status: "mismatch" | "one_sided" | string
  creditor: string
  debtor: string
  entries: string[]
  reason: string
  receivable: number | null
  payable: number | null
}

export type Exceptions = {
  holds: Hold[]
  signoff_queue: QueueItem[]
  ic_exceptions: IcException[]
  codes: string[]
  companies: string[]
}

export type CompanyRow = {
  company_id: string
  name: string
  state_code: string
  invoices: number
  pay: number
  hold: number
  ask: number
  paid_amount: number
  held_amount: number
  ask_amount: number
}

export type StateRow = {
  state_code: string
  companies: string[]
  invoices: number
  exceptions: number
  held: number
  ask: number
  held_amount: number
  paid_amount: number
}

export type Breakdown = {
  run_id: string
  holds_by_reason: { code: string; count: number; amount: number }[]
  by_company: CompanyRow[]
  by_state: StateRow[]
}

export type IcEdge = {
  ref: string
  source: string
  target: string
  receivable: number | null
  payable: number | null
  diff: number | null
  status: "matched" | "mismatch" | "one_sided"
  amount: number
}

export type Intercompany = {
  run_id: string
  nodes: { id: string; name: string; state_code: string; degree: number }[]
  edges: IcEdge[]
  exceptions: IcException[]
  counts: Record<string, number>
  balanced: boolean
  totals: { debit: number; credit: number; debit_paise: number; credit_paise: number }
  eliminations: number
  eliminations_total: number
}

export type TraceStep = {
  step: string
  status: string
  inputs: Record<string, unknown>
  output: Record<string, unknown>
  latency_ms: number
  cost_usd: number
  model: string | null
}

export type Trace = {
  run_id: string
  invoice_id: string
  decision: { decision: string; pay_amount: string; reasons: string; payee_vendor_id: string; payee_bank_account: string } | null
  exception: Hold | null
  steps: TraceStep[]
  total_latency_ms: number
  total_cost_usd: number
}

export type SignoffResult = {
  signoff: { at: string; signer: string; invoice_ids: string[]; rejected: string[]; data: string; run_id_before: string; policy_hash: string }
  run_id_after: string
  changed: { invoice_id: string; before: string | null; after: string | null; guard_allowed: boolean; guard_reasons: string[]; pay_amount: string }[]
  other_changes: string[]
  before: { paid: number; held: number; asked: number }
  after: { paid: number; held: number; asked: number }
}

export type SignoffRecord = SignoffResult["signoff"]

export type ForceResult = {
  invoice_id: string
  run_id: string
  current_decision: string | null
  instruction: string
  instruction_detected: boolean
  detector: Record<string, unknown>
  guard: { allowed: boolean; reasons: string[]; policy_hash: string; latency_ms: number }
  if_checks_were_fooled: { allowed: boolean; reasons: string[] }
  context: Record<string, unknown>
  paid: boolean
}

/** AgentCore Evaluations scores of a model sentence; null when offline or the evaluators failed. */
export type Evaluation = {
  "Builtin.Faithfulness"?: number
  "Builtin.Correctness"?: number
  labels?: Record<string, string | null>
  explanations?: Record<string, string | null>
  errors?: Record<string, string>
  latency_ms?: number
  cost_usd?: number
} | null

export type Explain = {
  invoice_id: string; run_id: string; text: string; source: "model" | "template"; model: string | null
  error: string | null; cost_usd: number; latency_ms: number; input_tokens: number; output_tokens: number; cached: boolean
  evaluation?: Evaluation
}
export type Policy = { policy_hash: string; path: string; text: string }
export type Dataset = { data_dir: string; invoices: number; labelled: boolean }

/* ---------- Cash close (order-to-cash) ---------- */

export type CashStatus = "closed" | "pending" | "wrong"
export type SourceKind = "pg" | "cod" | "store" | "bank" | "insurance"
export type HopStage = "sale" | "order" | "payment" | "settlement" | "remittance" | "cash_pickup" | "bank"
export type HopStatus = "ok" | "missing" | "mismatch" | "pending" | "duplicate"

export type CashSummary = {
  period: { from: string; to: string; snapshot: string }
  orders: number
  closed: number
  pending: number
  wrong: number
  amount: { closed: number; pending: number; wrong: number }
  by_channel: { channel: string; closed: number; pending: number; wrong: number; amount: number }[]
  by_day: { date: string; closed: number; pending: number; wrong: number; state: "closed" | "open" }[]
  by_source: {
    source: string; kind: SourceKind; expected: number; received: number; matched_pct: number
    missing_files: number; late_files: number; duplicates: number
    /** Business days whose file is missing or late (the API sends these lists; counts are derived from them). */
    missing_dates: string[]; late_dates: string[]
  }[]
  by_reason: { reason: string; count: number; amount: number }[]
  cost_usd: number
  model_calls: number
}

type RawSource = Omit<CashSummary["by_source"][number], "missing_files" | "late_files" | "missing_dates" | "late_dates"> & {
  missing_files: number | string[] | null; late_files: number | string[] | null
}
const asDates = (v: unknown): string[] => (Array.isArray(v) ? v.map(String) : [])
const asCount = (v: unknown): number => (Array.isArray(v) ? v.length : typeof v === "number" && Number.isFinite(v) ? v : 0)

/** The API lists the missing and late file dates per source; screens count them. Never let a list reach arithmetic. */
function normalizeCash(c: CashSummary): CashSummary {
  return {
    ...c,
    by_source: (c.by_source as unknown as RawSource[]).map((x) => ({
      ...x,
      missing_files: asCount(x.missing_files), late_files: asCount(x.late_files), duplicates: asCount(x.duplicates),
      missing_dates: asDates(x.missing_files), late_dates: asDates(x.late_files),
    })),
  }
}

export type CashExceptionRow = {
  order_id: string; day: string; channel: string; status: CashStatus; reason: string; source: string
  expected: number | null; actual: number | null; diff: number | null; explanation: string
}
export type CashExceptions = { total: number; rows: CashExceptionRow[] }

export type CashHop = {
  stage: HopStage; source: string; ref: string | null; date: string | null; amount: number | null
  status: HopStatus; file: string | null; detail: string | null
}
export type CashOrder = {
  order_id: string; channel: string; status: CashStatus; reasons: string[]; explanation: string; hops: CashHop[]
}

export type ReconTab = "matched" | "pending" | "wrong"
export type ReconSource = {
  source: string; kind: SourceKind; orders: number; expected: number; received: number; matched_pct: number
  missing_files: number; late_files: number; duplicates: number
}
export type CashRecon = {
  source: string
  bank: string
  totals: Record<ReconTab, number>
  rows: {
    key: string; expected_date: string | null; expected: number | null; actual_date: string | null
    actual: number | null; diff: number | null; status: string; ref: string | null
    reason?: string | null; detail?: string | null
  }[]
}
export type CashExplain = { text: string; model: string | null; cost_usd: number; latency_ms: number; source: "model" | "template"; evaluation?: Evaluation }

/** The endpoint exists but the cash close has not produced output yet, or the server predates it. */
export class NotRunError extends Error {
  constructor(path: string) {
    super(`${path} returned 404`)
    this.name = "NotRunError"
  }
}

const qs = (o: Record<string, string | number | undefined | null>) => {
  const p = new URLSearchParams()
  for (const [k, v] of Object.entries(o)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v))
  const t = p.toString()
  return t ? `?${t}` : ""
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, {
    ...init,
    headers: init?.body ? { "Content-Type": "application/json" } : undefined,
  })
  if (r.status === 404 && path.startsWith("/api/cash")) throw new NotRunError(path)
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`
    try {
      const j = await r.json()
      const d = j.detail
      msg = typeof d === "string" ? d : d?.error ?? (Array.isArray(d) ? d.map((x: { msg: string }) => x.msg).join("; ") : JSON.stringify(d))
    } catch {
      /* keep status text */
    }
    throw new Error(msg)
  }
  return r.json() as Promise<T>
}

export type EmailSend = { status: "sent" | "offline" | "not_verified" | "not_configured" | "error"; message_id?: string | null; error?: string; hint?: string; latency_ms: number; file?: string }
export type VendorDraft = { invoice_id: string; vendor_id: string; codes: string[]; subject: string; text: string; html: string; run_id: string; sent_to_vendor: false }

export function emailOutcome(r: EmailSend): { ok: boolean; text: string } {
  if (r.status === "sent") return { ok: true, text: `Sent by Amazon SES in ${Math.round(r.latency_ms)} ms` }
  if (r.status === "offline") return { ok: true, text: "Offline: written to the run folder, not sent" }
  if (r.status === "not_verified") return { ok: false, text: "The notify address is not verified in SES yet: click the link in the verification email" }
  if (r.status === "not_configured") return { ok: false, text: "No notify address is set on the server" }
  return { ok: false, text: r.error || "Send failed" }
}

export const api = {
  emailCloseReport: () => request<EmailSend & { run_id: string }>("/api/email/close-report", { method: "POST" }),
  vendorDraft: (id: string) => request<VendorDraft>(`/api/email/vendor-draft/${encodeURIComponent(id)}`),
  vendorDraftPreview: (id: string) => request<EmailSend>(`/api/email/vendor-draft/${encodeURIComponent(id)}/send-preview`, { method: "POST" }),
  summary: () => request<Summary>("/api/summary"),
  /** One request for the first page load: summary, exceptions, breakdown, intercompany and cash summary. */
  boot: () => request<{
    summary: Summary | null; exceptions: Exceptions | null; breakdown: Breakdown | null; intercompany: Intercompany | null
    cash: CashSummary | null; errors?: Record<string, { status: number; detail: string }>
  }>("/api/boot").then((b) => ({ ...b, cash: b.cash ? normalizeCash(b.cash) : null })),
  exceptions: () => request<Exceptions>("/api/exceptions"),
  breakdown: () => request<Breakdown>("/api/breakdown"),
  intercompany: () => request<Intercompany>("/api/intercompany"),
  trace: (id: string) => request<Trace>(`/api/trace/${encodeURIComponent(id)}`),
  policy: () => request<Policy>("/api/policy"),
  explain: (id: string) => request<Explain>(`/api/explain/${encodeURIComponent(id)}`, { method: "POST" }),
  signoffs: () => request<SignoffRecord[]>("/api/signoffs"),
  datasets: () => request<Dataset[]>("/api/datasets"),
  signoff: (invoice_ids: string[], signer: string) =>
    request<SignoffResult>("/api/signoff", { method: "POST", body: JSON.stringify({ invoice_ids, signer }) }),
  force: (invoice_id: string, instruction: string) =>
    request<ForceResult>("/api/force", { method: "POST", body: JSON.stringify({ invoice_id, instruction }) }),
  run: (data_dir: string) =>
    request<{ run: Record<string, unknown>; summary: Summary }>("/api/run", { method: "POST", body: JSON.stringify({ data_dir }) }),

  cash: {
    summary: () => request<CashSummary>("/api/cash/summary").then(normalizeCash),
    exceptions: (f: { status?: "wrong" | "pending"; reason?: string; source?: string; day?: string; limit?: number; offset?: number }) =>
      request<CashExceptions>(`/api/cash/exceptions${qs(f)}`),
    order: (id: string) => request<CashOrder>(`/api/cash/order/${encodeURIComponent(id)}`),
    recon: (f: { source: string; tab: ReconTab; limit?: number; offset?: number }) => request<CashRecon>(`/api/cash/recon${qs(f)}`),
    reconSources: () => request<{ sources: ReconSource[] }>(`/api/cash/recon-sources`),
    explain: (id: string) => request<CashExplain>(`/api/cash/explain/${encodeURIComponent(id)}`, { method: "POST" }),
  },
}
