const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 })
const inr2 = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: 2, maximumFractionDigits: 2 })
const int = new Intl.NumberFormat("en-IN")

/** Raw invoice amounts can be text ("INR 6,82,66,967.44"); unreadable gives null. */
export function parseAmount(v: unknown): number | null {
  if (typeof v === "number") return Number.isFinite(v) ? v : null
  const t = String(v ?? "").toUpperCase().replace(/INR|RS\.?|₹|,|\s/g, "")
  if (!t) return null
  const n = Number(t)
  return Number.isFinite(n) ? n : null
}

export const fmtINR = (v: unknown, paise = false) => {
  const n = parseAmount(v)
  return n === null ? "—" : (paise ? inr2 : inr).format(n)
}

/** Lakh and crore, the way an Indian finance team reads a headline number. */
export function fmtINRShort(v: number) {
  const a = Math.abs(v)
  if (a >= 1e7) return `₹${(v / 1e7).toLocaleString("en-IN", { maximumFractionDigits: 2 })} Cr`
  if (a >= 1e5) return `₹${(v / 1e5).toLocaleString("en-IN", { maximumFractionDigits: 2 })} L`
  return inr.format(v)
}

export const fmtInt = (v: number | null | undefined) => (v === null || v === undefined ? "—" : int.format(v))

export const fmtUSD = (v: number, digits = 4) => `$${v.toFixed(digits)}`

export const fmtMs = (v: number | null | undefined) =>
  v === null || v === undefined ? "—" : v < 1 ? `${v.toFixed(3)} ms` : v < 1000 ? `${v.toFixed(1)} ms` : `${(v / 1000).toFixed(2)} s`

export const shortHash = (h: string) => (h ? `${h.slice(0, 12)}…${h.slice(-4)}` : "")
