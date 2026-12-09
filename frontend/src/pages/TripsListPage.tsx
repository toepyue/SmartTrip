import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api/client'

export default function TripsListPage() {
  const [trips, setTrips] = useState<{ id: string; title: string }[] | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    api<{ id: string; title: string }[]>('/api/v1/trips', { signal: controller.signal })
      .then(setTrips)
      .catch(e => { if (!controller.signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [])
  return <section>
    <h1>My trips</h1>
    {error ? <p role="alert">{error}</p> : trips === null ? <p>Loading trips…</p>
      : trips.length === 0 ? <p>No saved trips yet.</p>
      : <ul>{trips.map(trip => <li key={trip.id}><Link to={`/trips/${trip.id}`}>{trip.title}</Link></li>)}</ul>}
  </section>
}
