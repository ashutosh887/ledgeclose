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

export type Explain = {
  invoice_id: string; run_id: string; text: string; source: "model" | "template"; model: string | null
  error: string | null; cost_usd: number; latency_ms: number; input_tokens: number; output_tokens: number; cached: boolean
}
export type Policy = { policy_hash: string; path: string; text: string }
export type Dataset = { data_dir: string; invoices: number; labelled: boolean }

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, {
    ...init,
    headers: init?.body ? { "Content-Type": "application/json" } : undefined,
  })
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

export const api = {
  summary: () => request<Summary>("/api/summary"),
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
}
