/** API fields for a typed second factor. */
// oxlint-disable-next-line react/only-export-components
export function secondFactorPayload(code, useRecovery) {
  return useRecovery ? { recovery_code: code.trim() } : { mfa_code: code.trim() }
}

/** A 6-digit authenticator code, or a recovery code for someone who lost the device. */
export default function SecondFactorField({ code, onCode, useRecovery, onUseRecovery }) {
  return (
    <div>
      <label className="block">
        <span className="text-[12px] text-text-secondary font-medium block mb-1.5">
          {useRecovery ? 'Recovery code' : '6-digit code from your authenticator app'}
        </span>
        <input
          key={useRecovery ? 'recovery' : 'totp'}
          value={code}
          onChange={(event) => onCode(event.target.value)}
          required
          autoFocus
          autoComplete={useRecovery ? 'off' : 'one-time-code'}
          {...(useRecovery
            ? { minLength: 8, maxLength: 64 }
            : { inputMode: 'numeric', pattern: '[0-9]{6}', maxLength: 6, title: 'Enter the 6 digits' })}
          className="w-full px-3 py-2 rounded-lg border border-border text-[13px] outline-none focus:border-accent transition-colors"
        />
      </label>
      <button
        type="button"
        className="mt-2 text-[12px] text-accent hover:underline"
        onClick={() => {
          onCode('')
          onUseRecovery(!useRecovery)
        }}
      >
        {useRecovery ? 'Use an authenticator code instead' : 'Use a recovery code instead'}
      </button>
    </div>
  )
}
