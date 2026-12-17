import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api/client'
import { usePageTitle } from '../lib/usePageTitle'

export default function TripsListPage() {
  const [trips, setTrips] = useState<{ id: string; title: string }[] | null>(null)
  const [error, setError] = useState('')

  usePageTitle('My trips')

  useEffect(() => {
    const controller = new AbortController()
    api<{ id: string; title: string }[]>('/api/v1/trips', { signal: controller.signal })
      .then(setTrips)
      .catch(e => { if (!controller.signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [])

  return (
    <section className="mx-auto max-w-5xl">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1>My trips</h1>
          <p className="mt-1 text-sm text-[#4a5e5a]">
            Evidence-backed itineraries with deterministic budget and schedule checks.
          </p>
        </div>
        <Link
          to="/trips/new"
          className="inline-flex items-center rounded-xl bg-[#086053] px-4 py-2.5 text-sm font-bold text-white! no-underline! shadow-xs hover:bg-[#0a7464]"
        >
          + Plan a trip
        </Link>
      </div>

      {error ? (
        <p role="alert" className="mt-6 rounded-xl border border-[#d68c95] bg-[#fdf1f2] p-4 font-medium text-[#8f2632]">
          {error}
        </p>
      ) : trips === null ? (
        <p className="mt-6 text-[#4a5e5a]">Loading trips…</p>
      ) : trips.length === 0 ? (
        <div className="st-card mt-6 grid place-items-center gap-3 p-10 text-center">
          <span aria-hidden="true" className="text-3xl">🗺️</span>
          <h2 className="text-lg font-bold text-[#112426]">No saved trips yet</h2>
          <p className="max-w-md text-sm text-[#4a5e5a]">
            Describe your trip goal or fill in the structured details to generate a verified itinerary.
          </p>
          <Link
            to="/trips/new"
            className="mt-2 rounded-xl bg-[#086053] px-4 py-2 text-sm font-bold text-white! no-underline!"
          >
            Plan a trip
          </Link>
        </div>
      ) : (
        <ul className="mt-6 grid gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
          {trips.map(trip => (
            <li key={trip.id}>
              <Link
                to={`/trips/${trip.id}`}
                className="st-card flex items-center justify-between gap-3 p-5 no-underline! transition-all hover:-translate-y-0.5 hover:border-[#086053] hover:shadow-md"
              >
                <div className="min-w-0">
                  <p className="truncate text-base font-bold text-[#112426]">{trip.title}</p>
                  <p className="mt-1 text-xs font-medium text-[#4a5e5a]">Open itinerary &amp; versions</p>
                </div>
                <span aria-hidden="true" className="text-lg font-bold text-[#086053]">→</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
