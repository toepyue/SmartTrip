import { useEffect, useRef } from 'react'
import type { Source } from '../types/smarttrip'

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
  name: 'Hotel', hotel_code: 'Hotel code', room_name: 'Room', room_code: 'Room code',
  board: 'Board', net: 'Rate per night',
  price_per_night: 'Price per night', nights: 'Nights', total: 'Total',
  commute_to_office_min: 'Commute to office (min)', local_transport_total: 'Local transport total',
  from: 'From', to: 'To', duration_min: 'Duration (min)', method: 'Estimation method',
  estimated: 'Estimated', rate: 'Exchange rate', provider: 'Provider',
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
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

export default function EvidenceDrawer({ sourceId, source, tz, onClose }: {
  sourceId: string | null; source: Source | undefined; tz: string; onClose: () => void
}) {
  const ref = useRef<HTMLDialogElement>(null)

  useEffect(() => {
    const dialog = ref.current
    if (!dialog) return
    if (sourceId && !dialog.open) dialog.showModal()
    if (!sourceId && dialog.open) dialog.close()
  }, [sourceId])

  return <dialog ref={ref} onClose={onClose} aria-labelledby="evidence-title"
    className="m-0 ml-auto h-full max-h-none w-full max-w-md bg-white p-0 backdrop:bg-black/40">
    {sourceId && <div className="grid gap-4 p-6">
      <div className="flex items-start justify-between gap-3">
        <h2 id="evidence-title" className="text-xl font-bold">Source {sourceId}</h2>
        <button type="button" onClick={() => ref.current?.close()} autoFocus
          className="rounded-md border border-[#086053] px-3 py-1 font-semibold text-[#07564c]">Close</button>
      </div>

      {!source ? <p className="rounded-md border-2 border-[#b58100] bg-[#fff8e1] p-3">
        No details for this source in this version. Treat the related price or time as unverified.
      </p> : <>
        <div className="flex flex-wrap gap-2">
          <span className={source.mode === 'LIVE'
            ? 'rounded bg-[#d6f5e6] px-2 py-0.5 text-sm font-bold text-[#07564c]'
            : 'rounded bg-[#fff1c2] px-2 py-0.5 text-sm font-bold text-[#5c4300]'}>{source.mode}</span>
          <span className="rounded bg-[#e3ece9] px-2 py-0.5 text-sm font-semibold">{CATEGORY[source.category] ?? source.category}</span>
        </div>
        <dl className="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-1">
          <dt className="font-semibold">Observed</dt><dd>{formatInstant(source.observed_at, tz)}</dd>
          <dt className="font-semibold">Expires</dt><dd>{formatInstant(source.expires_at, tz)}</dd>
        </dl>
        <section>
          <h3 className="font-semibold">Details</h3>
          <dl className="mt-1 grid grid-cols-[8rem_1fr] gap-x-3 gap-y-1">
            {Object.entries(source.payload)
              .filter(([k, v]) => !['source_id', 'note', 'rateKey', 'ignav_id', 'provider_observed_at'].includes(k) && v !== null && v !== undefined)
              .map(([key, value]) => <div key={key} className="contents">
                <dt className="text-[#4e615b]">{FIELD_LABEL[key] ?? key.replace(/_utc$/, '').replace(/_/g, ' ')}</dt>
                <dd className="wrap-break-word">{formatValue(key, value, tz)}</dd>
              </div>)}
          </dl>
        </section>
        <p className="text-sm text-[#4e615b]">
          Times shown in {tz}. {source.mode === 'LIVE'
            ? 'Live quote snapshot — no real booking or payment is made.'
            : 'Demo data only — no real booking is possible.'}
        </p>
      </>}
    </div>}
  </dialog>
}
