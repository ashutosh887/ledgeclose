import { lazy, Suspense, useEffect, useState, type ComponentType } from "react"
import { useTheme } from "next-themes"
import {
  ArrowLeftRight, Banknote, CalendarRange, FileText, FileWarning, GitFork, LayoutGrid, ListChecks, Menu, Moon, PenLine, Play, RefreshCw, ShieldCheck, Sun,
} from "lucide-react"
import { useRun } from "@/lib/store"
import { fmtDate, fmtInt } from "@/lib/format"
import { hashFor, parseHash, type Go, type ScreenId } from "@/lib/nav"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { Skeleton } from "@/components/ui/skeleton"

export type { ScreenId }

const Overview = lazy(() => import("@/screens/Overview"))
const Checklist = lazy(() => import("@/screens/Checklist"))
const CashClose = lazy(() => import("@/screens/CashClose"))
const Recon = lazy(() => import("@/screens/Recon"))
const ExceptionsScreen = lazy(() => import("@/screens/Exceptions"))
const Signoff = lazy(() => import("@/screens/Signoff"))
const Guard = lazy(() => import("@/screens/Guard"))
const IntercompanyScreen = lazy(() => import("@/screens/Intercompany"))
const RunScreen = lazy(() => import("@/screens/Run"))
const PolicyScreen = lazy(() => import("@/screens/Policy"))

type Item = { id: ScreenId; label: string; icon: ComponentType<{ className?: string }> }
const GROUPS: { label: string; items: Item[] }[] = [
  { label: "Close", items: [
    { id: "overview", label: "Close overview", icon: LayoutGrid },
    { id: "checklist", label: "Checklist", icon: ListChecks },
  ] },
  { label: "Cash", items: [
    { id: "cash", label: "Cash close", icon: Banknote },
    { id: "recon", label: "Reconciliations", icon: ArrowLeftRight },
  ] },
  { label: "Payables", items: [
    { id: "exceptions", label: "Exceptions", icon: FileWarning },
    { id: "signoff", label: "Sign-off queue", icon: PenLine },
    { id: "guard", label: "Pay guard", icon: ShieldCheck },
  ] },
  { label: "Group", items: [{ id: "intercompany", label: "Intercompany", icon: GitFork }] },
  { label: "Tools", items: [
    { id: "run", label: "Run on new data", icon: Play },
    { id: "policy", label: "Policy", icon: FileText },
  ] },
]

function Mark() {
  return (
    <svg viewBox="0 0 32 32" className="size-6 shrink-0" aria-hidden>
      <rect width="32" height="32" rx="6" fill="var(--primary)" />
      <path d="M8 19h16M8 23h16M8 25.5h16" stroke="var(--primary-foreground)" strokeWidth="1.6" />
      <path d="M10 8v8h7" stroke="var(--primary-foreground)" strokeWidth="2.4" fill="none" />
    </svg>
  )
}

function Nav({ screen, go, counts }: { screen: ScreenId; go: Go; counts: Partial<Record<ScreenId, number>> }) {
  return (
    <div className="flex flex-col gap-3 p-2">
      {GROUPS.map((g) => (
        <div key={g.label}>
          <div className="px-2.5 pb-1 text-[11.5px] font-medium text-muted-foreground">{g.label}</div>
          <ul className="flex flex-col gap-px">
            {g.items.map((s) => {
              const Icon = s.icon
              const active = s.id === screen
              const n = counts[s.id]
              return (
                <li key={s.id}>
                  <a
                    href={hashFor(s.id)}
                    onClick={(e) => { e.preventDefault(); go(s.id) }}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "flex h-8 w-full items-center gap-2.5 rounded-[5px] px-2.5 text-left text-[13px] outline-none focus-visible:ring-2 focus-visible:ring-ring",
                      active ? "bg-card font-medium text-foreground shadow-[inset_2px_0_0_var(--primary),0_0_0_1px_var(--border)]" : "text-muted-foreground hover:bg-sidebar-accent hover:text-foreground",
                    )}
                  >
                    <Icon className="size-4 shrink-0" />
                    <span className="flex-1 truncate">{s.label}</span>
                    {n !== undefined && n > 0 && <span className="num text-[11.5px] text-muted-foreground">{fmtInt(n)}</span>}
                  </a>
                </li>
              )
            })}
          </ul>
        </div>
      ))}
    </div>
  )
}

