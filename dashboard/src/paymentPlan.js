// Payment plans for off-plan projects (migration 024). The Admin API refuses
// a plan whose percentages don't add up to 100; these mirror that rule so
// the form can say so before saving.

export function planTotal(plan) {
  return plan.reduce((sum, step) => sum + (Number(step.percent) || 0), 0)
}

/** '' when the plan can be saved, otherwise what to fix. An empty plan is
 *  allowed: it means "not entered yet". */
export function planProblem(plan) {
  const steps = plan.filter((step) => step.milestone.trim() || step.percent !== '')
  if (!steps.length) return ''
  if (steps.some((step) => !step.milestone.trim())) return 'Every row needs a milestone.'
  if (steps.some((step) => !(Number(step.percent) > 0))) return 'Every percentage must be above 0.'
  const total = planTotal(steps)
  if (Math.abs(total - 100) > 0.01) return `Percentages add up to ${total}%, not 100%.`
  return ''
}

/** Form rows -> the API's [{milestone, percent}], dropping blank rows. */
export function planForApi(plan) {
  return plan
    .filter((step) => step.milestone.trim() || step.percent !== '')
    .map((step) => ({ milestone: step.milestone.trim(), percent: Number(step.percent) }))
}

/** "20 / 40 / 40" -- how portals show a plan at a glance. */
export function planSummary(plan) {
  return (plan || []).map((step) => Number(step.percent)).join(' / ')
}
