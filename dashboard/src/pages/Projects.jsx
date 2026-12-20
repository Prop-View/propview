import { HardHat, Plus, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { api, getAuth } from '../api'
import EmptyState from '../components/EmptyState'
import ErrorState from '../components/ErrorState'
import Loading from '../components/Loading'
import useApi from '../hooks/useApi'
import { planForApi, planProblem, planSummary, planTotal } from '../paymentPlan'

// Off-plan projects (migration 024). Every unit listed in a project shares
// its handover date, construction progress and payment plan, which is what
// the agent reads to a caller asking about an off-plan unit.

const fieldClass = 'w-full mt-1 px-3 py-2 rounded-lg border border-border bg-bg-card text-[13px] text-text outline-none focus:border-accent transition-colors'
const labelClass = 'text-[12px] text-text-secondary font-medium'

const STATUSES = [
  ['not_started', 'Not started'],
  ['under_construction', 'Under construction'],
  ['on_hold', 'On hold'],
  ['completed', 'Completed'],
  ['cancelled', 'Cancelled'],
]
const statusLabel = Object.fromEntries(STATUSES)

const EMPTY = {
  name: '',
  developer: '',
  city: '',
  state: '',
  dld_project_number: '',
  construction_status: '',
  escrow_account_registered: '',
  completion_percent: '',
  completion_as_of: '',
  expected_handover: '',
  advertising_permit: '',
  plan: [{ milestone: '', percent: '' }],
}

function toForm(project) {
  return {
    ...EMPTY,
    ...Object.fromEntries(Object.entries(project).map(([key, value]) => [key, value ?? ''])),
    escrow_account_registered:
      project.escrow_account_registered == null ? '' : String(project.escrow_account_registered),
    plan: project.payment_plan?.length
      ? project.payment_plan.map((step) => ({ milestone: step.milestone, percent: String(step.percent) }))
      : [{ milestone: '', percent: '' }],
  }
}

function toPayload(form) {
  const blank = (value) => (value === '' ? null : value)
  return {
    name: form.name.trim(),
    developer: blank(form.developer.trim()),
    city: form.city.trim(),
    state: form.state.trim(),
    dld_project_number: blank(form.dld_project_number.trim()),
    construction_status: blank(form.construction_status),
    escrow_account_registered: form.escrow_account_registered === '' ? null : form.escrow_account_registered === 'true',
    completion_percent: form.completion_percent === '' ? null : Number(form.completion_percent),
    completion_as_of: blank(form.completion_as_of),
    expected_handover: blank(form.expected_handover),
    advertising_permit: blank(form.advertising_permit.trim()),
    payment_plan: planForApi(form.plan),
  }
}

function monthYear(iso) {
  if (!iso) return null
  return new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { month: 'short', year: 'numeric' })
}

