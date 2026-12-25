import { expect, it } from 'vitest'
import { formatMoney } from './money'

it.each([
  [1_250_000, 'USD', '$1.3M'],
  [540_000, 'USD', '$540K'],
  [850_000, 'AED', 'AED 850K'],
  [1_200_000, 'AED', 'AED 1.2M'],
  [900, 'USD', '$900'],
  [540_000, null, '540K'],
])('formats %s in %s as %s', (amount, currency, expected) => {
  expect(formatMoney(amount, currency)).toBe(expected)
})
