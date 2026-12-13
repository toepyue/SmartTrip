import { useEffect, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { getVersion, listVersions, MOCK_CASES } from '../api/runs'
import type { MockCase } from '../api/runs'
import { USE_MOCK } from '../api/trips'
import type { Version, VersionList } from '../types/smarttrip'
import ValidationBanner from '../components/ValidationBanner'
import BudgetSummary from '../components/BudgetSummary'
import Timeline from '../components/Timeline'
import EvidenceDrawer from '../components/EvidenceDrawer'
import VersionActions from '../components/VersionActions'
import ExportLinks from '../components/ExportLinks'
import { usePageTitle } from '../lib/usePageTitle'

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
  const [openSource, setOpenSource] = useState<string | null>(null)
  const [list, setList] = useState<VersionList | null>(null)
  const [noVersions, setNoVersions] = useState(false)
  const versionId = versionParam ?? (USE_MOCK ? MOCK_VERSION_IDS[mockCase] : null)
  const activeCase = (Object.keys(MOCK_VERSION_IDS) as MockCase[]).find(c => MOCK_VERSION_IDS[c] === versionId)

  useEffect(() => {
    if (versionId) return
    let ignore = false
    setNoVersions(false)
    listVersions(id ?? '')
      .then(list => {
        if (ignore) return
        const pick = list.current_accepted_version_id ?? list.versions[0]?.version_id
        if (pick) setSearchParams({ version: pick }, { replace: true })
        else setNoVersions(true)
      })
      .catch(e => { if (!ignore) setError(e.message) })
    return () => { ignore = true }
  }, [id, versionId, setSearchParams])

  useEffect(() => {
    if (!versionId) return
    let ignore = false
    setVersion(null)
    setError('')
    getVersion(id ?? '', versionId)
      .then(v => { if (!ignore) setVersion(v) })
      .catch(e => { if (!ignore) setError(e.message) })
    listVersions(id ?? '')
      .then(l => { if (!ignore) setList(l) })
      .catch(e => { if (!ignore) setError(e.message) })
    return () => { ignore = true }
  }, [id, versionId])

  const acceptedId = list?.current_accepted_version_id ?? null
  const compareTarget = !acceptedId || !version ? undefined
    : version.state === 'Candidate' && version.version_id !== acceptedId ? version
    : version.version_id === acceptedId
      ? list?.versions.find(v => v.state === 'Candidate' && v.validation_status === 'Valid against evidence')
      : undefined

  usePageTitle(version ? `Version ${version.version_num} · ${version.state}` : noVersions ? 'No itinerary yet' : error ? 'Itinerary' : null)

  return <section className="mx-auto grid max-w-6xl gap-4">
    {USE_MOCK && <div className="flex flex-wrap items-center gap-2">
      <span className="rounded bg-[#fff1c2] px-2 py-0.5 text-sm font-bold text-[#5c4300]">MOCK</span>
      {MOCK_CASES.map(c =>
        <button key={c.id} type="button" className={caseButton}
          aria-pressed={activeCase === c.id}
          onClick={() => { setMockCase(c.id); setSearchParams({}) }}>
          {c.label}
        </button>
      )}
    </div>}

    {error && <p role="alert">{error}</p>}
    {noVersions && <section className="rounded-xl border border-[#cddad5] bg-white p-5">
      <h1>No itinerary yet</h1>
      <p className="mt-2">This trip has not been planned yet.</p>
      <Link to="/trips/new" className="mt-3 inline-block font-semibold">Plan a trip</Link>
    </section>}
    {!version && !error && !noVersions && <p>Loading itinerary…</p>}

    {version && <>
      <h1>Version {version.version_num} · {version.state}</h1>
      {version.validation.ai_assisted !== undefined && <p>Live flight quotes from Google Flights via SerpApi · {version.validation.ai_assisted ? 'Selected with DeepSeek' : 'Lowest combined fare'}</p>}
      {(version.validation.day_ideas?.length ?? 0) > 0 && <section className="rounded-xl border border-[#cddad5] bg-white p-5">
        <h2 className="font-bold">Suggested activities · DeepSeek</h2>
        <ul>{version.validation.day_ideas?.map(idea => <li key={idea.day}>{idea.day} · {idea.activity}</li>)}</ul>
      </section>}
      <ValidationBanner status={version.validation.status}
        reasons={version.validation.reasons} />
      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(18rem,1fr)]">
        <Timeline items={version.items} ruleResults={version.validation.schedule?.rule_results ?? []}
          onOpenEvidence={setOpenSource} />
        <BudgetSummary budget={version.validation.budget} />
      </div>
      <VersionActions version={version} currentAcceptedId={list?.current_accepted_version_id ?? null}
        compareTo={compareTarget && {
          to: `/trips/${version.trip_id}/compare?candidate=${compareTarget.version_id}`,
          label: compareTarget.version_id === version.version_id
            ? 'Compare with your accepted plan'
            : `Compare with newer candidate (version ${compareTarget.version_num})`,
        }}
        simulateTo={version.state === 'Accepted' && version.validation.ai_assisted === undefined ? `/trips/${version.trip_id}/simulate?version=${version.version_id}` : undefined}
        onChanged={updated => {
          setVersion(updated)
          listVersions(id ?? '').then(setList).catch(() => {})
        }} />

      <ExportLinks version={version} />

      {version.validation.assumptions.length > 0 && <p className="text-[#4e615b]">
        Assumptions: {version.validation.assumptions.join(' ')}
      </p>}

      {version.evidence.length > 0 && <section className="rounded-xl border border-[#cddad5] bg-white p-5">
        <h2 className="text-lg font-bold">Sources</h2>
        <ul className="mt-2 flex flex-wrap gap-2">
          {version.evidence.map(src => <li key={src.source_id}>
            <button type="button" onClick={() => setOpenSource(src.source_id)}
              className="rounded border border-[#71837e] px-2 py-0.5 text-sm">{src.source_id} · {src.mode}</button>
          </li>)}
        </ul>
      </section>}

      <EvidenceDrawer sourceId={openSource} source={version.evidence.find(s => s.source_id === openSource)}
        tz={version.items[0]?.tz ?? 'UTC'} onClose={() => setOpenSource(null)} />
    </>}
  </section>
}