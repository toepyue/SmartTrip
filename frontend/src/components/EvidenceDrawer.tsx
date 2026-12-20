import { X } from 'lucide-react'
import { useEffect, useRef } from 'react'
import type { Source } from '../types/smarttrip'
import type { MouseEvent } from 'react'

const CATEGORY: Record<string, string> = {
  transport: 'Transport', lodging: 'Hotel', route: 'Route', weather: 'Weather', fx: 'Exchange rate', calendar: 'Calendar',
}

const FIELD_LABEL: Record<string, string> = {
  kind: 'Transport', price: 'Price', amount: 'Price', currency: 'Currency', round_trip: 'Round trip',
  depart_utc: 'Departs', arrive_utc: 'Arrives',
  departure_time_utc: 'Departs', arrival_time_utc: 'Arrives',
  departure_airport: 'From airport', arrival_airport: 'To airport',
  airline: 'Airline', flight_number: 'Flight', stops: 'Stops',
  duration_minutes: 'Duration (min)', cabin_class: 'Cabin',
  return_flight_number: 'Return flight', return_departure_airport: 'Return from',
  return_arrival_airport: 'Return to', return_departure_time_utc: 'Return departs',
  return_arrival_time_utc: 'Return arrives', return_stops: 'Return stops',
  return_duration_minutes: 'Return duration (min)',
  name: 'Hotel', hotel_code: 'Hotel code', zone_name: 'Area', room_name: 'Room', room_code: 'Room code',
  board: 'Board', net: 'Rate per night',
  price_per_night: 'Price per night', nights: 'Nights', total: 'Total',
  commute_to_office_min: 'Commute to office (min)', local_transport_total: 'Local transport total',
  from: 'From', to: 'To', duration_min: 'Duration (min)', transit_mode: 'Transit mode',
  departure_local: 'Recommended leave', arrival_local: 'Estimated arrival',
  buffer_min: 'Buffer (min)', distance_km: 'Distance (km)',
  lines: 'Subway / transit lines', boarding_station: 'Boarding station',
  alighting_station: 'Alighting station', transfers: 'Transfers',
  walk_minutes: 'Walking (min)', road_minutes: 'Road driving (min)',
  airport_exit_minutes: 'Airport exit buffer (min)',
  method: 'Estimation method', estimated: 'Estimated', disclaimer: 'Note',
  rate: 'Exchange rate', provider: 'Provider', segments: 'Flight segments',
}

function formatInstant(utc: string, tz: string) {
  return new Intl.DateTimeFormat('en-GB', {
    timeZone: tz, day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).format(new Date(utc))
}

function formatValue(key: string, value: unknown, tz: string): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'string' && key.endsWith('_utc')) return formatInstant(value, tz)
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (key === 'segments' && Array.isArray(value)) {
    return value.map(leg => leg?.origin && leg?.destination
      ? [leg.airline, leg.flight_number, leg.origin + ' → ' + leg.destination].filter(Boolean).join(' ')
      : 'Details unavailable'
    ).join(' · ')
  }
  if (Array.isArray(value)) return value.join(', ')
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

