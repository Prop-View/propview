import { useEffect, useRef, useState } from 'react'
import { api, onReauthRequired } from '../api'
import SecondFactorField, { secondFactorPayload } from './SecondFactorField'

/**
 * Sensitive actions need a recent password or authenticator check. When the API
 * asks for one, this prompts, then api.js retries the original request.
 */
export default function ReauthDialog() {
  const dialogRef = useRef(null)
  const resolveRef = useRef(null)
  const [open, setOpen] = useState(false)
  const [mfaEnabled, setMfaEnabled] = useState(null)
  const [password, setPassword] = useState('')
  const [code, setCode] = useState('')
  const [useRecovery, setUseRecovery] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    const unsubscribe = onReauthRequired(() => new Promise((resolve) => {
      resolveRef.current = resolve
      setMfaEnabled(null)
      setPassword('')
      setCode('')
      setUseRecovery(false)
      setError('')
      setOpen(true)
      api.getMfaStatus()
        .then((status) => setMfaEnabled(status.enabled))
        .catch((requestError) => setError(requestError.message))
    }))
    return () => {
      unsubscribe()
      resolveRef.current?.(false)
    }
  }, [])

  useEffect(() => {
    if (open) dialogRef.current?.showModal()
  }, [open])

  function finish(confirmed) {
    setOpen(false)
    resolveRef.current?.(confirmed)
    resolveRef.current = null
  }

  async function submit(event) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      await api.reauthenticate(mfaEnabled ? secondFactorPayload(code, useRecovery) : { password })
      finish(true)
    } catch (requestError) {
      setCode('')
      setPassword('')
      setError(requestError.message)
    } finally {
      setBusy(false)
    }
  }

  if (!open) return null
  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="reauth-title"
      onCancel={(event) => {
        event.preventDefault()
        finish(false)
      }}
      className="m-auto w-[calc(100%-2rem)] max-w-sm rounded-xl border border-border bg-bg-card p-5 backdrop:bg-black/40"
    >
      <form onSubmit={submit} className="space-y-4">
        <div>
          <h2 id="reauth-title" className="text-[14px] font-semibold">Confirm it's you</h2>
          <p className="text-[12px] text-text-secondary mt-1">This action needs a recent identity check.</p>
        </div>
        {error && <p role="alert" className="text-[12px] text-hot">{error}</p>}
        {mfaEnabled === null && !error && <p className="text-[12px] text-text-muted">Loading...</p>}
        {mfaEnabled === true && (
          <SecondFactorField code={code} onCode={setCode} useRecovery={useRecovery} onUseRecovery={setUseRecovery} />
        )}
        {mfaEnabled === false && (
          <label className="block">
            <span className="text-[12px] text-text-secondary font-medium block mb-1.5">Password</span>
            <input
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              required
              autoFocus
              autoComplete="current-password"
              className="w-full px-3 py-2 rounded-lg border border-border text-[13px] outline-none focus:border-accent transition-colors"
            />
          </label>
        )}
        <div className="flex justify-end gap-2">
          <button type="button" onClick={() => finish(false)} className="px-4 py-2 rounded-lg border border-border text-[12px] font-medium">Cancel</button>
          <button type="submit" disabled={busy || mfaEnabled === null} className="px-4 py-2 rounded-lg bg-accent text-white text-[12px] font-medium disabled:opacity-50">
            {busy ? 'Checking...' : 'Confirm'}
          </button>
        </div>
      </form>
    </dialog>
  )
}
