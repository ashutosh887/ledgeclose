import { useCallback, useEffect, useState } from "react"
import { api, NotRunError, type CashStatus, type HopStage, type HopStatus, type SourceKind } from "./api"

type CashApi = typeof api.cash

/** In dev, `localStorage["ledgeclose-fixture"] = "1"` styles the Cash screens against invented numbers.
 *  The branch is dead in a production build, so the fixture is never bundled. */
export async function cashApi(): Promise<CashApi> {
  if (import.meta.env.DEV && localStorage.getItem("ledgeclose-fixture") === "1") {
    return (await import("@/dev/cashFixture")).fixtureApi as unknown as CashApi
  }
  return api.cash
}

export type Load<T> = { data: T | null; notRun: boolean; error: string | null; loading: boolean; reload: () => void }

/** Fetch one cash endpoint; a 404 means the cash close has not run, which is a state, not an error. */
export function useCash<T>(fn: (c: CashApi) => Promise<T>, deps: unknown[]): Load<T> {
  const [state, setState] = useState<Omit<Load<T>, "reload">>({ data: null, notRun: false, error: null, loading: true })
  const [tick, setTick] = useState(0)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const run = useCallback(fn, deps)
  useEffect(() => {
    let live = true
    setState((s) => ({ ...s, loading: true }))
    cashApi()
      .then((c) => run(c))
      .then(
        (data) => live && setState({ data, notRun: false, error: null, loading: false }),
        (e: Error) => live && setState({ data: null, notRun: e instanceof NotRunError, error: e instanceof NotRunError ? null : e.message, loading: false }),
      )
    return () => {
      live = false
    }
  }, [run, tick])
  return { ...state, reload: () => setTick((t) => t + 1) }
}

export const CASH_STATUS_VAR: Record<CashStatus, string> = { closed: "var(--pay)", pending: "var(--hold)", wrong: "var(--deny)" }
export const CASH_STATUS_LABEL: Record<CashStatus, string> = { closed: "Closed", pending: "Pending", wrong: "Wrong" }

export const KIND_LABEL: Record<SourceKind, string> = { pg: "Payment gateway", cod: "COD courier", store: "Store cash", bank: "Bank", insurance: "Insurance" }

export const STAGE_LABEL: Record<HopStage, string> = {
  sale: "Sale", order: "Order", payment: "Payment", settlement: "Settlement", remittance: "COD remittance", cash_pickup: "Cash pickup", bank: "Bank credit",
}

export const HOP_VAR: Record<HopStatus, string> = {
  ok: "var(--pay)", missing: "var(--deny)", mismatch: "var(--deny)", pending: "var(--hold)", duplicate: "var(--hold)",
}
export const HOP_LABEL: Record<HopStatus, string> = { ok: "Found", missing: "Missing", mismatch: "Amount differs", pending: "Not yet due", duplicate: "Duplicate" }

/** Reason codes arrive snake_case from the cash close; show them as words. */
export const reasonLabel = (r: string) => {
  const t = r.replace(/_/g, " ").trim()
  return t.charAt(0).toUpperCase() + t.slice(1)
}
