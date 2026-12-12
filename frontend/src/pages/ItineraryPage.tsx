import { useEffect, useState } from 'react'
import { useParams, useSearchParams } from 'react-router-dom'
import { getVersion, MOCK_CASES } from '../api/runs'
import type { MockCase } from '../api/runs'
import { USE_MOCK } from '../api/trips'
import type { Version } from '../types/smarttrip'
import ValidationBanner from '../components/ValidationBanner'
import BudgetSummary from '../components/BudgetSummary'
import Timeline from '../components/Timeline'

// version_id of each mock case (from tokyoCases.json)
const MOCK_VERSION_IDS: Record<MockCase, string> = {
  baseline: '00000000-0000-4000-8000-000000000040',
  transfer_conflict: '00000000-0000-4000-8000-000000000041',
  missing_fx: '00000000-0000-4000-8000-000000000042',
}

const caseButton = 'rounded-md border border-[#086053] px-3 py-1.5 font-semibold text-[#07564c] aria-pressed:bg-[#086053] aria-pressed:text-white'

export default function ItineraryPage() {
  const { id } = useParams()
  const [searchParams, setSearchParams] = useSearchParams()
  const versionParam = searchParams.get('version')
  const [mockCase, setMockCase] = useState<MockCase>('baseline')
  const [version, setVersion] = useState<Version | null>(null)
  const [error, setError] = useState('')
  const versionId = versionParam ?? MOCK_VERSION_IDS[mockCase]

  useEffect(() => {
    let ignore = false
    setVersion(null)
    setError('')
    getVersion(id ?? '', versionId)
      .then(v => { if (!ignore) setVersion(v) })
      .catch(e => { if (!ignore) setError(e.message) })
    return () => { ignore = true }
  }, [id, versionId])

  return <section className="mx-auto grid max-w-6xl gap-4">
    {USE_MOCK && <div className="flex flex-wrap items-center gap-2">
      <span className="rounded bg-[#fff1c2] px-2 py-0.5 text-sm font-bold text-[#5c4300]">MOCK</span>
      {MOCK_CASES.map(c =>
        <button key={c.id} type="button" className={caseButton}
          aria-pressed={!versionParam && mockCase === c.id}
          onClick={() => { setMockCase(c.id); setSearchParams({}) }}>
          {c.label}
        </button>
      )}
    </div>}

    {error && <p role="alert">{error}</p>}
    {!version && !error && <p>Loading itinerary…</p>}

    {version && <>
      <h1>Version {version.version_num} · {version.state}</h1>
      <ValidationBanner status={version.validation.status}
        reasons={version.validation.reasons} />
      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(18rem,1fr)]">
        <Timeline items={version.items} ruleResults={version.validation.schedule?.rule_results ?? []} />
        <BudgetSummary budget={version.validation.budget} />
      </div>
      {version.validation.assumptions.length > 0 && <p className="text-[#4e615b]">
        Assumptions: {version.validation.assumptions.join(' ')}
      </p>}
    </>}
  </section>
}