import { useEffect, useState } from 'react'
import { Link, Route, Routes, useNavigate } from 'react-router-dom'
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

  if (account === undefined) return <main className="account-shell" aria-live="polite">
    {error || 'Opening SmartTrip…'}
    {error && <button className="account-switch" onClick={() => window.location.reload()}>Retry</button>}
  </main>
  if (account === null) return <AccountPage onSuccess={updateAccount} />

  return <div key={account.id}>
    <header className="trip-header">
      <Link to="/" className="trip-brand">
        <span aria-hidden="true" className="inline-flex size-7 items-center justify-center rounded-lg bg-[#086053] text-sm text-white">✈</span>
        <span>SmartTrip</span>
      </Link>
      <nav aria-label="Primary"><Link to="/">Trips</Link><Link to="/trips/new">Plan a trip</Link>{!USE_MOCK && <Link to="/flights">航班对话</Link>}</nav>
      <span className="signed-in-name">{account.username}</span>
      <button className="account-switch text-sm font-semibold" disabled={busy} onClick={logout}>Sign out</button>
    </header>
    {error && <p className="account-error mx-[5vw] mt-3" role="alert">{error}</p>}
    <main className="trip-content">
      <Routes>
        <Route path="/" element={<TripsListPage />} />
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
