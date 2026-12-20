import { describe, expect, it } from 'vitest'
import { planForApi, planProblem, planSummary } from './paymentPlan'

const row = (milestone, percent) => ({ milestone, percent })

describe('payment plan', () => {
  it('accepts an empty plan and one that adds up to 100', () => {
    expect(planProblem([row('', '')])).toBe('')
    expect(planProblem([row('On booking', '20'), row('On handover', '80')])).toBe('')
  })

  it('names what is wrong', () => {
    expect(planProblem([row('On booking', '20')])).toMatch(/20%/)
    expect(planProblem([row('', '100')])).toMatch(/milestone/)
    expect(planProblem([row('On booking', '0'), row('Handover', '100')])).toMatch(/above 0/)
  })

  it('drops blank rows and sends numbers', () => {
    expect(planForApi([row(' On booking ', '20'), row('', ''), row('Handover', '80')])).toEqual([
      { milestone: 'On booking', percent: 20 },
      { milestone: 'Handover', percent: 80 },
    ])
  })

  it('summarises like the portals do', () => {
    expect(planSummary([{ percent: 10 }, { percent: 40 }, { percent: 50 }])).toBe('10 / 40 / 50')
  })
})
