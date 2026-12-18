import { useEffect, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import {
  ArrowUpRight, Camera, Check, ChevronRight, Landmark, MapPin, MapPinned, Pencil,
  Plus, Search, Utensils, X,
} from 'lucide-react'
import { api } from '../api/client'
import { usePageTitle } from '../lib/usePageTitle'
import { tripIdeas } from '../lib/tripIdeas'
import './TripsListPage.css'

type Trip = { id: string; title: string }
const ideaIcons = [Utensils, Landmark, Camera]

function SavedTrip({ trip, onRename }: { trip: Trip; onRename: (updated: Trip) => void }) {
  const [editing, setEditing] = useState(false)
  const [title, setTitle] = useState(trip.title)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  function cancel() {
    setTitle(trip.title)
    setEditing(false)
    setError('')
  }

  async function rename(e: FormEvent) {
    e.preventDefault()
    if (!title.trim() || busy) return
    if (title.trim() === trip.title) return cancel()
    setBusy(true)
    try {
      const updated = await api<Trip>('/api/v1/trips/' + encodeURIComponent(trip.id), {
        method: 'PATCH', body: JSON.stringify({ title: title.trim() }),
      })
      onRename(updated)
      setTitle(updated.title)
      setEditing(false)
      setError('')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to rename this trip.')
    } finally {
      setBusy(false)
    }
  }

  return <li className="st-card saved-trip">
    {editing ? <form onSubmit={rename} onKeyDown={e => { if (!busy && e.key === 'Escape') cancel() }}>
      <input autoFocus maxLength={80} aria-label="Trip name" value={title} disabled={busy}
        onChange={e => setTitle(e.target.value)} />
      <button type="submit" aria-label="Save name" disabled={!title.trim() || busy}><Check size={18} /></button>
      <button type="button" aria-label="Cancel rename" disabled={busy} onClick={cancel}><X size={18} /></button>
      {error && <p className="account-error" role="alert">{error}</p>}
    </form> : <>
      <Link to={'/trips/' + encodeURIComponent(trip.id)}>
        <span className="trip-icon"><MapPinned size={21} aria-hidden="true" /></span>
        <span className="trip-title">{trip.title}</span>
        <span className="trip-open">View itinerary <ChevronRight size={15} aria-hidden="true" /></span>
      </Link>
      <button type="button" className="trip-rename" title="Rename trip" aria-label={'Rename ' + trip.title}
        onClick={() => setEditing(true)}><Pencil size={16} /></button>
    </>}
  </li>
}

export default function TripsListPage() {
  const [trips, setTrips] = useState<Trip[] | null>(null)
  const [error, setError] = useState('')
  const [query, setQuery] = useState('')
  const [attempt, setAttempt] = useState(0)
  usePageTitle('My trips')

  useEffect(() => {
    const controller = new AbortController()
    api<Trip[]>('/api/v1/trips', { signal: controller.signal })
      .then(setTrips)
      .catch(e => { if (!controller.signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [attempt])

  const shown = trips?.filter(t => t.title.toLowerCase().includes(query.trim().toLowerCase()))
  return (
    <section className="trip-library">
      <div className="trip-cover">
        <h1>Where to next<span>?</span></h1>
        <p>Bring flights, stays and daily plans together in one itinerary.</p>
        <Link to="/trips/new" className="primary-action"><Plus size={19} aria-hidden="true" />Plan a trip</Link>
        <small><MapPin size={14} aria-hidden="true" />Lauterbrunnen, Switzerland</small>
      </div>

      <div className="library-head">
        <h2>My trips {trips && trips.length > 0 && <span>{trips.length}</span>}</h2>
        {trips && trips.length > 0 && <label className="library-filter">
          <Search size={17} aria-hidden="true" /><span className="sr-only">Search trips</span>
          <input type="search" placeholder="Search trips" value={query} onChange={e => setQuery(e.target.value)} />
        </label>}
      </div>
      {error ? (
        <p role="alert" className="account-error">{error} <button onClick={() => {
          setError(''); setAttempt(attempt + 1)
        }} className="font-bold underline">Retry</button></p>
      ) : !shown ? (
        <p role="status" className="text-[var(--muted)]">Loading trips…</p>
      ) : !trips?.length ? (
        <>
          <p className="library-hint">Your saved trips will appear here. Pick an idea to start with a destination and interests.</p>
          <ul className="trip-grid">
            {tripIdeas.map((idea, i) => {
              const Icon = ideaIcons[i]
              return <li key={idea.destination}>
                <Link className="st-card trip-idea" to="/trips/new" state={{ idea: idea.destination }}>
                  <span className="trip-icon"><Icon size={21} aria-hidden="true" /></span>
                  <span><strong>{idea.destination}</strong><small>{idea.preferences}</small></span>
                  <ArrowUpRight size={18} aria-hidden="true" />
                </Link>
              </li>
            })}
          </ul>
        </>
      ) : !shown.length ? (
        <p role="status" className="library-hint">No trips found. <button className="account-switch" onClick={() => setQuery('')}>Clear search</button></p>
      ) : (
        <ul className="trip-grid">
          {shown.map(trip => <SavedTrip key={trip.id} trip={trip} onRename={updated => {
            setTrips(items => items && items.map(item => item.id === updated.id ? updated : item))
            setQuery('')
          }} />)}
        </ul>
      )}
    </section>
  )
}
