import { lazy, Suspense, useEffect, useState } from 'react'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { api, isAuthenticated, onAuthExpired, onMfaEnrollmentRequired } from './api'
import Layout from './components/Layout'
import ReauthDialog from './components/ReauthDialog'
import {
  AcceptInvitation,
  ForgotPassword,
  Login,
  ResetPassword,
  Signup,
  VerifyEmail,
} from './pages/AccountPages'
import Analytics from './pages/Analytics'
import Appointments from './pages/Appointments'
import CallDetail from './pages/CallDetail'
import Calls from './pages/Calls'
import Dashboard from './pages/Dashboard'
import Landing from '../landing-page/src/Landing'
import Leads from './pages/Leads'
import MfaRequired from './pages/MfaRequired'
import Properties from './pages/Properties'
import Settings from './pages/Settings'
import Usage from './pages/Usage'

// Dev-only design sheet for the animation cast; never shipped in production builds.
const CharacterSheet = import.meta.env.DEV ? lazy(() => import('../landing-page/src/characters/CharacterSheet')) : null

export default function App() {
  return (
    <BrowserRouter>
      <AppRoutes />
    </BrowserRouter>
  )
}

function AppRoutes() {
  const [authed, setAuthed] = useState(isAuthenticated())

  const [mustEnrollMfa, setMustEnrollMfa] = useState(false)

  useEffect(() => onAuthExpired(() => {
    setAuthed(false)
    setMustEnrollMfa(false)
  }), [])
  useEffect(() => onMfaEnrollmentRequired(() => setMustEnrollMfa(true)), [])

  function handleLogin({ mfaEnrollmentRequired }) {
    setMustEnrollMfa(mfaEnrollmentRequired)
    setAuthed(true)
  }

  async function logout() {
    try {
      await api.logout()
    } finally {
      setAuthed(false)
      setMustEnrollMfa(false)
    }
  }

  if (authed && mustEnrollMfa) {
    return (
      <>
        <MfaRequired onDone={() => setMustEnrollMfa(false)} onLogout={logout} />
        <ReauthDialog />
      </>
    )
  }

  return (
    <>
      <Routes>
        <Route path="/login" element={authed ? <Navigate to="/" replace /> : <Login onLogin={handleLogin} />} />
        <Route path="/signup" element={authed ? <Navigate to="/" replace /> : <Signup />} />
        <Route path="/verify-email" element={authed ? <Navigate to="/" replace /> : <VerifyEmail />} />
        <Route path="/forgot-password" element={authed ? <Navigate to="/" replace /> : <ForgotPassword />} />
        <Route path="/reset-password" element={authed ? <Navigate to="/" replace /> : <ResetPassword />} />
        <Route path="/accept-invitation" element={authed ? <Navigate to="/" replace /> : <AcceptInvitation />} />
        {/* Visitors get the marketing site at / ; signed-in users get their dashboard. */}
        <Route path="/welcome" element={<Landing />} />
        {import.meta.env.DEV && (
          <Route path="/dev/characters" element={<Suspense fallback={null}><CharacterSheet /></Suspense>} />
        )}
        {!authed && <Route path="/" element={<Landing />} />}
        <Route element={authed ? <Layout onLogout={logout} /> : <Navigate to="/login" replace />}>
            <Route path="/" element={<Dashboard />} />
            <Route path="/calls" element={<Calls />} />
            <Route path="/calls/:callId" element={<CallDetail />} />
            <Route path="/leads" element={<Leads />} />
            <Route path="/properties" element={<Properties />} />
            <Route path="/appointments" element={<Appointments />} />
            <Route path="/analytics" element={<Analytics />} />
            <Route path="/settings" element={<Settings />} />
            <Route path="/usage" element={<Usage />} />
        </Route>
        <Route path="*" element={<Navigate to={authed ? '/' : '/login'} replace />} />
      </Routes>
      {authed && <ReauthDialog />}
    </>
  )
}
