import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react"
import { api, type Breakdown, type Exceptions, type Intercompany, type Summary } from "./api"

type Run = {
  summary: Summary | null
  exceptions: Exceptions | null
  breakdown: Breakdown | null
  ic: Intercompany | null
  error: string | null
  loading: boolean
  reload: () => Promise<void>
}

const Ctx = createContext<Run | null>(null)

export function RunProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<Omit<Run, "reload">>({
    summary: null, exceptions: null, breakdown: null, ic: null, error: null, loading: true,
  })
  const reload = useCallback(async () => {
    setState((s) => ({ ...s, loading: true }))
    try {
      const [summary, exceptions, breakdown, ic] = await Promise.all([
        api.summary(), api.exceptions(), api.breakdown(), api.intercompany(),
      ])
      setState({ summary, exceptions, breakdown, ic, error: null, loading: false })
    } catch (e) {
      setState((s) => ({ ...s, error: (e as Error).message, loading: false }))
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
