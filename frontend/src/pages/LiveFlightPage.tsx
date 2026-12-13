import { useRef, useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api } from '../api/client'
import { usePageTitle } from '../lib/usePageTitle'

export default function LiveFlightPage() {
  usePageTitle('Plan with live flights')
  const navigate = useNavigate()
  const last = useRef({ body: '', key: '' })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [start, setStart] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const form = new FormData(event.currentTarget)
    const body = JSON.stringify({
      origin: form.get('origin'), destination: form.get('destination'), start_date: start,
      end_date: form.get('return'), model_consent: form.get('ai') === 'on',
    })
    if (body !== last.current.body) last.current = { body, key: crypto.randomUUID() }
    setError('')
    setBusy(true)
    try {
      const result = await api<{ trip_id: string; version_id: string }>('/api/v1/flight-itineraries', {
        method: 'POST', body, headers: { 'Idempotency-Key': last.current.key },
      })
      navigate('/trips/' + result.trip_id + '?version=' + result.version_id)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not reach the flight planner.')
    } finally { setBusy(false) }
  }

  const input = 'rounded-md border border-[#71837e] bg-white px-3 py-2 font-normal'
  return <section className="mx-auto grid max-w-2xl gap-4">
    <h1>Plan with live flights</h1>
    <p>Search two one-way fares for one adult, in CNY. Enter a city or a three-letter airport code.</p>
    <form onSubmit={submit} aria-busy={busy} className="grid gap-4 rounded-xl border border-[#cddad5] bg-white p-5">
      <fieldset disabled={busy} className="grid gap-4 sm:grid-cols-2">
        <label className="grid gap-1 font-semibold">From<input className={input} name="origin" placeholder="Shanghai or PVG" required maxLength={80} /></label>
        <label className="grid gap-1 font-semibold">To<input className={input} name="destination" placeholder="New York or JFK" required maxLength={80} /></label>
        <label className="grid gap-1 font-semibold">Outbound date<input type="date" className={input} name="start" value={start} required onChange={e => setStart(e.target.value)} /></label>
        <label className="grid gap-1 font-semibold">Return departure date<input type="date" className={input} name="return" min={start || undefined} required /></label>
        <label className="flex items-start gap-2 sm:col-span-2"><input className="mt-1" name="ai" type="checkbox" />
          Allow DeepSeek to compare flight options and suggest activities on full days at the destination.</label>
      </fieldset>
      <p className="text-sm text-[#4e615b]">Searches Google Flights via SerpApi. Each date is local to its departure airport. Trips span 1–7 days.</p>
      {error && <p role="alert" className="font-semibold text-[#8f2632]">{error}</p>}
      <button disabled={busy} className="rounded-md bg-[#086053] px-4 py-2.5 font-semibold text-white disabled:opacity-60">
        {busy ? 'Checking flights and preparing your itinerary…' : 'Generate flight itinerary'}
      </button>
    </form>
    <Link to="/trips/demo">Open the Tokyo demo with sample flights and hotels</Link>
  </section>
}
