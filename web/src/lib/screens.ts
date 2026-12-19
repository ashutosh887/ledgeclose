import type { ComponentType } from "react"
import {
  ArrowLeftRight, Award, Banknote, CircleHelp, Workflow, MessageSquareText, FileText, FileWarning, GitFork, Home, LayoutGrid, ListChecks, PenLine, Play, ShieldCheck,
} from "lucide-react"
import type { ScreenId } from "./nav"

type Item = { id: ScreenId; label: string; icon: ComponentType<{ className?: string }> }
export const GROUPS: { label: string; items: Item[] }[] = [
  { label: "Close", items: [
    { id: "home", label: "Day-one close", icon: Home },
    { id: "overview", label: "Close detail", icon: LayoutGrid },
    { id: "checklist", label: "Checklist", icon: ListChecks },
    { id: "ask", label: "Ask the close", icon: MessageSquareText },
  ] },
  { label: "Payables", items: [
    { id: "exceptions", label: "Exceptions", icon: FileWarning },
    { id: "signoff", label: "Sign-off queue", icon: PenLine },
    { id: "guard", label: "Pay guard", icon: ShieldCheck },
  ] },
  { label: "Cash", items: [
    { id: "cash", label: "Cash close", icon: Banknote },
    { id: "recon", label: "Reconciliations", icon: ArrowLeftRight },
  ] },
  { label: "Group", items: [{ id: "intercompany", label: "Intercompany", icon: GitFork }] },
  { label: "Tools", items: [
    { id: "run", label: "Run on new data", icon: Play },
    { id: "policy", label: "Guard policy", icon: FileText },
  ] },
  { label: "Learn", items: [
    { id: "rubric", label: "Rubric L1 to L5", icon: Award },
    { id: "flow", label: "Data flow", icon: Workflow },
    { id: "help", label: "Help", icon: CircleHelp },
  ] },
]
