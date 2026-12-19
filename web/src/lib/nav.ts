export type ScreenId =
  | "home" | "overview" | "checklist" | "ask"
  | "cash" | "recon"
  | "exceptions" | "signoff" | "guard"
  | "intercompany"
  | "run" | "policy"
  | "flow" | "help" | "rubric"

export type Go = (id: ScreenId, params?: Record<string, string>) => void

export const SCREEN_IDS: ScreenId[] = ["home", "overview", "checklist", "ask", "cash", "recon", "exceptions", "signoff", "guard", "intercompany", "run", "policy", "flow", "help", "rubric"]

export type Route = { view: "landing" | "app"; id: ScreenId; params: Record<string, string> }

/** "#/" -> landing; "#/app" -> home; "#/app/recon?source=Razorpay" -> recon with params.
 *  Old links ("#recon?source=x") still open the screen. */
export function parseHash(): Route {
  const raw = window.location.hash.replace(/^#\/?/, "")
  if (!raw) return { view: "landing", id: "home", params: {} }
  const [path, q] = raw.split("?")
  const params = Object.fromEntries(new URLSearchParams(q ?? ""))
  const parts = path.split("/").filter(Boolean)
  const id = parts[0] === "app" ? parts[1] : parts[0]
  return { view: "app", id: SCREEN_IDS.includes(id as ScreenId) ? (id as ScreenId) : "home", params }
}

export function hashFor(id: ScreenId, params?: Record<string, string>) {
  const q = params ? new URLSearchParams(Object.entries(params).filter(([, v]) => v)).toString() : ""
  return `#/app${id === "home" ? "" : `/${id}`}${q ? `?${q}` : ""}`
}
