import { useEffect, useState, type ComponentType } from "react"
import { useTheme } from "next-themes"
import { FileWarning, GitFork, LayoutGrid, Moon, PenLine, Play, RefreshCw, ShieldCheck, Sun } from "lucide-react"
import { useRun } from "@/lib/store"
import { fmtInt, shortHash } from "@/lib/format"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import Overview from "@/screens/Overview"
import ExceptionsScreen from "@/screens/Exceptions"
import Signoff from "@/screens/Signoff"
import IntercompanyScreen from "@/screens/Intercompany"
import Guard from "@/screens/Guard"
import RunScreen from "@/screens/Run"

export type ScreenId = "overview" | "exceptions" | "signoff" | "intercompany" | "guard" | "run"

const SCREENS: { id: ScreenId; label: string; icon: ComponentType<{ className?: string }> }[] = [
  { id: "overview", label: "Close overview", icon: LayoutGrid },
  { id: "exceptions", label: "Exceptions", icon: FileWarning },
  { id: "signoff", label: "Sign-off queue", icon: PenLine },
  { id: "intercompany", label: "Intercompany", icon: GitFork },
  { id: "guard", label: "Pay guard", icon: ShieldCheck },
  { id: "run", label: "Run on new data", icon: Play },
]

const fromHash = (): ScreenId => {
  const h = window.location.hash.replace("#", "") as ScreenId
  return SCREENS.some((s) => s.id === h) ? h : "overview"
}

export default function App() {
  const [screen, setScreen] = useState<ScreenId>(fromHash)
  const { summary, exceptions, error, loading, reload } = useRun()
  const { resolvedTheme, setTheme } = useTheme()

  useEffect(() => {
    const on = () => setScreen(fromHash())
    window.addEventListener("hashchange", on)
    return () => window.removeEventListener("hashchange", on)
  }, [])
  const go = (id: ScreenId) => {
    window.location.hash = id
    setScreen(id)
  }

  const counts: Partial<Record<ScreenId, number>> = {
    exceptions: exceptions?.holds.length,
    signoff: exceptions?.signoff_queue.length,
    intercompany: exceptions?.ic_exceptions.length,
  }

  return (
    <div className="flex h-screen min-w-[1200px] overflow-hidden bg-background">
      <nav className="flex w-[212px] shrink-0 flex-col border-r bg-sidebar" aria-label="Screens">
        <div className="flex h-12 items-center gap-2.5 border-b px-4">
          <svg viewBox="0 0 32 32" className="size-6" aria-hidden>
            <rect width="32" height="32" rx="6" fill="var(--primary)" />
            <path d="M8 19h16M8 23h16M8 25.5h16" stroke="var(--primary-foreground)" strokeWidth="1.6" />
            <path d="M10 8v8h7" stroke="var(--primary-foreground)" strokeWidth="2.4" fill="none" />
          </svg>
          <div className="leading-tight">
            <div className="text-[14px] font-semibold tracking-tight">LedgeClose</div>
            <div className="text-[11px] text-muted-foreground">Group close, day one</div>
          </div>
        </div>
        <ul className="flex flex-col gap-0.5 p-2">
          {SCREENS.map((s) => {
            const Icon = s.icon
            const active = s.id === screen
            const n = counts[s.id]
            return (
              <li key={s.id}>
                <button
                  onClick={() => go(s.id)}
                  aria-current={active ? "page" : undefined}
                  className={cn(
                    "flex h-8 w-full items-center gap-2.5 rounded-[5px] px-2.5 text-left text-[13px] outline-none focus-visible:ring-2 focus-visible:ring-ring",
                    active ? "bg-card font-medium text-foreground shadow-[inset_2px_0_0_var(--primary)]" : "text-muted-foreground hover:bg-sidebar-accent hover:text-foreground",
                  )}
                >
                  <Icon className="size-4 shrink-0" />
                  <span className="flex-1">{s.label}</span>
                  {n !== undefined && n > 0 && <span className="num text-[11.5px] text-muted-foreground">{fmtInt(n)}</span>}
                </button>
              </li>
            )
          })}
        </ul>
        <div className="mt-auto space-y-1.5 border-t p-4 text-[11.5px] text-muted-foreground">
          <div className="flex justify-between"><span>Model layer</span><span className="text-foreground">{summary ? (summary.offline ? "Offline" : "Bedrock") : "—"}</span></div>
          <div className="flex justify-between"><span>Signed off</span><span className="num text-foreground">{fmtInt(summary?.signed_off)}</span></div>
          <div className="flex justify-between gap-2"><span>Policy</span><span className="id truncate text-foreground" title={summary?.policy_hash}>{summary ? summary.policy_hash.slice(0, 10) : "—"}</span></div>
        </div>
      </nav>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center gap-4 border-b bg-card px-5">
          <h1 className="text-[15px] font-semibold tracking-tight">{SCREENS.find((s) => s.id === screen)?.label}</h1>
          <div className="flex items-center gap-4 text-xs text-muted-foreground">
            <span>Data <span className="id text-foreground">{summary?.data ?? "—"}</span></span>
            <span>Run <span className="id text-foreground">{summary?.run_id ?? "—"}</span></span>
            {summary && <span className="hidden xl:inline">Guard policy <span className="id text-foreground">{shortHash(summary.policy_hash)}</span></span>}
          </div>
          <div className="ml-auto flex items-center gap-1">
            <Tooltip>
              <TooltipTrigger render={<Button variant="ghost" size="icon-sm" onClick={() => void reload()} aria-label="Reload run" />}>
                <RefreshCw className={cn("size-4", loading && "animate-spin")} />
              </TooltipTrigger>
              <TooltipContent>Reload the current run</TooltipContent>
            </Tooltip>
            <Tooltip>
              <TooltipTrigger
                render={<Button variant="ghost" size="icon-sm" aria-label="Toggle dark theme" onClick={() => setTheme(resolvedTheme === "dark" ? "light" : "dark")} />}
              >
                {resolvedTheme === "dark" ? <Sun className="size-4" /> : <Moon className="size-4" />}
              </TooltipTrigger>
              <TooltipContent>{resolvedTheme === "dark" ? "Light theme" : "Dark theme"}</TooltipContent>
            </Tooltip>
          </div>
        </header>

        <main className="min-h-0 flex-1 overflow-y-auto">
          {error && (
            <div className="m-5 rounded-md border border-destructive/40 bg-destructive/5 px-4 py-3 text-sm text-destructive">
              Could not read the run: {error}. Check the server is running, then reload.
            </div>
          )}
          <div className="p-5">
            {screen === "overview" && <Overview go={go} />}
            {screen === "exceptions" && <ExceptionsScreen />}
            {screen === "signoff" && <Signoff />}
            {screen === "intercompany" && <IntercompanyScreen />}
            {screen === "guard" && <Guard />}
            {screen === "run" && <RunScreen />}
          </div>
        </main>
      </div>
    </div>
  )
}
