import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import {
  Check, ChevronRight, MapPin, MapPinned, Pencil, Plus, Search, Trash2, X,
} from 'lucide-react'
import { api, ApiError } from '../api/client'
import { clearTripDrafts } from '../lib/tripDrafts'
import { usePageTitle } from '../lib/usePageTitle'
import './TripsListPage.css'

type Trip = { id: string; title: string }

function SavedTrip({ trip, onRename, onRequestDelete }: {
  trip: Trip; onRename: (updated: Trip) => void; onRequestDelete: (trip: Trip) => void
}) {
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
      <div className="saved-trip-actions">
        <button type="button" title="Rename trip" aria-label={'Rename ' + trip.title}
          onClick={() => setEditing(true)}><Pencil size={16} aria-hidden="true" /></button>
        <button type="button" className="trip-delete" title="Delete trip" aria-label={'Delete ' + trip.title}
          aria-haspopup="dialog" onClick={() => onRequestDelete(trip)}><Trash2 size={17} aria-hidden="true" /></button>
      </div>
    </>}
  </li>
}

export default function TripsListPage({ accountId }: { accountId: string }) {
  const [trips, setTrips] = useState<Trip[] | null>(null)
  const [error, setError] = useState('')
  const [query, setQuery] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [target, setTarget] = useState<Trip | null>(null)
  const [deleting, setDeleting] = useState(false)
  const [deleteError, setDeleteError] = useState('')
  const dialog = useRef<HTMLDialogElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  usePageTitle('My trips')

  useEffect(() => {
    const controller = new AbortController()
    api<Trip[]>('/api/v1/trips', { signal: controller.signal })
      .then(setTrips)
      .catch(e => { if (!controller.signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [attempt])

  useEffect(() => {
    if (target && !dialog.current?.open) dialog.current?.showModal()
  }, [target])

  async function deleteTrip() {
    if (!target || deleting) return
    setDeleting(true)
    setDeleteError('')
    try {
      await api<void>('/api/v1/trips/' + encodeURIComponent(target.id) + '?confirm=true', { method: 'DELETE' })
    } catch (err) {
      // The trip may already have been removed in another tab.
      if (!(err instanceof ApiError && err.status === 404 && err.code === 'NOT_FOUND')) {
        setDeleteError(err instanceof ApiError ? err.message : 'Unable to delete this trip. Please try again.')
        return
      }
    } finally {
      setDeleting(false)
    }
    clearTripDrafts(accountId, target.id)
    setTrips(items => items && items.filter(item => item.id !== target.id))
    dialog.current?.close()
    heading.current?.focus()
  }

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
        <h2 ref={heading} tabIndex={-1}>My trips {trips && trips.length > 0 && <span>{trips.length}</span>}</h2>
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
        <div className="library-empty" role="status">
          <MapPinned size={28} aria-hidden="true" />
          <strong>No saved trips yet</strong>
          <p>Your first itinerary will appear here when you plan a trip.</p>
        </div>
      ) : !shown.length ? (
        <p role="status" className="library-hint">No trips found. <button className="account-switch" onClick={() => setQuery('')}>Clear search</button></p>
      ) : (
        <ul className="trip-grid">
          {shown.map(trip => <SavedTrip key={trip.id} trip={trip} onRequestDelete={setTarget} onRename={updated => {
            setTrips(items => items && items.map(item => item.id === updated.id ? updated : item))
            setQuery('')
          }} />)}
        </ul>
      )}
      <dialog ref={dialog} className="st-card trip-delete-dialog" aria-labelledby="delete-trip-title"
        aria-describedby="delete-trip-warning" onCancel={e => { if (deleting) e.preventDefault() }}
        onClose={() => { setTarget(null); setDeleteError('') }}>
        <h2 id="delete-trip-title">Delete trip?</h2>
        <p id="delete-trip-warning">This will permanently delete <strong>“{target?.title}”</strong>, all its
          itinerary versions and linked chats. This can’t be undone.</p>
        {deleteError && <p className="account-error" role="alert">{deleteError}</p>}
        <div>
          <button type="button" disabled={deleting} onClick={() => dialog.current?.close()}>Cancel</button>
          <button type="button" className="confirm-delete" disabled={deleting} onClick={deleteTrip}>
            {deleting ? 'Deleting…' : 'Delete trip'}
          </button>
        </div>
      </dialog>
    </section>
  )
}
