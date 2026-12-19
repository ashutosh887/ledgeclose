import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react"
import { api, NotRunError, type Breakdown, type CashSummary, type Exceptions, type Intercompany, type Summary } from "./api"
import { cashApi } from "./cash"

type Run = {
  summary: Summary | null
  exceptions: Exceptions | null
  breakdown: Breakdown | null
  ic: Intercompany | null
  /** null while loading or when the cash close has not run; see cashNotRun */
  cash: CashSummary | null
  cashNotRun: boolean
  cashError: string | null
  error: string | null
  loading: boolean
  reload: () => Promise<void>
}

const Ctx = createContext<Run | null>(null)

export function RunProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<Omit<Run, "reload">>({
    summary: null, exceptions: null, breakdown: null, ic: null, cash: null, cashNotRun: false, cashError: null, error: null, loading: true,
  })
  const reload = useCallback(async () => {
    setState((s) => ({ ...s, loading: true }))
    const cashP = cashApi()
      .then((c) => c.summary())
      .then(
        (cash) => ({ cash, cashNotRun: false, cashError: null }),
        (e: Error) => ({ cash: null, cashNotRun: e instanceof NotRunError, cashError: e instanceof NotRunError ? null : e.message }),
      )
    try {
      const [summary, exceptions, breakdown, ic, c] = await Promise.all([
        api.summary(), api.exceptions(), api.breakdown(), api.intercompany(), cashP,
      ])
      setState({ summary, exceptions, breakdown, ic, ...c, error: null, loading: false })
    } catch (e) {
      const c = await cashP
      setState((s) => ({ ...s, ...c, error: (e as Error).message, loading: false }))
    }
  }, [])
  useEffect(() => {
    void reload()
  }, [reload])
  return <Ctx.Provider value={{ ...state, reload }}>{children}</Ctx.Provider>
}

export function useRun() {
  const v = useContext(Ctx)
  if (!v) throw new Error("useRun outside RunProvider")
  return v
}
