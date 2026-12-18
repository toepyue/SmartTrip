import { CalendarPlus, FileDown } from 'lucide-react'
import { USE_MOCK } from '../api/trips'
import type { Version } from '../types/smarttrip'

export default function ExportLinks({ version }: { version: Version }) {
  const base = `/api/v1/trips/${encodeURIComponent(version.trip_id)}/versions/${encodeURIComponent(version.version_id)}/export`

  return <section aria-labelledby="export-heading" className="st-card result-panel flex flex-wrap items-center justify-between gap-4">
    <div>
      <h2 id="export-heading">Export</h2>
      <p className="mt-1 text-sm text-[var(--muted)]">
        {USE_MOCK ? 'Connect to the SmartTrip server to download files.' : 'Download a copy or import the calendar file yourself.'}
      </p>
    </div>
    {!USE_MOCK && <div className="flex flex-wrap gap-3">
      <a href={`${base}?format=html`} download className="result-action">
        <FileDown size={17} aria-hidden="true" /> Download itinerary (HTML)
      </a>
      <a href={`${base}?format=ics`} download className="result-action">
        <CalendarPlus size={17} aria-hidden="true" /> Download calendar file (.ics)
      </a>
    </div>}
  </section>
}
