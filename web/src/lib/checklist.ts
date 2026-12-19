import type { Breakdown, CashSummary, Exceptions, Summary } from "./api"
import type { Tone } from "@/components/bits"
import { splitCodes, worstSeverity } from "./codes"
import { fmtInt } from "./format"
import type { ScreenId } from "./nav"

export type Area = "Payables" | "Controls" | "Group" | "Cash"
export type Task = {
  id: string
  area: Area
  name: string
  owner: "Agent" | "Controller"
  tone: Tone
  status: string
  detail: string
  done: number
  total: number
  screen: ScreenId
}

export const AREAS: Area[] = ["Payables", "Controls", "Group", "Cash"]

/** The close checklist, derived from what the run produced. Nothing here is typed in by hand:
 *  each task's status is a fact from /api/summary, /api/exceptions or /api/cash/summary. */
export function buildChecklist(s: Summary, ex: Exceptions | null, cash: CashSummary | null, cashNotRun: boolean): Task[] {
  const blockers = ex ? ex.holds.filter((h) => worstSeverity(splitCodes(h.codes)) === "blocker").length : 0
  const t: Task[] = [
    {
      id: "ap-match", area: "Payables", name: "Match invoices to PO and goods receipt", owner: "Agent",
      tone: "done", status: "Done", detail: `${fmtInt(s.invoices)} invoices checked`, done: s.invoices, total: s.invoices, screen: "exceptions",
    },
    {
      id: "ap-holds", area: "Payables", name: "Clear held invoices", owner: "Controller",
      tone: s.held === 0 ? "done" : blockers ? "blocked" : "open",
      status: s.held === 0 ? "Done" : blockers ? `${fmtInt(blockers)} blockers` : "Open",
      detail: `${fmtInt(s.held)} held with a reason each`, done: s.invoices - s.held, total: s.invoices, screen: "exceptions",
    },
    {
      id: "ap-signoff", area: "Payables", name: "Sign off invoices above the auto-pay limit", owner: "Controller",
      tone: s.asked === 0 ? "done" : "waiting", status: s.asked === 0 ? "Done" : "Waiting",
      detail: `${fmtInt(s.asked)} waiting, ${fmtInt(s.signed_off)} signed`, done: s.signed_off, total: s.signed_off + s.asked, screen: "signoff",
    },
    {
      id: "ctl-guard", area: "Controls", name: "Every payment carries a pay-guard allow", owner: "Agent",
      tone: s.payments_without_guard_allow === 0 ? "done" : "blocked", status: s.payments_without_guard_allow === 0 ? "Done" : "Failed",
      detail: `${fmtInt(s.paid - s.payments_without_guard_allow)} of ${fmtInt(s.paid)} payments allowed`,
      done: s.paid - s.payments_without_guard_allow, total: s.paid, screen: "guard",
    },
    s.wrong_payments === null
      ? { id: "ctl-eval", area: "Controls", name: "No wrong payment on the labelled set", owner: "Agent", tone: "neutral", status: "No labels", detail: "This folder has no labels.csv", done: 0, total: 0, screen: "run" }
      : {
          id: "ctl-eval", area: "Controls", name: "No wrong payment on the labelled set", owner: "Agent",
          tone: s.wrong_payments === 0 ? "done" : "blocked", status: s.wrong_payments === 0 ? "Done" : "Failed",
          detail: `${fmtInt(s.wrong_payments)} wrong payments${s.eval ? `, ${s.eval.planted_caught} of ${s.eval.planted_total} planted caught` : ""}`,
          done: s.wrong_payments === 0 ? 1 : 0, total: 1, screen: "run",
        },
    {
      id: "ic-elim", area: "Group", name: "Match and eliminate intercompany refs", owner: "Agent",
      tone: s.ic_exceptions === 0 ? "done" : "open", status: s.ic_exceptions === 0 ? "Done" : `${fmtInt(s.ic_exceptions)} held`,
      detail: `${fmtInt(s.ic_eliminations)} eliminated`, done: s.ic_eliminations, total: s.ic_eliminations + s.ic_exceptions, screen: "intercompany",
    },
    {
      id: "ic-balance", area: "Group", name: "Intercompany debits equal credits", owner: "Agent",
      tone: s.ic_balanced ? "done" : "blocked", status: s.ic_balanced ? "Done" : "Not balanced",
      detail: s.ic_balanced ? "Difference ₹0.00, summed in paise" : "Totals differ", done: s.ic_balanced ? 1 : 0, total: 1, screen: "intercompany",
    },
  ]
  if (!cash) {
    const why = cashNotRun ? "Cash close has not run yet" : "Cash figures not loaded"
    t.push(
      { id: "cash-recon", area: "Cash", name: "Reconcile orders to bank credits", owner: "Agent", tone: "neutral", status: "Not run", detail: why, done: 0, total: 0, screen: "cash" },
      { id: "cash-wrong", area: "Cash", name: "Resolve orders closed with the wrong amount", owner: "Controller", tone: "neutral", status: "Not run", detail: why, done: 0, total: 0, screen: "cash" },
      { id: "cash-files", area: "Cash", name: "Collect missing settlement files", owner: "Controller", tone: "neutral", status: "Not run", detail: why, done: 0, total: 0, screen: "cash" },
    )
  } else {
    const missing = cash.by_source.reduce((a, x) => a + x.missing_files, 0)
    const late = cash.by_source.reduce((a, x) => a + x.late_files, 0)
    t.push(
      {
        id: "cash-recon", area: "Cash", name: "Reconcile orders to bank credits", owner: "Agent",
        tone: cash.pending + cash.wrong === 0 ? "done" : "open", status: cash.pending + cash.wrong === 0 ? "Done" : `${fmtInt(cash.pending)} pending`,
        detail: `${fmtInt(cash.closed)} of ${fmtInt(cash.orders)} orders closed`, done: cash.closed, total: cash.orders, screen: "cash",
      },
      {
        id: "cash-wrong", area: "Cash", name: "Resolve orders closed with the wrong amount", owner: "Controller",
        tone: cash.wrong === 0 ? "done" : "blocked", status: cash.wrong === 0 ? "Done" : `${fmtInt(cash.wrong)} wrong`,
        detail: `${fmtInt(cash.wrong)} orders where money received differs`, done: cash.orders - cash.wrong, total: cash.orders, screen: "cash",
      },
      {
        id: "cash-files", area: "Cash", name: "Collect missing settlement files", owner: "Controller",
        tone: missing === 0 ? "done" : "open", status: missing === 0 ? "Done" : `${fmtInt(missing)} missing`,
        detail: `${fmtInt(missing)} missing, ${fmtInt(late)} late across ${fmtInt(cash.by_source.length)} sources`,
        done: missing === 0 ? 1 : 0, total: 1, screen: "recon",
      },
    )
  }
  return t
}

export function progressOf(tasks: Task[]) {
  const counted = tasks.filter((t) => t.tone !== "neutral")
  const done = counted.filter((t) => t.tone === "done").length
  return { done, total: counted.length, pct: counted.length ? (done / counted.length) * 100 : 0 }
}

export type CompanyStatus = { tone: Tone; label: string }
export function companyStatus(c: Breakdown["by_company"][number]): CompanyStatus {
  if (c.hold > 0) return { tone: "open", label: `${fmtInt(c.hold)} held` }
  if (c.ask > 0) return { tone: "waiting", label: `${fmtInt(c.ask)} for sign-off` }
  return { tone: "done", label: "Closed" }
}
