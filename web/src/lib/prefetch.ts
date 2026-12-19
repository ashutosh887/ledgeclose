/**
 * Warms a screen's chunk when the pointer or keyboard focus reaches a link to it,
 * so the click finds the code already loaded. One listener on the document; no nav changes needed.
 */
export function prefetchOnHover(loaders: Record<string, () => Promise<unknown>>) {
  if (typeof document === "undefined") return
  const seen = new Set<string>()
  const warm = (e: Event) => {
    const a = (e.target as Element | null)?.closest?.("a[href^='#/']")
    if (!a) return
    const m = /^#\/app(?:\/([a-z]+))?/.exec(a.getAttribute("href") ?? "")
    const key = m ? (m[1] ?? "home") : a.getAttribute("href") === "#/" ? "landing" : null
    if (!key || seen.has(key) || !loaders[key]) return
    seen.add(key)
    void loaders[key]().catch(() => seen.delete(key))
  }
  document.addEventListener("pointerover", warm, { passive: true })
  document.addEventListener("focusin", warm)
}
