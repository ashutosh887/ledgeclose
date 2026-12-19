import { useEffect, useState } from "react"

export const prefersReducedMotion = () =>
  typeof window !== "undefined" && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches

/** 0 to 1 with an ease-out, once on mount. Lands on 1 at once under reduced motion or in a hidden tab. */
export function useEnterProgress(ms = 900, delay = 0): number {
  const [p, setP] = useState(() => (prefersReducedMotion() ? 1 : 0))
  useEffect(() => {
    if (prefersReducedMotion()) { setP(1); return }
    let raf = 0
    let t0 = 0
    const tick = (now: number) => {
      if (!t0) t0 = now
      const k = Math.min(1, Math.max(0, (now - t0 - delay) / ms))
      setP(1 - Math.pow(1 - k, 3))
      if (k < 1) raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    const end = window.setTimeout(() => setP(1), ms + delay + 120)
    return () => { cancelAnimationFrame(raf); window.clearTimeout(end) }
  }, [ms, delay])
  return p
}
