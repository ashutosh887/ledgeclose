import { lazy, Suspense, useEffect, useState } from "react"
import { useTheme } from "next-themes"
import {
  ChevronsUpDown, CircleHelp, FileText, Info, Moon, RefreshCw, Search, Sun,
} from "lucide-react"
import { useRun } from "@/lib/store"
import { fmtDate, fmtInt } from "@/lib/format"
import { hashFor, parseHash, type Go, type Route, type ScreenId } from "@/lib/nav"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Separator } from "@/components/ui/separator"
import { Skeleton } from "@/components/ui/skeleton"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import {
  Breadcrumb, BreadcrumbItem, BreadcrumbLink, BreadcrumbList, BreadcrumbPage, BreadcrumbSeparator,
} from "@/components/ui/breadcrumb"
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuGroup, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import {
  Sidebar, SidebarContent, SidebarFooter, SidebarGroup, SidebarGroupContent, SidebarGroupLabel, SidebarHeader, SidebarInset,
  SidebarMenu, SidebarMenuBadge, SidebarMenuButton, SidebarMenuItem, SidebarProvider, SidebarRail, SidebarTrigger, useSidebar,
} from "@/components/ui/sidebar"
import { CommandPalette } from "@/components/CommandPalette"
import { ErrorBoundary } from "@/components/ErrorBoundary"
import { Mark } from "@/components/Mark"
import { GROUPS } from "@/lib/screens"
import { prefetchOnHover } from "@/lib/prefetch"

export type { ScreenId }

const load = {
  landing: () => import("@/screens/Landing"),
  home: () => import("@/screens/Home"),
  overview: () => import("@/screens/Overview"),
  checklist: () => import("@/screens/Checklist"),
  ask: () => import("@/screens/Ask"),
  cash: () => import("@/screens/CashClose"),
  recon: () => import("@/screens/Recon"),
  exceptions: () => import("@/screens/Exceptions"),
  signoff: () => import("@/screens/Signoff"),
  guard: () => import("@/screens/Guard"),
  intercompany: () => import("@/screens/Intercompany"),
  run: () => import("@/screens/Run"),
  policy: () => import("@/screens/Policy"),
  flow: () => import("@/screens/Flow"),
  help: () => import("@/screens/Help"),
  rubric: () => import("@/screens/Rubric"),
}
prefetchOnHover(load)
const Landing = lazy(load.landing)
const HomeScreen = lazy(load.home)
const Overview = lazy(load.overview)
const Checklist = lazy(load.checklist)
const AskScreen = lazy(load.ask)
const CashClose = lazy(load.cash)
const Recon = lazy(load.recon)
const ExceptionsScreen = lazy(load.exceptions)
const Signoff = lazy(load.signoff)
const Guard = lazy(load.guard)
const IntercompanyScreen = lazy(load.intercompany)
const RunScreen = lazy(load.run)
const PolicyScreen = lazy(load.policy)
const FlowScreen = lazy(load.flow)
const HelpScreen = lazy(load.help)
const RubricScreen = lazy(load.rubric)

const groupOf = (id: ScreenId) => GROUPS.find((g) => g.items.some((i) => i.id === id))!
const itemOf = (id: ScreenId) => groupOf(id).items.find((i) => i.id === id)!

function NavMenu({ screen, go, counts }: { screen: ScreenId; go: Go; counts: Partial<Record<ScreenId, number>> }) {
  const { setOpenMobile } = useSidebar()
  return (
    <>
      {GROUPS.map((g) => (
        <SidebarGroup key={g.label}>
          <SidebarGroupLabel>{g.label}</SidebarGroupLabel>
          <SidebarGroupContent>
            <SidebarMenu>
              {g.items.map((s) => {
                const Icon = s.icon
                const n = counts[s.id]
                return (
                  <SidebarMenuItem key={s.id}>
                    <SidebarMenuButton
                      isActive={s.id === screen}
                      tooltip={s.label}
                      render={<a href={hashFor(s.id)} aria-current={s.id === screen ? "page" : undefined} />}
                      onClick={(e) => { e.preventDefault(); go(s.id); setOpenMobile(false) }}
                    >
                      <Icon />
                      <span>{s.label}</span>
                    </SidebarMenuButton>
                    {n !== undefined && n > 0 && <SidebarMenuBadge className="num">{fmtInt(n)}</SidebarMenuBadge>}
                  </SidebarMenuItem>
                )
              })}
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>
      ))}
    </>
  )
}

