import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, isAuthenticated, onAuthExpired, onMfaEnrollmentRequired, onReauthRequired, setAuth } from './api'

function reply(status, body) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

describe('api auth handling', () => {
  const cleanups = []
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn())
    setAuth('sample', 'session-token', { id: 1, role: 'owner' }, '2099-01-01T00:00:00Z')
  })
  afterEach(() => {
    cleanups.splice(0).forEach((cleanup) => cleanup())
    vi.unstubAllGlobals()
    sessionStorage.clear()
  })

  it('reports a wrong password as such instead of as an expired session', async () => {
    const expired = vi.fn()
    cleanups.push(onAuthExpired(expired))
    fetch.mockResolvedValueOnce(reply(401, { detail: 'Invalid email or password' }))
    await expect(api.login('sample', 'a@example.test', 'nope')).rejects.toThrow('Invalid email or password')
    expect(expired).not.toHaveBeenCalled()
  })

  it('signs out when the session is rejected, including during re-authentication', async () => {
    const expired = vi.fn()
    cleanups.push(onAuthExpired(expired))
    fetch.mockResolvedValueOnce(reply(401, { detail: 'Invalid credentials' }))
    await expect(api.reauthenticate({ password: 'x' })).rejects.toThrow('session expired')
    expect(expired).toHaveBeenCalledOnce()
    expect(isAuthenticated()).toBe(false)
  })

  it('keeps the session when a re-authentication code is wrong', async () => {
    fetch.mockResolvedValueOnce(reply(401, { detail: 'Invalid MFA code' }))
    await expect(api.reauthenticate({ mfa_code: '000000' })).rejects.toThrow('Invalid MFA code')
    expect(isAuthenticated()).toBe(true)
  })

  it('prompts once for concurrent requests, then retries each with its body', async () => {
    let confirmed = false
    const prompt = vi.fn(async () => { confirmed = true; return true })
    cleanups.push(onReauthRequired(prompt))
    fetch.mockImplementation(async () => (confirmed ? reply(200, {}) : reply(403, { detail: 'reauth_required' })))
    const data = { target_url: 'https://example.test', events: ['lead.created'] }
    await Promise.all([api.createWebhook(data), api.enrollMfa()])
    expect(prompt).toHaveBeenCalledOnce()
    expect(fetch).toHaveBeenCalledTimes(4)
    const retried = fetch.mock.calls.slice(2).find(([url]) => url.endsWith('/webhooks'))
    expect(JSON.parse(retried[1].body)).toEqual(data)
  })

  it('does not retry when the prompt is cancelled', async () => {
    cleanups.push(onReauthRequired(async () => false))
    fetch.mockResolvedValue(reply(403, { detail: 'reauth_required' }))
    await expect(api.enrollMfa()).rejects.toThrow('Confirm your identity')
    expect(fetch).toHaveBeenCalledOnce()
  })

  it('announces when an owner must enroll in MFA', async () => {
    const enroll = vi.fn()
    cleanups.push(onMfaEnrollmentRequired(enroll))
    fetch.mockResolvedValue(reply(403, { detail: 'mfa_enrollment_required' }))
    await expect(api.getStats()).rejects.toThrow('two-factor')
    expect(enroll).toHaveBeenCalledOnce()
  })
})
