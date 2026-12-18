import { useEffect, useState } from 'react'
import Brand from './components/Brand'
import { LogOut, Map, Plane, PlusCircle } from 'lucide-react'
import { Link, NavLink, Route, Routes, useNavigate } from 'react-router-dom'
import { api, ApiError, type Account } from './api/client'
import { clearDrafts } from './lib/tripDrafts'
import AccountPage from './pages/AccountPage'
import TripsListPage from './pages/TripsListPage'
import LiveFlightPage from './pages/LiveFlightPage'
import { USE_MOCK } from './api/trips'
import TripInputPage from './pages/TripInputPage'
import ItineraryPage from './pages/ItineraryPage'
import RevisionComparePage from './pages/RevisionComparePage'
import SimulationPage from './pages/SimulationPage'
import ProactiveAgentModal from './components/ProactiveAgentModal'

const ACCOUNT_CHANGE = 'smarttrip-account-change'

export default function App() {
  const [account, setAccount] = useState<Account | null | undefined>(undefined)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const navigate = useNavigate()

  useEffect(() => {
    let pending: AbortController | undefined
    function check() {
      pending?.abort()
      const controller = new AbortController()
      pending = controller
      api<Account>('/api/v1/auth/me', { signal: controller.signal })
        .then(user => { if (!controller.signal.aborted) { setAccount(user); setError('') } })
        .catch(e => {
          if (controller.signal.aborted) return
          if (e instanceof ApiError && e.status === 401) { clearDrafts(); setAccount(null); setError('') }
          else { setAccount(undefined); setError('Could not reach SmartTrip. Check your connection and try again.') }
        })
    }
    function changed(e: StorageEvent) { if (e.key === ACCOUNT_CHANGE) { clearDrafts(); check() } }
    function ended() { clearDrafts(); pending?.abort(); setAccount(null); setError('') }
    clearDrafts(true)
    check()
    window.addEventListener('storage', changed)
    window.addEventListener('smarttrip-session-ended', ended)
    return () => {
      pending?.abort()
      window.removeEventListener('storage', changed)
      window.removeEventListener('smarttrip-session-ended', ended)
    }
  }, [])

  function updateAccount(next: Account | null) {
    setAccount(next)
    setError('')
    // Signal other tabs without storing identity or credentials in local storage.
    try { localStorage.setItem(ACCOUNT_CHANGE, crypto.randomUUID()) } catch { /* Storage is optional. */ }
  }

  async function logout() {
    setBusy(true)
    try {
      await api<void>('/api/v1/auth/logout', { method: 'POST' })
      clearDrafts()
      updateAccount(null)
      navigate('/', { replace: true })
    } catch { setError('Sign out failed. Please try again.') }
    finally { setBusy(false) }
  }

  if (account === undefined) return <main className="opening" aria-live="polite">
    <Brand />
    {error ? <>
      <p role="alert">{error}</p>
      <button className="primary-action" onClick={() => window.location.reload()}>Retry</button>
    </> : <p role="status">Opening SmartTrip…</p>}
  </main>
  if (account === null) return <AccountPage onSuccess={updateAccount} />

  return <div key={account.id}>
    <a href="#content" className="skip primary-action">Skip to content</a>
    <header className="trip-header">
      <div className="nav-shell">
        <Link to="/" aria-label="SmartTrip home"><Brand /></Link>
        <nav aria-label="Primary">
          <NavLink to="/" end><Map size={17} aria-hidden="true" />My trips</NavLink>
          <NavLink to="/trips/new"><PlusCircle size={17} aria-hidden="true" />New trip</NavLink>
          {!USE_MOCK && <NavLink to="/flights"><Plane size={17} aria-hidden="true" />Flight chat</NavLink>}
        </nav>
        <div className="profile">
          <span className="avatar" aria-hidden="true">{Array.from(account.username)[0]?.toUpperCase()}</span>
          <span className="username" title={account.username}>{account.username}</span>
          <button className="sign-out" disabled={busy} onClick={logout} title="Sign out">
            <LogOut size={17} aria-hidden="true" /><span>Sign out</span>
          </button>
        </div>
      </div>
    </header>
    {error && <p className="account-error mx-[5vw] mt-3" role="alert">{error}</p>}
    <main className="trip-content" id="content" tabIndex={-1}>
      <Routes>
        <Route path="/" element={<TripsListPage accountId={account.id} />} />
        <Route path="/trips/new" element={<TripInputPage accountId={account.id} />} />
        <Route path="/trips/:id/plan-again/:versionId" element={<TripInputPage accountId={account.id} />} />
        <Route path="/flights" element={<LiveFlightPage />} />
        <Route path="/trips/demo" element={<TripInputPage accountId={account.id} />} />
        <Route path="/trips/:id" element={<ItineraryPage accountId={account.id} />} />
        <Route path="/trips/:id/compare" element={<RevisionComparePage />} />
        <Route path="/trips/:id/simulate" element={<SimulationPage />} />
      </Routes>
    </main>
    <ProactiveAgentModal />
  </div>
}
