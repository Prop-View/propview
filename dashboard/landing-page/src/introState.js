// Session memory for the opening sequence: it plays once per browser session,
// and never for visitors who prefer reduced motion.
export const SPLASH_KEY = 'pv-intro-seen'

export function shouldPlaySplash() {
  try {
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return false
    return sessionStorage.getItem(SPLASH_KEY) !== '1'
  } catch {
    return false
  }
}