export default function App() {
  const [route, setRoute] = useState(parseHash)
  const [navOpen, setNavOpen] = useState(false)
  const { summary, exceptions, cash, error, loading, reload } = useRun()
  const { resolvedTheme, setTheme } = useTheme()

  useEffect(() => {
    const on = () => setRoute(parseHash())
    window.addEventListener("hashchange", on)
    return () => window.removeEventListener("hashchange", on)
  }, [])
  const go: Go = (id, params) => {
    const h = hashFor(id, params)
    if (window.location.hash !== h) window.location.hash = h
    setRoute({ id, params: params ?? {} })
    setNavOpen(false)
    document.getElementById("main")?.scrollTo({ top: 0 })
  }
  const screen = route.id

  const counts: Partial<Record<ScreenId, number>> = {
    exceptions: exceptions?.holds.length,
    signoff: exceptions?.signoff_queue.length,
    intercompany: exceptions?.ic_exceptions.length,
    cash: cash ? cash.wrong : undefined,
  }
  const period = cash ? `${fmtDate(cash.period.from)} – ${fmtDate(cash.period.to)}` : "1 Jul 2026 – 31 Dec 2026"
  const periodItems = [{ value: "current", label: period }]

  const side = (
    <>
      <div className="flex h-12 shrink-0 items-center gap-2.5 border-b px-4">
        <Mark />
        <div className="leading-tight">
          <div className="text-[14px] font-semibold tracking-tight">LedgeClose</div>
          <div className="text-[11px] text-muted-foreground">Group close</div>
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto"><Nav screen={screen} go={go} counts={counts} /></div>
      <dl className="space-y-1.5 border-t p-4 text-[11.5px] text-muted-foreground">
        <div className="flex justify-between"><dt>Model layer</dt><dd className="text-foreground">{summary ? (summary.offline ? "Offline" : "Bedrock") : "—"}</dd></div>
        <div className="flex justify-between"><dt>Signed off</dt><dd className="num text-foreground">{fmtInt(summary?.signed_off)}</dd></div>
        <div className="flex justify-between gap-2"><dt>Policy</dt><dd className="id truncate text-foreground" title={summary?.policy_hash}>{summary ? summary.policy_hash.slice(0, 10) : "—"}</dd></div>
      </dl>
    </>
  )

  return (
    <div className="flex h-dvh overflow-hidden bg-background">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:m-2 focus:rounded focus:bg-card focus:px-3 focus:py-2">Skip to content</a>
      <nav className="hidden w-[224px] shrink-0 flex-col border-r bg-sidebar lg:flex" aria-label="Screens">{side}</nav>
      <Sheet open={navOpen} onOpenChange={setNavOpen}>
        <SheetContent side="left" className="w-[260px] gap-0 bg-sidebar p-0 data-[side=left]:sm:max-w-[260px]">
          <SheetTitle className="sr-only">Screens</SheetTitle>
          <nav className="flex h-full flex-col" aria-label="Screens">{side}</nav>
        </SheetContent>
      </Sheet>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center gap-3 border-b bg-card px-3 sm:px-5">
          <Button variant="ghost" size="icon-sm" className="lg:hidden" aria-label="Open navigation" onClick={() => setNavOpen(true)}>
            <Menu className="size-4" />
          </Button>
          <div className="lg:hidden"><Mark /></div>
          <Select items={periodItems} value="current">
            <SelectTrigger size="sm" className="h-7 gap-2 text-[12.5px]" aria-label="Close period">
              <CalendarRange className="size-3.5 text-muted-foreground" />
              <SelectValue className="num" />
            </SelectTrigger>
            <SelectContent>
              {periodItems.map((p) => <SelectItem key={p.value} value={p.value}><span className="num">{p.label}</span></SelectItem>)}
            </SelectContent>
          </Select>
          <div className="hidden items-center gap-4 text-xs text-muted-foreground md:flex">
            <span>Quarter end <span className="num text-foreground">31 Dec 2026</span></span>
            <span>Data <span className="id text-foreground">{summary?.data ?? "—"}</span></span>
            <span className="hidden xl:inline">Run <span className="id text-foreground">{summary?.run_id ?? "—"}</span></span>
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

        <main id="main" className="min-h-0 flex-1 overflow-y-auto" tabIndex={-1}>
          {error && (
            <div className="mx-3 mt-4 rounded-md border border-destructive/40 bg-destructive/5 px-4 py-3 text-sm text-destructive sm:mx-5">
              Could not read the run: {error}. Check the server is running, then reload.
            </div>
          )}
          <div className="mx-auto max-w-[1480px] px-3 py-4 sm:px-5 sm:py-5">
            <Suspense fallback={<div className="grid gap-4"><Skeleton className="h-10 w-64" /><Skeleton className="h-40" /><Skeleton className="h-80" /></div>}>
              {screen === "overview" && <Overview go={go} />}
              {screen === "checklist" && <Checklist go={go} />}
              {screen === "cash" && <CashClose go={go} params={route.params} />}
              {screen === "recon" && <Recon go={go} params={route.params} />}
              {screen === "exceptions" && <ExceptionsScreen />}
              {screen === "signoff" && <Signoff />}
              {screen === "guard" && <Guard go={go} />}
              {screen === "intercompany" && <IntercompanyScreen />}
              {screen === "run" && <RunScreen />}
              {screen === "policy" && <PolicyScreen />}
            </Suspense>
          </div>
        </main>
      </div>
    </div>
  )
}
