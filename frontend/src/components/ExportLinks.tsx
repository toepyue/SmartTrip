import { USE_MOCK } from '../api/trips'
import type { Version } from '../types/smarttrip'

const linkStyle = 'rounded-md bg-[#086053] px-4 py-2 font-semibold text-white! no-underline! hover:bg-[#07564c]'

export default function ExportLinks({ version }: { version: Version }) {
  const base = `/api/v1/trips/${encodeURIComponent(version.trip_id)}/versions/${encodeURIComponent(version.version_id)}/export`

  return <section aria-labelledby="export-heading" className="grid gap-3 rounded-xl border border-[#cddad5] bg-white p-5">
    <h2 id="export-heading" className="text-lg font-bold">Export</h2>
    {USE_MOCK ? <p className="text-[#4e615b]">
      Export creates files on the SmartTrip server, so it is available when the app is connected to the backend.
    </p> : <>
      <p className="text-[#4e615b]">
        Download this version as a file. SmartTrip never adds anything to your calendar by itself.
      </p>
      <div className="flex flex-wrap gap-3">
        <a href={`${base}?format=html`} download className={linkStyle}>Download itinerary (HTML)</a>
        <a href={`${base}?format=ics`} download className={linkStyle}>Download calendar file (.ics)</a>
      </div>
    </>}
  </section>
}
