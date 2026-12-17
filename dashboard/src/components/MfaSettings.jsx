import { QRCodeSVG } from 'qrcode.react'
import { useEffect, useState } from 'react'
import { api } from '../api'

const primaryButton = 'px-4 py-2 rounded-lg bg-accent text-white text-[12px] font-medium disabled:opacity-50'
const secondaryButton = 'px-4 py-2 rounded-lg border border-border text-[12px] font-medium disabled:opacity-50'

/** Enroll in, or manage, authenticator-app codes for the signed-in user. */
export default function MfaSettings({ onEnrolled }) {
  const [status, setStatus] = useState(null)
  const [enrollment, setEnrollment] = useState(null)
  const [code, setCode] = useState('')
  const [recoveryCodes, setRecoveryCodes] = useState(null)
  const [justEnrolled, setJustEnrolled] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api.getMfaStatus().then(setStatus).catch((requestError) => setError(requestError.message))
  }, [])

  async function run(action) {
    setBusy(true)
    setError('')
    try {
      await action()
    } catch (requestError) {
      setError(requestError.message)
    } finally {
      setBusy(false)
    }
  }

  const start = () => run(async () => setEnrollment(await api.enrollMfa()))

  function confirm(event) {
    event.preventDefault()
    run(async () => {
      const result = await api.confirmMfa(code.trim())
      setRecoveryCodes(result.recovery_codes)
      setJustEnrolled(true)
      setEnrollment(null)
      setCode('')
    })
  }

  const regenerate = () => run(async () => {
    if (!window.confirm('Create new recovery codes? Your current ones will stop working.')) return
    setRecoveryCodes((await api.regenerateRecoveryCodes()).recovery_codes)
  })

  const disable = () => run(async () => {
    if (!window.confirm('Turn off two-factor authentication for your account?')) return
    await api.disableMfa()
    setStatus(await api.getMfaStatus())
  })

  function savedCodes() {
    setRecoveryCodes(null)
    if (justEnrolled && onEnrolled) {
      onEnrolled()
      return
    }
    run(async () => setStatus(await api.getMfaStatus()))
  }

  return (
    <div className="space-y-4">
      {error && <p role="alert" className="text-[12px] text-hot">{error}</p>}
      {recoveryCodes ? (
        <RecoveryCodes codes={recoveryCodes} onSaved={savedCodes} />
      ) : enrollment ? (
        <form onSubmit={confirm} className="space-y-4">
          <p className="text-[12px] text-text-secondary">
            Scan this with an authenticator app such as Google Authenticator or 1Password, then enter the code it shows.
          </p>
          <QRCodeSVG value={enrollment.otpauth_uri} size={176} marginSize={4} title="Authenticator setup QR code" />
          <p className="text-[12px] text-text-secondary">
            Can't scan it? Enter this key: <code className="break-all font-mono text-text">{enrollment.secret}</code>
          </p>
          <label className="block max-w-[220px]">
            <span className="text-[12px] text-text-secondary font-medium block mb-1.5">6-digit code</span>
            <input
              value={code}
              onChange={(event) => setCode(event.target.value)}
              required
              inputMode="numeric"
              pattern="[0-9]{6}"
              maxLength={6}
              title="Enter the 6 digits"
              autoComplete="one-time-code"
              className="w-full px-3 py-2 rounded-lg border border-border text-[13px] outline-none focus:border-accent transition-colors"
            />
          </label>
          <div className="flex gap-2">
            <button type="submit" disabled={busy} className={primaryButton}>Turn on</button>
            <button type="button" disabled={busy} className={secondaryButton} onClick={() => { setEnrollment(null); setCode(''); setError('') }}>Cancel</button>
          </div>
        </form>
      ) : status?.enabled ? (
        <div className="flex flex-col sm:flex-row sm:items-center gap-3">
          <span className="text-[12px] text-text-secondary flex-1">
            On. {status.recovery_codes_remaining} recovery codes left.
          </span>
          <button type="button" disabled={busy} className={secondaryButton} onClick={regenerate}>New recovery codes</button>
          {!status.required && <button type="button" disabled={busy} className={`${secondaryButton} text-hot`} onClick={disable}>Turn off</button>}
        </div>
      ) : status && (
        <div className="flex flex-col sm:flex-row sm:items-center gap-3">
          <span className="text-[12px] text-text-secondary flex-1">Off. Anyone with your password can sign in.</span>
          <button type="button" disabled={busy} className={primaryButton} onClick={start}>Set up</button>
        </div>
      )}
    </div>
  )
}

function RecoveryCodes({ codes, onSaved }) {
  const [copied, setCopied] = useState('')

  async function copy() {
    try {
      await navigator.clipboard.writeText(codes.join('\n'))
      setCopied('Copied.')
    } catch {
      setCopied('Copy failed. Select the codes and copy them yourself.')
    }
  }

  return (
    <div className="space-y-3">
      <p className="text-[12px] text-text-secondary">
        Save these recovery codes somewhere safe. Each works once if you lose your authenticator. They won't be shown again.
      </p>
      <ul aria-label="Recovery codes" className="grid grid-cols-1 sm:grid-cols-2 gap-1 rounded-lg bg-border-light p-3 font-mono text-[12px]">
        {codes.map((value) => <li key={value}>{value}</li>)}
      </ul>
      <div className="flex items-center gap-2">
        <button type="button" className={secondaryButton} onClick={copy}>Copy codes</button>
        <button type="button" className={primaryButton} onClick={onSaved}>I've saved them</button>
        {copied && <span role="status" className="text-[12px] text-text-secondary">{copied}</span>}
      </div>
    </div>
  )
}