function RunMenu() {
  const { summary, cash, reload, loading } = useRun()
  const period = cash ? `${fmtDate(cash.period.from)} to ${fmtDate(cash.period.to)}` : "Quarter to 31 Dec 2026"
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        render={<SidebarMenuButton size="lg" className="data-popup-open:bg-sidebar-accent" />}
      >
        <div className="grid min-w-0 flex-1 text-left leading-tight">
          <span className="truncate text-[13px] font-medium">Quarter close, Dec 2026</span>
          <span className="id truncate text-[11px] text-muted-foreground">{summary?.run_id ?? "loading run"}</span>
        </div>
        <ChevronsUpDown className="ml-auto size-4 text-muted-foreground" />
      </DropdownMenuTrigger>
      <DropdownMenuContent side="top" align="start" className="w-64">
        <DropdownMenuGroup>
          <DropdownMenuLabel>Current run</DropdownMenuLabel>
          <div className="space-y-1 px-2 pb-2 text-[12px]">
            <div className="flex justify-between gap-3"><span className="text-muted-foreground">Period</span><span className="num truncate">{period}</span></div>
            <div className="flex justify-between gap-3"><span className="text-muted-foreground">Data</span><span className="id truncate">{summary?.data ?? "—"}</span></div>
            <div className="flex justify-between gap-3"><span className="text-muted-foreground">Model layer</span><span>{summary ? (summary.offline ? "Offline rules" : "Bedrock") : "—"}</span></div>
            <div className="flex justify-between gap-3"><span className="text-muted-foreground">Policy</span><span className="id truncate" title={summary?.policy_hash}>{summary?.policy_hash.slice(0, 12) ?? "—"}</span></div>
          </div>
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        <DropdownMenuItem onClick={() => void reload()} disabled={loading}>
          <RefreshCw className={cn(loading && "animate-spin")} />Reload the run
        </DropdownMenuItem>
        <DropdownMenuItem onClick={() => { window.location.hash = "#/" }}>
          <FileText />About LedgeClose
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

function Shell({ route, go }: { route: Route; go: Go }) {
  const { exceptions, cash, error } = useRun()
  const { resolvedTheme, setTheme } = useTheme()
  const [palette, setPalette] = useState(false)
  const screen = route.id
  const counts: Partial<Record<ScreenId, number>> = {
    exceptions: exceptions?.holds.length,
    signoff: exceptions?.signoff_queue.length,
    intercompany: exceptions?.ic_exceptions.length,
    cash: cash ? cash.wrong : undefined,
  }
  const g = groupOf(screen)
  const item = itemOf(screen)

  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      if (e.key.toLowerCase() === "k" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); setPalette((p) => !p) }
    }
    window.addEventListener("keydown", on)
    return () => window.removeEventListener("keydown", on)
  }, [])

  return (
    <SidebarProvider>
      <Sidebar collapsible="icon" aria-label="Screens">
        <SidebarHeader>
          <SidebarMenu>
            <SidebarMenuItem>
              <SidebarMenuButton size="lg" render={<a href="#/" aria-label="LedgeClose: open the landing page" />} tooltip="LedgeClose: landing page">
                <Mark className="size-8" />
                <div className="grid leading-tight group-data-[collapsible=icon]:hidden">
                  <span className="text-[14px] font-semibold tracking-tight">LedgeClose</span>
                  <span className="text-[11.5px] text-muted-foreground">Group close</span>
                </div>
              </SidebarMenuButton>
            </SidebarMenuItem>
          </SidebarMenu>
        </SidebarHeader>
        <SidebarContent>
          <NavMenu screen={screen} go={go} counts={counts} />
        </SidebarContent>
        <SidebarFooter>
          <SidebarMenu>
            <SidebarMenuItem>
              <SidebarMenuButton tooltip="About and approach" render={<a href="#/" />}>
                <Info />
                <span>About and approach</span>
              </SidebarMenuButton>
            </SidebarMenuItem>
            <SidebarMenuItem><RunMenu /></SidebarMenuItem>
          </SidebarMenu>
        </SidebarFooter>
        <SidebarRail />
      </Sidebar>

      <SidebarInset className="min-w-0">
        <header className="sticky top-0 z-20 flex h-14 shrink-0 items-center gap-2 border-b bg-background/90 px-4 backdrop-blur sm:px-6 lg:px-8">
          <SidebarTrigger className="-ml-1" aria-label="Show or hide the menu" />
          <Separator orientation="vertical" className="mx-1 h-4 data-vertical:self-center" />
          <Breadcrumb className="min-w-0">
            <BreadcrumbList className="flex-nowrap">
              <BreadcrumbItem className="hidden sm:inline-flex">
                <BreadcrumbLink href="#/app" onClick={(e) => { e.preventDefault(); go("home") }}>{g.label}</BreadcrumbLink>
              </BreadcrumbItem>
              <BreadcrumbSeparator className="hidden sm:inline-flex" />
              <BreadcrumbItem className="min-w-0"><BreadcrumbPage className="truncate">{item.label}</BreadcrumbPage></BreadcrumbItem>
            </BreadcrumbList>
          </Breadcrumb>
          <div className="ml-auto flex items-center gap-1.5">
            <Button variant="outline" size="sm" className="hidden w-56 justify-start gap-2 text-muted-foreground md:inline-flex" onClick={() => setPalette(true)}>
              <Search className="size-3.5" />
              <span className="flex-1 text-left">Find an invoice or order</span>
              <kbd className="rounded border bg-muted px-1.5 font-mono text-[10.5px]">⌘K</kbd>
            </Button>
            <Button variant="ghost" size="icon-sm" className="md:hidden" aria-label="Find an invoice or order" onClick={() => setPalette(true)}>
              <Search className="size-4" />
            </Button>
            <Tooltip>
              <TooltipTrigger
                render={<Button variant="ghost" size="icon-sm" aria-label="Help" aria-current={screen === "help" ? "page" : undefined} onClick={() => go("help")} />}
              >
                <CircleHelp className="size-4" />
              </TooltipTrigger>
              <TooltipContent>Help: features, AWS services, glossary</TooltipContent>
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

        <div id="main" className="mx-auto w-full max-w-[1320px] px-4 py-6 sm:px-6 lg:px-8 lg:py-8">
          {error && (
            <div className="mb-6 rounded-lg border border-destructive/40 bg-destructive/5 px-4 py-3 text-sm text-destructive">
              Could not read the run: {error}. Check the server is running, then reload.
            </div>
          )}
          <ErrorBoundary key={screen}>
          <div key={screen} className="screen-in">
          <Suspense fallback={<div className="grid gap-4"><Skeleton className="h-10 w-64" /><Skeleton className="h-40" /><Skeleton className="h-80" /></div>}>
            {screen === "home" && <HomeScreen go={go} />}
            {screen === "overview" && <Overview go={go} />}
            {screen === "checklist" && <Checklist go={go} />}
            {screen === "ask" && <AskScreen go={go} />}
            {screen === "cash" && <CashClose go={go} params={route.params} />}
            {screen === "recon" && <Recon go={go} params={route.params} />}
            {screen === "exceptions" && <ExceptionsScreen params={route.params} />}
            {screen === "signoff" && <Signoff />}
            {screen === "guard" && <Guard go={go} />}
            {screen === "intercompany" && <IntercompanyScreen />}
            {screen === "run" && <RunScreen />}
            {screen === "policy" && <PolicyScreen />}
            {screen === "flow" && <FlowScreen go={go} />}
            {screen === "help" && <HelpScreen go={go} />}
            {screen === "rubric" && <RubricScreen go={go} />}
          </Suspense>
          </div>
          </ErrorBoundary>
        </div>
      </SidebarInset>
      <ErrorBoundary fallback={() => null}><CommandPalette open={palette} onOpenChange={setPalette} go={go} /></ErrorBoundary>
    </SidebarProvider>
  )
}

export default function App() {
  const [route, setRoute] = useState(parseHash)
  useEffect(() => {
    const on = () => setRoute(parseHash())
    window.addEventListener("hashchange", on)
    return () => window.removeEventListener("hashchange", on)
  }, [])
  const go: Go = (id, params) => {
    const h = hashFor(id, params)
    if (window.location.hash !== h) window.location.hash = h
    setRoute({ view: "app", id, params: params ?? {} })
    window.scrollTo({ top: 0 })
  }
  if (route.view === "landing") {
    return (
      <ErrorBoundary>
        <Suspense fallback={<div className="min-h-dvh bg-background" />}>
          <Landing />
        </Suspense>
      </ErrorBoundary>
    )
  }
  return <Shell route={route} go={go} />
}