export default function Projects() {
  const canManage = getAuth().user?.role === 'owner'
  const { data, loading, error, refetch } = useApi(() => api.listProjects(), [])
  const [form, setForm] = useState(null) // null = closed; {id?} = editing
  const [message, setMessage] = useState('')
  const [saving, setSaving] = useState(false)

  const projects = data?.items || []
  const problem = form ? planProblem(form.plan) : ''

  function set(name, value) {
    setForm((current) => ({ ...current, [name]: value }))
  }

  function setStep(index, name, value) {
    setForm((current) => ({
      ...current,
      plan: current.plan.map((step, i) => (i === index ? { ...step, [name]: value } : step)),
    }))
  }

  async function save(event) {
    event.preventDefault()
    if (problem) return
    setSaving(true)
    setMessage('')
    try {
      const payload = toPayload(form)
      if (form.id) await api.updateProject(form.id, payload)
      else await api.createProject(payload)
      setMessage(form.id ? 'Project updated.' : 'Project added.')
      setForm(null)
      refetch()
    } catch (requestError) {
      setMessage(`Save failed: ${requestError.message}`)
    } finally {
      setSaving(false)
    }
  }

  async function remove(project) {
    if (!window.confirm(`Delete ${project.name}? This cannot be undone.`)) return
    setMessage('')
    try {
      await api.deleteProject(project.id)
      setMessage('Project deleted.')
      refetch()
    } catch (requestError) {
      setMessage(`Delete failed: ${requestError.message}`)
    }
  }

  return (
    <div className="space-y-5 max-w-[1200px]">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-[22px] font-semibold tracking-[-0.02em]">Off-plan projects</h1>
          <p className="text-[13px] text-text-secondary mt-0.5">
            Developments sold before or during construction. Link a listing to its project with its project ID.
          </p>
        </div>
        {canManage && !form && (
          <button type="button" onClick={() => setForm({ ...EMPTY })} className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-accent text-white text-[12px] font-medium shrink-0">
            <Plus size={14} /> Add project
          </button>
        )}
      </div>

      {message && <p role="status" className={`text-[12px] ${message.includes('failed') ? 'text-hot' : 'text-text-secondary'}`}>{message}</p>}

      {form && (
        <form onSubmit={save} className="bg-bg-card rounded-xl border border-border p-5 space-y-4">
          <h2 className="text-[14px] font-semibold">{form.id ? `Edit ${form.name}` : 'New project'}</h2>
          <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <label className={labelClass}>Project name<input required maxLength={200} className={fieldClass} value={form.name} onChange={(e) => set('name', e.target.value)} /></label>
            <label className={labelClass}>Developer<input maxLength={200} className={fieldClass} value={form.developer} onChange={(e) => set('developer', e.target.value)} /></label>
            <label className={labelClass}>Community<input required maxLength={200} className={fieldClass} value={form.city} onChange={(e) => set('city', e.target.value)} placeholder="Dubai Creek Harbour" /></label>
            <label className={labelClass}>Emirate<input required maxLength={100} className={fieldClass} value={form.state} onChange={(e) => set('state', e.target.value)} placeholder="Dubai" /></label>
            <label className={labelClass}>DLD project number<input pattern="[A-Za-z0-9][A-Za-z0-9/\-]{0,39}" className={fieldClass} value={form.dld_project_number} onChange={(e) => set('dld_project_number', e.target.value)} /></label>
            <label className={labelClass}>Advertising permit (Trakheesi)<input pattern="[A-Za-z0-9][A-Za-z0-9/\-]{0,39}" className={fieldClass} value={form.advertising_permit} onChange={(e) => set('advertising_permit', e.target.value)} /></label>
            <label className={labelClass}>Construction status
              <select className={fieldClass} value={form.construction_status} onChange={(e) => set('construction_status', e.target.value)}>
                <option value="">Not entered</option>
                {STATUSES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            <label className={labelClass}>Escrow account registered
              <select className={fieldClass} value={form.escrow_account_registered} onChange={(e) => set('escrow_account_registered', e.target.value)}>
                <option value="">Not entered</option>
                <option value="true">Yes</option>
                <option value="false">No</option>
              </select>
            </label>
            <label className={labelClass}>Completion %<input type="number" min="0" max="100" step="0.1" className={fieldClass} value={form.completion_percent} onChange={(e) => set('completion_percent', e.target.value)} /></label>
            <label className={labelClass}>Completion as of<input type="date" className={fieldClass} value={form.completion_as_of} onChange={(e) => set('completion_as_of', e.target.value)} /></label>
            <label className={labelClass}>Expected handover<input type="date" className={fieldClass} value={form.expected_handover} onChange={(e) => set('expected_handover', e.target.value)} /></label>
          </div>

          <fieldset>
            <legend className={labelClass}>Payment plan</legend>
            <div className="space-y-2 mt-1">
              {form.plan.map((step, index) => (
                <div key={index} className="flex gap-2 items-center">
                  <input aria-label={`Milestone ${index + 1}`} maxLength={80} className={`${fieldClass} mt-0 flex-1`} placeholder={index === 0 ? 'On booking' : 'During construction'} value={step.milestone} onChange={(e) => setStep(index, 'milestone', e.target.value)} />
                  <input aria-label={`Percent ${index + 1}`} type="number" min="0" max="100" step="0.5" className={`${fieldClass} mt-0 w-24`} placeholder="%" value={step.percent} onChange={(e) => setStep(index, 'percent', e.target.value)} />
                  <button type="button" aria-label={`Remove milestone ${index + 1}`} onClick={() => set('plan', form.plan.filter((_, i) => i !== index))} className="p-2 text-text-muted hover:text-hot"><Trash2 size={14} /></button>
                </div>
              ))}
            </div>
            <div className="flex items-center justify-between mt-2">
              <button type="button" disabled={form.plan.length >= 12} onClick={() => set('plan', [...form.plan, { milestone: '', percent: '' }])} className="text-[12px] text-accent">Add milestone</button>
              <span className={`text-[12px] ${problem ? 'text-hot' : 'text-text-muted'}`}>{problem || `Total ${planTotal(form.plan)}%`}</span>
            </div>
          </fieldset>

          <p className="text-[12px] text-text-muted">
            The agent quotes handover as the developer's estimate, completion with its date, and the plan exactly as entered. It mentions escrow only when you mark it registered.
          </p>
          <div className="flex justify-end gap-3">
            <button type="button" onClick={() => setForm(null)} className="px-4 py-2 rounded-lg text-[12px] text-text-secondary">Cancel</button>
            <button type="submit" disabled={saving || Boolean(problem)} className="px-4 py-2 rounded-lg bg-accent text-white text-[12px] font-medium disabled:opacity-50">{saving ? 'Saving...' : 'Save project'}</button>
          </div>
        </form>
      )}

      {loading ? (
        <Loading />
      ) : error ? (
        <ErrorState message={error} onRetry={refetch} />
      ) : projects.length === 0 ? (
        <EmptyState icon={HardHat} title="No off-plan projects" description="Add a project, then list its units with completion status off_plan and its project ID." />
      ) : (
        <div className="grid sm:grid-cols-2 gap-4">
          {projects.map((project) => (
            <div key={project.id} className="bg-bg-card rounded-xl border border-border p-4">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <h3 className="text-[14px] font-semibold leading-tight">{project.name}</h3>
                  <p className="text-[12px] text-text-muted mt-0.5">
                    {[project.developer, `${project.city}, ${project.state}`].filter(Boolean).join(' · ')}
                  </p>
                </div>
                <span className="text-[11px] text-text-muted shrink-0">ID {project.id}</span>
              </div>
              <dl className="grid grid-cols-2 gap-x-4 gap-y-1.5 mt-3 text-[12px]">
                <dt className="text-text-muted">Status</dt>
                <dd>{statusLabel[project.construction_status] || '—'}</dd>
                <dt className="text-text-muted">Completion</dt>
                <dd>{project.completion_percent != null ? `${project.completion_percent}%${project.completion_as_of ? ` (as of ${monthYear(project.completion_as_of)})` : ''}` : '—'}</dd>
                <dt className="text-text-muted">Expected handover</dt>
                <dd>{monthYear(project.expected_handover) || '—'}</dd>
                <dt className="text-text-muted">Payment plan</dt>
                <dd>{project.payment_plan?.length ? planSummary(project.payment_plan) : '—'}</dd>
                <dt className="text-text-muted">Escrow</dt>
                <dd>{project.escrow_account_registered == null ? '—' : project.escrow_account_registered ? 'Registered' : 'Not registered'}</dd>
                <dt className="text-text-muted">Units listed</dt>
                <dd>{project.listing_count}</dd>
              </dl>
              {canManage && (
                <div className="flex justify-between mt-4 pt-3 border-t border-border-light">
                  <button type="button" onClick={() => remove(project)} className="text-[12px] text-hot">Delete</button>
                  <button type="button" onClick={() => { setMessage(''); setForm(toForm(project)) }} className="text-[12px] text-accent">Edit</button>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
