import { Link, Route, Routes } from 'react-router-dom'
import TripsListPage from './pages/TripsListPage'
import TripInputPage from './pages/TripInputPage'
import ItineraryPage from './pages/ItineraryPage'
import RevisionComparePage from './pages/RevisionComparePage'
import SimulationPage from './pages/SimulationPage'

const NAV = [
  { to: '/', label: 'Trips' },
  { to: '/trips/new', label: 'New Trip' },
]

export default function App() {
  return (
    <div className="min-h-screen bg-gray-50 text-gray-900">
      <header className="border-b border-gray-200 bg-white px-6 py-3">
        <Link to="/" className="text-lg font-semibold tracking-tight">
          SmartTrip
        </Link>
        <nav className="mt-1 flex gap-4 text-sm text-gray-600">
          {NAV.map((n) => (
            <Link key={n.to} to={n.to} className="hover:text-gray-900">
              {n.label}
            </Link>
          ))}
        </nav>
      </header>
      <main className="p-6">
        <Routes>
          <Route path="/" element={<TripsListPage />} />
          <Route path="/trips/new" element={<TripInputPage />} />
          <Route path="/trips/:id" element={<ItineraryPage />} />
          <Route path="/trips/:id/compare" element={<RevisionComparePage />} />
          <Route path="/trips/:id/simulate" element={<SimulationPage />} />
        </Routes>
      </main>
    </div>
  )
}
