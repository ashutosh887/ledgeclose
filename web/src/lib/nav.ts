export type ScreenId =
  | "overview" | "checklist"
  | "cash" | "recon"
  | "exceptions" | "signoff" | "guard"
  | "intercompany"
  | "run" | "policy"

export type Go = (id: ScreenId, params?: Record<string, string>) => void

export const SCREEN_IDS: ScreenId[] = ["overview", "checklist", "cash", "recon", "exceptions", "signoff", "guard", "intercompany", "run", "policy"]

/** "#recon?source=Razorpay" -> { id: "recon", params: { source: "Razorpay" } } */
export function parseHash(): { id: ScreenId; params: Record<string, string> } {
  const raw = window.location.hash.replace(/^#/, "")
  const [id, q] = raw.split("?")
  const params = Object.fromEntries(new URLSearchParams(q ?? ""))
  return { id: SCREEN_IDS.includes(id as ScreenId) ? (id as ScreenId) : "overview", params }
}

export function hashFor(id: ScreenId, params?: Record<string, string>) {
  const q = params ? new URLSearchParams(Object.entries(params).filter(([, v]) => v)).toString() : ""
  return `#${id}${q ? `?${q}` : ""}`
}
