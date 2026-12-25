import { createContext, lazy, Suspense, useContext, useEffect, useState } from 'react'
import { createBrowserRouter, Navigate, Outlet, RouterProvider, ScrollRestoration, useLocation } from 'react-router-dom'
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
import Projects from './pages/Projects'
import Properties from './pages/Properties'
import Settings from './pages/Settings'
import Usage from './pages/Usage'
import './pageTransitions.css'

// Dev-only design sheet for the animation cast; never shipped in production builds.
const CharacterSheet = import.meta.env.DEV ? lazy(() => import('../landing-page/src/characters/CharacterSheet')) : null

const AuthContext = createContext(null)
const useAuth = () => useContext(AuthContext)

// Routes live in a data router (not <BrowserRouter> + <Routes>) so links can
// opt into the browser's View Transitions API with `viewTransition`; see
// pageTransitions.css. They must be declared here, not in a nested <Routes>:
// navigations from a descendant <Routes> drop the viewTransition option.
const router = createBrowserRouter([
  {
    element: <Root />,
    children: [
      { path: 'login', element: <GuestOnly><LoginRoute /></GuestOnly> },
      { path: 'signup', element: <GuestOnly><Signup /></GuestOnly> },
      { path: 'verify-email', element: <GuestOnly><VerifyEmail /></GuestOnly> },
      { path: 'forgot-password', element: <GuestOnly><ForgotPassword /></GuestOnly> },
      { path: 'reset-password', element: <GuestOnly><ResetPassword /></GuestOnly> },
      { path: 'accept-invitation', element: <GuestOnly><AcceptInvitation /></GuestOnly> },
      { path: 'welcome', element: <Landing /> },
      ...(import.meta.env.DEV
        ? [{ path: 'dev/characters', element: <Suspense fallback={null}><CharacterSheet /></Suspense> }]
        : []),
      {
        // Visitors get the marketing site at / ; signed-in users get their dashboard.
        path: '/',
        element: <AppGate />,
        children: [
          { index: true, element: <Dashboard /> },
          { path: 'calls', element: <Calls /> },
          { path: 'calls/:callId', element: <CallDetail /> },
          { path: 'leads', element: <Leads /> },
          { path: 'properties', element: <Properties /> },
          { path: 'projects', element: <Projects /> },
          { path: 'appointments', element: <Appointments /> },
          { path: 'analytics', element: <Analytics /> },
          { path: 'settings', element: <Settings /> },
          { path: 'usage', element: <Usage /> },
        ],
      },
      { path: '*', element: <CatchAll /> },
    ],
  },
])

export default function App() {
  return <RouterProvider router={router} />
}

function Root() {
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
    <AuthContext.Provider value={{ authed, handleLogin, logout }}>
      <ScrollRestoration />
      <Outlet />
      {authed && <ReauthDialog />}
    </AuthContext.Provider>
  )
}

function GuestOnly({ children }) {
  return useAuth().authed ? <Navigate to="/" replace /> : children
}

function LoginRoute() {
  return <Login onLogin={useAuth().handleLogin} />
}

function AppGate() {
  const { authed, logout } = useAuth()
  const { pathname } = useLocation()
  if (authed) return <Layout onLogout={logout} />
  return pathname === '/' ? <Landing /> : <Navigate to="/login" replace />
}

function CatchAll() {
  return <Navigate to={useAuth().authed ? '/' : '/login'} replace />
}
