import { useEffect, useState } from 'react'
import { api } from './api'

const CURRENCY_BY_MARKET = { US: 'USD', AE: 'AED' }

/** "$1.2M", "AED 850K". An unknown currency (settings not loaded yet) shows
 *  the bare number: no symbol is better than the wrong one. */
export function formatMoney(amount, currency) {
  const n = Number(amount)
  const short = n >= 1_000_000 ? `${(n / 1_000_000).toFixed(1)}M` : n >= 1_000 ? `${(n / 1_000).toFixed(0)}K` : `${n}`
  if (currency === 'USD') return `$${short}`
  return currency ? `${currency} ${short}` : short
}

/** The agency's currency, from its market setting. Null until it loads. */
export function useCurrency() {
  const [currency, setCurrency] = useState(null)
  useEffect(() => {
    let active = true
    api.getSettings()
      .then((settings) => { if (active) setCurrency(CURRENCY_BY_MARKET[settings.market] ?? null) })
      .catch(() => {})
    return () => { active = false }
  }, [])
  return currency
}
