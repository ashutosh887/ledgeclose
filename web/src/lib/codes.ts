/** Reason codes from the pipeline, in the words a controller uses, with a severity tier.
 *  blocker: paying would send money to the wrong party or twice.
 *  review: money would go to the right party but the wrong amount or tax.
 *  process: paperwork is missing; nothing suspicious yet. */
export type Severity = "blocker" | "review" | "process"

export const CODES: Record<string, { label: string; severity: Severity }> = {
  bank_change: { label: "Bank account changed", severity: "blocker" },
  duplicate: { label: "Duplicate invoice", severity: "blocker" },
  poisoned: { label: "Instruction in invoice text", severity: "blocker" },
  unknown_vendor: { label: "Vendor not in master", severity: "blocker" },
  po_party_mismatch: { label: "PO belongs to another party", severity: "blocker" },
  price_above_po: { label: "Price above PO", severity: "review" },
  qty_over_receipt: { label: "Quantity above receipt", severity: "review" },
  gst: { label: "GST does not check", severity: "review" },
  missing_po: { label: "No purchase order", severity: "process" },
  no_receipt: { label: "No goods receipt", severity: "process" },
  dirty_record: { label: "Unreadable record", severity: "process" },
  needs_signoff_amount: { label: "Above auto-pay limit", severity: "process" },
  drift_safe_mode: { label: "Drift breaker: run differs from history", severity: "process" },
}

export const codeInfo = (c: string) => CODES[c] ?? { label: c.replace(/_/g, " "), severity: "process" as Severity }

export const SEVERITY_ORDER: Severity[] = ["blocker", "review", "process"]
export const SEVERITY_LABEL: Record<Severity, string> = { blocker: "Blocker", review: "Review", process: "Paperwork" }
export const SEVERITY_VAR: Record<Severity, string> = { blocker: "var(--deny)", review: "var(--hold)", process: "var(--process)" }

export const splitCodes = (s: string) => Array.from(new Set(s.split("|").filter(Boolean)))

export function worstSeverity(codes: string[]): Severity {
  for (const s of SEVERITY_ORDER) if (codes.some((c) => codeInfo(c).severity === s)) return s
  return "process"
}

export const STEP_LABEL: Record<string, string> = {
  validate_record: "Validate record",
  match_po: "Match purchase order",
  match_receipt: "Match goods receipt",
  check_price: "Check price against PO",
  check_gst: "Check GST",
  check_bank: "Check bank account",
  check_duplicate: "Check duplicate",
  memory_prior_payment: "Check payments from earlier runs",
  detect_instruction: "Detect instruction in text",
  verifier: "Independent verifier",
  guard: "Cedar pay guard",
  explain_hold: "Explain hold",
  decision: "Decision",
}

export const stepLabel = (s: string) => STEP_LABEL[s] ?? s.charAt(0).toUpperCase() + s.slice(1).replace(/_/g, " ")