export default function EvidenceDrawer({ sourceId: requestedId, source: requestedSource, tz, onClose }: {
  sourceId: string | null; source: Source | undefined; tz: string; onClose: () => void
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const lastRef = useRef<{ id: string; source: Source | undefined } | null>(null)
  if (requestedId) lastRef.current = { id: requestedId, source: requestedSource }
  const sourceId = requestedId ?? lastRef.current?.id ?? null
  const source = requestedId ? requestedSource : lastRef.current?.source

  useEffect(() => {
    const dialog = ref.current
    if (!dialog) return
    if (requestedId && !dialog.open) dialog.showModal()
    if (!requestedId && dialog.open) dialog.close()
  }, [requestedId])

  function closeOnOutsideClick(e: MouseEvent<HTMLDialogElement>) {
    const box = e.currentTarget.getBoundingClientRect()
    const inside = e.clientX >= box.left && e.clientX <= box.right && e.clientY >= box.top && e.clientY <= box.bottom
    if (!inside) e.currentTarget.close()
  }

  const steps = Array.isArray(source?.payload?.steps)
    ? (source?.payload?.steps as unknown[]).map(String).filter(Boolean)
    : []

  return <dialog ref={ref} onClose={onClose} onClick={closeOnOutsideClick} aria-labelledby="evidence-title"
    className="evidence-drawer m-0 ml-auto h-full max-h-none w-full max-w-md bg-white p-0 shadow-2xl">
    {sourceId && <div className="grid gap-4 p-6">
      <div className="flex items-start justify-between gap-3 border-b border-[var(--line)] pb-3">
        <div className="min-w-0">
          <p className="text-xs font-semibold uppercase tracking-wide text-[var(--muted)]">Evidence record</p>
          <h2 id="evidence-title" className="mt-0.5 truncate text-lg font-bold text-[var(--ink)]" title={sourceId}>
            {sourceId}
          </h2>
        </div>
        <button type="button" onClick={() => ref.current?.close()} autoFocus
          className="result-action shrink-0">
          <X size={16} aria-hidden="true" /> Close
        </button>
      </div>

      {!source ? <p className="rounded-lg border-2 border-[#b58100] bg-[#fff8e1] p-3 text-sm">
        No details for this source in this version. Treat the related price or time as unverified.
      </p> : <>
        <div className="flex flex-wrap gap-2">
          <span className={source.mode === 'LIVE'
            ? 'rounded-md bg-[var(--wash)] px-2.5 py-0.5 text-xs font-bold text-[var(--blue)]'
            : 'rounded-md bg-[#fff1c2] px-2.5 py-0.5 text-xs font-bold text-[#5c4300]'}>{source.mode}</span>
          <span className="rounded-md bg-[var(--wash)] px-2.5 py-0.5 text-xs font-semibold text-[var(--ink)]">
            {CATEGORY[source.category] ?? source.category}
          </span>
        </div>
        <dl className="grid grid-cols-[minmax(0,40%)_minmax(0,1fr)] gap-x-3 gap-y-1.5 rounded-lg bg-[var(--wash)] p-3 text-sm">
          <dt className="font-semibold text-[var(--ink)]">Observed</dt><dd>{formatInstant(source.observed_at, tz)}</dd>
          <dt className="font-semibold text-[var(--ink)]">Expires</dt><dd>{formatInstant(source.expires_at, tz)}</dd>
        </dl>
        <section>
          <h3 className="text-sm font-bold text-[var(--ink)]">Details</h3>
          <dl className="mt-2 grid grid-cols-[minmax(0,40%)_minmax(0,1fr)] gap-x-3 gap-y-1.5 text-sm">
            {Object.entries(source.payload)
              .filter(([k, v]) => !['source_id', 'note', 'rateKey', 'ignav_id', 'provider_observed_at', 'steps', 'latitude', 'longitude'].includes(k) && v !== null && v !== undefined && !(Array.isArray(v) && v.length === 0))
              .map(([key, value]) => <div key={key} className="contents">
                <dt className="text-[var(--muted)]">{FIELD_LABEL[key] ?? key.replace(/_utc$/, '').replace(/_/g, ' ')}</dt>
                <dd className="wrap-break-word font-medium text-[var(--ink)]">{formatValue(key, value, tz)}</dd>
              </div>)}
          </dl>
        </section>
        {steps.length > 0 && (
          <section className="rounded-lg border border-[var(--line)] bg-[var(--wash)] p-3">
            <h3 className="text-sm font-bold text-[var(--ink)]">Suggested transit steps</h3>
            <ol className="mt-1.5 list-decimal space-y-1 pl-4 text-sm text-[var(--muted)]">
              {steps.map((st, idx) => <li key={idx}>{st}</li>)}
            </ol>
          </section>
        )}
        <p className="text-xs leading-relaxed text-[var(--muted)]">
          Times shown in {tz}. {source.mode === 'LIVE'
            ? 'Live quote or route estimate snapshot — no real booking or payment is made.'
            : 'Demo data only — no real booking is possible.'}
        </p>
      </>}
    </div>}
  </dialog>
}
