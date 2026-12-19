import { StrictMode } from "react"
import { createRoot } from "react-dom/client"
import { ThemeProvider } from "next-themes"
import "./index.css"
import App from "./App"
import { RunProvider } from "@/lib/store"
import { TooltipProvider } from "@/components/ui/tooltip"
import { Toaster } from "@/components/ui/sonner"

// After a deploy, an open tab still points at the old hashed chunks, which are gone. Reload once to pick up the new build.
const RELOAD_KEY = "ledgeclose-chunk-reload"
const reloadOnce = () => {
  if (sessionStorage.getItem(RELOAD_KEY)) return
  sessionStorage.setItem(RELOAD_KEY, "1")
  window.location.reload()
}
window.addEventListener("vite:preloadError", (e) => { e.preventDefault(); reloadOnce() })
window.addEventListener("unhandledrejection", (e) => {
  if (/dynamically imported module|Importing a module script failed/i.test(String(e.reason?.message ?? e.reason))) reloadOnce()
})
window.setTimeout(() => sessionStorage.removeItem(RELOAD_KEY), 10_000)

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ThemeProvider attribute="class" defaultTheme="light" enableSystem={false} storageKey="ledgeclose-theme">
      <TooltipProvider delay={150}>
        <RunProvider>
          <App />
          <Toaster position="bottom-right" />
        </RunProvider>
      </TooltipProvider>
    </ThemeProvider>
  </StrictMode>,
)
