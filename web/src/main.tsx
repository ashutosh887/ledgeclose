import { StrictMode } from "react"
import { createRoot } from "react-dom/client"
import { ThemeProvider } from "next-themes"
import "./index.css"
import App from "./App"
import { RunProvider } from "@/lib/store"
import { TooltipProvider } from "@/components/ui/tooltip"
import { Toaster } from "@/components/ui/sonner"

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
