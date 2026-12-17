import MfaSettings from '../components/MfaSettings'
import { AccountFrame } from './AccountPages'

/** Shown instead of the dashboard while MFA_REQUIRED_FOR_OWNERS blocks an unenrolled owner. */
export default function MfaRequired({ onDone, onLogout }) {
  return (
    <AccountFrame title="Set up two-factor authentication">
      <div className="bg-bg-card rounded-xl border border-border p-5 space-y-4">
        <p className="text-[12px] text-text-secondary">Owner accounts need a second sign-in step before using the dashboard.</p>
        <MfaSettings onEnrolled={onDone} />
        <button type="button" onClick={onLogout} className="block w-full text-center text-[12px] text-accent hover:underline">Sign out</button>
      </div>
    </AccountFrame>
  )
}
